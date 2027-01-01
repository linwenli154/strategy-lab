"""Locate a short, contiguous quote in a downloaded disclosure or statistical release.

No discovery snippets, generated text or private questions are stored in the result.
Page numbers refer to the PDF file, not to the issuer's printed numbering.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import re
from unicodedata import normalize
from urllib.parse import urlsplit

from evidence import JOINED_DECIMALS, METRICS
from providers import ServiceError, public_url


_MAX_QUOTE = 240
_UNSAFE = re.compile(r'[\x00-\x08\x0b-\x1f\x7f\u202a-\u202e\u2066-\u2069]|</?[a-zA-Z!][^>]*>|\]\s*\(')
_ERROR = re.compile(r'页面不存在|页面未找到|网页已删除|访问受限|访问被拒绝|安全验证|验证码验证|'
                    r'page not found|not found|access denied|forbidden|(?:^|\s)(?:403|404|502|503)\b', re.I)
_METRICS = METRICS | {'研发投入', '经营活动产生的现金流量净额', '营业总收入',
                      '主要业务', '主营业务', '产量', '销量', '保有量', '增速', '出口', '进口', '销售额'}
_ALIASES = {'营收': '营业收入', '业务': '主要业务', '归母净利润': '净利润', '现金流': '经营活动产生的现金流量净额'}


def _compact(value):
    return ''.join(value.split())


def _metadata(candidate, source):
    if not isinstance(candidate, dict) or not isinstance(source, dict) or source.get('original_read') is not True:
        raise ServiceError('原文尚未成功读取。')
    for key in ('title', 'publisher'):
        value = candidate.get(key)
        if not isinstance(value, str) or not value.strip() or len(value) > 250 or _UNSAFE.search(value):
            raise ServiceError('原文标题或发布方无效。')
    if not re.fullmatch('[a-f0-9]{64}', str(source.get('content_hash'))):
        raise ServiceError('原文缺少有效的内容指纹。')
    if 'expected_sha256' in candidate and candidate['expected_sha256'] != source['content_hash']:
        raise ServiceError('本次读取的文件与留存的公告指纹不一致，请核实公告版本。')
    if any(not isinstance(candidate.get(k, ''), str) for k in ('keyword', 'issuer', 'code')):
        raise ServiceError('无法确认原文对应的研究对象。')
    if bool(_compact(candidate.get('keyword', ''))) == bool(_compact(candidate.get('issuer', ''))):
        raise ServiceError('请明确检索企业或统计主题。')
    try:
        for url in (candidate['url'], source['url']):
            parsed = urlsplit(public_url(url, resolve=False))
            if parsed.query or parsed.fragment or re.search(r'[\s\\<>]', url):
                raise ValueError
        if (source.get('original_url', candidate['url']) != candidate['url']
                or urlsplit(candidate['url']).hostname != parsed.hostname):
            raise ValueError
        published = date.fromisoformat(candidate['published_at'])
        fetched = datetime.fromisoformat(source['retrieved_at'])
        if (published.isoformat() != candidate['published_at'] or fetched.tzinfo is None
                or published > fetched.astimezone(timezone(timedelta(hours=8))).date()
                or type(candidate['year']) is not int or not 1900 <= candidate['year'] <= published.year):
            raise ValueError
    except (ValueError, KeyError, TypeError, OverflowError):
        raise ServiceError('原文链接、发布日期或研究年份与检索记录不符。') from None


_DECLARED_CODE = re.compile(r'(?:公司|证券|股票)\s*代码\s*:?\s*(\d+)')
_SHORT_NAME = r'(\*?[A-Za-z0-9\u3400-\u9fff·-]{2,12}?)'
_STOCK_FIELDS = re.compile(r'(?:A股)?(?:股票|证券)简称:?' + _SHORT_NAME
                           + r'(?:A股)?(?:股票|证券)代码:?(\d{6})(?:\(A股\).*)?')
_COVER_FIELDS = re.compile(r'(?:公司|证券|股票)代码:?(\d{6})(?:公司|证券|股票)简称:?'
                           + _SHORT_NAME + r'(?:公告编号:?.+)?')
_LISTING = re.compile(r'A股(上海|深圳|北京)证券交易所' + _SHORT_NAME + r'(\d{6})(?!\d).*')
_LEGAL_FIELD = re.compile(r'公司(?:的)?(?:法定)?中文(?:名称|全称):?(.+)')
_PERIOD = re.compile(r'(\d{4})年(半年度报告|年?度报告|报)(摘要|全文)?')
_COVER_NAME = re.compile(r'([\u3400-\u9fffA-Za-z0-9()·&-]{2,52}?(?:有限公司|有限责任公司))'
                         r'(?=(?:19|20)\d{2}年|$)')


def _issuer_error():
    raise ServiceError('原件的主体、报告期或证券标识未通过核对。', code='issuer_mismatch')


def _fields(pages, code):
    """Read only the cover and labelled current A-share fields, not mentions in prose."""
    if not pages or pages[0].get('page') != 1:
        _issuer_error()
    legal, pairs, declared = {}, {}, set()
    for page in pages[:12]:
        n = page['page']
        if type(n) is not int or not 1 <= n <= 12:
            break
        previous = ''
        related = False
        for raw in page['text'][:6000].splitlines():
            line = _compact(normalize('NFKC', raw))
            if not line:
                continue
            if re.match(r'(?:主要|控股|参股|重要)?(?:子公司|母公司|关联方|被投资单位)', line):
                related = True
            if related or line.startswith(('H股', 'B股')):
                continue
            if n == 1 or re.match(r'^(?:A股)?(?:公司|证券|股票)(?:代码|简称)', line):
                declared.update(_DECLARED_CODE.findall(normalize('NFKC', raw)))
            if code and declared - {code}:
                _issuer_error()
            if m := _LEGAL_FIELD.fullmatch(line):
                legal[m[1]] = n
            if n == 1 and (m := _COVER_FIELDS.fullmatch(line)):
                pairs.setdefault((m[2], m[1]), n)
            elif m := _STOCK_FIELDS.fullmatch(line):
                pairs.setdefault((m[1], m[2]), n)
            elif '股票简称股票代码' in previous and (m := _LISTING.fullmatch(line)):
                if not m[3].startswith({'上海': '6', '深圳': ('0', '3'), '北京': ('4', '8', '9')}[m[1]]):
                    _issuer_error()
                pairs.setdefault((m[2], m[3]), n)
            previous = line
    return legal, pairs, declared


def _cover_identity(candidate, pages, legal, names, pairs, declared):
    """Require the document heading and the current share class to agree."""
    code, issuer = candidate['code'], candidate['issuer']
    lines = [_compact(normalize('NFKC', line)) for line in pages[0]['text'][:1200].splitlines() if line.strip()]
    headings, printed = [], set()
    for line in lines[:8]:
        if re.match(r'(?:一、|第一节|重要提示)', line):
            break
        if match := _COVER_NAME.match(line):
            printed.add(match[1])
        if m := re.fullmatch(r'(?:证券|股票|公司)简称:?' + _SHORT_NAME, line):
            if m[1] != issuer:
                _issuer_error()
        period = _PERIOD.search(line)
        if period:
            headings.append(period)
            if line[period.end():] and not re.fullmatch(
                    r'(?:(?:公司|证券|股票)代码:?\d{6}|\((?:更正后?|修订[版稿后]?|更新[版后]?|补充后)\))',
                    line[period.end():]):
                _issuer_error()
    interim = '半年度报告' in candidate['title']
    if not headings or any(int(p[1]) != candidate['year'] or (p[2] == '半年度报告') != interim
                           or (p[3] == '摘要') != candidate['summary'] for p in headings):
        _issuer_error()
    if len(printed) > 1 or (legal and printed != {legal}) or names and set(names) != printed:
        _issuer_error()
    if pairs:
        # A bare stock row outside the issuer's own company profile could
        # describe an affiliate. Require the cover, legal field or listing table.
        if set(pairs) != {(issuer, code)} or not printed:
            _issuer_error()
        # A short profile can omit the repeated legal-name field. Accept
        # the explicit stock pair only when the cover literally names that
        # issuer plus the legal suffix. Never drop regions or group qualifiers.
        if (not names and 1 not in pairs.values() and printed != {issuer + '股份有限公司'}
                and not any('股票简称股票代码' in _compact(p['text'])
                            for p in pages[:12] if p['page'] in pairs.values())):
            _issuer_error()
    elif (legal or declared != {code} or not lines or not re.fullmatch(
            re.escape(issuer) + r'(?:(?:证券|股票|公司)代码:?\d{6})?' + re.escape(headings[0][0])
            + r'(?:(?:证券|股票|公司)代码:?\d{6})?', lines[0])):
        _issuer_error()
    return next(iter(printed), '')


def filing_time_valid(published_at, retrieved_at):
    """Compare the disclosure day in China and the actual fetch instant on replay."""
    try:
        published = date.fromisoformat(published_at)
        fetched = datetime.fromisoformat(retrieved_at)
        return (published.isoformat() == published_at and fetched.tzinfo is not None
                and fetched <= datetime.now(timezone.utc)
                and published <= fetched.astimezone(timezone(timedelta(hours=8))).date())
    except (TypeError, ValueError, OverflowError):
        return False


def filing_identity(candidate, source, legal):
    """Bind a differing legal name to the current stock identifier in this PDF alone."""
    _metadata(candidate, source)
    pages = source.get('pages')
    code, issuer = candidate.get('code'), candidate.get('issuer')
    if (not filing_time_valid(candidate['published_at'], source['retrieved_at'])
            or not pages or source.get('kind') != 'PDF' or source.get('url') != candidate['url']
            or not re.fullmatch(r'[0-9]{6}', code or '') or not issuer
            or not all(isinstance(p, dict) and isinstance(p.get('text'), str) and
                       type(p.get('page')) is int for p in pages[:12])):
        _issuer_error()
    names, pairs, declared = _fields(pages, code)
    printed = _cover_identity(candidate, pages, legal, names, pairs, declared)
    return dict(legal=printed, issuer=issuer, code=code, year=candidate['year'], title=candidate['title'],
                pages=sorted({1, *names.values(), *pairs.values()}))


def _check_report(candidate, pages):
    cover = _compact(pages[0]['text'])[:1200]
    period = re.search(r'(\d{4})年(?:年?度报告|报)(摘要)?', cover)
    if not period or int(period[1]) != candidate['year']:
        raise ServiceError('原文封面的报告年度与所选年份不符。')
    if 'summary' in candidate and bool(period[2]) != candidate['summary']:
        raise ServiceError('原文的年报全文或摘要类型与目录不符。')
    name = _compact(candidate['issuer'])
    code = candidate.get('code') or (name if re.fullmatch(r'\d{6}', name) else '')
    _, pairs, declared = _fields(pages, code)
    if ((pairs and code and not name.isdigit() and set(pairs) != {(name, code)})
            or not (name in cover if not code else code in declared or any(c == code for _, c in pairs))):
        raise ServiceError('原文封面或公司信息无法确认当前企业。')


_NBS_LINKS = re.compile(r'(?m)^[^\S\r\n]*(?:相关链接|政府机构网站)[：:]?[^\S\r\n]*\r?$')
_NBS_CREDITS = re.compile(r'(?m)^[^\S\r\n]*资[^\S\r\n]*料[^\S\r\n]*来[^\S\r\n]*源[^\S\r\n]*[：:][^\S\r\n]*\r?$')


def _nbs_body_hit(line, topic):
    """A contributor's name alone does not identify the subject of the data."""
    compact = _compact(line).lower()
    if re.match(r'^(?:注[：:]?)?(?:\[\d+\])?(?:资料|数据)?来源[：:]', compact):
        return False
    for clause in re.split(r'[。；;，,]', compact):
        if topic.lower() not in clause:
            continue
        if re.search(r'(?:资料|数据)(?:来自|来源|由.{1,80}(?:提供|报送|汇总))', clause):
            continue
        if re.fullmatch(r'(?:根据|据|由)?[\u3400-\u9fff·a-z]{1,48}'
                        r'(?:协会|联合会|委员会|研究院|研究所|监测中心|局|办公室|总署)'
                        r'(?:(?:统计|发布|提供|测算|公布)(?:的数据|数据)?(?:显示)?)?', clause):
            continue
        return True
    return False


