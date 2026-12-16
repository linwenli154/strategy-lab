"""Opt-in public retrieval. The project keeps small original extracts, not PDFs.

A lookup has a separate zero-price HTTP quota. It never contacts an LLM or sends
the focus question. A report refers to a frozen copy of its inputs.
"""
from copy import deepcopy
from datetime import datetime
import re
from time import monotonic
from uuid import uuid4
from zoneinfo import ZoneInfo

from disclosure_search import normalize_issuer, search_reports
from evidence import SourceReader
from official_transport import official_request, original_url
from original_locator import locate_original
from providers import ServiceError, now
from research_brief import pending, study_for
from service_usage import metered_request
from stat_search import POSTAL_METRICS, search_statistics

LIMITS = dict(global_daily_limit=300, visitor_daily_limit=45, max_search_calls=5)
MAX_ORIGINALS = 16


def current_study(project):
    return (project.get('run') or {}).get('study') or study_for(project, project['question'])


def _identity(subject):
    """Return exact name and optional ticker; neither one alone overrides a mismatch."""
    coded = re.fullmatch(r'(.+?)[（(]([0-9]{6})[）)]', subject)
    name, code = coded.groups() if coded else (subject, '')
    if name == '四川长虹电器股份有限公司' and code == '600839':
        name = '四川长虹'
    return name.removesuffix('股份有限公司'), code


def _term(subject):
    name, code = _identity(subject)
    try:
        return normalize_issuer(code or name)
    except ServiceError:
        return ''


def comparison_terms(project):
    """Only for an unambiguous two-company scope; never send the free-text question."""
    scope = current_study(project)['scope']
    if scope['kind'] != 'comparison' or pending(scope) or len(scope['subjects']) != 2:
        return ()
    terms = tuple(_term(s) for s in scope['subjects'])
    return terms if all(terms) and len(set(terms)) == 2 else ()


def _industry_name(subject):
    return re.sub(r'^(?:全国|中国|国内)', '', subject.removesuffix('行业').removesuffix('产业'))


def _industry_term(name, question):
    for metric in dict.fromkeys(POSTAL_METRICS.values()):
        if not metric.startswith(name):
            continue
        suffix = metric.removeprefix(name).removeprefix('行业')
        if metric in question or suffix and re.search(
                re.escape(name) + r'(?:行业|产业)?的?' + re.escape(suffix), question):
            return metric
    for suffix in ('业务量', '业务收入', '产量', '销量', '保有量', '销售额', '增加值', '营业收入', '总产值'):
        if name + suffix in question:
            return name + suffix
    return name


def search_defaults(project):
    study = current_study(project)
    scope = study['scope']
    names = scope['subjects']
    question = project.get('submitted_question') or project['question']
    years = re.findall(r'(?<!\d)((?:19|20)\d{2})\s*年', question)
    if not years and scope.get('origin') == 'inherited':
        years = re.findall(r'(?<!\d)((?:19|20)\d{2})(?!\d)', study.get('brief', {}).get('period', ''))
    last = datetime.now(ZoneInfo('Asia/Shanghai')).year - 1
    year = int(years[-1]) if years else last
    kind = 'stats' if scope['kind'] == 'industry' else 'reports'
    name = names[0] if names else ''
    if kind == 'stats':
        name = _industry_name(name)
        if name:
            name = _industry_term(name, question)
    else:
        name = _term(name)
    return kind, name, year


def _error(error):
    # No upstream response text, redirected links, server details or key names.
    if error.code.startswith(('usage_', 'free_')):
        return '公开检索额度已用完或暂时不可用，本轮已停止。'
    if error.http_status:
        return f'官方来源返回 HTTP {error.http_status}'
    if error.code == 'official_size':
        return '文件超过单份读取上限'
    if error.code == 'official_incomplete':
        return '文件不完整'
    if error.code == 'lookup_limit':
        return '已达到单次检索的请求或时间上限。'
    if error.code == 'issuer_mismatch':
        return '证券简称与代码未能同时匹配公告目录，请核对后重试。'
    if error.code in ('network_error', 'official_address', 'request_deadline_exceeded'):
        return '当前网络未能读到官方来源'
    return '未能确认正文与检索条件相符，或原文无法读取'


