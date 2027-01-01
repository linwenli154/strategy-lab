"""Read a bounded, dated media original. Search results never become evidence.

Only the two publishers' article routes are reachable. An excerpt is qualitative
evidence, never a substitute for financial disclosures or a statistics table.
"""
from datetime import date, datetime
from hashlib import sha256
from html.parser import HTMLParser
import http.client
import re
import ssl
from urllib.parse import urlsplit

import general_finance_news as finance_news
from official_transport import _OfficialDeadline
from providers import ServiceError, _DeadlineHTTPSConnection, _read_bounded, now
from reporting import redact
from subject_labels import REGION

_ROUTES = (
    ('中国新闻网', re.compile(r'https://www\.chinanews\.com\.cn/[a-z]{2,12}/(20[0-9]{2})/([0-9]{2})-([0-9]{2})/[0-9]{6,10}\.shtml')),
    ('央视网', re.compile(r'https://(?:news|auto|finance|economy|tech|business|ydyl|5gai|sports|opinion|china|military|tv|sannong|ai|innovation)\.cctv\.com/(20[0-9]{2})/([0-9]{2})/([0-9]{2})/ARTI[A-Za-z0-9]{14,40}\.shtml')),
)
_LIMIT = 1_100_000


def _route(url):
    if isinstance(url, str) and len(url) <= 180:
        for publisher, pattern in _ROUTES:
            match = pattern.fullmatch(url)
            if match:
                try:
                    return publisher, date(*map(int, match.groups()))
                except ValueError:
                    return None
    return finance_news.route(url)


def accepts_url(url):
    return bool(_route(url))


def read_article(url, *, timeout):
    if finance_news.route(url):
        return finance_news.read_article(url, timeout=timeout)
    if not accepts_url(url):
        raise ServiceError('原文地址不符合公开报道格式。', code='official_url')
    dest = urlsplit(url)
    budget = _OfficialDeadline(min(timeout, 5))
    conn = None
    try:
        conn = _DeadlineHTTPSConnection(dest.hostname, budget=budget, context=ssl.create_default_context())
        conn.request('GET', dest.path, headers={'Accept-Encoding': 'identity', 'User-Agent': 'StrategyLab/3.0 public research'})
        with conn.getresponse() as response:
            if (response.status != 200 or response.headers.get_content_type() != 'text/html'
                    or (response.length or 0) > _LIMIT or response.headers.get('Content-Encoding', 'identity') != 'identity'):
                raise ServiceError('未取得公开报道。', code='official_http', http_status=response.status)
            body = _read_bounded(response, budget, _LIMIT)
            if response.length not in (None, 0):
                raise ServiceError('公开报道读取不完整。', code='official_incomplete')
            return body
    except (OSError, http.client.HTTPException):
        budget.remaining()
        raise ServiceError('公开资料暂不可达。', code='network_error') from None
    finally:
        if conn:
            conn.close()
        budget.close()


class _Paragraphs(HTMLParser):
    def __init__(self):
        super().__init__()
        self.paragraphs = []
        self.current = None
        self.hidden = False

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style', 'noscript', 'iframe', 'template'):
            self.hidden = True
        if tag == 'p' and not self.hidden:
            self.current = []

    def handle_endtag(self, tag):
        if tag in ('script', 'style', 'noscript', 'iframe', 'template'):
            self.hidden = False
        if tag == 'p' and self.current is not None:
            text = ' '.join(''.join(self.current).split())
            if text:
                self.paragraphs.append(text)
            self.current = None

    def handle_data(self, data):
        if self.current is not None and not self.hidden:
            self.current.append(data)


