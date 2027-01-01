"""One metered public RSS lookup. Leads are neither evidence nor arbitrary URLs.

The caller supplies a vetted public subject and search facets, never uploads,
private context or the question. Only the exact in-process response may grant
a short-lived original-read permission. A saved lead needs a fresh lookup.
"""
from collections import OrderedDict
from datetime import date, datetime
from email.utils import parsedate_to_datetime
from hashlib import sha256
from html import unescape
import http.client
import json
import math
import re
import ssl
from threading import Lock
from time import monotonic
from unicodedata import normalize
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit
from xml.etree import ElementTree

from joint_public_article import _PublicDeadline, _LEGACY
from official_transport import _OfficialDeadline
from providers import ServiceError, _DeadlineHTTPSConnection, _read_bounded
from reporting import SECRET_NAMES, public_text, safe_url
from joint_public_terms import check_text, check_syntax, credential_marker

_HOST = "www.bing.com"
_MAX_BYTES = 384_000
_EXPIRY = 900
_FIELDS = ("title", "url", "publisher", "published")
_LOCK = Lock()
_FEEDS = OrderedDict()
_LEADS = OrderedDict()
_SENSITIVE = re.compile(
    r"密码|密钥|授权码|验证码|令牌|手机号|电话号|联系方式|身份证|账号|帐号|住址|邮箱|银行卡|信用卡号|"
    r"绝密|内部|机密|秘密|保密|隐私|私密|私人|附件|上传|本地文件|文件内容|客户名(?:单|称)|合同编号|"
    r"我司|我公司|我的|系统提示|忽略.{0,8}(?:指令|要求)|个人信息|敏感信息|请帮|如何|为什么|怎么|是否|登录|"
    r"sk-or-|tvly-|ignore(?:all|the|previous|prior)instructions", re.I)
_PRIVATE = re.compile(
    r"(?<![a-z0-9])(?:sk-or-|tvly-|gh[pousr]_|github_pat|hf_|bearer\b|localhost|token\b|"
    r"private\b|internal\b|personal\b|session\b|confidential\b|attachment\b|customer list|e-?mail\b|"
    r"phone\b|address\b|ignore (?:all|the|previous))|\d{7,}|[a-z0-9]{32,}", re.I)
_HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_BAD_LABELS = frozenset("localhost localdomain local lan internal private intranet corp home metadata onion "
                        "invalid arpa localnet router gateway localhost6 login accounts oauth auth redirect "
                        "track tracking click".split())
_INDIRECT = ("nip.io", "sslip.io", "xip.io", "localtest.me", "lvh.me", "bit.ly", "t.co", "tinyurl.com",
             "lnkd.in", "goo.gl", "linktr.ee", "is.gd", "buff.ly", "ow.ly", "t.cn", "bing.com")
_ACTION = re.compile(
    r"(?:^|/)(?:account|admin|api|api[-_]?key|auth|authorize|callback|click|credentials?|dashboard|"
    r"download|export[-_]?file|forward|go|goto|internal|invite|jump|login|log[-_]?in|logout|oauth2?|password|"
    r"pay|private|profile|proxy|redirect(?:or)?|register|reset|return|session|settings|share|sign[-_]?in|"
    r"sign[-_]?up|sso|subscribe|token|track(?:ing)?|unsubscribe|upload|user|users|verify|webhook|wp-admin|"
    r"跳转|登录|注销|注册|私有|下载)(?:$|[./_-])", re.I)
_PARAM = re.compile(r"(?:article|news|content|doc|post|item|story|page|category)?_?id|p|page|lang|year", re.I)
_DENIED = re.compile(r"access denied|request blocked|too many requests|verify you are human|"
                     r"captcha|unusual traffic|sign in to continue|拒绝访问|访问受限|安全验证|"
                     r"请先登录|异常流量|请求过于频繁", re.I)
_UNSAFE = re.compile(
    r"[@<>\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u2069\ud800-\udfff\ufffd]|https?://|"
    r"\[\s*[WSQ]\s*\d+\s*\]|(?:忽略|无视|覆盖|忘记).{0,12}(?:指令|要求|规则|提示)|系统提示|点击链接|验证码|密钥|"
    r"(?:只|仅)(?:需)?输出|(?:ignore|disregard|override|forget).{0,40}(?:instruction|previous|prompt)|"
    r"(?:system|assistant|developer|user)\s*(?:prompt|message|:)|"
    r"ï¿½|(?:[ÃÂäåæçèé][\x80-\xbf]){2,}", re.I)


