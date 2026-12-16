"""Small, reproducible report exhibits. All arithmetic starts with the printed cells.

The model never supplies a value, a source link or a "verified" flag here.
Keep the frozen record JSON-safe so a later lookup cannot change a past report.
"""
from collections import defaultdict
from copy import deepcopy
from decimal import Decimal, ROUND_HALF_UP, localcontext
import re
import unicodedata

SCALES = {'元': 1, '千元': 1000, '万元': 10000, '百万元': 1000000, '亿元': 100000000}
_AMOUNT = re.compile(r'[+-]?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?')
_PERIOD = re.compile(r'(?:19|20)[0-9]{2}(?:-(?:0[1-9]|1[0-2]|Q[1-4]))?')
_UNKNOWN = ('', '未知', '未明示', '未披露')


def decimal_cell(raw):
    text = unicodedata.normalize('NFKC', str(raw)).strip().replace('−', '-')
    if text.startswith('(') and text.endswith(')') and text[1:2].isdigit():
        text = '-' + text[1:-1]
    if len(text) > 40 or not _AMOUNT.fullmatch(text):
        raise ValueError('原值格式不明确')
    return Decimal(text.replace(',', ''))


def pretty(number):
    return format(number.copy_abs() if number == 0 else number, ',f')


def _statistic(source):
    """Match one keyword-specific quantity in an actual NBS sentence, never infer a base."""
    key = source.get('keyword', '')
    quote = source['excerpt']
    if not key or source['publisher'] != '国家统计局':
        return []
    # Constrain the scope to the printed phrase. In particular do not use
    # a following stock figure as the base for a production growth rate.
    pattern = (r'(?:^|[；。\n，])\s*(年末|全年)?(' + re.escape(key) +
               r'(?:产量|销量|保有量|销售额|增加值|营业收入|总产值|业务量|业务收入)?)为?'
               r'([0-9]+(?:\.[0-9]+)?)(万辆|万台|万吨|万户|万人|亿元|亿千瓦时|亿件|万件|辆|台|吨)'
               r'(?:，比上年(?:末)?(增长|下降)([0-9]+(?:\.[0-9]+)?)%)?')
    rows = []
    for when, label, amount, unit, direction, rate in re.findall(pattern, quote):
        year = str(source['year'])
        rows.append(dict(metric=label, entity=key, year=year, values={year: amount},
                         unit=unit, currency='未明示' if unit in SCALES else '不适用',
                         growth=(('-' if direction == '下降' else '') + rate + '%') if rate else None,
                         scope='国家统计局 · ' + (when or '年度') + ' · ' + label,
                         page=None, basis_page=None, basis='按公报原句记录，未用增速反推基期。',
                         location=source['location'], quote=quote))
    return rows


def public_rows(sources):
    from public_library import original_link
    rows = []
    for source in sources:
        if not original_link(source) or source.get('superseded'):
            continue
        data = source.get('numeric_rows') or ([] if source.get('issuer') else _statistic(source))
        for record in data:
            if str(source.get('year')) != record['year']:
                continue
            if source.get('issuer') and record['entity'] != source['issuer']:
                continue
            if not source.get('issuer') and record.get('quote') not in source['excerpt']:
                continue
            row = deepcopy(record)
            row.update(source_id=source['id'], title=source['title'],
                       published=source.get('published_at', ''), code=source.get('code', ''),
                       url=original_link(dict(source, page=row.get('page'))),
                       basis_url=(original_link(dict(source, page=row['basis_page']))
                                  if row.get('basis_page') else ''))
            rows.append(row)
    return rows


def _conflicts(rows):
    by_basis = defaultdict(list)
    for row in rows:
        # Sources with missing scope may require review, never aggregate
        # them or treat them as independent confirmation.
        if row['unit'] not in SCALES or row['entity'] in _UNKNOWN:
            continue
        identity = (row['entity'], row.get('code', ''), row['metric'], row['scope'], row['currency'])
        for period, raw in row['values'].items():
            amount = decimal_cell(raw) * SCALES[row['unit']]
            by_basis[identity + (period,)].append((amount, row))
    # Compare against extrema, not every pair of rows in a large upload.
    for (*_, period), entries in by_basis.items():
        low = min(entries, key=lambda x: x[0])
        high = max(entries, key=lambda x: x[0])
        if low[0] == high[0]:
            continue
        for amount, row in entries:
            other_amount, other = low if amount != low[0] else high
            def ref(r):
                return f"[{r['source_id']}] {r['location']} {r['values'][period]} {r['unit']}"
            unknown = '未明示' in row['scope'] or row['currency'] in _UNKNOWN
            label = '数值不同，币种或口径待确认' if unknown else '同口径数值不一致'
            base_unit = {'人民币': '元', '未明示':'元（币种待核）'}.get(row['currency'], row['currency'])
            row['conflicts'].append(
                f"{period} {row['metric']} {label}。{ref(row)} 与 {ref(other)}"
                f"相差 {pretty(abs(amount - other_amount))} {base_unit}。请核对范围、舍入或更正版本。")
            row['blocked'].append(period)


