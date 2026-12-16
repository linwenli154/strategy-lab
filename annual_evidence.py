"""Extract only unambiguous three-year amounts from a located CNInfo disclosure.

Labels and headers may wrap. Amounts must already be distinct cells in the PDF
reader's output. No splitting by magnitude, reversing growth, or currency guess.
"""
from __future__ import annotations

import re

from original_locator import _check_report, _metadata
from providers import ServiceError


_METRICS = {
    '营业收入': '营业收入',
    '营业总收入': '营业总收入',
    '利润总额': '利润总额',
    '归属于上市公司股东的净利润': '归母净利润',
    '归属于上市公司股东的扣除非经常性损益的净利润': '扣非归母净利润',
    '经营活动产生的现金流量净额': '经营现金流',
}
_ASSETS = {'总资产': 'assets', '资产总额': 'assets', '归属于上市公司股东的净资产': 'equity'}
_UNIT = r'(?:百万元|亿元|万元|千元|元)'
_LABEL = re.compile(r'(' + '|'.join((*_METRICS, *_ASSETS)) + r')(?:\((' + _UNIT + r')\))?')
_DECLARATION = re.compile(r'单位:(人民币)?(' + _UNIT + r')(?:币种:(人民币|美元|港币|欧元))?')
_TITLE = re.compile(r'(?:[一二三四五六七八九十0-9.]+、?|\([一二三0-9]+\))?'
                    r'(?:公司)?(?:近[三3]年的?)?主要会计数据(?:和财务指标)?')
_BAD_CONTEXT = re.compile(r'母公司|合并前|调整前|调整后|重述前|重述后|[√☑\uf052]是|季度|半年度')
_NUMBER = r'(?:[0-9]{1,3}(?:,[0-9]{3}){1,6}|[0-9]{1,20})(?:\.[0-9]{1,4})?'
_AMOUNT = re.compile(rf'(?:[+−-]?{_NUMBER}|\({_NUMBER}\)|（{_NUMBER}）)')
_GROWTH = re.compile(r'[+−-]?[0-9]{1,9}(?:\.[0-9]{1,6})?[%％]?')
_STATEMENT_LABEL = {
    '营业收入': r'(?:其中:)?营业收入',
    '营业总收入': r'(?:一、)?营业总收入',
    '归母净利润': r'(?:1\.)?归属于母公司股东的净利润(?:\(净亏损以“[-－]”号填列\))?',
    '利润总额': r'(?:四、)?利润总额(?:\(亏损总额以“[-－]”号填列\))?',
    '经营现金流': r'经营活动产生(?:/\(使用\))?的现金流量净额',
}
_NOTE = r'(?:[一二三四五六七八九十]+(?:、[0-9]+|\([0-9]+\)(?:\([a-z]\))?),?){0,2}'
_PUNCT = str.maketrans('（）：％', '():%')
_OMISSION = '\n…\n'


def _label(text):
    return ''.join(text.split()).translate(_PUNCT)


def adjusted_layout(page):
    """Prove which year the two adjustment headings span before using any cells.

    PDF text order alone can put both labels *after* the oldest year. Require
    the previous year centred above both headings, between current and growth,
    and check the actual numeric runs against these columns. Other layouts are
    unsupported and must not interrupt reading the rest of the document.
    """
    entries = []

    def collect(text, cm, tm, _font, _size):
        label = _label(text)
        if not label:
            return
        if cm[1] or cm[2] or tm[1] or tm[2] or cm[0] <= 0 or tm[0] <= 0 or len(entries) >= 3000:
            raise ValueError('不支持的表格坐标')
        entries.append((label, tm[4] * cm[0] + cm[4], tm[5] * cm[3] + cm[5]))

    try:
        page.extract_text(visitor_text=collect)
        return _adjusted_columns(entries)
    except Exception:
        return {}