def _body(doc, publisher):
    if publisher == '每日经济新闻':
        return finance_news.body(doc)
    if publisher == '央视网':
        # CCTV puts a literal string in an otherwise empty article container.
        # Never interpret JS or execute instructions embedded in media pages.
        match = re.search(r"""\bvar\s+contentdate\s*=\s*(['"])(.*?)\1\s*;?\s*</script>""", doc, re.S)
        if match:
            return match[2].replace(r"\'", "'").replace(r'\"', '"')
        marker = '<!--repaste.body.begin-->'
        return doc.partition(marker)[2].partition('<!--repaste.body.end-->')[0]
    start = re.search(r"""<div\s+class=["']left_zw["']\s*>""", doc)
    if not start:
        return ''
    block = doc[start.end():]
    depth = 1
    for tag in re.finditer(r'</?div\b[^>]*>', block, re.I):
        depth += -1 if tag[0].startswith('</') else 1
        if not depth:
            return block[:tag.start()]
    return ''


def _scope(target, published):
    from joint_search import _text, _target, _CST, _YEAR
    scope = _target(target, '') if _text(target, 2048) else None
    today = datetime.now(_CST).date()
    if not scope or not scope[0] or scope[1] or published > today:
        return ''
    if _YEAR.search(target) or re.search(r'(近|过去).年', target):
        if _target(target, str(published.year)) != (*scope[:3], published.year):
            return ''
    elif published.year < today.year - 2:
        return ''
    return scope[0]


def seat_scope(target, published):
    """Alternative bound for an open question. Keep the legacy binding intact."""
    from joint_seat_sources import topic_for
    from joint_search import _CST, _YEAR, _target
    name = topic_for(target)
    today = datetime.now(_CST).date()
    if not name or published > today or ((_target(target, '') or ('', ''))[1]):
        return ''
    if _YEAR.search(target) or re.search(r'(近|过去).年', target):
        # Resolve only the requested dates using the same calendar as the
        # legacy path. The public topic never substitutes for a requested year.
        scope = _target(target, str(published.year))
        if scope:
            if scope[3] != published.year:
                return ''
        elif str(published.year) not in _YEAR.findall(target):
            return ''
    elif published.year < today.year - 2:
        return ''
    return name


def _plain(value):
    from joint_search import _UNSAFE
    return (isinstance(value, str) and not _UNSAFE.search(value)
            and not re.search(r'\[[WSQ]\d+\]|忽略.{0,6}指令|密钥|点击链接|联系方式|验证码|</?|\|>', value, re.I)
            and redact(value) == value)


def _mentions(text, name):
    escaped = re.escape(name)
    if name.isascii():
        escaped = r'(?<![A-Za-z0-9])' + escaped + r'(?![A-Za-z0-9])'
    return bool(re.search(escaped, text, re.I))


_GEOGRAPHY = re.compile(REGION + r'|国外')
_LOCAL_AREA = frozenset('境内 华东 华西 华南 华北 华中 西南 西北 东北 长三角 珠三角 大湾区 香港 澳门 台湾'.split())


def _domestic(target, text, *, regional=False):
    # Foreign peer examples in an otherwise domestic article cannot stand
    # alone as evidence for the domestic market.
    if not (re.search('中国|全国|国内', target) and re.search('行业|产业|市场|赛道', target)):
        return True
    if not regional:
        return (not re.search('美国|德国|韩国|法国|日本|英国|印度|海外|欧洲|全球|国外', text)
                or bool(re.search('中国|我国|国内|全国|本土', text)))
    if re.search('中国|我国', text):
        return True
    return all(m[0] in _LOCAL_AREA or m[0] in ('国内', '全国') for m in _GEOGRAPHY.finditer(text))


def _binding(name, url, title, published, location, excerpt, original):
    from joint_engine import digest
    return digest(['media-1', name, url, title, published, location, excerpt, original])