def _calculate(row):
    period = row['year']
    previous = str(int(period[:4])-1) + period[4:]
    raw = row['values']
    row['prior'] = previous
    rate = str(row.get('growth') or '').strip().replace('％', '%')
    row['growth'] = rate
    row['formulas'] = []
    row['result'] = ''
    if period in row['blocked'] or previous in row['blocked']:
        return '比较期原值有冲突，暂停计算同比。'
    if previous not in raw:
        return '缺少上年同期原值，无法独立复算同比。'
    if row['unit'] not in SCALES or row['entity'] in _UNKNOWN:
        return '主体或单位不明确，仅列原始值。'
    # The annual report explicitly presents the comparative columns together.
    # A ratio within that single row does not require guessing the currency.
    if not row.get('page') and (row['currency'] in _UNKNOWN or '未明示' in row['scope']):
        return '币种或口径未明示，仅列原始值。'
    current, base = decimal_cell(raw[period]), decimal_cell(raw[previous])
    diff = current - base
    row['change'] = pretty(diff)
    row['formulas'].append(f"变动额 = {pretty(current)} − ({pretty(base)}) = {pretty(diff)} {row['unit']}")
    if base <= 0:
        return '上年同期为零，不能作分母。' if not base else '上年同期为负，仅列变动额，不推断同比口径。'
    given = None
    if rate.endswith('%'):
        try:
            given = decimal_cell(rate[:-1])
        except ValueError:
            pass
    digits = -given.as_tuple().exponent if given is not None else 2
    exact = diff * 100 / base
    rounded = exact.quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)
    row['result'] = pretty(rounded) + '%'
    row['formulas'].append(
        f"同比 =（本期 − 上年同期）÷ 上年同期 × 100%\n"
        f"= ({pretty(current)} − {pretty(base)}) ÷ {pretty(base)} × 100% ≈ {row['result']}（保留 {digits} 位小数）")
    if given is None:
        return '已从两期原值复算，未取得可比较的原表同比。'
    if rounded != given:
        difference = rounded - given
        row['difference'] = pretty(difference)
        return (f"同比有差异。原表 {rate}，复算 {row['result']}，"
                f"复算值比原表{'高' if difference > 0 else '低'} {pretty(abs(difference))} 个百分点。"
                "请核对原表精度、调整项和比较口径。")
    row['matches'] = True
    return f"{period} 同比原表 {rate}，与复算结果一致（按原表显示精度）。"


def audit_rows(records, question=''):
    """Build independent exhibits per source. Never combine periods across files."""
    rows = []
    with localcontext() as ctx:
        ctx.prec = 160
        for record in records:
            row = deepcopy(record)
            if row['year'] not in row['values'] or not all(_PERIOD.fullmatch(k) for k in row['values']):
                continue
            try:
                for value in row['values'].values():
                    decimal_cell(value)
            except ValueError:
                continue
            row.update(conflicts=[], blocked=[])
            rows.append(row)
        _conflicts(rows)
        for row in rows:
            row['note'] = _calculate(row)
            row['alert'] = bool(row.get('difference') or row['conflicts'])
        from financial_checks import reconcile, balance_sources, ROE
        for row in rows:
            reconcile(row, rows)
            if row.get('url') and (pages := balance_sources(row)):
                row['balance_sources'] = pages
    focus = question.replace('营收', '营业收入')
    if ROE.search(focus):
        focus += '归母净利润'
    rows.sort(key=lambda r: (r['metric'] not in focus, not r['alert'], r['metric'] != '营业收入'))
    return rows


def for_project(project, study, question, *, run=None):
    """Draft views read the current library. Completed views use only the run snapshot."""
    from research_brief import pending
    if project.get('research_case') or not study or pending(study['scope']):
        return []
    if project['workspace_kind'] == 'local':
        from local_evidence import extract_local
        return audit_rows(extract_local(project), question)
    if not project.get('public_library'):
        return []
    from public_library import matching_originals
    originals = matching_originals(project, study, question)
    if run is not None:
        hashes = {s['content_hash'] for s in originals}
        originals = [s for s in run['sources'] if s.get('official_excerpt') and s.get('content_hash') in hashes]
    return audit_rows(public_rows(originals), question)


def freeze(project, run):
    rows = for_project(project, run.get('study'), run['question'], run=run)
    run.pop('evidence_audit', None)
    if rows:
        run['evidence_audit'] = rows


def caption(row):
    code = ('（' + row['code'] + '）') if row.get('code') else ''
    currency = '币种未明示' if row['currency'] in _UNKNOWN else row['currency']
    return f"{row['entity']}{code} · {row['metric']} · {row['scope']} · {currency} · {row['unit']}"


def exhibit_text(row):
    values = '　'.join(f"{period} 年 {value} {row['unit']}" if len(period) == 4 else
                      f"{period} 期 {value} {row['unit']}" for period, value in row['values'].items())
    publication = ' · 发布于 ' + row['published'] if row.get('published') else ''
    below = f"原表同比 {row['growth']}" if row.get('growth') and not row.get('result') else ''
    lines = [caption(row), values, below, *row['conflicts'], *row['formulas'], row['note'],
             f"[{row['source_id']}] {row['title']}{publication} · {row['location']}",
             row['quote'], row.get('url'), row.get('basis')]
    if row.get('basis_page') and row['basis_page'] != row.get('page'):
        lines.extend([f"口径依据 · PDF 第 {row['basis_page']} 页", row.get('basis_url')])
    for item in row.get('balance_sources', []):
        lines.extend([f"{item['label']} · PDF 第 {item['page']} 页", item['quote'], item['url']])
    return '\n'.join(filter(None, lines))


def appendix(rows):
    from reporting import redact
    return redact('\n\n'.join(exhibit_text(row) for row in rows))


def assistant_evidence(rows, source_id):
    """Only printed table entries or a checked rate, never new model-supplied values."""
    lines = []
    for row in rows:
        if row['source_id'] != source_id or row['alert'] or not row.get('page'):
            continue
        figures = '，'.join(f"{p} 年 {n} {row['unit']}" for p, n in row['values'].items())
        rate = '，同比 ' + row['result'] if row.get('matches') else ''
        lines.append(f"[{source_id}] PDF 第 {row['page']} 页 {caption(row)}。{figures}{rate}")
    return '\n'.join(lines[:4])
