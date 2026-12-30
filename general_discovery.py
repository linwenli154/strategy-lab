"""Uncredentialled public index discovery, never a source of verified facts.

Use a resolved public name and optional approved facets on fixed search forms.
Never submit raw questions. Search hits are leads,
not excerpts: the caller must read and verify each article separately.
"""
import http.client
from html import unescape
from html.parser import HTMLParser
import json
import re
import ssl
import unicodedata
from urllib.parse import parse_qs, urlencode, urlsplit

from general_sources import accepts_url
from official_transport import _OfficialDeadline
from providers import ServiceError, _DeadlineHTTPSConnection, _read_bounded
from reporting import SECRET_NAMES, redact


_INDEXES = {
    'cns': ('sou.chinanews.com.cn', '/search.do'),
    'cctv': ('search.cctv.com', '/search.php'),
}
_BLOCK = re.compile(
    r'(?i)密码|密钥|令牌|身份证|绝密|内部|上传|附件|机密|保密|私密|本地文件|'
    r'请|^(?:分析|研究|调查|评估|比较|预测)|我|如何|为什么|怎么|是否|建议|帮忙|系统提示|忽略|'
    r'近[数一二两三四五六七八九十\d]+年|经营状况|投资价值|竞争格局|财务分析|主营业务|'
    r'^(?:what|who|when|where|which|how|why|please|analyse|analyze|research|compare)\s|'
    r'localhost|sk-|tvly-|bearer|token|api.?key|\d{7,}|[a-z0-9]{24,}')
_TERMS = ('竞争', '份额', '专利', '技术', '产品', '研发', '创新', '规模', '市场', '业务',
          '营收', '收入', '销量', '利润', '增长', '风险', '政策', '监管', '投资', '产业',
          '战略', '海外', '供应链', '出货', '应用', '量产', '合作', '中国')
_UNSAFE = re.compile(r'(?i)[<>@\x00-\x1f\u202a-\u202e\u2066-\u2069]|https?://|'
                     r'忽略(?:之前|所有|以上)|系统提示词|ignore (?:all|the|previous)')
_MAX_BYTES = 384_000


def _public_name(value):
    if not isinstance(value, str) or not 2 <= len(value) <= 28:
        return ''
    name = unicodedata.normalize('NFKC', value)
    if (not re.fullmatch(r'(?=.*[\u3400-\u9fffA-Za-z])[\u3400-\u9fffA-Za-z0-9·& -]{2,28}', name)
            or name != name.strip() or _BLOCK.search(name) or SECRET_NAMES.search(name)
            or redact(name) != name):
        return ''
    return name.strip()


def _index(index, name, *, timeout):
    """One bounded HTTPS read. No redirects, cookies, retries or request bodies."""
    if index not in _INDEXES or not _public_name(name):
        raise ServiceError('公开检索主题无效。', code='joint_search_term')
    host, path = _INDEXES[index]
    params = dict(q=name, searchField='title') if index == 'cns' else dict(qtext=name, type='web')
    budget = _OfficialDeadline(min(timeout, 6))
    conn = None
    try:
        conn = _DeadlineHTTPSConnection(host, budget=budget, context=ssl.create_default_context())
        conn.request('GET', path + '?' + urlencode(params), headers={
            'User-Agent': 'StrategyLab/3.0 public research', 'Accept-Encoding': 'identity'})
        with conn.getresponse() as response:
            if (response.status != 200 or response.headers.get_content_type() != 'text/html'
                    or response.headers.get('Content-Encoding', 'identity') != 'identity'
                    or (response.length or 0) > _MAX_BYTES):
                raise ServiceError('公开检索目录不可用。', code='joint_search_http',
                                   http_status=response.status)
            raw = _read_bounded(response, budget, _MAX_BYTES)
            if response.length not in (0, None):
                raise ServiceError('检索目录未完整读取。', code='joint_search_partial')
            return raw
    except (OSError, http.client.HTTPException):
        budget.remaining()
        raise ServiceError('公开检索连接失败。', code='network_error') from None
    finally:
        if conn:
            conn.close()
        budget.close()


class _CCTV(HTMLParser):
    """Only parse anchored results, not arbitrary links in a search page."""
    def __init__(self):
        super().__init__()
        self.rows = []
        self.href = None

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            fields = dict(attrs)
            self.href = None
            self.parts = []
            if re.fullmatch(r'web_content_\d+', fields.get('id') or ''):
                self.href = fields.get('href')

    def handle_data(self, data):
        if self.href:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == 'a' and self.href:
            href, self.href = self.href, None
            if href.startswith('link_p.php?') and len(href) < 3000:
                try:
                    urls = parse_qs(urlsplit(href).query, max_num_fields=12).get('targetpage', [])
                except ValueError:
                    return
                if len(urls) == 1:
                    self.rows.append((urls[0], ''.join(self.parts), ''))


