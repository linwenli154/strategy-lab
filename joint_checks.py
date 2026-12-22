"""Reproducible checks on the same explicitly cited excerpts seen by the panel.

Never interpret a search snippet, a user assertion or a model response as a
filing. A quoted official growth rate with no base amount is not a calculation.
"""
from __future__ import annotations

from collections import Counter
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP, localcontext
import re
import unicodedata
from urllib.parse import urlsplit

from official_transport import original_url

_NUMBER = r'(?:[0-9]{1,3}(?:,[0-9]{3}){1,5}|[0-9]{1,18})(?:\.[0-9]{1,6})?'
_LABELS = (
    '营业收入', '营业总收入', '归属于上市公司股东的净利润',
    '归属于上市公司股东的扣除非经常性损益的净利润', '经营活动产生的现金流量净额'
)
_ROW = re.compile(
    r'(?:^| )(' + '|'.join(_LABELS) + r') *(-?' + _NUMBER + r') +(' + _NUMBER +
    r') +([+-]?[0-9]{1,6}(?:\.[0-9]{1,3})?) *%(?= |$)')
_UNIT = re.compile(r'单位 *: *(?:人民币 *)?(百万元|千元|万元|亿元|元)(?= |$|项目|[0-9])')
_REPORT = re.compile(
    r'[^\s]{1,28} +(20\d\d) *年年?度报告(?:全文|_?摘要)?'
    r'(?:\((?:更正后?|修订[版稿后]?|更新[版后]?|补充后)\))?')
_METRIC = r'([\u3400-\u9fffA-Za-z0-9]{1,16}(?:产量|销量|保有量|增加值|营业收入|销售额|出口额|进口额|业务量|业务收入))'
_STAT_UNIT = r'(?:万亿|亿|万|千)?(?:元|辆|台|部|吨|件|套|块|支|米|千瓦时|千瓦|平方米|人次|人)'
_AMOUNT = r'(' + _NUMBER + r')(' + _STAT_UNIT + r')'
_YOY = re.compile(r'(?:^|[。;，,])(?:全年)?' + _METRIC + _AMOUNT +
                  r',(?:比上年|同比)(增长|下降)([0-9]{1,4}(?:\.[0-9]{1,3})?)%(?=[。;，,]|$)')
_CHANGE = re.compile(r'(?:^|[。;，,])年末' + _METRIC + _AMOUNT +
                     r',比上年末(增加|减少)(' + _NUMBER + r')\3(?=[。;，,]|$)')
_BASE = re.compile(r'(?:^|[。;，,])(?:全年)?(?:全国)?' + _METRIC + _AMOUNT + r'(?=[,。;]|$)')
_PARTIAL = re.compile(
    '季度|半年|月度|上月|当月|部分|样本|规模以上|地区|城乡|城镇|农村|境外|出口|进口|试点|地方|重点|'
    '各省|各市|分省|分市|分区|东部|西部|中部|东北|省|自治区|直辖市|城市|县|园区|国际|全球|'
    '北京|上海|天津|重庆|新疆|广西|宁夏|西藏|内蒙古|香港|澳门|台湾|广东|江苏|浙江|山东|四川|'
    '河南|河北|湖北|湖南|福建|安徽|辽宁|陕西|江西|云南|山西|贵州|黑龙江|吉林|甘肃|海南|青海')


def _number(text):
    return Decimal(text.replace(',', ''))


def industrial_row(text, year, location):
    """A national industrial table is scoped to large producers. Never mix
    it with a narrative, a regional subtotal or a different table."""
    header = rf'表 *(\d{{1,2}}) *{year}年规模以上工业主要产品产量及其增长速度(?:\[\d{{1,3}}\])?'
    match = re.fullmatch(
        header + r' 产品名称 单位 产量 比上年增长\(%\) 〔中间行省略〕 '
        r'(?:其中:)?([\u3400-\u9fffA-Za-z0-9]{1,11})(?:\[\d{1,3}\])? '
        r'(' + _STAT_UNIT + r') (' + _NUMBER + r') ([+-]?\d{1,4}(?:\.\d{1,3})?)', text)
    if not match or not re.fullmatch(rf'网页 · 表{match[1]} · 提取文本第 [1-9]\d* 行', location):
        return
    _, product, unit, value, rate = match.groups()
    if _PARTIAL.search(product):
        return
    direction = '下降' if rate.startswith('-') else '增长'
    return f'规模以上工业{product}产量{value}{unit},比上年{direction}{rate.lstrip("+-")}%。'