def _adjusted_columns(entries):
    marks = [i for i, t in enumerate(entries) if t[0] in ('调整前', '调整后')]
    if len(marks) != 2 or marks[1] != marks[0] + 1:
        return {}
    first, last = marks
    left, right = entries[first], entries[last]
    years = [t for t in entries[max(0, first - 10):first] if re.fullmatch(r'\d{4}年?', t[0])]
    growth = [t for t in entries[max(0, first - 10):first] if t[0].startswith(('本年比上年', '本期比上年同期'))]
    if len(years) != 3 or len(growth) != 1 or left[0] == right[0]:
        return {}
    current, previous, oldest = years
    year = int(current[0][:4])
    span = right[1] - left[1]
    if not (int(previous[0][:4]) == year - 1 and int(oldest[0][:4]) == year - 2
            and current[1] < left[1] < previous[1] < right[1] < growth[0][1] < oldest[1]
            and abs(previous[1] - (left[1] + right[1]) / 2) <= span / 8
            and abs(left[2] - right[2]) < 1 and 0 < previous[2] - left[2] < 40
            and all(abs(t[2] - previous[2]) < 20 for t in (current, oldest, growth[0]))):
        return {}
    columns = [current[1], left[1], right[1], growth[0][1], oldest[1]]
    edges = [(a + b) / 2 for a, b in zip(columns, columns[1:])]
    runs = {}
    for label, x, y in entries[last + 1:]:
        if '季度' in label or '单位:' in label:
            break
        if y >= left[2] or x < columns[0] - span / 2 or x > columns[-1] + span / 2 or not _AMOUNT.fullmatch(label):
            continue
        runs.setdefault(round(y, 1), []).append((sum(x > edge for edge in edges), label))
    # In a weighted ROE row, the fourth (change in percentage points)
    # cell may occupy a different baseline or contain non-numeric text.
    rows = [[v for _, v in cells] for cells in runs.values()
            if [col for col, _ in cells] in ([0, 1, 2, 3, 4], [0, 1, 2, 4])]
    return dict(year=year, order=left[0] + right[0], rows=rows) if rows else {}


def _headers(lines, year, layout):
    pattern = re.compile(rf'(?:主要会计数据)?{year}年{year - 1}年'
                         rf'((?:本年比上年|本期比上年同期)增减(?:\(%\))?)?{year - 2}年'
                         r'(调整后调整前|调整前调整后)?')
    for i, line in enumerate(lines):
        if str(year) not in line:
            continue
        for end in range(i + 1, min(i + 6, len(lines)) + 1):
            text = '\n'.join(lines[i:end]).strip()
            match = pattern.fullmatch(_label(text))
            if match and len(text) <= 100:
                if not match[2] and end < len(lines) and _label(lines[end]).startswith(('调整前', '调整后')):
                    continue
                if match[2] and (not match[1] or layout.get('year') != year or layout.get('order') != match[2]):
                    break
                yield i, end, text, match[1], layout if match[2] else None
                break


def _same_title(candidate, pages, title):
    """An exchange abbreviation need not be a substring of the legal name."""
    if candidate['issuer'] in title:
        return True
    code = candidate.get('code')
    if not code or not title:
        return False
    cover = [_label(line) for line in pages[1].splitlines()[:8]]
    identity = f"公司代码:{code}公司简称:{candidate['issuer']}"
    suffixes = ('摘要',) if candidate.get('summary') else ('', '全文')
    return identity in cover and any(f"{title}{candidate['year']}年年度报告{suffix}" in cover
                                     for suffix in suffixes)


def _context(candidate, pages, page, lines, start):
    # SZSE summaries can put the table's unit and year-end block on one
    # page and the annual flow header at the top of the following page.
    prefix = [(page, line) for line in lines[max(0, start - 14):start]]
    if start <= 3 and page - 1 in pages:
        prefix = [(page - 1, line) for line in pages[page - 1].splitlines()[-12:]] + prefix
    titles = [i for i, (_, line) in enumerate(prefix) if _TITLE.fullmatch(_label(line))]
    if not titles:
        return None
    index = titles[-1]
    if _BAD_CONTEXT.search(_label(''.join(line for _, line in prefix[max(0, index - 2):]))):
        return None
    section = prefix[index:]
    year = candidate['year']
    for line in lines[:min(start, 5)]:
        title = re.fullmatch(r'(.*?)([0-9]{4})年年度报告(?:摘要|全文)?', _label(line))
        if title and (title[2] != str(year) or title[1] and not _same_title(candidate, pages, title[1])):
            return None
    if section[0][0] != page:
        # A continuation has only a matching running title and/or page number
        # before its flow header. Do not borrow a unit across another section.
        for line in lines[:start]:
            label = _label(line)
            if label and not label.isdigit() and not (
                    candidate['issuer'] in label and label.endswith((f'{year}年年度报告', f'{year}年年度报告摘要',
                                                                     f'{year}年年度报告全文'))):
                return None
    adjustment = '公司是否需追溯调整或重述以前年度会计数据'
    assets = f'{year}年末{year-1}年末本年末比上年末增减{year-2}年末'
    unchanged = re.compile(r'□是[√☑\uf052]否')
    if any(_label(line) == adjustment for _, line in section) and not any(
            unchanged.fullmatch(_label(line)) for _, line in section):
        return None
    for n, line in section[1:]:
        label = _label(line)
        if not label or n != section[0][0] or label in (adjustment, assets) or _DECLARATION.fullmatch(label):
            continue
        if unchanged.fullmatch(label) or label.startswith(tuple(_ASSETS)):
            continue
        return None
    units = [(n, line.strip(), _DECLARATION.fullmatch(_label(line)))
             for n, line in section if '单位:' in _label(line) or '币种:' in _label(line)]
    if not units:
        return ('', '未明示', section[0][1].strip(), section[0][0])
    n, basis, declaration = units[0]
    if (len(units) != 1 or not declaration
            or declaration[1] and declaration[3] and declaration[1] != declaration[3]):
        return None
    return declaration[2], declaration[3] or declaration[1] or '未明示', basis, n