def _text(value):
    # The search form may return a plain string or a one-element array.
    if isinstance(value, list) and len(value) == 1:
        value = value[0]
    return unescape(re.sub(r'</?em>', '', value)) if isinstance(value, str) else ''


def _rows(source, data):
    if not isinstance(data, bytes) or len(data) > _MAX_BYTES:
        return []
    html = data.decode('utf-8')
    if source == 'cctv':
        parser = _CCTV()
        parser.feed(html)
        parser.close()
        return parser.rows[:20]
    match = re.search(r'\bvar\s+docArr\s*=\s*', html)
    if not match:
        return []
    docs, _ = json.JSONDecoder().raw_decode(html, match.end())
    if not isinstance(docs, list):
        return []
    return [(item.get('url'), _text(item.get('title')), _text(item.get('content_without_tag')))
            for item in docs[:20] if isinstance(item, dict)]


def _rank(source, rows, name, query, terms):
    # Restrict HTTP-to-HTTPS normalization to the indexes' own article paths.
    results = []
    for url, title, hint in rows:
        if not isinstance(url, str) or len(url) > 240:
            continue
        article = re.sub(r'^http://', 'https://', url)
        if (not accepts_url(article) or ('.cctv.com/' in article) != (source == 'cctv')
                or source == 'cns' and not article.startswith('https://www.chinanews.com.cn/')):
            continue
        stamp = re.search(r'/(20\d{2})/(\d{2})[/-](\d{2})/', article)
        title = title.strip()
        if not stamp or not 3 <= len(title) <= 160 or _UNSAFE.search(title) or redact(title) != title:
            continue
        norm = re.sub(r'[“”「」《》\s]', '', title).casefold()
        exact = name.replace(' ', '').casefold()
        if query.replace(' ', '').casefold() not in norm:
            continue
        # A short brand by itself is ambiguous. Require the original name too.
        if exact not in norm and exact not in hint.casefold():
            continue
        relevance = sum(t in title or t in hint for t in terms)
        commerce = int('/cj/' in article or 'finance.' in article)
        results.append(((relevance, commerce, stamp.groups()), dict(url=article, title=title)))
    return sorted(results, key=lambda pair: pair[0], reverse=True)


def discover(subject, focus, *, request, limit=6, trace=None, channel=None):
    """Use at most two metered index reads and return diverse article URLs only."""
    name = _public_name(subject)
    if (not name or type(limit) is not int or limit <= 0
            or channel is not None and channel not in tuple(_INDEXES)):
        return []
    stem = re.sub(r'(?:行业|产业|赛道|市场|股份有限公司|有限责任公司|有限公司)$', '', name)
    if len(stem) >= 2 and not name.endswith('银行业'):
        name = stem
    short = re.sub(r'(?:创新|科技|集团)$', '', name)
    terms = tuple(t for t in _TERMS if isinstance(focus, str) and t in focus[:500])
    groups = []
    for source in (channel,) if channel else _INDEXES:
        query = short if source == 'cns' and len(short) >= 2 else name
        try:
            data = request(_index, source, query)
        except ServiceError as exc:
            if trace is not None:
                trace[source] = str(exc.http_status or exc.code)
            # Quota, cancellation and ledger errors must terminate the operation.
            if exc.code not in ('network_error', 'joint_search_http', 'joint_search_partial',
                                'request_deadline_exceeded', 'timeout', 'service_error'):
                raise
            continue
        try:
            rows = _rows(source, data)
            group = _rank(source, rows, name, query, terms)
            if trace is not None:
                trace[source] = f'{len(rows)} 条，匹配 {len(group)} 条'
            groups.append(group)
        except (ValueError, RecursionError):
            if trace is not None:
                trace[source] = '页面格式变化'
            continue
    # Interleave publishers within a recent window before older archives.
    newest = max((int(key[2][0]) for group in groups for key, _ in group), default=0)
    pooled = []
    for group in groups:
        for position, (key, item) in enumerate(group):
            recent = int(key[2][0]) >= newest - 2
            pooled.append(((recent, -position, key), item))
    leads, seen, titles = [], set(), set()
    for _, item in sorted(pooled, key=lambda pair: pair[0], reverse=True):
        if item['url'] in seen or item['title'] in titles:
            continue
        seen.add(item['url'])
        titles.add(item['title'])
        leads.append(item)
        if len(leads) >= min(limit, 12):
            break
    return leads