def previous_slug(url, published):
    """Only an NBS article slug exactly one day earlier within the month."""
    if published.day == 1:
        return False
    prior = published - timedelta(days=1)
    return bool(re.fullmatch(
        rf'https://www\.stats\.gov\.cn/sj/zxfb/{published:%Y%m}/t{prior:%Y%m%d}_[0-9]+\.html', url))


def dated_industrial_row(text, title, location, url, published):
    """Old snapshots without independent publication-date evidence stay excluded."""
    year = published.year - 1
    if f'/t{published:%Y%m%d}_' not in urlsplit(url).path:
        if not previous_slug(url, published) or title != f'中华人民共和国{year}年国民经济和社会发展统计公报':
            return
        marker = re.fullmatch(
            rf'(网页 · 表\d{{1,2}} · 提取文本第 [1-9]\d* 行) · 发布 {published:%Y/%m/%d} '
            rf'(?:[01]\d|2[0-3]):[0-5]\d · 国家统计局署名 {published.year}年{published.month}月{published.day}日',
            location)
        if not marker:
            return
        location = marker[1]
    return industrial_row(text, year, location)


def _annual(text, year):
    if re.search('调整前|调整后|追溯|重述|季度|半年度', text):
        return
    # Join split Chinese labels, but never merge adjacent numeric table cells.
    text = re.sub(r'(?<=[\u3400-\u9fff]) +(?=[\u3400-\u9fff])', '', text)
    headers = list(re.finditer(
        rf'(?<!\d){year} *年 *{year-1} *年 *本年比上年增减(?: *{year-2} *年)?', text))
    units = _UNIT.findall(text)
    if (len(headers) != 1 or len(units) != 1 or len(re.findall('单位 *:', text)) != 1
            or _UNIT.search(text).end() > headers[0].start()):
        return
    body = text[headers[0].end():]
    if re.match(r' *\d{4} *年', body):
        return
    rows = _ROW.findall(body)
    for metric, current, prior, rate in rows:
        if sum(other == metric for other, *_ in rows) != 1 or _number(prior) <= 0:
            continue
        reported = Decimal(rate)
        with localcontext() as ctx:
            ctx.prec = 48
            growth = ((_number(current) - _number(prior)) * 100 / _number(prior)).quantize(
                Decimal(1).scaleb(reported.as_tuple().exponent), rounding=ROUND_HALF_UP)
        match = '与披露值一致' if growth == reported else '与披露值不一致，请复核单位、舍入及口径'
        # Give reviewers a reproducible conversion tied to this exact metric,
        # period and source. Do not infer units from surrounding narrative.
        conversion = ''
        scale = {'元': 100_000_000, '千元': 100_000, '万元': 10_000, '百万元': 100}.get(units[0])
        if scale and growth == reported and abs(_number(current)) >= scale:
            value = (_number(current) / scale).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
            conversion = f'{year} 年折算为 {current} ÷ {scale:,} ≈ {value} 亿元。'
        yield (f'{year} 年{metric}同比',
               f'{year} 年 {current} {units[0]}，{year-1} 年 {prior} {units[0]}。'
               f'（{current} − {prior}）÷ {prior} × 100% ≈ {growth}%，原文 {rate}%，{match}。{conversion}')


def _regional_margin(text, year):
    """Use a single unambiguous annual geographic row, never a product margin."""
    if re.search('调整前|调整后|追溯|重述|季度|半年度', text):
        return
    header = re.match(
        r'^单位 *: *(?:人民币 *)?(百万元|千元|万元|亿元|元) (?:项目 )?营业收入 营业成本 毛利率 '
        r'营业收入比上年同期增减 营业成本比上年同期增减 毛利率比上年同期增减 ', text)
    if not header or len(re.findall('单位 *:', text)) != 1:
        return
    parts = re.split(' 分(?:地区|地域|区域) ', text)
    if len(parts) != 2 or len(re.findall('境外|海外|国外', parts[1])) != 1:
        return
    change = r' [+-]?[0-9]{1,5}(?:\.[0-9]{1,3})?%'
    row = re.fullmatch(
        r'(?:(?:境内|国内) ' + _NUMBER + ' ' + _NUMBER + change * 4 + ' )?'
        r'(境外|海外|国外) (' + _NUMBER + ') (' + _NUMBER + r') (-?\d{1,5}\.\d{2})%' + change * 3, parts[1])
    if not row:
        return
    region, sales, cost, printed = row.groups()
    if _number(sales) <= 0:
        return
    with localcontext() as ctx:
        ctx.prec = 48
        margin = ((_number(sales) - _number(cost)) * 100 / _number(sales)).quantize(
            Decimal('0.01'), rounding=ROUND_HALF_UP)
    match = '与披露值一致' if margin == Decimal(printed) else '与披露值不一致，请复核原表'
    yield (f'{year} 年{region}毛利率',
           f'{region}营业收入 {sales} {header[1]}，营业成本 {cost} {header[1]}。'
           f'（{sales} − {cost}）÷ {sales} × 100% ≈ {margin}%，原文 {printed}%，{match}。')


