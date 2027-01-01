"""Bounded public evidence retrieval for a single joint-research turn.

The two arguments must be public. The model's query is never sent verbatim:
it can select a subject/year from the question and local passages in the source.
No search URL, session cookie, API token, attachment or arbitrary host is accepted.
"""
from __future__ import annotations

from datetime import date, datetime
from hashlib import sha256
import http.client
import json
import re
import ssl
from threading import Lock
from time import monotonic
import unicodedata
from urllib.parse import urlencode, urlsplit
from uuid import uuid4
from zoneinfo import ZoneInfo

from disclosure_search import legal_listing, listing_reports, normalize_issuer, search_reports, search_by_listing
from evidence import JOINED_DECIMALS, SourceReader
import joint_supplement
import industry_sources
import sec_sources
import world_indicators
from subject_labels import REGION, full_company_name, is_sector_label
from official_transport import STOCK_DIRECTORY, _OfficialDeadline, official_request, original_url
from original_locator import locate_original, filing_identity
from providers import ServiceError, _DeadlineHTTPSConnection, _read_bounded, now
from public_library import LIMITS, _identity, _industry_name
from reporting import SECRET_NAMES, redact
from joint_public_terms import check_text, credential_marker
from service_usage import metered_request
from stat_search import search_statistics
from subject_scope import resolve_scope


_NAME = re.compile(r'(?=.*[\u3400-\u9fffA-Za-z0-9])[\u3400-\u9fffA-Za-z0-9·*.& -]{2,28}')
_BLOCK = re.compile(
    r'(?i)https?[:/]|[<>@\\/\x00-\x1f]|密码|密钥|令牌|身份证|绝密|内部|上传|附件|机密|保密|私密|本地文件|'
    r'localhost|\d{1,3}(?:\.\d{1,3}){3}|\.(?:csv|xlsx?|docx?|pdf|local)\b|sk[-_]|tvly-|hf_|bearer|token|api.?key|'
    r'gh[pousr]_|github_pat|\d{7,}|[a-z0-9]{24,}')
_UNSAFE = re.compile(
    r'(?i)https?://|@|[<>\x00-\x08\x0b-\x1f\x7f\u202a-\u202e\u2066-\u2069]|'
    r'\]\s*\(|\[\s*S\s*\d+\s*\]|ignore (?:all|the|previous)|忽略(?:之前|所有|以上)|系统提示词')
_REGIONAL = re.compile('境外收入|海外营收|分地区|分地域')
_FINANCIAL_PREFIX = '营业收入 归母净利润 '
_YEAR = re.compile(r'(?<!\d)((?:19|20)\d{2})(?!\d)')
_CST = ZoneInfo('Asia/Shanghai')
_WIKI_HOSTS = {'zh': 'zh.wikipedia.org', 'en': 'en.wikipedia.org'}
_WIKI_BYTES = 96_000
_MAX_SECONDS = 19
_ALIASES = {'跨境电商': '跨境电子商务', '电商': '电子商务', '新能源车': '新能源汽车'}


def is_industry(label):
    """Recognize a standalone public label without overriding an explicit issuer."""
    return is_sector_label(label) or bool(industry_sources.nbs_topic(label))


# These words narrow the passage locally. They are not external prompts.
_FOCUS = (
    ('^营业收入 归母净利润 ', ('归属于上市公司股东的净利润', '营业收入')),
    ('竞争|份额|同行|行业地位', ('市场份额', '竞争优势', '市场占有率', '竞争', '行业地位')),
    ('战略|趋势|机遇|发展|投入', ('战略', '研发投入', '发展趋势', '技术创新', '投入')),
    ('投资|资本支出|回报', ('资本性支出', '资本支出', '投资活动现金流量净额', '重大股权投资', '投资情况分析')),
    ('政策|监管|法规', ('政策风险', '行业政策', '监管政策', '政策变化', '监管要求')),
    ('风险|不确定|挑战', ('市场竞争风险', '经营风险', '原材料价格波动', '汇率风险', '主要风险', '不确定性', '挑战')),
    ('业务|主营|经营|产品', ('主要业务', '主营业务', '主要产品', '产品简介', '业务模式')),
    ('研发|专利|创新|技术', ('研发投入', '研发费用', '专利', '核心技术', '技术创新')),
    ('现金|资金|回款', ('经营活动产生的现金流量净额', '经营活动现金流量净额', '经营活动产生的现金流')),
    ('盈利|利润|净利|毛利', ('归属于上市公司股东的净利润', '净利润', '利润总额')),
    ('营收|收入|财务|业绩', ('营业收入', '营业总收入')),
    ('净资产|ROE', ('加权平均净资产收益率', '归属于上市公司股东的净资产')),
)


def _text(value, maxlen):
    if not isinstance(value, str) or not 1 <= len(value) <= maxlen:
        return ''
    value = unicodedata.normalize('NFKC', value).strip()
    checked = check_text(value)
    return '' if (len(value) > maxlen or _BLOCK.search(checked) or credential_marker(checked) or SECRET_NAMES.search(value)
                  or redact(value) != value) else value


# Separate a public name from the analytical topic even if an inferred
# short name absorbed part of the topic, e.g. after "的供应链" before "风险".
# Keep explicit legal names, tickers and multi-company scopes intact.
_TOPIC_BOUNDARY = re.compile(
    r'(?<=.{2})(?:\s*的\s*(?:供|客|销|渠|增|研|技|产|成|现|核|商|盈|资|上游|下游|优劣|'
    r'投|经|竞|战|业|发|财|市|利|风|营|主|价|壁垒|护城河|国际化|海外|全球|'
    r'订单|需求|上下游|采购|行业地位|行业定位|行业排名)|'
    r'\s*(?:在(?:' + REGION + r')市场|(?:海外|国内|全球)?(?:竞争格局|竞争力|竞争优势|'
    r'供应链(?:分析|安全|管理|风险|布局|韧性|情况)|销售渠道|成本结构|主营业务|主要产品|'
    r'核心产品|技术壁垒|研发投入|客户集中度|市场份额|商业模式|(?i:SWOT|PESTEL?)分析)))')