def _currency_glossary(pages, row):
    """Only explicit definitions in the report's glossary can resolve 元 here."""
    for page, text in pages.items():
        if page > row['page'] or '释义' not in _label(text[:300]):
            continue
        for line in text.splitlines():
            units, _, meanings = _label(line).partition('指')
            names = units.split('、')
            if (row['unit'] in names and len(line) <= 100 and len(names) <= 5
                    and all(re.fullmatch(_UNIT, name) for name in names)
                    and meanings.split('、') == ['人民币' + name for name in names]):
                row.update(currency='人民币', basis=line.strip(), basis_page=page)
                return


def _rows(lines, growth_label, layout=None):
    pending = []
    for line in lines[:25]:
        pending.append(line)
        if len(pending) > 5:
            break
        raw = '\n'.join(pending).strip()
        cell = re.search(r'(?<!\S)[(（+−-]?[0-9]', raw)
        if not cell:
            if not any(label.startswith(_label(raw).split('(')[0]) for label in (*_METRICS, *_ASSETS)):
                break
            continue
        label = _LABEL.fullmatch(_label(raw[:cell.start()]))
        if not label:
            break
        pending.clear()
        values = raw[cell.start():].split()
        if len(values) != (3 + bool(growth_label) + bool(layout)):
            continue
        before = None
        if layout:
            if not isinstance(layout.get('rows'), list) or values not in layout['rows']:
                continue
            before = values.pop(2 if layout['order'] == '调整后调整前' else 1)
        growth = values.pop(2) if growth_label else None
        if not all(_AMOUNT.fullmatch(value) for value in values) or (before and not _AMOUNT.fullmatch(before)):
            continue
        if growth in ('不适用', '-', '--', '—'):
            growth = None
        if growth is not None:
            if not _GROWTH.fullmatch(growth) or ('%' not in _label(growth) and '%' not in growth_label):
                continue
            growth = _label(growth).removesuffix('%') + '%'
        yield _METRICS.get(label[1]) or _ASSETS[label[1]], label[2], values, growth, raw, before


def _pages(candidate, source, located):
    if not all(isinstance(obj, dict) for obj in (candidate, source, located)):
        return {}
    if (not candidate.get('issuer') or source.get('kind') != 'PDF' or candidate.get('url') != source.get('url')
            or any(located.get(k) != candidate.get(k) for k in ('title', 'year', 'publisher', 'published_at'))
            or any(located[k] != candidate.get(k) for k in ('issuer', 'code', 'summary') if k in located)
            or any(located.get(k) != source.get(k) for k in ('url', 'content_hash', 'kind'))):
        return {}
    pages = source.get('pages')
    if not isinstance(pages, list) or not pages or not all(
            isinstance(p, dict) and type(p.get('page')) is int and p['page'] > 0
            and isinstance(p.get('text'), str) for p in pages):
        return {}
    try:
        _metadata(candidate, source)
        _check_report(candidate, pages)
    except ServiceError:
        return {}
    texts = {p['page']: p['text'] for p in pages}
    cover = _label(pages[0]['text'])[:1200]
    code = re.search(r'公司代码:(\d{6})(?!\d)', cover)
    if code and candidate.get('code') and code[1] != candidate['code']:
        return {}
    if (pages[0]['page'] != 1 or len(texts) != len(pages) or _label(candidate['issuer']) not in cover
            or type(located.get('page')) is not int or not isinstance(located.get('excerpt'), str)
            or not located['excerpt'] or located['excerpt'] not in texts.get(located['page'], '')):
        return {}
    return texts