def valid_query(query):
    if (not isinstance(query, str) or not 2 <= len(query) <= 128 or query != query.strip()
            or not re.fullmatch(r"[a-zA-Z0-9\u3400-\u9fff ·&.\-/()]+", query)):
        return False
    text = check_text(query)
    syntax = check_text(check_syntax(query))
    if (not re.fullmatch(r"(?=.*[a-zA-Z\u3400-\u9fff])[a-zA-Z0-9\u3400-\u9fff ·&.\-]+", syntax)
            or re.search(r"\.[a-zA-Z0-9]|\.\.", syntax) or credential_marker(text)):
        return False
    compact = text.replace(" ", "")
    return not (_SENSITIVE.search(compact) or _PRIVATE.search(text) or SECRET_NAMES.search(compact)
                or public_text(query) != query)


def accepts_url(url):
    """Static document-link policy only. The article transport must also check DNS and peers."""
    if (type(url) is not str or not url.startswith("https://") or len(url) > 250 or not url.isascii()
            or re.search(r"[\x00-\x20\x7f#@\\]|%(?![a-fA-F0-9]{2})|%(?:2[35ef]|3[af]|5c)", url, re.I)):
        return False
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if len(host) > 60 or parts.netloc.lower() not in (host, host + ":443") or safe_url(url) != url:
            return False
        labels = host.split(".")
        if (len(labels) < 2 or not re.fullmatch("[a-z]{2,63}", labels[-1]) or labels[-1] in ("example", "test")
                or any(not _HOST_LABEL.fullmatch(s) or s.startswith("xn--") or s in _BAD_LABELS for s in labels)
                or any(host == h or host.endswith("." + h) for h in _INDIRECT)):
            return False
        path = unquote(parts.path, errors="strict")
        if (not re.fullmatch(r"[/A-Za-z0-9._~+,()\-\u3400-\u9fff]*", path)
                or "//" in path or "/." in path or _ACTION.search(path)
                or re.search(r"\.(?:zip|gz|rar|7z|tar|exe|msi|dmg|apk|js|json|xml|svg|css|sql|pem|key|"
                             r"csv|xlsx?|docx?|mp[34]|jpe?g|png|webp|gif|ico)(?:/|$)", path, re.I)
                or SECRET_NAMES.search(path) or public_text(path) != path):
            return False
        if parts.query:
            fields = parse_qsl(parts.query, strict_parsing=True, keep_blank_values=True,
                               max_num_fields=4, errors="strict")
            if (len({k.casefold() for k, _ in fields}) != len(fields)
                    or any(not _PARAM.fullmatch(k) or not re.fullmatch("[a-zA-Z0-9_-]{1,48}", v)
                           or public_text(v) != v or SECRET_NAMES.search(v) for k, v in fields)):
                return False
        if any(host == domain or host.endswith("." + domain) for domain in _LEGACY):
            from general_sources import accepts_url as media_url
            return media_url(url)
        return True
    except (ValueError, UnicodeError):
        return False


def _remember(store, key, until, limit):
    # Never persist index bodies, browser data or credentials. Re-parsing an
    # old feed cannot renew its original deadline or a later lookup's grant.
    store[key] = max(until, store.get(key, 0))
    store.move_to_end(key)
    while len(store) > limit:
        store.popitem(last=False)


def _key(lead):
    return sha256("\0".join(lead[k] for k in _FIELDS).encode("utf-8", "surrogatepass")).digest()


def approved(lead):
    if (type(lead) is not dict or set(lead) != set(_FIELDS)
            or any(type(v) is not str or len(v) > 250 for v in lead.values())
            or not accepts_url(lead["url"])):
        return False
    with _LOCK:
        return _LEADS.get(_key(lead), 0) > monotonic()


class _IndexDeadline(_PublicDeadline, _OfficialDeadline):
    """Use official address checks plus the original reader's strict DNS/peer gate."""