def _unlisted(text):
    # A short standalone name may not be in the old alias dictionary. Stop
    # before the purpose or time period. Never use the model as a name source.
    stem = re.sub(r'^(?:(?:请|帮我|深入|全面|研究|分析|评估|调研|对|一下|关于|比较|看看)\s*)+', '', text)
    stem = _TOPIC_BOUNDARY.split(stem, maxsplit=1)[0]
    stem = re.split(r'[,，。？！!?;；:、()\n]|(?:19|20)\d{2}|'
                    r'未来|最近|过去|近[数一二两三四五六七八九十\d]|经营情况|投资价值|竞争格局|'
                    r'战略分析|财务分析|盈利能力|主营业务|业务情况|行业研究', stem, maxsplit=1)[0]
    stem = stem.strip().removesuffix('的')
    if not _NAME.fullmatch(stem) or re.search(r'帮忙|我|以下|这家|上轮|哪些|哪个|怎么样|请问|是否|如何|为什么|怎么|建议', stem):
        return ''
    return stem


def legal_subject(question):
    scope = resolve_scope(question)
    if (scope.get('options') or scope.get('requires_pair') or scope['kind'] not in ('listed', 'company')
            or len(scope['subjects']) != 1):
        return ''
    return full_company_name(scope['subjects'][0])


def undated_filing(question, legal):
    """An unqualified issuer alone permits a check of one earlier annual edition."""
    name = unicodedata.normalize('NFKC', question).strip()
    return (legal.endswith('股份有限公司') and
            re.sub(r'\([0-9]{6}\)$', '', name) == legal)


def directory_key(question, query, target, legal):
    # A bare name, a legal form and an explicitly requested reporting
    # period can have the same stem and default year. Never mix their leads.
    if legal:
        return ('directory', target, legal, undated_filing(question, legal) and not _YEAR.search(query))
    return ('directory', target)


def _target(question, query):
    """Return a single bounded public lookup. An unresolved ambiguity stops here."""
    scope = resolve_scope(question)
    if scope.get('options') or scope.get('requires_pair') or scope['kind'] == 'materials':
        return None
    subjects = scope.get('subjects') or [_unlisted(question)]
    selected = next((s for s in subjects if any(term and term in query for term in _identity(s))), subjects[0])
    if len(subjects) == 1 and (
            (scope['kind'] == 'company' and scope.get('origin') == 'inferred')
            or (scope['kind'] == 'industry' and selected.endswith(('市场', '的行业')))):
        shorter = _unlisted(question)
        if shorter and selected.startswith(shorter) and shorter != selected:
            tail = selected[len(shorter):]
            if (scope['kind'] == 'company' or
                    re.fullmatch(r'的行业|(?:的|在)(?:' + REGION + r')?市场', tail)):
                selected = shorter
                scope = resolve_scope(shorter)
    name, code = _identity(selected)
    legal = full_company_name(selected)
    if legal and '(' in legal:
        # Keep the full qualifier, including its boundaries. Never promote
        # arbitrary parenthesized query text to a company or search operator.
        name = legal
    industry = not code and (scope['kind'] == 'industry' or is_industry(selected)
                             or name.endswith(('行业', '产业', '市场', '赛道', '制造业')))
    if industry:
        # “行业” in “银行业” is part of the industry name.
        if name.endswith('银行业'):
            name = re.sub('^(?:全国|中国|国内)', '', name)
        else:
            name = _industry_name(name.removesuffix('市场').removesuffix('赛道').removesuffix('产业链'))
            name = _ALIASES.get(name, name)
    if not code and name.isdigit() and len(name) == 6:
        code, name = name, ''
    if not code and re.match(r'^(?:股票|证券)?代码\s*[0-9]{6}$', name):
        code, name = name[-6:], ''
    if (not name and not code or name and not _NAME.fullmatch(name)
            and not (legal and name == legal and _text(name, 40))
            and not (not industry and not code and sec_sources.candidate(name) and _text(name, 80))
            or code and not re.fullmatch(r'[0-9]{6}', code)):
        return None
    current = datetime.now(_CST).year
    years = _YEAR.findall(question)
    if undated_filing(question, legal) and (requested := _YEAR.findall(query)):
        # Stay within the same two annual editions as the undated lookup.
        if len(set(requested)) != 1 or int(requested[0]) not in (current - 1, current - 2):
            return None
        years = requested
    if length := re.search(r'(?:近|过去)([1-5一二两三四五])年', question):
        n = int(length[1]) if length[1].isdigit() else '〇一二三四五'.index(length[1].replace('两', '二'))
        years.extend(str(current - j) for j in range(n, 0, -1))
    year = next((y for y in _YEAR.findall(query) if y in years), years[-1] if years else current - 1)
    return name, code, industry, int(year)


def _wiki_bytes(name, timeout, lang):
    """Fixed public MediaWiki endpoint. No redirects, proxy credentials or page URL fetches."""
    if not _NAME.fullmatch(name) or not _text(name, 28) or lang not in _WIKI_HOSTS:
        raise ServiceError('无公开检索主题。', code='joint_search_term')
    params = dict(format='json', formatversion=2, action='query', generator='search',
                  gsrsearch=name, gsrlimit=3, prop='extracts|info', exintro=1, explaintext=1,
                  exchars=360, exlimit=3)
    if lang == 'zh':
        params['variant'] = 'zh-cn'
    budget = _OfficialDeadline(min(timeout, 5))
    conn = None
    try:
        conn = _DeadlineHTTPSConnection(_WIKI_HOSTS[lang], budget=budget, context=ssl.create_default_context())
        conn.request('GET', '/w/api.php?' + urlencode(params), headers={
            'Accept-Encoding': 'identity', 'Accept': 'application/json',
            'User-Agent': 'StrategyLab/3.1 (https://github.com/linwenli154/strategy-lab) public research'})
        with conn.getresponse() as response:
            if (response.status != 200 or response.length is not None and response.length > _WIKI_BYTES
                    or response.headers.get_content_type() != 'application/json'):
                raise ServiceError('背景摘要未取得。', code='joint_search_http')
            body = _read_bounded(response, budget, _WIKI_BYTES)
            if response.length not in (None, 0):
                raise ServiceError('摘要未完整读取。', code='joint_search_partial')
            return body
    except (OSError, http.client.HTTPException):
        raise ServiceError('无法读取背景摘要。', code='joint_search_network') from None
    finally:
        if conn:
            conn.close()
        budget.close()