def _article_blocks(candidate, source):
    topic = _compact(candidate['keyword'])
    title = _compact(source.get('title') or '')
    head = title or _compact(source['text'][:600])
    if str(candidate['year']) + '年' not in head:
        raise ServiceError('统计原文标题无法确认所选年份。')
    if title and _compact(candidate['title']) not in title:
        raise ServiceError('统计原文标题与检索目录不符。')
    # Match the visible publication date, not the CMS page generation date.
    if candidate['publisher'] == '国家邮政局':
        stamp = re.search(r'日期[：:]\s*(\d{4})-(\d{2})-(\d{2})\b', source['text'][:600])
        if not stamp or title != _compact(candidate['title']):
            raise ServiceError('邮政统计原文的标题或发布日期不明确。')
    else:
        stamp = re.search(r'(\d{4})[/-](\d{2})[/-](\d{2})\s+\d{1,2}:\d{2}', source['text'][:600])
    if stamp and '-'.join(stamp.groups()) != candidate['published_at']:
        raise ServiceError('统计原文发布日期与检索目录不符。')
    text = source['text']
    nbs = candidate['publisher'] == '国家统计局'
    if nbs:
        # The annual bulletin's final contributor list precedes a mobile copy
        # and site navigation. Bound table lookahead too, preserving raw lines.
        annual = candidate['title'] == f"中华人民共和国{candidate['year']}年国民经济和社会发展统计公报"
        for marker in (_NBS_LINKS, _NBS_CREDITS) if annual else (_NBS_LINKS,):
            boundary = marker.search(text, stamp.end() if stamp else 0)
            if boundary:
                text = text[:boundary.start()]
    heading, n = '', 0
    for row in re.finditer(r'[^\n\r]+', text):
        line = row[0].strip()
        if not line:
            continue
        n += 1
        if stamp and row.start() <= stamp.start():
            continue
        if re.fullmatch(r'[一二三四五六七八九十]+、.{1,36}', line):
            heading = '' if _UNSAFE.search(line) else line + ' · '
        if topic.lower() in _compact(line).lower() and _compact(candidate['title']) not in _compact(line):
            if nbs and not _nbs_body_hit(line, topic):
                continue
            # The HTML reader puts some table columns on separate lines. Preserve
            # the contiguous original, including column names and following values.
            table = re.match(r'^表\s*\d+', line)
            if table:
                heading = table[0] + ' · '
            if table or len(line) < 12:
                line = text[row.start():row.start()+_MAX_QUOTE+2].lstrip()
            yield None, f'网页 · {heading}提取文本第 {n} 行', line