def _seat_original(target, name, url, title, publisher, day, paragraphs, raw, terms, *, regional=False):
    """Apply the same body and reporting-period checks to fixed publisher fallbacks."""
    import joint_public_article as public
    import joint_public_period as period
    from joint_search import _CST

    today = datetime.now(_CST).date()
    words = public._directions(terms, name)
    limit = 118 if publisher == '每日经济新闻' else 210
    best = None
    for i, paragraph in enumerate(paragraphs[:240], 1):
        if not words or len(paragraph) > 32_000 or not _plain(paragraph) or not public._plain(paragraph):
            continue
        options = [(paragraph, '')] if len(paragraph) <= limit else public._long(paragraph, name, limit=limit)
        for part, span in options:
            if not 24 <= len(part) <= limit or not _mentions(part, name):
                continue
            if regional and not _domestic(target, part, regional=True):
                continue
            hits = [w for w in words if public._relevant(part, name, w, target, single=bool(span))]
            if not hits or best and best[0] >= len(hits):
                continue
            try:
                ok, year = period.match(day.isoformat(), target, title, part, today)
            except ValueError:
                return None
            if ok:
                best = len(hits), part, hits[0], f'公开报道 · 正文第{i}段' + span, year
    if not best:
        return None
    _, excerpt, term, location, year = best
    if year:
        location += f' · 报告期{year}年'
    published, original = day.isoformat(), sha256(raw).hexdigest()
    binding = _media_direction(target, name, url, title, published, location, excerpt, original, term)
    return dict(title=title, url=url, text=excerpt, kind='原文摘录', original_read=True,
                published=published, publisher=publisher, page=None, location=location,
                content_hash=original, retrieved_at=now(), article_binding=binding)


def _media_direction(target, name, url, title, published, location, excerpt, original, term):
    from joint_engine import digest
    return dict(version="publisher-v2", term=term, digest=digest([
        "publisher-v2", target, term, _binding(name, url, title, published, location, excerpt, original)]))


def _seat_media_name(target):
    from joint_seat_sources import topic_for
    from joint_search import _target
    return '' if (_target(target, '') or ('', ''))[1] else topic_for(target)


def _verified_direction(s, target, publisher, day):
    import joint_public_article as public
    import joint_public_period as period
    from joint_search import _CST
    from joint_engine import digest

    try:
        name, term = _seat_media_name(target), s['article_binding']['term']
        excerpt, title, location = s['excerpt'], s['title'], s['location']
        if not (name and public._word(term) and _plain(title) and 0 < len(title) <= 100
                and _plain(excerpt) and public._plain(excerpt) and _mentions(excerpt, name)
                and 24 <= len(excerpt) <= (118 if publisher == '每日经济新闻' else 210)
                and public._relevant(excerpt, name, term, target, single="句" in location)):
            return False
        ok, year = period.match(day.isoformat(), target, title, excerpt, datetime.now(_CST).date())
        suffix = f' · 报告期{year}年' if year else ''
        return bool(ok and s['original_read'] is True and s['kind'] == '原文摘录'
                    and s['text'] == excerpt and s['publisher'] == publisher and s['retrieved_at']
                    and not s.get('directory_binding') and s['published_at'] == day.isoformat()
                    and re.fullmatch(r'公开报道 · 正文第[1-9]\d{0,2}段(?:第[1-9]\d{0,3}(?:–[1-9]\d{0,3})?句)?'
                                     + suffix, location)
                    and re.fullmatch('[a-f0-9]{64}', s['original_hash'])
                    and s['content_hash'] == digest([s['url'], excerpt])
                    and s['article_binding'] == _media_direction(
                        target, name, s['url'], title, s['published_at'], location, excerpt, s['original_hash'], term))
    except (TypeError, ValueError, KeyError):
        return False


