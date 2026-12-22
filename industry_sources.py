"""Chinese year-end generating capacity. Only public year indices leave the app.

The two publications need not be independent. Preserve printed precision and
scope (especially 并网). Capacity in kW is distinct from electricity in kWh.
"""
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import http.client
import re
import ssl
from urllib.parse import urlsplit

from evidence import PlainHTML
from official_transport import _OfficialDeadline, original_url
from providers import ServiceError, _DeadlineHTTPSConnection, _read_bounded, now


# Directory hints only. Values must be read afresh and matched to each release.
_NEA = {
    2021: ('2022-01-26', 'https://www.nea.gov.cn/2022-01/26/c_1310441589.htm'),
    2022: ('2023-01-18', 'https://www.nea.gov.cn/2023-01/18/c_1310691509.htm'),
    2023: ('2024-01-26', 'https://www.nea.gov.cn/2024-01/26/c_1310762246.htm'),
    2024: ('2025-01-21', 'https://www.nea.gov.cn/20250121/097bfd7c1cd3498897639857d86d5dac/c.html'),
    2025: ('2026-01-29', 'https://www.nea.gov.cn/20260129/6874f211acd0417eab7ac10c3061a7c2/c.html'),
}
_MAX_BYTES = 350_000
_CST = timezone(timedelta(hours=8))
_TERMS = re.compile(
    r'(?:全国|国内|中国)?(?:电力(?:工业)?|风力发电|风电|太阳能(?:发电)?|光伏(?:发电)?|发电|风光发电)'
    r'(?:行业|产业)?(?:累计)?(?:装机(?:容量|规模)?)?')
_VALUE = r'[0-9]{1,8}(?:\.[0-9]{1,4})?'
_NEA_PAIR = rf'约?({_VALUE})亿千瓦，同比增长({_VALUE})[%％]'
_RELEASE = re.compile(
    rf'截至(?:(20[0-9]{{2}})年底|12月底)，全国(?:累计)?发电装机容量{_NEA_PAIR}。'
    rf'其中，(风电|太阳能发电)装机容量{_NEA_PAIR}；(风电|太阳能发电)装机容量{_NEA_PAIR}。')
_NBS_PAIR = rf'({_VALUE})万千瓦，增长({_VALUE})[%％]'
_ANNUAL = re.compile(
    rf'年末全国发电装机容量({_VALUE})万千瓦，比上年末增长({_VALUE})[%％]。其中(?:\[[0-9]{{1,3}}\])?，'
    rf'火电装机容量{_NBS_PAIR}；水电装机容量{_NBS_PAIR}；核电装机容量{_NBS_PAIR}；'
    rf'(并网风电|风电)装机容量{_NBS_PAIR}；(并网太阳能发电|太阳能发电)装机容量{_NBS_PAIR}。')


def accepts_url(url):
    return isinstance(url, str) and any(url == u for _, u in _NEA.values())


def nbs_topic(name):
    if isinstance(name, str) and len(name) <= 36 and _TERMS.fullmatch(name):
        return '发电装机容量'


def supports(name, year):
    return type(year) is int and year in _NEA and bool(nbs_topic(name))


def _title(year):
    return f'国家能源局发布{year}年全国电力{"工业" if year < 2025 else ""}统计数据'


def _fetch(url, *, timeout=6):
    """GET one fixed HTML article. Never follow redirects or copy caller headers."""
    if not accepts_url(url):
        raise ServiceError('仅允许读取已登记的年度电力统计原文。', code='official_url')
    budget = _OfficialDeadline(min(timeout, 8))
    conn = None
    try:
        conn = _DeadlineHTTPSConnection('www.nea.gov.cn', budget=budget, context=ssl.create_default_context())
        conn.request('GET', urlsplit(url).path, headers={
            'User-Agent': 'StrategyLab/3.0 public research', 'Accept-Encoding': 'identity'})
        with conn.getresponse() as response:
            if response.status != 200:
                raise ServiceError('电力统计原文无法读取。', code='official_http', http_status=response.status)
            if (response.headers.get('Content-Type', '').split(';')[0].strip().lower() != 'text/html'
                    or (response.length is not None and response.length > _MAX_BYTES)):
                raise ServiceError('电力统计原文格式或大小不符合要求。', code='official_size')
            body = _read_bounded(response, budget, _MAX_BYTES)
            if response.length not in (0, None):
                raise ServiceError('电力统计原文下载不完整。', code='official_incomplete')
            return body
    except (OSError, http.client.HTTPException):
        budget.remaining()
        raise ServiceError('无法连接国家能源局公开资料服务。', code='network_error') from None
    finally:
        if conn:
            conn.close()
        budget.close()