def postal_clause(metric):
    """Same matcher for visible annual excerpts and offline record verification."""
    units = '万亿元|亿元|万元|元' if metric.endswith('收入') else '亿件|万件|件'
    number = r'[0-9]{1,14}(?:\.[0-9]{1,6})?'
    return re.compile(
        re.escape(metric) + (r'(?:（不包括邮政储蓄银行直接营业收入）)?' if metric == '邮政行业业务收入' else '')
        + rf'(?:累计)?(?:完成|为|达)({number})({units})[，,]同比(增长|下降)({number})[%％][。；;]')


def _postal_row(candidate, source):
    """Keep the exact national metric and its own rate, never a nearby subtotal."""
    from official_transport import postal_article
    from stat_search import POSTAL_METRICS
    metric = POSTAL_METRICS.get(candidate['keyword'])
    year = str(candidate['year'])
    if (not metric or not postal_article(source['url']) or source['url'] != candidate['url']
            or candidate['title'] != year + '年邮政行业发展统计公报'):
        raise ServiceError('未能确认邮政行业统计公报。')
    income = metric.endswith('收入')
    clause = postal_clause(metric)
    rows = []
    for _, location, line in _article_blocks(candidate, source):
        body = re.match(year + r'年[，,]?(?:全国)?', line)
        if not body:
            continue
        start = body.end()
        if metric.startswith('快递'):
            # Postal delivery comprises several services. Only allow the express
            # component of the matching national total, not a city or province.
            parent = postal_clause('邮政行业业务收入' if income else '邮政行业寄递业务量')
            context = parent.match(line, start)
            if context and re.match(r'其中[，,：:]', line[context.end():]):
                start = context.end() + 3
        match = clause.match(line, start)
        if not match:
            continue
        amount, unit, direction, rate = match.groups()
        rows.append(dict(metric=metric, entity=candidate['keyword'], year=year, values={year: amount},
                         unit=unit, currency='未明示' if income else '不适用',
                         growth=('-' if direction == '下降' else '') + rate + '%',
                         scope='国家邮政局 · 全国年度 · ' + metric, page=None, basis_page=None,
                         basis='同比为行业公报披露值，未反推上年基数。',
                         location=location, quote=match[0]))
    if len(rows) != 1:
        raise ServiceError('未定位到唯一的全国年度指标及其同比。')
    return rows[0]