def _regional_composition(text, year):
    """Compare overseas revenue against this filing's two total-revenue rows.

    Require the same two annual columns and the intervening region header.
    A quoted market share or gross margin is never a revenue mix.
    """
    pct = r'([+-]?\d{1,5}\.\d{2})%'
    amount = '(' + _NUMBER + ')'
    row = re.fullmatch(
        rf'单位 *: *(?:人民币 *)?(百万元|千元|万元|亿元|元) (?:项目 )?{year} *年 {year-1} *年 '
        rf'同比增减 金额 占营业收入比重 金额 占营业收入比重 营业收入合计 {amount} 100(?:\.0+)?% '
        rf'{amount} 100(?:\.0+)?% [+-]?\d{{1,5}}(?:\.\d{{1,3}})?% 〔中间行省略〕 分(?:地区|地域|区域) '
        rf'(?:(?:境内|国内) {_NUMBER} \d{{1,3}}\.\d{{2}}% {_NUMBER} \d{{1,3}}\.\d{{2}}% '
        rf'[+-]?\d{{1,5}}\.\d{{2}}% )?(境外|海外|国外) {amount} {pct} {amount} {pct} {pct}', text)
    if not row:
        return
    unit, total, last_total, area, sales, share, prior, previous, growth = row.groups()
    if (not 0 < _number(sales) <= _number(total)
            or not 0 < _number(prior) <= _number(last_total)):
        return
    with localcontext() as ctx:
        ctx.prec = 48

        def pct_of(numerator, denominator):
            return (numerator * 100 / denominator).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

        now = pct_of(_number(sales), _number(total))
        old = pct_of(_number(prior), _number(last_total))
        delta = pct_of(_number(sales) - _number(prior), _number(prior))
        matches = (now, old, delta) == (Decimal(share), Decimal(previous), Decimal(growth))
        match = '与披露值一致' if matches else '与披露值不一致，请复核原表及单位'
        scale = {'元': 100_000_000, '千元': 100_000, '万元': 10_000, '百万元': 100}.get(unit)
        conversion = ''
        if scale and matches and _number(sales) >= scale:
            value = (_number(sales) / scale).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
            conversion = f'{year} 年折算为 {sales} ÷ {scale:,} ≈ {value} 亿元。'
    yield (f'{year} 年{area}收入占比与同比',
           f'{unit}口径。{year} 年 {sales} ÷ {total} × 100% ≈ {now}%，'
           f'{year-1} 年 {prior} ÷ {last_total} × 100% ≈ {old}%。'
           f'{area}收入同比（{sales} − {prior}）÷ {prior} × 100% ≈ {delta}%，{match}。'
           f'{conversion}收入占比不能替代市场份额。')


def _statistics(text, year):
    compact = text.replace(' ', '')
    for metric, value, unit, change, rate in _YOY.findall(compact):
        yield (f'{year} 年{metric}同比',
               f'原文为 {value} {unit}，同比{change} {rate}%。未列上年基数，仅核对原文，未独立复算同比。')
    for metric, value, unit, direction, delta in _CHANGE.findall(compact):
        increase = direction == '增加'
        base = _number(value) - _number(delta) if increase else _number(value) + _number(delta)
        if base < 0:
            continue
        sign = '−' if increase else '+'
        yield (f'{year-1} 年末{metric}（按差额反推）',
               f'据 {year} 年末数和比上年末{direction}量，{value} {sign} {delta} = {base:,f} {unit}。'
               '按公报披露精度推算，未经上年原文独立验证。')