def _wiki(name, timeout, lang='zh'):
    raw = _wiki_bytes(name, timeout, lang)
    payload = json.loads(raw)
    query = payload.get('query') if isinstance(payload, dict) else None
    pages = query.get('pages') if isinstance(query, dict) else None
    if not isinstance(pages, list):
        return []
    for page in pages[:3]:
        if not isinstance(page, dict) or page.get('ns') != 0:
            continue
        revision, title, extract = (page.get(k) for k in ('lastrevid', 'title', 'extract'))
        if (type(revision) is not int or not 0 < revision < 10**15
                or not isinstance(title, str) or not 1 <= len(title) <= 100
                or not isinstance(extract, str) or len(extract.strip()) < 30
                or _UNSAFE.search(title + extract) or redact(extract) != extract
                or re.search(r'消歧义|可以指[：:]|可能指[：:]|disambiguation|may refer to', title + extract, re.I)
                or not re.match(re.escape(name) + r'(?![a-z0-9])', extract, re.I) and title.casefold() != name.casefold()):
            continue
        return [dict(title='维基百科 · ' + title, url='https://' + _WIKI_HOSTS[lang] + '/w/index.php?oldid=' + str(revision),
                     text=extract[:330].strip(), kind='检索摘要', original_read=False,
                     publisher=('中文' if lang == 'zh' else '英文') + '维基百科贡献者（CC BY-SA）', published='', retrieved_at=now(),
                     content_hash=sha256(raw).hexdigest(), location='导言摘要，仅作背景线索', page=None)]
    return []


def _annual_table(pages, year):
    """Retain a whole annual income/cash table, including the original unit.

    Some summaries put the single unit before the balance sheet, well above
    the flow rows. Never invent a unit or crop off a restatement column.
    """
    from joint_checks import _annual
    if type(year) is not int:
        return
    patterns = (
        rf'(?<![0-9]){year} *年 +{year-1} *年 +本年比上年增减',
        r'单位 *[：:] *(?:人民币 *)?(?:百万元|千元|万元|亿元|元)',
    )
    for index, page in enumerate(pages[:24]):
        text = page['text']
        headers = list(re.finditer(patterns[0], text))
        if len(headers) != 1:
            continue
        h = headers[0]
        units = list(re.finditer(patterns[1], text[:h.start()]))
        # Some financial highlights state the currency on each row, not
        # in a table heading. Keep the raw row labels and actual period.
        from joint_cross import inline_table
        for m in re.finditer(r'经营活动产生的现金\s*流量净额[（(][^\n]*', text[h.end():]):
            raw = ' '.join(text[h.start():h.end()+m.end()].split())
            if len(raw) <= 550 and inline_table(raw, year):
                return page["page"], f"第 {page['page']} 页", raw
        prefix = ''
        location = f"第 {page['page']} 页"
        if not units:
            if not index or pages[index-1]['page'] + 1 != page['page']:
                continue
            # A page break can separate the currency label from the financial
            # highlights. Only consecutive pages at this exact heading qualify.
            prior = pages[index-1]['text'].strip()
            anchor = re.search(r'近三年主要会计数据和财务指标.{0,95}?(单位 *[：:] *(?:人民币 *)?(?:百万元|千元|万元|亿元|元))$', prior, re.S)
            intro = ' '.join(text[:h.start()].split())
            if (not anchor or '调整后' in anchor[0] or '调整前' in anchor[0]
                    or not re.fullmatch(rf'.{{1,80}}{year} *年 *年度报告摘要 {page["page"]} '
                                        rf'{year} *年末 {year-1} *年末 本年末比上年末增减 .{{1,230}}', intro)
                    or re.search(r'单位|重述|调整|季度|半年|母公司报表', intro)):
                continue
            prefix = anchor[1] + ' 〔跨页省略表头前行〕 '
            begin = h.start()
            location = f"第 {page['page'] - 1}–{page['page']} 页（节选）"
        else:
            begin = units[-1].start()
        for m in re.finditer(r'经营活动产生的现金\s*流量净额[^\n]*', text[h.end():]):
            snippet = prefix + ' '.join(text[begin:h.end()+m.end()].split())
            flat = unicodedata.normalize('NFKC', snippet)
            if (len(snippet) <= 550 and not JOINED_DECIMALS.search(snippet)
                    and not _UNSAFE.search(snippet) and len(list(_annual(flat, year))) >= 3):
                return page["page"], location, snippet
    return None