def _quote(text, pattern, topic):
    # Match through PDF whitespace while keeping the original punctuation and numbers.
    offsets = [i for i, char in enumerate(text) if not char.isspace()]
    flat = _compact(text)
    best = None
    for match in pattern.finditer(flat):
        pos, stop = match.span()
        vicinity = flat[max(0, pos-24):stop+64]
        if (topic and topic.lower() not in vicinity.lower()) or re.search(r'\.{4}|…{2}|·{4}', vicinity):
            continue
        score = 2 if match[0] != topic else 1
        if re.match(r'[（(][^）)]{1,12}[）)]', flat[stop:stop+16]):
            score += 1
        if re.search(r'\d', flat[stop:stop+18]):
            score += 3
        if '业务' in match[0] and re.search(r'产品|公司|从事|报告期', vicinity):
            score += 4
        if topic and pos >= len(topic) and flat[pos-len(topic):pos] == topic:
            score += 5
        if topic and re.match(r'^表\d', flat) and re.search(r'\d', flat[stop:stop+90]):
            score += 4
        if best is None or score > best[0]:
            best = score, offsets[pos]
    if not best:
        return None
    score, index = best
    start = max(0, index - 80)
    for boundary in ('。', '；', '\n'):
        cut = text.rfind(boundary, start, index) if topic else text.find(boundary, start, index)
        if cut >= 0:
            start = cut + 1
            break
    stop = start + _MAX_QUOTE
    end = text.find('。', index, stop)
    if end >= 0:
        stop = end + 1
    if not topic:
        # A complete row with its column labels is safer than a partial next row.
        line_end = text.find('\n', index, stop)
        if line_end > index and re.search(r'\d[%％]?\s*$', text[index:line_end]):
            stop = line_end
    if stop < len(text) and text[stop] != '\n' and text[stop-1] != '。':
        end = text.rfind('\n', index + 16, stop)
        if end >= 0:
            stop = end
        elif text[stop].isdigit() and text[stop-1].isdigit():
            stop = index + 1 + max(text[index:stop].rfind(mark) for mark in ' ，；')
    chunk = text[start:stop].strip()
    if (len(chunk) < 12 or _UNSAFE.search(chunk) or JOINED_DECIMALS.search(chunk) or not pattern.search(_compact(chunk))
            or (topic and topic.lower() not in _compact(chunk).lower())):
        return None
    return score, chunk