def _article(year, body):
    if not isinstance(body, bytes) or len(body) > _MAX_BYTES:
        return
    stamp, url = _NEA[year]
    title = _title(year)
    page = PlainHTML()
    try:
        page.feed(body.decode('utf-8'))
        page.close()
    except (UnicodeError, AssertionError, ValueError):
        # Malformed declarations can cause HTMLParser to reject the page.
        return
    text = ' '.join(''.join(page.parts).split())
    if (''.join(page.title).strip() != title + '---国家能源局'
            or f'{title} 发布时间：{stamp} 来源：国家能源局 ' not in text[:420]
            or text.count('发布时间：') != 1 or text.count('来源：') != 1
            or date.fromisoformat(stamp) > datetime.now(_CST).date()):
        return
    matches = list(_RELEASE.finditer(text))
    if len(matches) != 1 or len(re.findall(r'截至(?:20[0-9]{2}年底|12月底)，全国(?:累计)?发电装机容量', text)) != 1:
        return
    match = matches[0]
    # The first sentence links the month-only cut-off to the full reporting year.
    if not re.search(r'[0-9]{1,2}月[0-9]{1,2}日，' + title + r'。 *$', text[:match.start()]):
        return
    if match[1] not in (None, str(year)) or match[4] == match[7]:
        return
    return dict(title=title, publisher='国家能源局', url=url, published=stamp, text=match[0],
                kind='原文摘录', original_read=True, page=None,
                location='网页 · 正文 · 年末全国装机容量',
                content_hash=sha256(body).hexdigest(), retrieved_at=now())


def lookup(name, year, *, request, limit=2):
    """One annual page for all three metrics. No query data sent to the agency."""
    if type(limit) is not int or limit < 1 or not supports(name, year):
        return []
    try:
        item = _article(year, request(_fetch, _NEA[year][1], timeout=6))
    except ServiceError as error:
        if error.code.startswith(('usage_', 'free_', 'lookup_')):
            raise
        return []
    except OSError:
        return []
    return [item] if item else []


def nbs_excerpt(text, year):
    """Only a complete annual paragraph, allowing duplicate mobile layouts."""
    if (not isinstance(text, str) or type(year) is not int
            or f'中华人民共和国{year}年国民经济和社会发展统计公报' not in text[:600]):
        return
    rows = {line.strip() for line in text.splitlines() if '年末全国发电装机容量' in line}
    if len(rows) == 1:
        row = rows.pop()
        if _ANNUAL.fullmatch(row):
            return row


def _nbs_date(url, published, location):
    if not original_url(url):
        return False
    if re.fullmatch(rf'https://www\.stats\.gov\.cn/sj/zxfb/{published:%Y%m}/t{published:%Y%m%d}_[0-9]+\.html', url):
        return True
    # Some NBS URLs precede the date. Accept only if both visible dates match.
    from joint_checks import previous_slug
    return previous_slug(url, published) and bool(re.search(
        rf' · 发布 {published:%Y/%m/%d} (?:[01]\d|2[0-3]):[0-5]\d · '
        rf'国家统计局署名 {published.year}年{published.month}月{published.day}日$', location))


def capacity_rows(source):
    """Validate original and archived representations. Return printed values only."""
    if (not isinstance(source, dict) or source.get('original_read') is not True
            or source.get('joint_upload') or source.get('kind') != '原文摘录'):
        return []
    url, title = source.get('url'), source.get('title')
    location, text = source.get('location'), source.get('text')
    if (not all(isinstance(x, str) and 0 < len(x) <= 550 for x in (title, location, text, url))
            or not location.startswith('网页') or source.get('excerpt', text) != text):
        return []
    stamp = source.get('published_at') or source.get('published')
    try:
        published = date.fromisoformat(stamp)
    except (TypeError, ValueError):
        return []
    if (published.isoformat() != stamp or source.get('published', stamp) != stamp
            or published > datetime.now(_CST).date()):
        return []
    if source.get('retrieved_at') is not None:
        try:
            fetched = datetime.fromisoformat(source['retrieved_at'])
            if fetched.tzinfo is None or fetched.astimezone(_CST).date() < published:
                return []
        except (TypeError, ValueError, OverflowError):
            return []
    if source.get('year', published.year - 1) != published.year - 1:
        return []
    year = published.year - 1
    if source.get('publisher') == '国家能源局':
        m = _RELEASE.fullmatch(text)
        if (title != _title(year) or _NEA.get(year) != (stamp, url) or not m
                or m[1] not in (None, str(year)) or m[4] == m[7]):
            return []
        unit = '亿千瓦'
        rows = [('全国发电', m[2], m[3]), (m[4], m[5], m[6]), (m[7], m[8], m[9])]
    elif source.get('publisher') == '国家统计局':
        m = _ANNUAL.fullmatch(text)
        if (title != f'中华人民共和国{year}年国民经济和社会发展统计公报'
                or not _nbs_date(url, published, location) or not m):
            return []
        unit = '万千瓦'
        rows = [('全国发电', m[1], m[2]), (m[9], m[10], m[11]), (m[12], m[13], m[14])]
    else:
        return []
    return [dict(year=year, metric=metric+'装机容量', amount=value, unit=unit, growth=rate)
            for metric, value, rate in rows]