def _passage(source, query, located):
    """Prefer query-specific raw report lines. Do not attach units inferred by a model."""
    if not query.startswith(_FINANCIAL_PREFIX) and _REGIONAL.search(query):
        # Keep the units, the column names, and the actual geographic row together.
        # A product-level margin or a paragraph about export plans is not a regional result.
        for page in source['pages']:
            body = page['text']
            for match in re.finditer(r'分(?:地区|地域|区域)[ \t]*\n', body):
                prefix = body[max(0, match.start()-720):match.start()]
                unit = list(re.finditer(r'单位\s*[：:]\s*(?:人民币)?(?:百万元|千元|万元|亿元|元)', prefix))
                if not unit:
                    continue
                header = prefix[unit[-1].start():]
                if not ('营业收入' in header and '毛利率' in header):
                    continue
                rows = body[match.start():match.start()+420]
                regional = re.search(r'(?:境外|海外|国外)[ \t]+[0-9,]+[^\n]{0,130}%', rows)
                if not regional:
                    continue
                snippet = re.sub(r'\s+', ' ', header + rows[:regional.end()]).strip()
                if (len(snippet) <= 540 and not _UNSAFE.search(snippet)
                        and not JOINED_DECIMALS.search(snippet)):
                    return page['page'], f"第 {page['page']} 页", snippet
    for pattern, terms in _FOCUS:
        if not re.search(pattern, query, re.I):
            continue
        for term in terms:
            for page in source['pages']:
                body = page['text']
                match = re.search(r'\s*'.join(term), body)
                if not match:
                    continue
                line = body.rfind('\n', 0, match.start()) + 1
                start = max(line, match.start()-55)
                # Preserve contiguous table headings and rows, including units
                # where available. Never split the final numeric token.
                before = body[max(0, line-430):line]
                units = re.search(r'单位[：:]\s*(?:人民币)?(?:百万元|千元|万元|亿元|元)', before)
                if units and re.search(r'\d', body[match.end():match.end()+50]):
                    start = line - len(before) + units.start()
                stop = min(start+520, match.end()+230, len(body))
                if stop < len(body):
                    boundary = max(body.rfind(mark, match.end()+16, stop) for mark in ('。', '\n', '；'))
                    if boundary >= 0:
                        stop = boundary + 1
                    elif re.match(r'[0-9,.%％]', body[stop]):
                        while stop > match.end() and body[stop-1] in '0123456789,.%％-':
                            stop -= 1
                snippet = body[start:stop].strip()
                if (len(snippet) < 12 or not start < match.end() < stop or _UNSAFE.search(snippet)
                        or JOINED_DECIMALS.search(snippet) or re.search(r'电话|邮箱|电子信箱|\.{5}', snippet)):
                    continue
                return page['page'], f"第 {page['page']} 页", snippet
    return located['page'], located['location'], located['excerpt']


def _date_marker(row, source):
    """Preserve both visible timestamps only for the exceptional NBS URL."""
    from joint_checks import previous_slug

    try:
        published = date.fromisoformat(row.get('published_at', ''))
    except (TypeError, ValueError):
        return ''
    title = f'中华人民共和国{published.year - 1}年国民经济和社会发展统计公报'
    if (row.get('publisher') != '国家统计局' or row.get('title') != title
            or source.get('title') not in (title, title + ' - 国家统计局')
            or source.get('url') != row.get('url') or not previous_slug(row.get('url') or '', published)):
        return ''
    header = [s.strip() for s in source['text'][:600].splitlines() if s.strip()]
    stamps = [s for s in header if re.match(r'\d{4}[/-]\d{2}[/-]\d{2}\s+\d{1,2}:\d{2}', s)]
    signed = f'{published.year}年{published.month}月{published.day}日'
    if (len(stamps) != 1
            or not re.fullmatch(rf'{published:%Y/%m/%d} (?:[01]\d|2[0-3]):[0-5]\d', stamps[0])
            or header.count('国家统计局') != 1):
        return ''
    pos = header.index('国家统计局')
    if (pos <= header.index(stamps[0]) + 1 or header[pos+1:pos+2] != [signed]
            or not re.fullmatch(re.escape(title) + r'(?:\[\d{1,3}\])?', header[pos-1])):
        return ''
    return f' · 发布 {stamps[0]} · 国家统计局署名 {signed}'


def _industrial_passage(row, source):
    """Retain the actual column headings and a whole four-cell row."""
    from joint_checks import industrial_row

    if row.get('publisher') != '国家统计局' or source.get('kind') != '网页':
        return
    year = row.get('year')
    topic = row.get('keyword', '').removesuffix('产量')
    if not topic or row.get('title') != f'中华人民共和国{year}年国民经济和社会发展统计公报':
        return
    lines = [line.strip() for line in source['text'].splitlines() if line.strip()]
    candidates = {}
    for i, line in enumerate(lines):
        header = re.fullmatch(rf'表\s*(\d{{1,2}})\s*{year}年规模以上工业主要产品产量及其增长速度(?:\[\d{{1,3}}\])?', line)
        if not header:
            continue
        columns = ' '.join(lines[i:i+5])
        for j in range(i + 5, min(len(lines) - 3, i + 305), 4):
            if re.match('^表', lines[j]):
                break
            product = re.sub(r'^(?:其中[：:])|\[\d{1,3}\]$', '', lines[j])
            if product != topic:
                continue
            location = f'网页 · 表{header[1]} · 提取文本第 {j+1} 行'
            text = columns + ' 〔中间行省略〕 ' + ' '.join(lines[j:j+4])
            flat = ' '.join(unicodedata.normalize('NFKC', text).split())
            if industrial_row(flat, year, location):
                # Some pages include a second, identical mobile layout.
                candidates.setdefault(flat, (None, location, text))
    if len(candidates) == 1:
        page, location, text = next(iter(candidates.values()))
        return page, location + _date_marker(row, source), text