def _reports(term, year, transport, focus):
    rows = search_reports(term, year, transport=transport)
    if '摘要' in focus:
        rows.sort(key=lambda c: not c.get('summary'))
    yield from rows
    # A ticker query can return only the full file. If it couldn't be used,
    # check the same index by its exact exchange abbreviation for the summary.
    # This generator is never advanced after a successful read or a quota stop.
    if len(rows) == 1 and term.isdigit():
        for alternate in search_reports(rows[0]['issuer'], year, transport=transport):
            if alternate['code'] == rows[0]['code'] and alternate['url'] != rows[0]['url']:
                yield alternate


def _checked_reports(scope, candidates):
    identities = [_identity(s) for s in scope['subjects']]
    for candidate in candidates:
        issuer, ticker = candidate['issuer'], candidate['code']
        for name, code in identities:
            if code and (name == issuer or code == ticker) and (name, code) != (issuer, ticker):
                raise ServiceError('证券简称与代码不符。', code='issuer_mismatch')
        yield candidate


def collect_comparison(project, visitor, year, *, transport=None):
    """Two independent, metered lookups. Keep each result even if the other fails."""
    terms = comparison_terms(project)
    if not terms:
        raise ServiceError('请先确认两家不同的企业。')
    batch = uuid4().hex
    for term in terms:
        event = collect(project, visitor, 'reports', term, year, transport=transport)
        event['batch'] = batch
    return list(reversed(project['public_library']['history'][:2]))


def _read_first(library, event, candidates, transport, focus):
    from financial_checks import annual_target
    _, metric = annual_target(focus)
    fallback = None
    seen = set()
    choices = iter(candidates)
    while len(seen) < 3:
        try:
            candidate = next(choices)
        except StopIteration:
            break
        except ServiceError as exc:
            if not fallback:
                raise
            event['failures'].append(dict(title='补查同期摘要', url=fallback[0]['url'], reason=_error(exc)))
            break
        # A readable full report may still have an ambiguous numeric table.
        # Try the companion summary, never an older or differently revised edition.
        if fallback:
            previous = fallback[0]
            if (not candidate.get('summary')
                    or any(candidate.get(k) != previous.get(k) for k in ('issuer', 'code', 'year', 'published_at'))
                    or candidate['title'].partition('报告摘要')[-1] != previous['title'].partition('报告')[-1].removeprefix('全文')):
                continue
        url = candidate['url']
        if url in seen or not original_url(url):
            continue
        seen.add(url)
        try:
            source = SourceReader(timeout=14, transport=transport).read(url)
            if source['url'] != url:
                raise ServiceError('原文地址发生变化。')
            item = locate_original(candidate, source, focus=focus)
            if candidate.get('issuer'):
                from annual_evidence import extract_annual
                if rows := extract_annual(candidate, source, item):
                    item['numeric_rows'] = rows
        except ServiceError as exc:
            event['failures'].append(dict(title=candidate['title'], url=url, reason=_error(exc)))
            if exc.code.startswith(('usage_', 'free_', 'lookup_')):
                if fallback:
                    break
                event['error'] = _error(exc)
                return
            continue
        target = next((r for r in item.get('numeric_rows', []) if r['metric'] == metric), None)
        if target and candidate.get('issuer'):
            # Library, source list, report and exports must open the same row.
            # A bare keyword hit can be total profit instead of parent profit.
            item.update(page=target['page'], location=target['location'], excerpt=target['quote'])
        elif metric and candidate.get('issuer'):
            if fallback:
                continue
            if not candidate.get('summary'):
                fallback = (candidate, item)
                continue
        if fallback:
            event['table_fallback'] = True
            event['failures'].append(dict(title=fallback[0]['title'], url=fallback[0]['url'],
                reason='全文未定位到可复算的指标表，已改用同期官方摘要。'))
        return _keep_original(library, event, candidate, item)
    if fallback:
        return _keep_original(library, event, *fallback)
    event['error'] = ('原文未能通过核对。可补查或调整检索词。' if seen else
                      '目录中没有匹配项。请核对年份、证券简称或统计关键词。')