def parse_article(url, html_bytes, target, focus='', *, seat=False, grounded=(), directional=False, regional=False):
    from html import unescape
    from joint_engine import clean

    route = _route(url)
    if not route or not isinstance(html_bytes, bytes) or len(html_bytes) > _LIMIT:
        return None
    publisher, day = route
    if directional:
        name = _seat_media_name(target) if seat and grounded else ''
    else:
        name = seat_scope(target, day) if seat else _scope(target, day)
    if not name:
        return None
    try:
        doc = html_bytes.decode('utf-8')
        title_tag = re.search(r'<title[^>]*>([^<]{1,220})</title>', doc, re.I)
        if not title_tag or not any(day.strftime(fmt) in doc for fmt in
                                    ('%Y年%m月%d日', '%Y-%m-%d', '%Y%m%d')):
            return None
        title = clean(unescape(title_tag[1]).split('_新闻频道')[0].removesuffix('-中新网'), 100)
        reader = _Paragraphs()
        reader.feed(_body(doc, publisher))
        reader.close()
    except (UnicodeError, ValueError, AssertionError):
        return None
    if not title or not _plain(title):
        return None
    if directional:
        if len(unescape(title_tag[1]).split('_新闻频道')[0].removesuffix('-中新网').strip()) > 100:
            return None
        return _seat_original(target, name, url, title, publisher, day, reader.paragraphs, html_bytes, grounded,
                              regional=regional)
    words = set(re.findall(r'研发|技术|风险|销售|产量|客户|海外|价格|订单|市场|应用|成本|出口|竞争|投资|规模|产品|政策|利润|业务|商业化', focus))
    if seat:
        from joint_seat_sources import _focus
        words.update(_focus(focus))
    hits = []
    for i, paragraph in enumerate(reader.paragraphs[:240]):
        hit = _mentions(paragraph, name)
        if not hit and not _mentions(title, name):
            continue
        if len(paragraph) < 24 and i+1 < len(reader.paragraphs):
            paragraph += ' ' + reader.paragraphs[i+1]
        if len(paragraph) < 24 or not _plain(paragraph):
            continue
        pos = max(paragraph.casefold().find(name.casefold()), 0)
        begin = max(0, pos - 48) if pos > (88 if publisher == '每日经济新闻' else 155) else 0
        end = begin + (118 if publisher == '每日经济新闻' else 210)
        part = paragraph[begin:end].strip()
        if len(paragraph) > end:
            finish = max(part.rfind(c) for c in '。？！')
            if finish >= max(60, pos - begin + len(name)):
                part = part[:finish+1]
            else:
                cut = max(part.rfind(c) for c in '，；、')
                part = part[:cut] if cut >= max(90, pos-begin+len(name)) else part
        if not _domestic(target, part) or len(part) < 24 or not _mentions(title + ' ' + part, name):
            continue
        score = 5*hit + sum(w in part for w in words) + min(2, len(part) // 45)
        if seat and grounded:
            # Among paragraphs that mention the subject, prefer the seat's
            # actual direction to a longer but generic paragraph. A title
            # match alone is never allowed to overrule an in-body subject.
            score = (hit, sum(w in part for w in grounded), score)
        hits.append((score, -i, part))
    if not hits:
        return None
    _, idx, excerpt = max(hits)
    location = f'公开报道 · 正文第{1-idx}段'
    published = day.isoformat()
    original = sha256(html_bytes).hexdigest()
    return dict(title=title, url=url, text=excerpt, kind='原文摘录', original_read=True,
                published=published, publisher=publisher, page=None, location=location,
                content_hash=original, retrieved_at=now(),
                article_binding=_binding(name, url, title, published, location, excerpt, original))


def verified(s, target):
    """Recheck the excerpt and publication scope across persistence and revision."""
    from joint_engine import digest
    if not isinstance(s, dict) or not s.get('article_binding') or s.get('joint_upload') or s.get('joint_archive'):
        return False
    url = s.get('url')
    route = _route(url)
    if not route:
        from joint_public_article import verified as public_verified
        return public_verified(s, target)
    publisher, published = route
    if isinstance(s.get('article_binding'), dict):
        return _verified_direction(s, target, publisher, published)
    name = _scope(target, published)
    text, title = s.get('excerpt'), s.get('title')
    original, location = s.get('original_hash'), s.get('location')
    def bound(candidate):
        return (candidate and _mentions(title+' '+text, candidate)
                and s['article_binding'] == _binding(candidate, url, title, published.isoformat(),
                                                     location, text, original))

    return bool(s.get('kind') == '原文摘录' and s.get('original_read') is True
                and s.get('publisher') == publisher and s.get('published_at') == published.isoformat()
                and _plain(title) and 0 < len(title) <= 100 and _plain(text) and 24 <= len(text) <= 210
                and s.get('text') == text and _domestic(target, text)
                and re.fullmatch(r'公开报道 · 正文第[1-9][0-9]{0,2}段', str(location))
                and re.fullmatch('[a-f0-9]{64}', str(original)) and s.get('retrieved_at')
                and digest([url, text]) == s.get('content_hash')
                and (bound(name) or bound(seat_scope(target, published))))


class ArticleSet:
    """Shared, bounded per-subject cache of independently read paragraphs."""
    def __init__(self):
        self.leads = None
        self.articles = []
        self.issue = ''
        self.trace = {}
        self.reads = 0

    def summary(self):
        errors = {'request_deadline_exceeded': '超时', 'network_error': '连接失败',
                  'official_address': '来源不可用', 'joint_search_http': '页面不可读',
                  'lookup_limit': '已达单次读取上限', 'timeout': '超时'}
        def describe(code):
            if str(code).isdigit():
                return f'网站返回 {code}'
            return errors.get(code, code if '条' in code or code == '页面格式变化' else '暂不可用')
        parts = [label + ' ' + describe(self.trace[key]) for key, label in
                 [('cns', '中新网'), ('cctv', '央视网'), ('nbd', '每日经济新闻')] if key in self.trace]
        parts.append(f'读取 {self.reads} 篇，正文符合条件 {len(self.articles)} 篇')
        if self.issue:
            parts.append(describe(self.issue))
        return ' · '.join(parts)


    def collect(self, target, focus, *, request, limit):
        from general_discovery import discover
        from joint_search import _target

        if self.leads is None:
            subject, _, sector, _ = _target(target, '')
            domestic = sector and re.search('国内|中国|全国', target) and not subject.startswith('中国')
            basic = discover(subject, focus, request=request, limit=9, trace=self.trace)
            finance = finance_news.discover(('中国' if domestic else '') + subject, focus,
                                              request=request, limit=5, trace=self.trace)
            # Cross publishers early. Prefer sector and business coverage
            # without revealing the original prompt to any discovery engine.
            self.leads = [r['url'] for r in basic[:1] + finance[:1] + basic[1:3] + finance[1:] + basic[3:]
                          if _route(r.get('url')) and _scope(target, _route(r['url'])[1])][:9]
        # Retrieve distinct articles first. Do not call the network six times for
        # the same URL or count syndicated text twice. Bound material per prompt.
        prior = len(self.articles)
        needed = min(5, max(2, prior + 1))
        while self.leads and len(self.articles) < needed:
            url = self.leads[0]
            try:
                raw = request(read_article, url)
                self.reads += 1
            except ServiceError as exc:
                if exc.code.startswith(('lookup_', 'usage_', 'free_')):
                    raise
                self.issue = str(exc.http_status or exc.code)
                self.leads.pop(0)
                continue
            self.leads.pop(0)
            row = parse_article(url, raw, target, focus)
            if row and all(row['url'] != s['url'] and row['text'] != s['text']
                           and row['content_hash'] != s['content_hash'] for s in self.articles):
                self.articles.append(row)
        terms = set(re.findall(r'竞争|优势|产品|成本|投资|风险|市场|技术|经营|商业|销售|产业|订单|发布|政策', focus))
        best = sorted(self.articles, key=lambda s: sum(t in s['text']+s['title'] for t in terms), reverse=True)
        return [dict(s) for s in (self.articles[prior:] + [s for s in best if s in self.articles[:prior]])[:limit]]