def _confirm_consolidated(row, pages):
    """Require the very same two amounts, order, unit and line item.

    The first two columns may only be used when the statement explicitly
    designates them as consolidated. Never infer the third year's scope
    or transfer currency information from an unrelated line in the PDF.
    """
    metric, unit = row['metric'], row['unit']
    if (metric not in _STATEMENT_LABEL or row['currency'] not in ('人民币', '未明示')
            or row['page'] != row['basis_page']):
        return
    year = int(row['year'])
    years = f'{year}年度{year - 1}年度'
    pair = list(row['values'].values())[:2]
    statement = '现金流量表' if metric == '经营现金流' else '利润表'
    headers = {
        f'{year}年度合并及公司{statement}(除特别注明外，金额单位为人民币{unit})'
        f'项目附注{years}{years}合并合并公司公司': 4,
        f'合并{statement}{year}年1—12月单位:{unit}币种:人民币项目附注{years}': 2,
    }
    for page, text in pages.items():
        if (statement not in text or row['entity'] not in _label(text[:250])
                or not all(value in text for value in pair)):
            continue
        lines = text.splitlines()
        for i, line in enumerate(lines):
            if statement not in line:
                continue
            for end in range(i + 1, min(i + 7, len(lines)) + 1):
                header = '\n'.join(lines[i:end]).strip()
                count = headers.get(_label(header))
                if count:
                    break
            else:
                continue
            for j in range(end, len(lines)):
                if re.search(r'(?:利润表|现金流量表|单位[:：]|调整前|调整后)', lines[j]):
                    break
                cells = lines[j].split()[-count:]
                if cells[:2] != pair or len(cells) != count or not all(_AMOUNT.fullmatch(v) for v in cells):
                    continue
                for start in range(j, max(end - 1, j - 3), -1):
                    raw = '\n'.join(lines[start:j + 1]).strip()
                    label = _label(raw.rsplit(None, count)[0])
                    basis = header + _OMISSION + raw
                    if len(basis) <= 220 and re.fullmatch(_STATEMENT_LABEL[metric] + _NOTE, label):
                        row.update(scope='年报主要会计数据（本期及上期与合并报表一致）',
                                   currency='人民币', basis_page=page, basis=basis)
                        return


def _weighted_row(lines, layout):
    """Only the main weighted return, never the recurring/EPS row or a change."""
    label = re.compile(r'加权平均净资产收益率(\(%\))?')
    eps = re.compile(r'(?:扣除非经常性损益后的)?(?:基本|稀释)每股收益\(元[/／]股\)')
    pending, found = [], None
    for line in lines[:20]:
        pending.append(line)
        if len(pending) > 4:
            break
        raw = '\n'.join(pending).strip()
        start = re.search(r'(?<!\S)[(（+−-]?[0-9]', raw)
        if not start:
            continue
        name = _label(raw[:start.start()])
        pending.clear()
        if eps.fullmatch(name):
            continue
        match = label.fullmatch(name)
        if not match:
            break
        cells = raw[start.start():].replace('％', '%').split()
        if found or len(cells) != 4 + bool(layout):
            return None
        change = cells.pop(-2)
        if not re.fullmatch(r'(?:(?:增加|减少)[0-9]+(?:\.[0-9]+)?个百分点|[+−-]?[0-9]+(?:\.[0-9]+)?%)', change):
            return None
        if layout and cells not in layout['rows']:
            return None
        if not all(_GROWTH.fullmatch(c) and (match[1] or c.endswith('%')) for c in cells):
            return None
        found = cells[0].removesuffix('%') + '%', raw
    return found


def _header_at(lines, pattern):
    for end in range(1, min(len(lines), 6) + 1):
        header = '\n'.join(lines[:end]).strip()
        if re.fullmatch(pattern, _label(header)):
            return end, header
    return None


def _continuation(candidate, pages, page):
    """Follow a table only to the same issuer's immediately following page."""
    lines = pages.get(page + 1, '').strip().splitlines()
    if not lines:
        return []
    title = re.fullmatch(r'(.+?)(\d{4})年年度报告(?:摘要|全文)?', _label(lines[0]))
    if not title or title[2] != str(candidate['year']) or not _same_title(candidate, pages, title[1]):
        return []
    if len(lines) > 1 and re.fullmatch(r'\d+(?:/\d+)?', _label(lines[1])):
        return lines[2:]
    return lines[1:]


def _after_rows(lines, rows):
    """Stay in the same contiguous section even if a damaged row was skipped."""
    cursor = 0
    for row in rows:
        raw = row[4]
        end = cursor + len(raw.splitlines())
        if '\n'.join(lines[cursor:end]).strip() != raw:
            return None
        cursor = end
    return lines[cursor:]


