"""Day 09. Read-only evidence menu for independent reviewers.

No transport, chat, plan or generated answer enters this menu. L entries are
private to an explicitly authorised local analysis. Send neither their labels
nor their contents to an external service. Fingerprints detect changes to the
frozen menu, not the truth of a document or the identity of its author.
"""
from collections import Counter, defaultdict
import csv
from hashlib import sha256
from io import StringIO
from itertools import islice, zip_longest
import json
import re

from audit_trail import audit_rows, caption, public_rows
from local_evidence import extract_local
from local_materials import MAX_FILES
from public_library import matching_originals, original_link
from reporting import redact
from research_brief import pending


_LIMIT = 16
_FIELDS = {'id', 'source_id', 'title', 'location', 'url', 'excerpt', 'label', 'digest'}


def _digest(entry, previous, count):
    payload = [previous, count, {k: v for k, v in entry.items() if k != 'digest'}]
    return sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def verify_catalog(catalog):
    """Check all entries, including ordering, truncation and the selected provenance."""
    if not isinstance(catalog, list) or not 1 <= len(catalog) <= _LIMIT:
        return False
    previous = ''
    for number, item in enumerate(catalog, 1):
        if (not isinstance(item, dict) or set(item) != _FIELDS
                or any(not isinstance(v, str) or (not v.strip() and k != 'url') for k, v in item.items())
                or item['id'] != f'E{number}' or len(item['excerpt']) > 380
                or not re.fullmatch('[SL][1-9][0-9]*', item['source_id'])
                or (item['source_id'][0] == 'L') != (item['url'] == '')
                or item['digest'] != _digest(item, previous, len(catalog))):
            return False
        previous = item['digest']
    return True


def _entry(sid, title, location, label, excerpt, url=''):
    label = ' '.join(redact(label).split())
    return dict(source_id=sid, title=redact(title), location=redact(location), url=url,
                label=label[:96], excerpt=redact(excerpt))


def _financial(row, years):
    """One indicator is one exhibit, even when both growth and inputs are available."""
    year, values = row['year'], row['values']
    # A local workbook can extend past the requested period. Do not present
    # a more recent calculation in answer to a historical question.
    historical = years and year[:4] not in years
    if historical:
        values = {k: v for k, v in values.items() if k[:4] in years}
        if not values:
            return None
        year = max(values)
    label = f"{row['entity']} · {year} · {row['metric']} · {row['unit']}"
    lines = [caption(row)]
    if row['source_id'].startswith('L'):
        lines.append('用户上传，未经外部核验。')
    cells = '、'.join(f"{p} 期 {v} {row['unit']}" for p, v in values.items())
    lines.append('原表数值　' + cells)
    if not historical and row['growth']:
        lines.append(f"原表 {year} 同比 {row['growth']}")
    if not historical and row['formulas']:
        # Additional ROE and turnover formulas must never be labelled as growth.
        formula = row['formulas'][1 if row['result'] else 0].splitlines()[-1]
        if row['result']:
            formula = '同比 ' + formula
        lines.append(f"程序复算（{year} 对 {row['prior']}）　{formula}")
    if not historical and not row['result']:
        lines.append(row['note'])
    # Never split an amount to fit. The full table remains in the audit trail.
    quote = '原表摘录　' + row['quote']
    if not historical and len('\n'.join([*lines, quote])) <= 380:
        lines.append(quote)
    location = row['location']
    if row.get('basis_page') and row['basis_page'] != row.get('page'):
        location += f" · 口径依据第 {row['basis_page']} 页"
    return _entry(row['source_id'], row['title'], location, label,
                  '\n'.join(lines), row.get('url', ''))


def _checked(records, run):
    # Rebuild from source cells and require the frozen exhibit to agree. No
    # fallback to a raw table when reconciliation was blocked or failed.
    frozen = run.get('evidence_audit', [])
    rows = defaultdict(list)
    for row in audit_rows(records, run['question']):
        if not row['alert'] and not row['blocked'] and row in frozen:
            rows[row['source_id']].append(row)
    return rows


def _years(study):
    years = set()
    for period in study.get('brief', {}).get('period', '').split('、'):
        limits = re.findall(r'(?:19|20)\d{2}', period)
        years.update(limits)
        if len(limits) == 2:
            years.update(str(y) for y in range(int(limits[0]), int(limits[1])))
    return years


def _public(project, run, years):
    sources = run.get('sources', [])
    ids = Counter(s.get('id') for s in sources)
    candidates = [s for s in sources if s.get('official_excerpt') and s.get('original_read')
                  and re.fullmatch(r'S[1-9]\d*', s.get('id', '')) and ids[s['id']] == 1
                  and re.fullmatch('[a-f0-9]{64}', s.get('content_hash', ''))
                  and s.get('year') and s.get('excerpt') and (not years or str(s['year']) in years)
                  and (s.get('issuer') and s.get('code') or s.get('keyword'))]
    snapshot = dict(project, public_library={'items': candidates})
    sources = matching_originals(snapshot, run['study'], run['question'])
    records = public_rows(sources)
    checked = _checked(records, run)
    for source in sources:
        sid, year = source['id'], str(source['year'])
        rows = checked[sid]
        if source.get('issuer') and source.get('numeric_rows'):
            items = [_financial(r, years) for r in rows
                     if r['entity'] == source['issuer'] and r['year'] == year]
            # A different page may contain a distinct narrative (e.g. main
            # business). Never reintroduce a conflicting or duplicated table.
            if (items and len(items) == len(source['numeric_rows'])
                    and not any(r['metric'] in source['excerpt'] for r in rows)
                    and not re.search(r'\d[,.，%％]|\d+元', source['excerpt'])):
                items.append(_entry(sid, source['title'], source['location'],
                                    f"{source['issuer']} · {year} · 原文摘录",
                                    f"{year} 年原文摘录\n{source['excerpt']}", original_link(source)))
            yield items
            continue
        # A statistical bulletin often prints several quantities in the same
        # sentence. Retain the sentence once, never infer a missing base.
        if len(rows) != sum(r['source_id'] == sid for r in records):
            continue
        topic = source.get('issuer') or source['keyword']
        detail = '、'.join(dict.fromkeys(r['metric'] for r in rows)) or source['location']
        label = f'{topic} · {year} · {detail}'
        excerpt = f"{source['publisher']} · {year} 年原文摘录\n{source['excerpt']}"
        yield [_entry(sid, source['title'], source['location'], label, excerpt, original_link(source))]