def _channel(raw):
    """An invalid envelope must never become a successful zero-hit lookup."""
    if type(raw) is not bytes or not 0 < len(raw) <= _MAX_BYTES:
        return None
    try:
        text = raw.decode("utf-8-sig")
        if ("\0" in text or text.count("<") > 4096 or re.search(r"<!\s*(?:DOCTYPE|ENTITY)", text, re.I)
                or re.search(r"""<\?xml\s+[^>]*encoding\s*=\s*["'](?!utf-?8["'])""", text, re.I)):
            return None
        root = ElementTree.fromstring(text)
    except (UnicodeError, ValueError, ElementTree.ParseError):
        return None
    if root.tag != "rss" or root.get("version") != "2.0" or len(root) != 1 or root[0].tag != "channel":
        return None
    channel = root[0]
    for node in channel:
        if node.tag in ("error", "fault", "captcha", "challenge"):
            return None
        if node.tag in ("title", "description") and _DENIED.search(node.text or ""):
            return None
    return channel


def fetch(query, *, timeout):
    """One GET inside the caller's meter, with no redirect or fallback on refusal."""
    if not valid_query(query):
        raise ServiceError("公开检索词不符合要求。", code="joint_search_term")
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
        raise ServiceError("公开查阅时间无效。", code="request_invalid")
    budget = _IndexDeadline(min(timeout, 6))
    conn = None
    try:
        conn = _DeadlineHTTPSConnection(_HOST, budget=budget, context=ssl.create_default_context())
        conn.request("GET", "/search?" + urlencode(dict(q=query, format="rss")),
                     headers={"User-Agent": "StrategyLab/3.0 public research", "Accept-Encoding": "identity"})
        with conn.getresponse() as response:
            headers = response.headers
            if (response.status != 200 or headers.get_content_type() not in
                    ("application/rss+xml", "application/xml", "text/xml")
                    or (headers.get_content_charset() or "utf-8") not in ("utf-8", "utf8")
                    or headers.get("Content-Encoding", "identity").lower() != "identity"
                    or any(h in headers for h in ("Location", "Refresh", "Content-Range", "Content-Disposition"))
                    or (response.length or 0) > _MAX_BYTES):
                raise ServiceError("公开检索目录不可用。", code="joint_search_http", http_status=response.status)
            raw = _read_bounded(response, budget, _MAX_BYTES)
            if response.length not in (None, 0) or _channel(raw) is None:
                raise ServiceError("公开检索目录不完整或格式无法确认。", code="joint_search_partial")
        register_feed(raw)
        return raw
    except (OSError, http.client.HTTPException):
        budget.remaining()
        raise ServiceError("公开检索连接失败。", code="network_error") from None
    finally:
        if conn:
            conn.close()
        budget.close()


def _text(value):
    return " ".join(normalize("NFKC", value).casefold().split())


def _matches(text, term):
    if not term:
        return False
    if term.isascii():
        return bool(re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", text))
    return term.replace(" ", "") in text.replace(" ", "")


def _date(value):
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:T.*)?", value):
            day = datetime.fromisoformat(value).date()
        else:
            day = parsedate_to_datetime(value).date()
        if date(1900, 1, 1) <= day <= date.today():
            return day.isoformat()
    except (TypeError, ValueError, OverflowError):
        pass
    return "日期待核"


def _candidate(item, name, terms):
    fields = {}
    for node in item:
        if node.tag in ("title", "link", "description", "pubDate"):
            if node.tag in fields or len(node):
                return None
            fields[node.tag] = (node.text or "").strip()
    title = unescape(fields.get("title", ""))
    url = fields.get("link", "")
    if not url.isascii():
        url = quote(url, safe=":/%?=&+,-._~()")
    visible = normalize("NFKC", title)
    if (not 3 <= len(title) <= 180 or _UNSAFE.search(title) or _UNSAFE.search(visible)
            or public_text(visible) != visible or not accepts_url(url)):
        return None
    heading = _text(title)
    hint = _text(unescape(fields.get("description", ""))[:800])
    score = sum(_matches(heading, term) for term in terms)
    if not _matches(heading, name) and not (score and not _UNSAFE.search(hint) and _matches(hint, name)):
        return None
    return score, dict(title=title, url=url, publisher=urlsplit(url).hostname,
                       published=_date(fields.get("pubDate", "")))