def _roe_inputs(candidate, pages, page, header, body, parsed, layout, unit, profit):
    """Use only the original disclosure block attached to the parent profit.

    Summary tables can combine balances and flows with one annual heading.
    In a full report require an explicit year-end heading for balances.
    """
    year = candidate['year']
    remaining = _after_rows(body, parsed)
    if remaining is None or layout and not candidate.get('summary'):
        return {}
    found, duplicates = {}, set()

    def balances(rows, heading):
        for key, local_unit, values, _, raw, _ in rows:
            if key not in ('assets', 'equity'):
                continue
            if key in found:
                duplicates.add(key)
            quote = heading + _OMISSION + raw
            if (unit or local_unit) != profit['unit'] or (local_unit and local_unit != profit['unit']):
                continue
            if len(quote) <= 240:
                found[key] = (values[:2], page, quote)

    if candidate.get('summary'):
        balances(parsed, header)
    end_header = _header_at(remaining, rf'{year}年末{year-1}年末'
                            rf'(?:本期末比上年同期末|本年末比上年末)增减(?:\(%\))?{year-2}年末')
    if end_header and not layout:
        end, heading = end_header
        rest = remaining[end:]
        closing = list(_rows(rest, _label(heading)))
        remaining = _after_rows(rest, closing)
        if remaining is None or any(r[0] not in ('assets', 'equity') for r in closing):
            return {}
        balances(closing, heading)
    weighted_page, heading = page, header
    if not remaining:
        remaining = _continuation(candidate, pages, page)
        weighted_page += 1
    if remaining and _label(remaining[0]) in ('(二)主要财务指标', '主要财务指标'):
        item = _header_at(remaining[1:], rf'主要财务指标{year}年{year-1}年'
                          rf'(?:本期比上年同期|本年比上年)增减(?:\(%\))?{year-2}年')
        if item and not layout:
            count, heading = item
            remaining = remaining[1 + count:]
        else:
            remaining = []
    elif end_header or weighted_page != page:
        remaining = []
    if weighted := _weighted_row(remaining, layout):
        value, raw = weighted
        quote = heading + _OMISSION + raw
        if len(quote) <= 240:
            found['weighted'] = (value, weighted_page, quote)
    result = {}
    for key, (values, n, raw) in found.items():
        if key not in duplicates:
            result.update({key: values, key + '_page': n, key + '_quote': raw})
    return result


def extract_annual(candidate, source, located):
    """Return one short evidence record per metric, or [] on ambiguous input."""
    pages = _pages(candidate, source, located)
    if not pages:
        return []
    year = candidate['year']
    periods = [str(year - n) for n in range(3)]
    result, duplicate = {}, set()
    layouts = {p['page']: p['adjusted_layout'] for p in source['pages'] if isinstance(p.get('adjusted_layout'), dict)}
    for page, text in pages.items():
        if str(year) not in text or not any(name in text for name in ('营业', '利润', '经营活动')):
            continue
        lines = text.splitlines()
        for start, end, header, growth_label, layout in _headers(lines, year, layouts.get(page, {})):
            context = _context(candidate, pages, page, lines, start)
            if not context:
                continue
            unit, currency, basis, basis_page = context
            if layout and (not unit or currency == '未明示'):
                continue
            parsed = list(_rows(lines[end:], growth_label, layout))
            for metric, local_unit, values, growth, raw, before in parsed:
                if metric in ('assets', 'equity'):
                    continue
                quote = header + _OMISSION + raw
                if (not (unit or local_unit) or (unit and local_unit and unit != local_unit)
                        or len(quote) > 240 or len(basis) > 100):
                    continue
                if metric in result:
                    duplicate.add(metric)
                result[metric] = dict(
                    metric=metric, entity=candidate['issuer'], scope='年报主要会计数据（未明示合并）',
                    currency=currency, unit=local_unit or unit, values=dict(zip(periods, values)),
                    growth=growth, year=str(year), page=page, location=f'第 {page} 页 · 主要会计数据',
                    quote=quote, basis=basis, basis_page=basis_page,
                )
                if before:
                    result[metric]['before_adjustment'] = before
                if metric == '归母净利润':
                    inputs = _roe_inputs(candidate, pages, page, header, lines[end:], parsed, layout, unit, result[metric])
                    if inputs:
                        result[metric]['roe_inputs'] = inputs
    rows = [row for metric, row in result.items() if metric not in duplicate]
    if not candidate.get('summary'):
        for row in rows:
            _confirm_consolidated(row, pages)
            if row['currency'] == '未明示' and row['basis_page'] == row['page'] and row['unit'] in row['quote']:
                _currency_glossary(pages, row)
    return rows
