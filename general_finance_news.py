"""Read-only access to the public 每日经济新闻 search form and dated articles.

No redirects, credentials, cookies, JS or tracking requests. Only return leads
to the caller. The shared article reader verifies dates and original paragraphs.
"""
from datetime import date
from html import unescape
import http.client
import json
import re
import ssl
from urllib.parse import urlsplit

from official_transport import _OfficialDeadline
from providers import ServiceError, _DeadlineHTTPSConnection, _read_bounded
from reporting import redact


_HOST = 'www.nbd.com.cn'
_SEARCH = '/news-search/queryByMatch'
_ARTICLE = re.compile(r'https://www\.nbd\.com\.cn/articles/(20[0-9]{2}-[0-9]{2}-[0-9]{2})/[0-9]{6,10}\.html')
_PRICE = re.compile(r'ETF|涨停|跌停|早盘|尾盘|板块|概念股|个股|涨幅|跌幅|盘中异动|大盘|震荡|涨超|跌超', re.I)
_BLOCKED = re.compile(r'付费内容|付费阅读|登录后(?:查看|阅读)|订阅后|会员专享|会员可见|付费后|余额不足|登录解锁')


def route(url):
    # Publisher's robots.txt excludes URLs containing this article identifier.
    if not isinstance(url, str) or len(url) > 100 or '3005502' in url:
        return None
    match = _ARTICLE.fullmatch(url)
    if match:
        try:
            return '每日经济新闻', date.fromisoformat(match[1])
        except ValueError:
            return None


def _fetch(*, timeout, url=None, name=None):
    """Exactly one search POST or a single GET to an allowlisted article."""
    headers = {'User-Agent': 'StrategyLab/3.0 public research', 'Accept-Encoding': 'identity'}
    if name is not None:
        from general_discovery import _public_name
        if url is not None or not _public_name(name):
            raise ServiceError('无公开检索主题。', code='joint_search_term')
        headers['Content-Type'] = 'application/json'
        payload = json.dumps({'keyword': name, 'from': 0, 'size': 8, 'includeAd': True,
                              'platform': [0, 1]}, ensure_ascii=False).encode('utf-8')
        path, expected, cap = _SEARCH, 'application/json', 280_000
    else:
        if not route(url):
            raise ServiceError('原文地址无效。', code='official_url')
        path, expected, cap = urlsplit(url).path, 'text/html', 1_100_000
        payload = None
    budget = _OfficialDeadline(min(timeout, 4))
    conn = None
    try:
        conn = _DeadlineHTTPSConnection(_HOST, budget=budget, context=ssl.create_default_context())
        conn.request('GET' if payload is None else 'POST', path, body=payload, headers=headers)
        with conn.getresponse() as response:
            if (response.status != 200 or response.headers.get_content_type() != expected
                    or response.headers.get('Content-Encoding', 'identity') != 'identity'
                    or (response.length or 0) > cap):
                raise ServiceError('未取得可读的财经资料。', code='joint_search_http',
                                   http_status=response.status)
            raw = _read_bounded(response, budget, cap)
            if response.length not in (0, None):
                raise ServiceError('财经资料读取不完整。', code='joint_search_partial')
            return raw
    except (OSError, http.client.HTTPException):
        budget.remaining()
        raise ServiceError('公开财经资料暂不可达。', code='network_error') from None
    finally:
        if conn:
            conn.close()
        budget.close()


def read_article(url, *, timeout):
    return _fetch(url=url, timeout=timeout)


def _index(name, *, timeout):
    return _fetch(name=name, timeout=timeout)


def _rank(rows, name, terms):
    from general_discovery import _UNSAFE
    from general_sources import _mentions
    short = re.sub(r'(?:股份有限公司|有限责任公司|有限公司|集团|科技|创新)$', '', name)
    seen, titles, results = set(), set(), []
    for row in rows[:8]:
        if not isinstance(row, dict):
            continue
        raw, title = row.get('url'), row.get('title')
        if not isinstance(raw, str) or not isinstance(title, str) or len(title) > 600:
            continue
        url = re.sub('^http://', 'https://', raw)
        checked = route(url)
        if not checked or url in seen or checked[1].isoformat() != row.get('publishTime'):
            continue
        title = unescape(re.sub(r'<em class="highlight">|</em>', '', title)).strip()
        if (not 3 <= len(title) <= 160 or title in titles or _UNSAFE.search(title)
                or redact(title) != title or _PRICE.search(title)):
            continue
        if not _mentions(title, name):
            # A short headline can become a lead only with an explicit
            # full-name match in the index. The original is checked afresh.
            if len(short) < 2 or short == name or not _mentions(title, short):
                continue
            previews = (unescape(re.sub(r'<em class="highlight">|</em>', '', row[k][:600]))
                        for k in ('digest','content') if isinstance(row.get(k), str))
            if not any(not _UNSAFE.search(pre) and _mentions(pre, name) for pre in previews):
                continue
        # Listings without a preview are often video-only. Never use the
        # preview as evidence or pass it to a model.
        has_text = any(isinstance(row.get(k), str) and row[k].strip()
                       for k in ('digest', 'content'))
        score = (has_text, '？' not in title, sum(word in title for word in terms),
                 len(title) <= 60, checked[1])
        results.append((score, dict(url=url, title=title)))
        seen.add(url)
        titles.add(title)
    return [item for _, item in sorted(results, key=lambda pair: pair[0], reverse=True)]


def discover(subject, focus, *, request, limit=6, trace=None):
    """One metered search. Never forward the question, model query or uploads."""
    from general_discovery import _public_name, _TERMS
    name = _public_name(subject)
    if not name or type(limit) is not int or limit < 1:
        return []
    stem = re.sub(r'(?:行业|产业|赛道|市场)$', '', name)
    if len(stem) >= 2 and not name.endswith('银行业'):
        name = stem
    terms = tuple(t for t in _TERMS if isinstance(focus, str) and t in focus[:500])
    try:
        raw = request(_index, name)
    except ServiceError as exc:
        if trace is not None:
            trace['nbd'] = str(exc.http_status or exc.code)
        if exc.code not in ('network_error', 'joint_search_http', 'joint_search_partial',
                            'request_deadline_exceeded', 'timeout', 'service_error'):
            raise
        return []
    try:
        envelope = json.loads(raw)
        if not isinstance(envelope, dict) or envelope.get('code') != 200:
            raise ValueError
        rows = envelope['data']['searchResults']
        if not isinstance(rows, list):
            raise ValueError
    except (KeyError, TypeError, ValueError, RecursionError):
        if trace is not None:
            trace['nbd'] = '页面格式变化'
        return []
    hits = _rank(rows, name, terms)
    if trace is not None:
        trace['nbd'] = f'{len(rows)} 条，匹配 {len(hits)} 条'
    return hits[:limit]


def body(doc):
    """Only the public article body, excluding investor questions and navigation."""
    if not isinstance(doc, str) or _BLOCKED.search(doc):
        return ''
    article = doc.partition('<!--文章主体-->')[2].partition('<div class="g-articl-text">')[2]
    text, marker, _ = article.partition('<!-- 正文 -->')[2].partition('<!-- 当没有勾选')
    if not marker or '<p' not in text:
        return ''
    return re.sub(r'<p\b[^>]*\bhdy-question\b[^>]*>.*?</p>', '', text, flags=re.I | re.S)