def locate_original(candidate, source, focus=''):
    """Return citation metadata only. The caller handles discovery and deduplication."""
    _metadata(candidate, source)
    text = source.get('text')
    if not isinstance(text, str) or not text.strip() or _ERROR.search((source.get('title') or '') + ' ' + text[:160]):
        raise ServiceError('未取得可读的正式原文。')
    topic = _compact(candidate.get('keyword') or '')
    if source.get('kind') == 'PDF' and candidate.get('issuer'):
        pages = source.get('pages')
        if not pages or not all(isinstance(p, dict) and type(p.get('page')) is int and p['page'] > 0
                                and isinstance(p.get('text'), str) for p in pages):
            raise ServiceError('原文缺少可核对的 PDF 页码。')
        _check_report(candidate, pages)
        blocks = ((p['page'], f"第 {p['page']} 页", p['text']) for p in pages)
    elif source.get('kind') == '网页' and topic and not candidate.get('issuer'):
        if candidate['publisher'] == '国家邮政局':
            row = _postal_row(candidate, source)
            return {**{k: candidate[k] for k in ('title', 'publisher', 'published_at', 'year')},
                    **{k: source[k] for k in ('url', 'retrieved_at', 'content_hash', 'kind')},
                    'page': None, 'location': row['location'], 'excerpt': row['quote'],
                    'truncated': bool(source.get('truncated')), 'numeric_rows': [row]}
        blocks = _article_blocks(candidate, source)
    else:
        raise ServiceError('原文格式与检索类型不符。')

    wanted = {m for m in _METRICS if m in focus}
    wanted.update(value for key, value in _ALIASES.items() if key in focus)
    if topic:
        wanted.add(topic)
    terms = wanted or {'营业收入', '营业总收入', '主要业务', '主营业务'}
    pattern = re.compile('|'.join(re.escape(t) for t in sorted(terms, key=len, reverse=True)), re.I)
    best = None
    for page, location, block in blocks:
        hit = _quote(block, pattern, topic)
        # A line can mix genuine data with a credit. Check the selected quote
        # as well, since scoring may prefer digits in a different sentence.
        if hit and topic and candidate['publisher'] == '国家统计局' and not _nbs_body_hit(hit[1], topic):
            continue
        if hit and (best is None or hit[0] > best[0]):
            best = hit[0], page, location, hit[1]
    if best is None:
        raise ServiceError('已打开原文，但在可读取范围内未定位到相关正文。')
    _, page, location, excerpt = best
    return {**{k: candidate[k] for k in ('title', 'publisher', 'published_at', 'year')},
            **{k: source[k] for k in ('url', 'retrieved_at', 'content_hash', 'kind')},
            'page': page, 'location': location, 'excerpt': excerpt,
            'truncated': bool(source.get('truncated'))}