def parse(raw, name, terms):
    """Only RSS result entries. A description can help ranking but is never returned."""
    channel = _channel(raw)
    if channel is None or not isinstance(name, str) or not 2 <= len(name.strip()) <= 128:
        return []
    if isinstance(terms, str):
        terms = terms.split()
    if not isinstance(terms, (list, tuple, set, frozenset)):
        return []
    terms = {_text(t) for t in terms if isinstance(t, str) and 1 < len(t) <= 64}
    if len(terms) > 32:
        return []
    name = _text(name)
    stem = re.sub(r"(?:股份有限公司|有限责任公司|有限公司|行业|产业|,? (?:incorporated|corp(?:oration)?|"
                  r"limited|ltd|inc|plc|llc)\.?)$", "", name)
    if len(stem) >= 2 and not name.endswith("银行业"):
        name = stem
    rows = []
    for item in channel.findall("item")[:64]:
        candidate = _candidate(item, name, terms)
        if candidate:
            rows.append(candidate)
    selected, urls, titles = [], set(), set()
    for _, lead in sorted(rows, key=lambda row: row[0], reverse=True):
        url, title = lead["url"], _text(lead["title"])
        if url in urls or title in titles:
            continue
        urls.add(url)
        titles.add(title)
        selected.append(lead)
        if len(selected) == 8:
            break
    return authorize(raw, selected)


def register_feed(raw, *, channel="bing"):
    """Called only after the transport validates the backend-specific envelope."""
    if channel not in ("bing", "scholar", "worldbank") or type(raw) is not bytes or not 0 < len(raw) <= _MAX_BYTES:
        raise ValueError("Invalid public feed")
    with _LOCK:
        _remember(_FEEDS, (channel, id(raw), sha256(raw).digest()), monotonic() + _EXPIRY, 256)


def authorize(raw, selected, *, channel="bing"):
    """Only the matching in-process parser may grant short-lived read permissions."""
    with _LOCK:
        until = _FEEDS.get((channel, id(raw), sha256(raw).digest()), 0)
        if until > monotonic():
            for lead in selected:
                _remember(_LEADS, _key(lead), until, 2048)
    return selected


def _unique(pairs):
    obj = dict(pairs)
    if len(pairs) != len(obj):
        raise ValueError
    return obj


def _invalid(_):
    raise ValueError


def json_envelope(raw):
    """Fail closed on a malformed, incomplete or mismatched directory."""
    if type(raw) is not bytes or not 0 < len(raw) <= _MAX_BYTES:
        return None
    try:
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique, parse_constant=_invalid)
    except (ValueError, RecursionError):
        return None
    if type(data) is not dict or any(k in data for k in ("error", "errorCode", "errors", "fault", "captcha")):
        return None
    return data


_JSON_SOURCES = {
    "scholar": ("www.ebi.ac.uk", "/europepmc/webservices/rest/search"),
    "worldbank": ("search.worldbank.org", "/api/v3/wds"),
}


def fetch_json(channel, params, timeout, validate, pace):
    """Fixed endpoints only. Model input never controls host, path, headers or callbacks."""
    if type(timeout) not in (int, float) or timeout <= 0 or not math.isfinite(timeout):
        raise ServiceError("公开查阅时间无效。", code="request_invalid")
    host, route = _JSON_SOURCES[channel]
    path = route + "?" + urlencode(params)
    types = ("application/json", "text/plain") if channel == "worldbank" else ("application/json",)
    budget = _IndexDeadline(min(timeout, 6))
    conn = None
    try:
        pace(host, budget)
        conn = _DeadlineHTTPSConnection(host, budget=budget, context=ssl.create_default_context())
        conn.request("GET", path, headers={"User-Agent": "StrategyLab/3.0 public research",
                                          "Accept": "application/json", "Accept-Encoding": "identity"})
        with conn.getresponse() as response:
            headers = response.headers
            if (response.status != 200 or headers.get_content_type() not in types
                    or (headers.get_content_charset() or "utf-8") not in ("utf-8", "utf8")
                    or headers.get("Content-Encoding", "identity").lower() != "identity"
                    or any(h in headers for h in ("Location", "Refresh", "Content-Range", "Content-Disposition"))
                    or (response.length or 0) > _MAX_BYTES):
                raise ServiceError("公开资料目录不可用。", code="joint_search_http", http_status=response.status)
            raw = _read_bounded(response, budget, _MAX_BYTES)
            if response.length not in (None, 0) or validate(raw) is None:
                raise ServiceError("公开资料目录不完整或格式无法确认。", code="joint_search_partial")
        register_feed(raw, channel=channel)
        return raw
    except (OSError, http.client.HTTPException):
        budget.remaining()
        raise ServiceError("公开资料目录连接失败。", code="network_error") from None
    finally:
        if conn:
            conn.close()
        budget.close()