def _in_scope(entity, scope):
    if scope['kind'] not in ('company', 'group', 'listed', 'comparison', 'benchmark'):
        return True
    def name(text):
        return re.sub(r'[（(]\d{6}[）)]$', '', text).removesuffix('股份有限公司')
    return any(name(entity) == name(subject) for subject in scope['subjects'])


_CATEGORIES = {
    '营收与利润': r'营收|收入|利润|净利|毛利|盈利',
    '资金与负债': r'应收|回款|现金|资金|负债|偿债',
    '渠道与销售': r'渠道|门店|经销|销售|客流|订单|成交|销量|退货',
    '生产与成本': r'库存|存货|采购|生产|产量|交付|成本|费用',
    '市场与战略': r'市场|战略|竞争|份额|需求|渗透率|转型',
    '投资与估值': r'投资|并购|扩产|回报|估值|资本开支',
}


def _passage_label(location, text):
    # Selection sees location and fixed topic names only. A preview, even
    # just the first few words, can disclose an entire short answer.
    topics = [name for name, pattern in _CATEGORIES.items() if re.search(pattern, text)]
    return location + ' · ' + ('、'.join(topics[:3]) or '本地资料')


def _passages(material, sid, scope, years):
    title, text, kind = material['name'], material['text'], material['kind']
    prefix = '用户上传，未经外部核验。\n'
    if kind in ('csv', 'xlsx'):
        meta = material['summary']
        positions = meta.get('row_numbers', [])
        reader = csv.reader(StringIO(text), strict=True)
        headers = next(reader, [])
        sheet = meta.get('sheet') or kind.upper()
        try:
            for i, cells in enumerate(reader):
                if i >= len(positions) or len(cells) != len(headers):
                    continue
                data = dict(zip(headers, cells))
                entity = next((data[k] for k in ('企业','公司','企业名称','公司名称','主体') if data.get(k)), '')
                if entity and not _in_scope(entity, scope):
                    continue
                period = next((data[k] for k in ('期间','年份','年度','日期') if data.get(k)), '')
                if period and years and period[:4] not in years:
                    continue
                loc = f"{sheet} · 第 {positions[i]} 行"
                excerpt = ' ｜ '.join(f'{k}={v}' for k, v in data.items() if v)
                if excerpt and len(prefix + excerpt) <= 380:
                    position = f'{kind.upper()} · 第 {positions[i]} 行'
                    yield _entry(sid, title, loc, _passage_label(position, excerpt), prefix + excerpt)
        except csv.Error:
            return
    else:
        page = ''
        for line_num, line in enumerate(text.splitlines(), 1):
            if kind == 'pdf' and re.fullmatch(r'第 \d+ 页', line):
                page = line + ' · '
                continue
            parts = re.split(r'(?<=[。！？])', line.strip()) if len(line) > 350 else [line.strip()]
            for number, part in enumerate(parts, 1):
                if part and len(prefix + part) <= 380:
                    loc = f'{page}提取文本第 {line_num} 行'
                    if len(parts) > 1:
                        loc += f' · 第 {number} 句'
                    yield _entry(sid, title, loc, _passage_label(loc, part), prefix + part)


def _local(project, run, years):
    if (project.get('material_consent') is not True
            or run.get('input_version', project.get('data_version')) != project.get('data_version')):
        return
    scope = run['study']['scope']
    records = extract_local(project)
    checked = _checked(records, run)
    financial_sources = {r['source_id'] for r in records}
    for i, material in enumerate(project.get('materials', [])[:MAX_FILES], 1):
        sid = f'L{i}'
        if sid in financial_sources:
            yield [_financial(r, years) for r in checked[sid] if _in_scope(r['entity'], scope)]
        else:
            yield list(islice(_passages(material, sid, scope, years), _LIMIT))


def catalog(project, run):
    """Enumerate eligible evidence fairly across sources. Reviewers choose what to read."""
    kind = project.get('workspace_kind')
    scope = (run.get('study') or {}).get('scope')
    if (kind not in ('ai', 'local') or run.get('workspace_kind') != kind
            or project.get('research_case') or not scope or pending(scope)):
        return []
    groups = (_public if kind == 'ai' else _local)(project, run, _years(run['study']))
    entries, seen = [], set()
    for batch in zip_longest(*groups):
        for item in batch:
            if not item or not 0 < len(item['excerpt']) <= 380 or len(entries) >= _LIMIT:
                continue
            identity = (item['source_id'], item['excerpt'])
            if identity not in seen:
                entries.append(dict(id=f'E{len(entries)+1}', **item))
                seen.add(identity)
    previous = ''
    for entry in entries:
        previous = entry['digest'] = _digest(entry, previous, len(entries))
    return entries if verify_catalog(entries) else []