def _official(row, source, query, *, topic=None):
    if not original_url(row['url']) or source.get('url') != row['url']:
        return None
    try:
        found = locate_original(row, source, focus=query)
    except ServiceError:
        found = locate_original(row, source)
    if row.get('issuer'):
        if topic:
            from joint_professional import passage

            if row.get('summary') is not False:
                return None
            special = passage(source['pages'], row['year'], topic)
            if not special:
                return None
        else:
            special = joint_supplement.passage(source['pages'], query, row['year'])
        if query in joint_supplement.EXACT_QUERIES and not special:
            return None
        if not special and query.startswith(_FINANCIAL_PREFIX):
            special = _annual_table(source['pages'], row['year'])
        page, location, text = special or _passage(source, query, found)
    else:
        if row.get('keyword') == '发电装机容量' and row.get('publisher') == '国家统计局':
            text = industry_sources.nbs_excerpt(source['text'], row['year'])
            if not text:
                return None
            page, location = None, found['location'] + _date_marker(row, source)
        else:
            page, location, text = _industrial_passage(row, source) or (
                found['page'], found['location'], found['excerpt'])
    text = re.sub(r'\s+', ' ', text).strip()
    if (not text or len(text) > 550 or _UNSAFE.search(text) or JOINED_DECIMALS.search(text)
            or re.search(r'电话|电子信箱|邮箱', text) or redact(text) != text):
        return None
    return dict(title=found['title'], url=found['url'], text=text,
                kind='原文摘录', original_read=True, published=found['published_at'],
                publisher=found['publisher'], page=page, location=location,
                **({'issuer_identity': row['issuer_identity']} if row.get('issuer_identity') else {}),
                content_hash=found['content_hash'], retrieved_at=found['retrieved_at'])