def _national_pairs(entries):
    # The same national metric and units in two separate annual publications.
    # Old vintages can have a different baseline than the official rate.
    amounts = {}
    for year, sid, compact in entries:
        for metric, value, unit in _BASE.findall(compact):
            amounts.setdefault((year, metric, unit), []).append((sid, value))
    for year, sid, compact in sorted(entries, reverse=True):
        for name, value, unit, direction, rate in _YOY.findall(compact):
            metric = name.removeprefix('全国')
            current = amounts.get((year, metric, unit), [])
            previous = amounts.get((year-1, metric, unit), [])
            if len(current) != 1 or len(previous) != 1 or current[0] != (sid, value):
                continue
            old_id, prior = previous[0]
            if _number(prior) <= 0:
                continue
            reported = Decimal(rate) * (-1 if direction == '下降' else 1)
            with localcontext() as ctx:
                ctx.prec = 48
                result = ((_number(value) - _number(prior)) * 100 / _number(prior)).quantize(
                    Decimal(1).scaleb(reported.as_tuple().exponent), rounding=ROUND_HALF_UP)
            note = ('与本期公报同比吻合。' if result == reported else
                    '两者有别，统计基数可能调整，也可能受舍入影响。引用官方同比请以本期公报为准。')
            yield dict(id=sid, label=f'{year} 年{name}同比（两期公报原值对照）',
                       detail=f'{year} 年 {value} {unit}，{year-1} 年 {prior} {unit} [{old_id}]。'
                              f'（{value} − {prior}）÷ {prior} × 100% ≈ {result}%。'
                              f'本期公报披露同比{direction} {rate}%。{note}')


def _checks(source, entries):
    if (not isinstance(source, dict) or source.get('original_read') is not True
            or source.get('joint_upload') or source.get('kind') not in ('原文摘录', 'PDF', '网页')
            or not original_url(source.get('url'))):
        return
    title, url, location = source.get('title'), source['url'], source.get('location')
    text = source.get('excerpt') or source.get('text')
    if (not all(isinstance(s, str) and 0 < len(s) <= 550 for s in (text, title, location))
            or source.get('text') and source['text'] != text):
        return
    try:
        published = date.fromisoformat(source.get('published_at') or source.get('published'))
    except (ValueError, TypeError):
        return
    text = ' '.join(unicodedata.normalize('NFKC', text).split())
    path = urlsplit(url)
    if (path.hostname == 'static.cninfo.com.cn' and source.get('publisher') == '巨潮资讯网'
            and path.path.startswith('/finalpage/' + published.isoformat() + '/')):
        period = _REPORT.fullmatch(unicodedata.normalize('NFKC', title))
        if period and int(period[1]) == published.year-1:
            if re.fullmatch(r'第 *[1-9][0-9]* *页', location):
                yield from _annual(text, int(period[1]))
                yield from _regional_margin(text, int(period[1]))
            span = re.fullmatch(r'第 ([1-9]\d{0,3})(?:–([1-9]\d{0,3}))? 页（节选）', location)
            if span and (not span[2] or int(span[2]) == int(span[1]) + 1):
                yield from _regional_composition(text, int(period[1]))
    elif (path.hostname == 'www.stats.gov.cn' and source.get('publisher') == '国家统计局'
          and location.startswith('网页')):
        period = re.fullmatch(r'(?:中华人民共和国)?(20\d\d)年国民经济和社会发展统计公报', title.replace(' ', ''))
        if period and int(period[1]) == published.year-1:
            table = dated_industrial_row(text, title, location, url, published)
            if title.startswith('中华人民共和国') and table:
                entries.append((int(period[1]), source['id'], table))
                yield from _statistics(table, int(period[1]))
                return
            if f'/t{published:%Y%m%d}_' not in path.path:
                return
            if title.startswith('中华人民共和国') and not _PARTIAL.search(text + location):
                entries.append((int(period[1]), source['id'], text.replace(' ', '')))
            yield from _statistics(text, int(period[1]))


def compute(sources):
    """Return at most twelve attributed checks. Do not combine different scopes."""
    results = []
    entries = []
    seen = set()
    sources = list(sources)
    counts = Counter(s['id'] for s in sources if isinstance(s, dict) and isinstance(s.get('id'), str))
    for item in sources:
        sid = item.get('id') if isinstance(item, dict) else None
        if not isinstance(sid, str) or counts[sid] != 1 or not re.fullmatch(r'S[1-9][0-9]{0,3}', sid):
            continue
        for label, detail in _checks(item, entries):
            key = item['url'], label, detail
            if key not in seen:
                results.append(dict(id=sid, label=label, detail=detail))
                seen.add(key)
    pairs = list(_national_pairs(entries))
    matched = {(row['id'], row['label'].split('（')[0]) for row in pairs}
    return (pairs + [row for row in results if (row['id'], row['label']) not in matched])[:12]