def _keep_original(library, event, candidate, item):
    url = candidate['url']
    item.update({k: candidate[k] for k in ('issuer', 'code', 'keyword', 'summary') if k in candidate})
    records = library['items']
    previous = next((r for r in records if r['content_hash'] == item['content_hash']), None)
    if previous:
        item['id'] = previous['id']
        # One document can answer several questions. Keep up to four
        # different locations without counting them as independent sources.
        last_hit = {k: previous[k] for k in ('page','location','excerpt','keyword') if k in previous}
        if previous.get('keyword'):
            last_hit['numeric_rows'] = previous.get('numeric_rows', [])
        previous_hits = [last_hit, *previous.get('other_hits', [])]
        others = [hit for hit in previous_hits if (hit['location'], hit['excerpt'], hit.get('keyword')) !=
                  (item['location'], item['excerpt'], item.get('keyword'))]
        if others:
            item['other_hits'] = others[:3]
        records.remove(previous)
        event['repeat'] = True
    elif len(records) >= MAX_ORIGINALS:
        event['error'] = '项目原文已达 16 份，请另建项目。'
        return
    else:
        item['id'] = 'P' + str(len(records) + 1)
    # Keep changed originals for inspection, but do not use both editions
    # as corroboration. A summary is a distinct, explicitly labelled work.
    for prior in records:
        if prior['url'] == url or (item.get('code') and
                (prior.get('code'), prior['year'], prior.get('summary')) ==
                (item['code'], item['year'], item.get('summary'))):
            prior['superseded'] = True
    records.insert(0, item)
    event.update(result=item['id'], url=url, content_hash=item['content_hash'])


def collect(project, visitor, kind, term, year, *, transport=None, publisher=None):
    """Explicit foreground action. Redo discovery even on retry, never replay a saved URL."""
    if project.get('workspace_kind') != 'ai' or project.get('research_case'):
        raise ServiceError('当前项目不支持外部检索。')
    if pending(current_study(project)['scope']) or (project.get('run') or {}).get('status') == 'needs_clarification':
        raise ServiceError('请先在研究报告中确认对象。')
    if kind not in ('reports', 'stats') or not isinstance(term, str):
        raise ServiceError('请选择公开资料类型。')
    term = normalize_issuer(term) if kind == 'reports' else term.strip()
    if kind == 'stats' and not re.fullmatch(r'[\u3400-\u9fffA-Za-z0-9]{2,28}', term):
        raise ServiceError('请填写 2 至 28 个字的统计关键词。')
    this_year = datetime.now(ZoneInfo('Asia/Shanghai')).year
    if type(year) is not int or not 1990 <= year <= this_year - int(kind == 'reports'):
        raise ServiceError('请核对资料年份，年报仅支持已结束的年度。')
    library = deepcopy(project.get('public_library') or dict(items=[], history=[]))
    attempt = uuid4().hex
    event = dict(kind=kind, term=term, year=year, at=now(), failures=[], calls=0,
                 turn=(project.get('run') or {}).get('id', ''))
    deadline = monotonic() + 35

    def request(url, **kwargs):
        remaining = deadline - monotonic()
        if remaining <= 0 or event['calls'] >= LIMITS['max_search_calls']:
            raise ServiceError('本轮公开检索已结束。', code='lookup_limit')
        kwargs['timeout'] = min(remaining, kwargs['timeout'])
        with metered_request('public-originals', visitor, attempt, 'search', LIMITS):
            event['calls'] += 1
            return (transport or official_request)(url, **kwargs)

    try:
        focus = project.get('submitted_question') or project['question']
        candidates = (_checked_reports(current_study(project)['scope'], _reports(term, year, request, focus))
                      if kind == 'reports'
                      else search_statistics(term, year, transport=request, publisher=publisher))
        _read_first(library, event, candidates, request, focus)
    except ServiceError as exc:
        event['error'] = _error(exc) if exc.code != 'service_error' else '未能读取完整目录，请核对检索词或稍后补查。'
    library['history'] = [event, *library['history'][:11]]
    project['public_library'] = library
    return event