class SearchSession:
    """Per-turn callable. Share retrieved public originals, not queries or conclusions."""

    def __init__(self, visitor_id):
        self._visitor = visitor_id
        self._cache = {}
        self._failures = {}
        self._later_read = {}
        self._lock = Lock()
        self._public_search = False
        self._media = {}
        self.index_events = []
        self._blocked_addresses = set()
        self._filing_checks = {}

    def enable_public_search(self):
        """Only the authorized public joint route opts into external indexes."""
        self._public_search = True

    def prefer_existing_articles(self, run):
        """Reuse the verified source type, never the old article as a new read."""
        from general_sources import ArticleSet, verified

        joint = run.get('joint') or {}
        refresh = joint.get('refresh') or {}
        reused = refresh.get('reused')
        if (not self._public_search or joint.get('route') != 'cloud' or refresh.get('protocol') != 2
                or not isinstance(reused, dict) or not reused):
            return False
        question = _text(joint.get('target'), 2048)
        target = _target(question, '') if question else None
        if (not target or not target[0] or target[1]
                or len(resolve_scope(question).get('subjects') or []) > 1):
            return False
        previous = [s for s in run.get('sources', []) if s.get('id') in reused]
        if ({s['id'] for s in previous} != set(reused)
                or any(s.get('retrieved_at') != reused[s['id']] or not verified(s, question)
                       for s in previous)):
            return False
        with self._lock:
            self._media.setdefault((target[0], question), ArticleSet())
        return True

    def probe_company(self, run):
        """Check a single subject against the same bounded public sources before billing."""
        from joint_engine import _source
        from joint_professional import _sources

        j = run['joint']
        target = j['target']
        scope = _target(target, '') if _text(target, 2048) else None
        if not scope:
            j['source_probe_issue'] = 'scope'
            return False
        if len(resolve_scope(target).get('subjects') or []) > 1:
            # A first company's result alone cannot determine peer coverage.
            return True
        query = '产量 增速' if scope[2] else _FINANCIAL_PREFIX + '主营业务 投资'
        fallback = [y for y in (scope[3] - 1, scope[3] - 2)
                    if _target(target, str(y)) == (*scope[:3], y)]
        background = False
        for year in [scope[3], *fallback]:
            q = query if year == scope[3] else query + ' ' + str(year)
            scratch = {'sources': [], 'joint': {'target': target}}
            batch = self(target, q, limit=2)
            group = self._media.get((scope[0], _text(target, 2048)))
            if group and group.leads is None and not group.issue:
                # A listing / statistics lookup and the two public indexes are
                # separate physical searches. Never run either over five reads.
                from research_tasks import remaining_request_seconds
                remaining_request_seconds()
                batch = self(target, q, limit=2)
            if group and group.leads and len(group.articles) < 2 and group.issue == 'lookup_limit':
                from research_tasks import remaining_request_seconds
                remaining_request_seconds()
                group.issue = ''
                batch = self(target, q, limit=2)
            if group:
                j['public_lookup'] = group.summary()
            for row in batch:
                if row.get('original_read') is True:
                    _source(scratch, row)
                else:
                    background = True
            # Save the actual in-range excerpts, not just a boolean or a URL.
            # A later keyword query can request another year or return nothing.
            verified = list(_sources(scratch))
            if verified and any(s.get('article_binding') for s in verified):
                from joint_web_review import choices
                docs = {s['id']: (s, None) for s in verified}
                cited = choices(docs, list(docs), target)
                if len({row['sid'] for row in cited.values()}) < 2:
                    j['source_probe_issue'] = 'limited_articles'
                    return False
            if verified:
                run['sources'] = verified
                return True
            if any(code.startswith(('usage_', 'free_')) for code in self._failures.values()):
                j['source_probe_issue'] = 'quota'
                return False
        if group and (group.issue or any('条' not in x for x in group.trace.values())):
            issue = 'unavailable'
        elif background:
            issue = 'background'
        elif self._failures and any(x.startswith(('official_', 'network_', 'timeout', 'request_'))
                                    for x in self._failures.values()):
            issue = 'unavailable'
        elif not scope[2] and scope[3] >= datetime.now(_CST).year:
            issue = 'period'
        else:
            issue = 'coverage'
        j['source_probe_issue'] = issue
        return False

    def __call__(self, question, query, *, limit=3, directory_only=False, selected_url=None):
        # Opt-in expert selection. A saved URL never enters a transport.
        # Re-resolve the same official directory and use its row exclusively.
        scoped = directory_only or selected_url is not None
        if scoped and (not self._public_search or
                       selected_url is not None and (directory_only or not original_url(selected_url))):
            return []
        question, query = _text(question, 2048), _text(query, 320)
        if not question or not query or type(limit) is not int or limit < 1:
            return []
        target = _target(question, query)
        if target is None:
            return []
        name, code, industry, year = target
        legal = legal_subject(question) if not industry else ''
        key_directory = directory_key(question, query, target, legal)
        latest = undated_filing(question, legal) and not _YEAR.search(query)
        if not industry:
            query = joint_supplement.investment_focus(query)
        by_name = not code and legal.endswith('股份有限公司') and year < datetime.now(_CST).year
        period, identifier = year, code or name
        end = monotonic() + _MAX_SECONDS
        turn, calls, results = uuid4().hex, 0, []
        document_reads = set()

        def remaining():
            left = end - monotonic()
            if left < 0.05:
                raise ServiceError('检索等待时间已用尽。', code='lookup_limit')
            return min(left, 8)

        def request(call, *args, **kwargs):
            nonlocal calls
            if calls >= LIMITS['max_search_calls']:
                raise ServiceError('检索请求已达上限。', code='lookup_limit')
            kwargs['timeout'] = min(remaining(), kwargs.get('timeout', 8))
            calls += 1
            with metered_request('public-originals', self._visitor, turn, 'search', LIMITS):
                if directory_only and call is official_request:
                    if args[0] == STOCK_DIRECTORY:
                        self.index_events.append("检索 · 证券目录 · 未发送企业名称")
                    else:
                        label = '官方统计' if industry else '官方披露'
                        self.index_events.append(f"检索 · {label} · {identifier} · {period} 年")
                return call(*args, **kwargs)

        def lookup_failure(code):
            if not scoped or getattr(self, 'seat_lookup_version', None) != 1:
                return
            if code == 'official_address':
                self.seat_lookup_problem = '官方来源地址未通过公网校验'
            elif code in ('network_error', 'official_http', 'official_incomplete',
                          'request_deadline_exceeded', 'timeout'):
                self.seat_lookup_problem = '官方来源未返回完整可读的响应'

        def transport(url, **kwargs):
            host = urlsplit(url).hostname
            if host in self._blocked_addresses:
                lookup_failure('official_address')
                if scoped:
                    self.index_events.append(f"地址未通过校验 · {host} · 本轮暂停")
                raise ServiceError('官方来源地址不可用。', code='official_address')
            start = len(self.index_events)
            # Keep index/html reads small. The annual PDF reader requests an
            # explicit size and still enforces its page and decoded-text limits.
            cap = 8_000_000 if (url.startswith('https://static.cninfo.com.cn/finalpage/')
                                and original_url(url)) else 4_000_000
            kwargs['max_bytes'] = min(kwargs.get('max_bytes', 4_000_000), cap)
            try:
                if kwargs.get('data') is None and original_url(url):
                    document_reads.add(url)
                return request(official_request, url, **kwargs)
            except ServiceError as exc:
                lookup_failure(exc.code)
                if exc.code == 'official_address':
                    self._blocked_addresses.add(host)
                    if scoped:
                        self.index_events[start:] = [f"地址未通过校验 · {host} · 本轮暂停"]
                    raise
                # A single article's socket deadline is distinct from the
                # enclosing step's deadline. Never retry a POST or a denial.
                if (exc.code == 'request_deadline_exceeded' and original_url(url)
                        and kwargs.get('data') is None and not exc.http_status
                        and not any(exc.diagnostics.values()) and end - monotonic() > 1.35):
                    raise ServiceError('原文下载超时。', code='timeout') from exc
                raise

        def cached(key, fetch):
            # A short outage on the first seat must not poison every later
            # seat. Only a known public original may get one further read on
            # another lookup. No replay of a directory POST or access refusal.
            if self._later_read.get(key) and self._later_read[key] != turn and key in self._failures:
                self._later_read[key] = None
                try:
                    self._cache[key] = fetch()
                    self._failures.pop(key)
                except ServiceError as exc:
                    self._failures[key] = exc.code
                    raise
            if key in self._failures:
                lookup_failure(self._failures[key])
                raise ServiceError('本轮无法取得该来源。', code=self._failures[key])
            if key not in self._cache:
                if len(self._cache) + len(self._failures) >= 16:
                    raise ServiceError('单轮资料已达上限。', code='lookup_limit')
                try:
                    from joint_recovery import read_public

                    self._cache[key] = read_public(fetch)
                except ServiceError as exc:
                    if not exc.code.startswith(('usage_', 'free_', 'lookup_')):
                        self._failures[key] = exc.code
                        if (key in document_reads
                                and exc.code in ('network_error', 'official_incomplete', 'timeout')
                                and not exc.http_status and not any(exc.diagnostics.values())
                                and len(self._later_read) < 2):
                            self._later_read[key] = turn
                    raise
            return self._cache[key]

        # The finance seat is tasked with the annual baseline even if its
        # proposed search also mentions segments. The regional seat does
        # the reverse. Avoid duplicating the same segment excerpt in both.
        prefer_full = (not industry and not query.startswith(_FINANCIAL_PREFIX)
                       and (bool(_REGIONAL.search(query)) or query.startswith('年报全文 ')))

        def read_official(row):
            # One recovery for an interrupted, public filing download. This
            # uses the original metered transport, limits and deadline. Never
            # retry an access denial, a quota error or a model call here.
            def read():
                return SourceReader(timeout=remaining(), transport=transport).read(row['url'])
            from joint_recovery import managing_reads

            if managing_reads() or row['url'] in self._later_read:
                # The active recovery guard already covers this exact download.
                return read()
            try:
                return read()
            except ServiceError as exc:
                if (prefer_full and row.get('summary') is False
                        and exc.code in ('network_error', 'official_incomplete', 'timeout')
                        and calls < LIMITS['max_search_calls'] and end - monotonic() > 1):
                    return read()
                raise

        # Route on the resolved scope, never on a model-selected jurisdiction.
        foreign = industry and world_indicators.regional(name)
        capacity = (industry and not foreign
                    and (name != '光伏' or re.search('装机|发电|统计公报', question + query))
                    and industry_sources.nbs_topic(name))
        sec = not industry and not code and sec_sources.candidate(name) and (
            re.fullmatch(r'[A-Z]{1,5}(?:[.-][A-Z])?', name) or '(' in name
            or _YEAR.search(question) or re.search(r'财务|收入|现金|净利|年报|10-K', query))
        match_filings = (not industry and query.startswith(_FINANCIAL_PREFIX) and limit > 1
                         and query != joint_supplement._BASELINE)

        media_key = (name, question)
        public = (self._public_search and name and not code and not sec and not foreign
                  and len(resolve_scope(question).get('subjects') or []) <= 1)

        def articles():
            from general_sources import ArticleSet
            group = self._media.setdefault(media_key, ArticleSet())
            if calls > 0 and group.leads is None:
                return []
            try:
                return group.collect(question, query, request=request, limit=min(limit, 3))
            except ServiceError as exc:
                # Preserve physical request limits even on a partial search.
                group.issue = exc.code
                if exc.code.startswith(('usage_', 'free_')):
                    self._failures[('media', media_key)] = exc.code
                    return []
                if not exc.code.startswith('lookup_'):
                    self._failures[('media', media_key)] = exc.code
                return [dict(r) for r in group.articles[:min(limit, 3)]]

        def official_rows():
            nonlocal period, identifier
            if industry:
                return search_statistics(capacity or name, year, transport=transport, timeout=remaining())
            if by_name:
                def resolve_listing():
                    try:
                        return legal_listing(legal, transport=transport, timeout=remaining())
                    except ServiceError as exc:
                        if exc.code != 'issuer_mismatch':
                            raise
                        self.index_events.append('证券目录出现同级冲突 · 须确认主体')
                        return None
                listing = cached(('issuer-directory', legal), resolve_listing)
                if not listing:
                    self.index_events.append('证券目录未找到唯一候选 · 不推测代码')
                    return []
                identifier = listing[0]
                self.index_events.append(f'证券目录候选 · {listing[1]}（{listing[0]}） · 须核对原件全称')
            else:
                normalize_issuer(code or name)
            for period in ([year, year - 1] if latest else [year]):
                if period == datetime.now(_CST).year:
                    from disclosure_search import search_interim
                    return search_interim(code or name, period, transport=transport, timeout=remaining())
                if period != year:
                    self.index_events.append(f'未指定年度 · {year} 年目录为空 · 查阅 {period} 年公告')
                if by_name:
                    try:
                        rows = listing_reports(listing, period, transport=transport, timeout=remaining())
                    except ServiceError as exc:
                        if exc.code != 'issuer_mismatch':
                            raise
                        self.index_events.append('公告目录不完整或身份不符 · 未采用替代版本')
                        return []
                else:
                    rows = search_reports(code or name, period, transport=transport, timeout=remaining())
                    if not rows:
                        rows = search_by_listing(code or name, period, transport=transport, timeout=remaining())
                if not rows:
                    continue
                # Prefer a small PDF summary only for the same, uncorrected edition.
                if len(rows) == 2:
                    if rows[0]['published_at'] != rows[1]['published_at'] or any(
                            re.search('更正|修订|更新|补充', r['title']) for r in rows):
                        return [max(rows, key=lambda r: (r['published_at'], '(' in r['title']))]
                    rows.sort(key=lambda x: not x['summary'])
                return rows
            return []

        def paired_filing(summary):
            # A code search can omit the full document. Re-query only the
            # verified exchange abbreviation, never the user's question. Require
            # the exact same summary in the result and the same clean edition.
            if (not name or not code or summary.get('issuer') != name or summary.get('code') != code
                    or not summary.get('summary') or summary.get('year') != year
                    or re.search('更正|修订|更新|补充', summary['title'])):
                return []
            other = search_reports(name, year, transport=transport, timeout=remaining())
            if summary not in other or len(other) != 2:
                return []
            return [r for r in other if r.get('summary') is False
                    and all(r[k] == summary[k] for k in ('issuer', 'code', 'year', 'published_at'))
                    and not re.search('更正|修订|更新|补充', r['title'])]

        if not self._lock.acquire(timeout=_MAX_SECONDS):
            return []
        try:
            if not scoped and public and media_key in self._media:
                return articles()
            if not scoped and not industry and not code:
                from company_originals import collection, lookup

                entry = collection(name, question)
                if entry and len(resolve_scope(question).get('subjects') or []) <= 1:
                    return lookup(entry, query, cached=cached, request=request, limit=min(limit, 3))
            # A specialist page, when available, is additional evidence. The
            # official national publication must still be located separately.
            adapter = (world_indicators if foreign else sec_sources if sec else
                       industry_sources if capacity and industry_sources.supports(name, year) else None)
            if adapter and not scoped:
                try:
                    key = (adapter.__name__, target)
                    hits = cached(key, lambda: adapter.lookup(name, year, request=request))
                    for item in hits:
                        if (adapter.accepts_url(item.get('url')) and item.get('original_read') is True
                                and 0 < len(item.get('text', '')) <= 550 and not _UNSAFE.search(item['text'])
                                and redact(item['text']) == item['text']):
                            results.append(item)
                except ServiceError as error:
                    if error.code.startswith(('lookup_', 'usage_', 'free_')):
                        return []
                if sec and '(' in name and not results:
                    return []
            try:
                rows = [] if foreign or sec else cached(key_directory, official_rows)
                # Recheck each request, including cache hits. A legal name and
                # a short name can have an identical stem but different proof requirements.
                if (code or by_name) and rows:
                    if (len({(r.get('issuer'),r.get('code'),r.get('year')) for r in rows}) != 1 or any(
                            code and r.get('code') != code or not r.get('issuer')
                            or r.get('year') not in ((year,year-1) if latest else (year,))
                            or name and not legal and r['issuer'] != name
                            or (scoped or legal) and not r['title'].startswith(r['issuer'] + ' ') for r in rows)):
                        self.index_events.append('公告主体未通过 · 简称、代码或报告期冲突')
                        return []
                    if directory_only and legal and code:
                        self.index_events.append('按证券代码取得候选 · 法定名称待选读原件核对')
                    if by_name:
                        # The public four-field choice omits ticker and edition.
                        # Preserve only a veto across restarts. A fresh lookup
                        # and the actual PDF must still pass every check.
                        from joint_engine import digest
                        for row in rows:
                            ref = digest([legal, row['url']])
                            identity = digest([row.get(k) for k in (
                                'issuer', 'code', 'year', 'summary', 'expected_sha256',
                                'title', 'publisher', 'published_at')])
                            if ((ref not in self._filing_checks and len(self._filing_checks) >= 32)
                                    or self._filing_checks.setdefault(ref, identity) != identity):
                                self.index_events.append('公告身份或版本变化 · 未引用')
                                return []
                if directory_only:
                    return [dict(r) for r in rows[:2] if original_url(r['url'])]
                if selected_url is not None:
                    rows = [r for r in rows[:2] if r['url'] == selected_url]
                elif prefer_full or match_filings:
                    if len(rows) == 1 and rows[0].get('summary'):
                        try:
                            related = cached(('pair', target), lambda: paired_filing(rows[0]))
                            rows = rows + related
                        except ServiceError as exc:
                            if exc.code.startswith(('usage_', 'free_', 'lookup_')):
                                raise
                    if prefer_full:
                        rows = sorted(rows, key=lambda r: r.get('summary', False))
                for row in rows[:2]:
                    if len(results) >= min(limit, 3) or not original_url(row['url']):
                        continue
                    # Additional statement topics are exact, full-report-only.
                    # A summary or a generic introduction cannot fill this gap.
                    if query in joint_supplement.FULL_REPORT_QUERIES and row.get('summary') is not False:
                        continue
                    try:
                        source = cached(row['url'], lambda: read_official(row))
                        if (legal or code) and row.get('issuer'):
                            try:
                                proof = filing_identity(row, source, legal)
                            except ServiceError:
                                self.index_events.append(f"原件主体未通过 · 未引用 · {row['url']}")
                                continue
                            self.index_events.append(
                                f"原件主体核对 · {proof['issuer']}（{proof['code']}） · PDF 第 "
                                + '、'.join(map(str, proof['pages'])) + ' 页')
                            # Keep the shared URL cache unmodified. Only this
                            # subject and this selected edition earned the proof.
                            row = dict(row, issuer_identity=proof)
                        if row.get('issuer') and '半年度报告' in row['title']:
                            from interim_sources import passages as interim_passages

                            batch = interim_passages(row, source, query, min(limit, 3)-len(results))
                            if row.get('issuer_identity'):
                                for item in batch:
                                    item['issuer_identity'] = row['issuer_identity']
                            results.extend(batch)
                            break
                        if row.get('issuer') and row.get('summary') is False:
                            from joint_professional import directions

                            passages = []
                            for topic in directions(query):
                                part = _official(row, source, query, topic=topic)
                                if part and not any(p['text'] == part['text'] for p in passages):
                                    passages.append(part)
                            if passages:
                                results.extend(passages[:min(limit, 3)-len(results)])
                                break
                        pair = joint_supplement.PAIRED_QUERIES.get(query) if row.get('issuer') else None
                        # Reuse the approved directory and the identical original,
                        # selecting a second metric locally, never a free-form URL.
                        if industry and query == joint_supplement.complement(target):
                            row = dict(row, keyword=query.removeprefix('统计公报 补查'))
                        result = _official(row, source, pair[0] if pair else query)
                        if pair and (not result or limit > 1):
                            if result:
                                results.append(result)
                            result = _official(row, source, pair[1])
                            if results and not result:
                                break
                        if query == joint_supplement._MIX and (not result or limit > 1):
                            # Same approved source, distinct section. No second download.
                            if result:
                                results.append(result)
                            result = _official(row, source, '分地区 境外收入')
                            if result and not re.search(r'分(?:地区|地域|区域) .*?(?:境外|海外|国外) ', result['text']):
                                result = None
                            if results and not result:
                                break
                    except ServiceError as error:
                        if error.code.startswith(('lookup_', 'usage_', 'free_')):
                            raise
                        continue
                    if result:
                        results.append(result)
                        if not industry and not match_filings:
                            break  # Only the finance pass compares summary with full tables.
            except ServiceError as error:
                if scoped and error.code.startswith(('usage_', 'free_', 'lookup_')):
                    raise
                if error.code.startswith(('usage_', 'free_', 'lookup_')) or error.code == 'issuer_mismatch':
                    return [dict(item) for item in results[:min(limit, 3)]]
            if legal or code:
                from joint_seat_sources import _binding
                for item in results:
                    if item.get('issuer_identity'):
                        item['directory_binding'] = _binding(question, item)
            if scoped or code and legal:
                return [dict(item) for item in results[:min(limit, 3)]]
            if public and not results and query not in joint_supplement.EXACT_QUERIES:
                return articles()
            if (name and not (adapter and results) and len(results) < min(limit, 3) and query != joint_supplement._BASELINE
                    and not query.startswith(('年报全文 ', '统计公报 '))):
                try:
                    summary = cached(('zh', name), lambda: request(_wiki, name))
                    if not summary and name.isascii() and re.search('[A-Za-z]', name):
                        summary = cached(('en', name), lambda: request(_wiki, name, lang='en'))
                    results.extend(summary)
                except (ServiceError, ValueError, RecursionError):
                    pass
            return [dict(item) for item in results[:min(limit, 3)]]
        finally:
            self._lock.release()


def search(question, query, *, limit=3):
    """One-off lookup. Use SearchSession(visitor_id) to share documents between seats."""
    return SearchSession('joint-public')(question, query, limit=limit)