def matching_originals(project, study, question):
    """Never infer group scope from a subsidiary. Keep each project's corpus separate."""
    if project.get('workspace_kind') != 'ai' or project.get('research_case') or pending(study['scope']):
        return []
    scope = study['scope']
    subjects = scope['subjects']
    if scope.get('origin') == 'inherited' and not re.search(r'(?<!\d)(?:19|20)\d{2}(?!\d)', question):
        question += ' ' + study.get('brief', {}).get('period', '')
    years = set(re.findall(r'(?<!\d)((?:19|20)\d{2})(?=\s*(?:年|[-~至—、]))', question))
    for a, b in re.findall(r'(\d{4})\s*年?\s*[-~至—]\s*(\d{4})', question):
        if 0 < int(b)-int(a) <= 30:
            years.update(str(y) for y in range(int(a), int(b)+1))
    industries = [_industry_name(s) for s in subjects if s.endswith(('行业', '产业'))]
    postal = {metric for metric in POSTAL_METRICS.values() if metric in question}
    if not postal:
        postal = {term for name in industries if name and
                  (term := _industry_term(name, question)) in POSTAL_METRICS.values()}
    matches = []
    for row in (project.get('public_library') or {}).get('items', []):
        if row.get('superseded') or not original_url(row.get('url')):
            continue
        if years and str(row['year']) not in years:
            continue
        if row.get('issuer'):
            related = any(name == row['issuer'] and (not ticker or ticker == row['code'])
                          for name, ticker in map(_identity, subjects))
            explicit = re.search(re.escape(row['issuer']) + r'(?=的|[0-9年，。 、,（(]|$)', question)
            code = re.search(r'(?<!\d)' + re.escape(row['code']) + r'(?!\d)', question)
            if not related and (subjects or not (explicit or code)):
                continue
        else:
            def relevant(hit):
                term = hit['keyword']
                if postal and row.get('publisher') == '国家邮政局':
                    return POSTAL_METRICS.get(term) in postal
                return (term in question or any(term in s for s in subjects)
                        or any(name and name in term for name in industries))
            hit = max((h for h in (row, *row.get('other_hits', [])) if relevant(h)),
                      key=lambda h: len(h['keyword']) if h['keyword'] in question else 0, default=None)
            if not hit:
                continue
            if hit is not row:
                row = {**row, 'numeric_rows': [], **hit}
        matches.append(row)
    return matches[:6]


def attach_originals(project, run):
    """Resolve at start, never add evidence retroactively to a finished answer."""
    if project.get('workspace_kind') != 'ai' or project.get('research_case'):
        return
    sources = run['sources']
    valid = matching_originals(project, run['study'], run['question'])
    cfg = run.get('config') or {}
    if (cfg.get('public_free_v3') is True and cfg.get('free_only') is True
            and not pending(run['study']['scope']) and (valid or cfg.get('search_authorized') is False)):
        # A direct turn has no planner tools. Only current, matching originals
        # can supply evidence. Never reuse a previous tool graph under new IDs.
        run['public_free_qa'] = True
        sources.clear()
        for key in ('search_results', 'facts', 'calculations'):
            run[key] = []
    # Cloud runs may also contain verified facts pointing at prior source IDs.
    # Preserve these references. Local model runs have no such fact graph.
    if run.get('offline_inference'):
        sources[:] = [s for s in sources if not s.get('official_excerpt')]
    for row in valid:
        if any(s.get('content_hash') == row['content_hash'] for s in sources):
            continue
        number = max([int(s['id'][1:]) for s in sources] + [0]) + 1
        frozen = {k: v for k, v in row.items() if k != 'other_hits'}
        sources.append(dict(frozen, id=f'S{number}', library_id=row['id'],
                            original_read=True, cached=True, official_excerpt=True,
                            text=row['excerpt'], snippet=row['excerpt'], truncated=True))


def original_link(row):
    if not original_url(row.get('url')):
        return ''
    page = row.get('page')
    return row['url'] + (f'#page={page}' if type(page) is int and page > 0 else '')


def citation(row, *, link=True):
    label = ('PDF ' if row.get('page') else '') + row['location']
    text = (f"[{row['id']}] {row['title']} · {row['publisher']} · 发布于 {row['published_at']} · {label}"
            f"\n{row['excerpt']}")
    return text + (f"\n读取于 {row['retrieved_at']}\n{original_link(row)}" if link else '')
