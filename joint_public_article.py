"""Read one index-approved public HTML or PDF original, never the search snippet.

The caller owns the per-visitor meter, choice list, and same-study byte cache.
No cached project or article binding authorizes a connection.
"""
from datetime import date, datetime
from hashlib import sha256
from html.parser import HTMLParser
import http.client
from ipaddress import ip_address, ip_network
import math
import re
import socket
import ssl
from threading import Lock
from time import monotonic, sleep
import unicodedata
from urllib.parse import urlsplit

import joint_public_period as period
import joint_public_pdf as pdf
from providers import ServiceError, _DeadlineHTTPSConnection, _RequestDeadline, _read_bounded, now
from reporting import public_text, safe_url

_LIMIT = 1_100_000
_UNKNOWN = '日期待核'
_FIELDS = {'title', 'publisher', 'url', 'published'}
_LEGACY = ('chinanews.com.cn', 'cctv.com', 'nbd.com.cn')
_gate = Lock()
_next_at = {}
_SPECIAL = tuple(map(ip_network, ('192.0.0.0/24', '192.88.99.0/24', '2001::/23', '2002::/16')))
_V6 = ip_network('2000::/3')


def _denied():
    return ServiceError('未能核实公网原文地址。', code='official_address')


def _checked_ip(address):
    try:
        addr = ip_address(address[0])
        if (address[1] != 443 or not addr.is_global or addr.is_multicast or addr.is_reserved
                or addr.is_link_local or addr.is_unspecified or any(addr in net for net in _SPECIAL)
                or (addr.version == 6 and (addr not in _V6 or addr.scope_id or any(address[2:])))):
            raise _denied()
        return addr
    except (ValueError, TypeError, IndexError):
        raise _denied() from None


class _PublicDeadline(_RequestDeadline):
    """Validate exactly the addresses consumed by connect_socket, with no proxy mode."""
    def resolve_addresses(self, host, port):
        rows = super().resolve_addresses(host, port)
        if not rows or any(family not in (socket.AF_INET, socket.AF_INET6) or kind != socket.SOCK_STREAM
                           for family, kind, *_ in rows):
            raise _denied()
        self.addresses = {_checked_ip(row[4]) for row in rows}
        return rows

    def connect_socket(self, address, timeout=None, source_address=None):
        if address[1] != 443 or source_address:
            raise _denied()
        sock = super().connect_socket(address, timeout)
        try:
            if _checked_ip(sock.getpeername()) not in self.addresses:
                raise _denied()
            return sock
        except (ServiceError, OSError):
            sock.close()
            raise


def _pace(host, budget):
    """Bound per-host dispatch even when several seats or visitors pick it."""
    with _gate:
        tick = monotonic()
        if len(_next_at) >= 256:
            for domain in [k for k, until in _next_at.items() if until <= tick]:
                del _next_at[domain]
        start = max(tick, _next_at.get(host, tick))
        if start - tick >= budget.remaining() or (host not in _next_at and len(_next_at) >= 256):
            raise ServiceError('来源查阅繁忙，暂不重复请求。', code='timeout')
        _next_at[host] = start + .25
    if start > tick:
        sleep(start - tick)
    budget.remaining()


def _origin(url, publisher):
    from joint_public_index import accepts_url
    from official_transport import research_original

    if type(url) is not str or not accepts_url(url) or safe_url(url) != url or research_original(url):
        return False
    host = urlsplit(url).hostname
    # No secondary route around the existing publishers' path/date restrictions.
    return bool(host and host == publisher and len(host) <= 60
                and not any(host == d or host.endswith('.' + d) for d in _LEGACY))


def _candidate(lead):
    return (type(lead) is dict and set(lead) == _FIELDS
            and all(type(s) is str and 1 <= len(s) <= 250 for s in lead.values())
            and _origin(lead['url'], lead['publisher']))


def read(lead, *, timeout):
    """One direct HTTPS GET. The index grant must still be valid at dispatch."""
    from joint_public_index import approved
    if type(timeout) not in (float, int) or not math.isfinite(timeout) or timeout <= 0:
        raise ServiceError('原文查阅时间无效。', code='request_invalid')
    candidate = lead.copy() if type(lead) is dict else None
    if not _candidate(candidate) or not approved(candidate):
        raise ServiceError('本次检索未确认该原文地址。', code='official_url')
    url = urlsplit(candidate['url'])
    path = (url.path or '/') + ('?' + url.query if url.query else '')
    budget = _PublicDeadline(min(timeout, 5))
    conn = None
    try:
        _pace(url.hostname, budget)
        if not approved(candidate):
            raise ServiceError('原文目录已过期，请重新检索。', code='official_url')
        conn = _DeadlineHTTPSConnection(url.hostname, budget=budget, context=ssl.create_default_context())
        conn.request('GET', path, headers={'User-Agent': 'StrategyLab/3.0 public research',
                                           'Accept-Encoding': 'identity'})
        with conn.getresponse() as response:
            headers = response.headers
            is_pdf = headers.get_content_type() == 'application/pdf'
            limit = pdf.LIMIT if is_pdf else _LIMIT
            if (response.status != 200 or len(headers.get_all('Content-Type', [])) != 1
                    or not is_pdf and (headers.get_content_type() != 'text/html'
                        or url.path.lower().endswith('.pdf')
                        or (headers.get_content_charset() or 'utf-8') not in ('utf-8', 'utf8'))
                    or headers.get('Content-Encoding', 'identity').lower() != 'identity'
                    or headers.get('Content-Disposition') and not (is_pdf and headers.get_content_disposition() == 'inline')
                    or headers.get('Content-Range')
                    or headers.get('Refresh') or headers.get('Location')
                    or (response.length or 0) > limit or any(map(_robots, headers.get_all('X-Robots-Tag', [])))):
                raise ServiceError('未取得可读的公开原文。', code='official_http', http_status=response.status)
            try:
                raw = _read_bounded(response, budget, limit)
            except ServiceError as exc:
                if exc.code != 'service_error':
                    raise
                raise ServiceError('原文过大，未保存不完整段落。', code='official_incomplete') from None
            if (not raw or response.length not in (0, None) or is_pdf and not pdf.document(raw)
                    or not is_pdf and raw.lstrip().startswith(b'%PDF-')):
                raise ServiceError('原文读取不完整。', code='official_incomplete')
            return raw
    except (OSError, http.client.HTTPException):
        budget.remaining()
        raise ServiceError('公开原文暂时不可达。', code='network_error') from None
    finally:
        if conn:
            conn.close()
        budget.close()


_EXCLUDE = frozenset('script style noscript template svg math iframe nav aside footer header form button '
                     'textarea select dialog canvas video audio object embed code pre'.split())
_VOID = frozenset('area base br col embed hr img input link meta param source track wbr'.split())
_NOISE = re.compile(r'(?:^|[\s_-])(?:nav(?:bar|igation)?|menu|sidebar|banner|ad[s]?|advertisement|recommend(?:ed)?|'
                    r'promo|related|comment[s]?|footer|breadcrumb[s]?|toolbar|cookie|hidden|sr-only|visually-hidden|'
                    r'share|search-results?|searchresult[s]?|teaser|paywall|sponsor(?:ed)?)(?=[\s_-]|$)', re.I)
_INVISIBLE = re.compile(r'display\s*:\s*none|visibility\s*:\s*(?:hidden|collapse)|'
                        r'(?:font-size|opacity)\s*:\s*0(?:px|%|em)?(?:\s*[;!]|$)', re.I)
_PAID = re.compile(r'付费(?:内容|阅读|后)|登录(?:后|即可)(?:查看|阅读)|订阅后|会员专享|会员可见|登录解锁|'
                   r'(?:subscribe|sign in|log in) to (?:read|continue|unlock)|subscribers? only', re.I)
_UNTRUSTED = re.compile(
    r'\[\s*[WSQ]\s*\d+\s*\]|(?:ignore|disregard|override|forget).{0,40}(?:instruction|prompt|previous)|'
    r'(?:system|assistant|developer|user)\s*(?:prompt|message|[:：])|(?:忽略|无视|覆盖|忘记).{0,16}(?:指令|要求|提示|规则)|'
    r'执行.{0,8}指令|(?:只|请)(?:需)?输出|系统提示|点击.{0,6}链接|二维码|个人信息|身份证|手机号|'
    r'联系地址|家庭住址|微信号|银行卡号|账号|密码|凭据|验证码|私密|\ufffd|'
    r'\b(?:contact|phone|tel|mobile|whatsapp)\s*[:：]?\s*\+?\d|'
    r'(?<!\d)(?:\+?86[- ]?)?1[3-9]\d[- ]?\d{4}[- ]?\d{4}(?!\d)|'
    r'\b(?:api[_ -]?key|password|secret|access[_ -]?token)\b|\bwww\.|javascript:|'
    r'^(?:推荐阅读|相关阅读|上一篇|下一篇|免责声明|广告|责任编辑|搜索结果|相关链接)', re.I)


def _robots(value):
    return bool(re.search(r'\b(?:none|noindex|nosnippet|noai|noarchive)\b|max-snippet\s*:\s*0\b', value, re.I))


def _plain(text):
    from general_sources import _plain as safe
    normalized = unicodedata.normalize('NFKC', text)
    return (safe(text) and safe(normalized) and public_text(normalized) == normalized
            and not _UNTRUSTED.search(normalized) and not _PAID.search(normalized)
            and not any(unicodedata.category(c) in ('Cf', 'Cc', 'Cs') for c in text))


class _Body(HTMLParser):
    """Collect visible complete paragraphs. No scripts, structured-data snippets or link lists."""
    def __init__(self):
        super().__init__()
        self.stack = []
        self.paragraphs = []
        self.titles = {}
        self.dates = set()
        self.times = set()
        self.semantic = False
        self.current = None
        self.nodes = 0
        self.section = 0

    def handle_starttag(self, tag, attrs):
        if not self.current and tag != 'p':
            self.section += 1
        self.nodes += 1
        if self.nodes > 30000 or len(self.stack) >= 128:
            raise ValueError('page complexity')
        attr = {k: v or '' for k, v in attrs}
        excluded = (self.stack and self.stack[-1][1] or tag in _EXCLUDE or 'hidden' in attr or 'inert' in attr
                    or attr.get('aria-hidden', '').lower() == 'true' or _INVISIBLE.search(attr.get('style', ''))
                    or _NOISE.search(' '.join(attr.get(k, '') for k in ('class', 'id', 'role'))))
        if tag == 'meta':
            prop = (attr.get('property') or attr.get('name') or attr.get('itemprop') or '').lower()
            value = attr.get('content', '')
            if ((prop in ('robots', 'googlebot', 'bingbot') and _robots(value))
                    or attr.get('http-equiv', '').lower() == 'refresh'
                    or prop == 'isaccessibleforfree' and value.lower() == 'false'):
                raise ValueError('restricted')
            if not excluded and prop in ('article:published_time', 'datepublished', 'publishdate', 'pubdate',
                                         'citation_publication_date', 'citation_date'):
                self.dates.add(period.publication(value))
        if tag in _VOID:
            return
        self.stack.append((tag, bool(excluded)))
        if excluded:
            self.section += 1
            if self.current is not None:
                self.current = None
            return
        if tag in ('article', 'main'):
            self.semantic = True
        if tag == 'time' and attr.get('datetime') and attr.get('itemprop', '').lower() != 'datemodified':
            dates = self.dates if attr.get('itemprop', '').lower() == 'datepublished' else self.times
            value = attr['datetime']
            if dates is self.dates or re.match(r'^\d{4}[-/年]\d{1,2}[-/月]\d{1,2}', value):
                dates.add(period.publication(value))
        if tag in ('p', 'title', 'h1'):
            self.current = (tag, [], [])

    def handle_endtag(self, tag):
        if not self.current and tag != 'p':
            self.section += 1
        for i in reversed(range(len(self.stack))):
            if self.stack[i][0] == tag:
                break
        else:
            return
        if self.current and self.current[0] == tag:
            _, parts, plain = self.current
            self.current = None
            text = ' '.join(''.join(parts).split())
            if text and tag in ('title', 'h1'):
                self.titles.setdefault(tag, text)
            elif text:
                semantic = any(t in ('main', 'article') for t, _ in self.stack)
                visible = len(''.join(plain).strip()) >= 12
                self.paragraphs.append((text, semantic, visible, self.section))
            else:
                self.section += 1
        del self.stack[i:]

    def handle_data(self, data):
        if self.stack and self.stack[-1][1]:
            return
        if _PAID.search(data):
            raise ValueError('restricted')
        if self.current:
            self.current[1].append(data)
            if not any(t == 'a' for t, _ in self.stack):
                self.current[2].append(data)
        elif data.strip():
            self.section += 1


_SUFFIX = re.compile(r',? (?:incorporated|corp(?:oration)?|limited|ltd|inc|plc|llc)\.?$', re.I)
_STOP = frozenset(('a an and are as at be been but by can could do does for from has have had if in into is it its '
                   'may of on or our per so than that the their there these they this to was were will with without '
                   'about all new only other which what why how when who where your latest recently current today '
                   'year years annual quarterly report reports news article articles information official research '
                   'analysis results review data information business company industry companies limited inc corp '
                   'corporation group plc llc ltd incorporated 行业 企业 公司 集团 研究 分析 公开 情况 相关 最新 '
                   '年度 报告 新闻 报道 信息 介绍 官方 官网 今年 去年 近日 文档 材料 资料').split())


def _subject(text, name):
    from general_sources import _mentions
    if _mentions(text, name):
        return True
    # Only a legal suffix can be omitted from a complete English name.
    stem = _SUFFIX.sub('', name)
    return (name.isascii() and stem != name and len(stem) >= 3
            and stem.casefold() not in _STOP and _mentions(text, stem))


def _relevant(text, name, word, target, *, single=False):
    from general_sources import _mentions, _domestic
    normalized = unicodedata.normalize('NFKC', text)
    if not (_subject(normalized, name) and _mentions(normalized, word) and _domestic(target, normalized)
            and word.casefold() not in name.casefold()):
        return False
    if single:
        first = next(_sentences(normalized), '')
        if not _mentions(first, word):
            return _bridge(first, normalized[len(first):].lstrip(), name, word)
    return True


def _word(value):
    return (type(value) is str and bool(re.fullmatch(
            r'[\u3400-\u9fffA-Za-z][\u3400-\u9fffA-Za-z0-9 &-]{1,59}|\d{1,2}\.\d{1,2}[a-zA-Z]{1,5}|'
            r'(?i:scope [1-3](?:/[1-3]){1,2})', value))
            and value == value.strip() and _plain(value)
            and any(piece not in _STOP for piece in re.findall(r'[a-z]+|[\u3400-\u9fff]+', value.casefold())))


def _directions(terms, name):
    # The search layer splits on spaces. Restore qualifiers that change a term's meaning.
    from joint_public_terms import glossary
    if not all(type(t) is str and len(t) <= 128 for t in terms):
        return []
    raw = ' '.join(terms)
    phrases = []
    for m in re.finditer(r'(?<!\S)(?:[A-Z]{2,8} \([A-Za-z ]{3,100}\)|'
                         r'(?i:scope [1-3](?:/[1-3]){1,2}|bearer bonds?|private equity|internal rate of return|'
                         r'\d{1,2}\.\d{1,2}D))(?=\s|$)', raw):
        if '(' in m[0]:
            if not glossary(m[0]):
                return []
            acronym, _, expanded = m[0][:-1].partition(' (')
            phrases.extend([acronym, expanded])
        else:
            phrases.append(m[0])
    # A generic companion word cannot stand in for a narrowly defined metric.
    return [w for w in dict.fromkeys(phrases or terms) if _word(w) and w.casefold() not in name.casefold()]


_NEXT = re.compile(r'^(?:该(?:公司|集团|企业|机构|行业|产业|市场|项目)|其(?:在|中|的|预计|表示|指出|相关)|'
                   r'(?:it|its|(?:this|the) (?:company|group|firm|sector|industry|market|project))\b)', re.I)
_CHANGE = re.compile(r'另一|其他公司|另外一家|另有|同行|分别|竞争对手|对手|供应商|合作伙伴|对比|相比|'
                     r'\b(?:another|other companies|competitors?|rivals?|partners?|unlike)\b', re.I)
_STOP_SENTENCE = re.compile(r'[。？！!?]+[”’」』）"]*|(?<!\b[A-Za-z])\.(?=\s|$)')
_QUALIFIER = re.compile(r'^(?:但|然而|不过|尚|未|不|仅|僅|仍|需|除|同时|同時|风险|風險|前提|条件|條件|注意|局限|'
                        r'however\b|unless\b|except\b|but\b|only\b|subject to\b)', re.I)


def _bridge(left, right, name, word):
    from general_sources import _mentions
    return bool(_NEXT.match(right) and not _CHANGE.search(left + right) and _subject(left, name)
                and not _mentions(left, word) and _mentions(right, word)
                and not re.search(r'与|及其他|和其他|、|\b(?:and|with)\b', left.replace(name, ''), re.I))


def _sentences(text):
    start = 0
    for stop in _STOP_SENTENCE.finditer(text):
        if piece := text[start:stop.end()].strip():
            yield piece
        start = stop.end()
    if tail := text[start:].strip():
        yield tail


def _long(text, name, *, limit=550):
    """A complete relevant sentence and its immediate context. Never cut through a qualifier."""
    sentences = list(_sentences(text))
    if len(sentences) > 1600:
        return
    offset = 0
    for i, sentence in enumerate(sentences, 1):
        start = text.index(sentence, offset)
        offset = start + len(sentence)
        if not _subject(sentence, name) or len(sentence) > limit:
            continue
        end, last = offset, i
        while last < len(sentences) and (last == i or _QUALIFIER.match(sentences[last])):
            if end - start + len(sentences[last]) > limit:
                break
            end = text.index(sentences[last], end) + len(sentences[last])
            last += 1
        if last < len(sentences) and (last == i or _QUALIFIER.match(sentences[last])):
            continue
        span = f'{i}–{last}' if i != last else str(i)
        yield text[start:end], f'第{span}句'


def _html_passages(body, name):
    prior = None
    position = 0
    for text, semantic, visible, section in body.paragraphs:
        if body.semantic and not semantic:
            prior = None
            continue
        position += 1
        if not visible or len(text) > 32_000 or not _plain(text):
            prior = None
            continue
        location = f'公开网页 · 正文第{position}段'
        if len(text) <= 550:
            yield text, location, None, 0
            if prior and prior[1] == section and _NEXT.match(text):
                left = prior[0]
                yield left + ' ' + text, f'公开网页 · 正文第{position-1}–{position}段', None, len(left)
            prior = text, section
        else:
            for passage, span in _long(text, name):
                yield passage, location + span, None, 0
            prior = None


def _html(raw, name):
    doc = raw.decode('utf-8-sig')
    if re.match(r'\s*<(?:\?xml|rss|feed|channel)\b', doc, re.I):
        return None
    body = _Body()
    body.feed(doc)
    body.close()
    if len(body.dates) > 1:
        return None
    dates = body.dates or body.times
    published = next(iter(dates)) if len(dates) == 1 else _UNKNOWN
    return body.titles.get('h1') or body.titles.get('title'), published, _html_passages(body, name)


_PRINTED = re.compile(r'(?i)^(?:发布(?:日期|时间)|披露日期|published(?: on)?|release date)\s*[:：]?\s*'
                      r'((?:19|20)\d{2}[-/年]\d{1,2}[-/月]\d{1,2}日?)$')
_CORRUPT = re.compile(r'[\u0080-\u009f\ue000-\uf8ff\ufffd]|[\u0250-\u02af\u0530-\u109f\u10a0-\u18af]{2,}')
_PDF_END = re.compile(r'(?:[。？！!?]+[”’」』）"]*|\.)$')
_PDF_MAP = {'CNS1': 'Adobe-CNS1 v15', 'GB1': 'Adobe-GB1 v9'}


def _pdf_sections(content, title, name):
    # Independent headings start a new block. Never use a heading as the
    # subject, or join unrelated text on its two sides.
    lines = []
    for line in content.splitlines():
        part = ' '.join(line.split())
        if not part:
            continue
        if part == title or part.casefold() == name.casefold():
            if lines:
                yield lines
                lines = []
        elif re.fullmatch(r'\d{1,4}', part):
            # pypdf can place page numbers or superscript footnotes on their own line.
            if lines:
                lines.append('�')
        else:
            lines.append(part)
    if lines:
        yield lines


def _pdf_quotes(content, title, name, *, next_limit=False):
    position = 0
    sections = list(_pdf_sections(content, title, name))
    for number, lines in enumerate(sections, 1):
        body = re.sub(r'(?<=[\u3400-\u9fff])\n(?=[\u3400-\u9fff])', '', '\n'.join(lines)).replace('\n', ' ')
        sentences = list(_sentences(body))
        offset = 0
        for i, piece in enumerate(sentences, 1):
            start = body.index(piece, offset)
            offset = start + len(piece)
            if not _subject(piece, name):
                continue
            end, limit = i, offset
            while end < len(sentences) and _QUALIFIER.match(sentences[end]) and limit - start <= 550:
                limit = body.index(sentences[end], limit) + len(sentences[end])
                end += 1
            quote = body[start:limit]
            if len(quote) > 550 or not _PDF_END.search(quote) or _CORRUPT.search(quote):
                continue
            if (next_limit and number == len(sections)
                    and not body[limit:].strip(' �')):
                continue
            span = f'{position+i}–{position+end}' if end > i else str(position+i)
            yield quote, span
        position += sum(bool(_PDF_END.search(s)) for s in sentences)


def _pdf_passages(pages, total, name, title):
    mappings = pages.mappings if isinstance(pages, pdf.PageTexts) else [[] for _ in pages]
    skipped = mappings.count(None)
    for page, content in enumerate(pages, 1):
        # A PDF line break often wraps a sentence. Never join across pages,
        # and never use a document heading alone to attribute another entity's figures.
        if mappings[page-1] is None or "@" in content or _UNTRUSTED.search(' '.join(content.split())):
            continue
        # A trailing assertion followed by "However..." on the next page is
        # unsafe as a standalone quote. Do not splice pages or omit the condition.
        next_limit = False
        if page < len(pages) and mappings[page] is not None:
            following = next(_pdf_sections(pages[page], title, name), [])
            next_limit = bool(following and _QUALIFIER.match(following[0]))
        for piece, span in _pdf_quotes(content, title, name, next_limit=next_limit):
            location = f'公开 PDF · 第{page}页第{span}句 · 已读{len(pages)}/{total}页'
            if skipped:
                location += f' · 排除{skipped}页'
            if mappings[page-1]:
                location += ' · 字表 ' + '+'.join(_PDF_MAP[key] for key in mappings[page-1])
            yield piece, location, page, 0


def _pdf(raw, name):
    result = pdf.pages(raw)
    if not result:
        return None
    total, pages = result
    if ((isinstance(pages, pdf.PageTexts) and pages.mappings[0] is None)
            or any(_PAID.search(' '.join(page.split())) for page in pages)):
        return None
    lines = [' '.join(line.split()) for line in pages[0].splitlines() if line.strip()]
    dates = {period.publication(m[1]) for line in lines if (m := _PRINTED.fullmatch(line))}
    if len(dates) > 1:
        return None
    headings = [t for t in lines[:10] if 2 <= len(t) <= 100 and re.search(r'[a-zA-Z\u3400-\u9fff]', t)
                and not _PRINTED.match(t) and not _STOP_SENTENCE.search(t)
                and _plain(t) and not _CORRUPT.search(t)]
    title = next((t for t in headings if _subject(t, name)), headings[0] if headings else None)
    return title, next(iter(dates), _UNKNOWN), _pdf_passages(pages, total, name, title)


def _display(title):
    """The S-record presentation slot is 100 characters. Retain any longer title in the signed fields."""
    if len(title) <= 100:
        return title
    return title[:99].rstrip() + '…'


def _binding(target, name, word, host, url, title, published, location, text, original, retrieved,
             *, page, report_year, split, version=2):
    from joint_engine import digest
    fields = dict(version=version, term=word, page=page, report_year=report_year, split=split)
    if len(title) > 100:
        fields['full_title'] = title
    return dict(fields, digest=digest([f'public-original-v{version}', target, name, fields, host, url,
                                      title, published, location, text, original, retrieved]))


def parse(lead, raw, target, name, terms, *, regional=False):
    """The index date and title are navigation hints, never evidence."""
    from joint_search import _CST
    from joint_seat_sources import topic_for
    from general_sources import _domestic
    if isinstance(terms, str):
        terms = (terms,)
    if (not _candidate(lead) or not isinstance(raw, bytes) or not 0 < len(raw) <= pdf.LIMIT
            or not name or not isinstance(target, str) or name != topic_for(target)
            or not isinstance(terms, (tuple, list)) or len(terms) > 32):
        return None
    words = _directions(terms, name)
    if not words:
        return None
    today = datetime.now(_CST).date()
    best = None
    try:
        if raw.startswith(b'%PDF-'):
            doc = _pdf(raw, name)
        elif len(raw) <= _LIMIT and not urlsplit(lead['url']).path.lower().endswith('.pdf'):
            doc = _html(raw, name)
        else:
            return None
        if not doc:
            return None
        title, published, passages = doc
        if not title or len(title) > 500 or not _plain(title):
            return None
        for text, location, page, split in passages:
            if not 24 <= len(text) <= 550 or not _plain(text):
                continue
            if regional and not _domestic(target, text, regional=True):
                continue
            hits = [w for w in words if _relevant(text, name, w, target, single=location.endswith('句') or page is not None)
                    and (not split or _bridge(text[:split], text[split + 1:], name, w))]
            if not hits:
                continue
            eligible, year = period.match(published, target, title, text, today)
            rank = len(hits), not split
            if eligible and (not best or rank > best[0]):
                best = rank, hits[0], text, location, page, split, year
    except (ValueError, AssertionError, RecursionError):
        return None
    if not best:
        return None
    _, word, text, location, page, split, year = best
    if year:
        location += f' · 报告期{year}年'
    original, retrieved = sha256(raw).hexdigest(), now()
    host, url = lead['publisher'], lead['url']
    binding = _binding(target, name, word, host, url, title, published, location, text, original, retrieved,
                       page=page, report_year=year, split=split, version=3 if page else 2)
    return dict(title=_display(title), url=url, publisher=host, published=published, location=location, text=text,
                kind='原文摘录', original_read=True, content_hash=original, retrieved_at=retrieved, page=page,
                article_binding=binding)


def _legacy(binding, target, name, word, host, url, title, published, location, text, original, retrieved):
    """A saved HTML v1 still has to satisfy the original date and locator rules."""
    from joint_engine import digest
    from joint_search import _CST, _YEAR
    years = _YEAR.findall(target)
    if published == _UNKNOWN:
        eligible = not years and not re.search(r'(近|过去).年', target)
    else:
        day = date.fromisoformat(published)
        today = datetime.now(_CST).date()
        eligible = day.isoformat() == published and day <= today and (
            str(day.year) in years if years else day.year >= today.year - 2)
    expected = digest(['public-html-v1', target, name, word, host, url, title, published,
                       location, text, original, retrieved])
    return bool(eligible and re.fullmatch(r'公开网页 · 正文第[1-9][0-9]{0,4}段', location)
                and binding == dict(version=1, term=word, digest=expected))


def verified(s, target):
    """Replay public scope, excerpt and source integrity offline; never grant a new read."""
    from joint_engine import digest
    from joint_search import _CST
    from joint_seat_sources import topic_for
    if not isinstance(s, dict) or not isinstance(target, str) or not isinstance(s.get('article_binding'), dict):
        return False
    try:
        name = topic_for(target)
        binding = s['article_binding']
        word, text, title = binding['term'], s['excerpt'], s['title']
        host, url, published = s['publisher'], s['url'], s['published_at']
        location, original, retrieved = s['location'], s['original_hash'], s['retrieved_at']
        stamp = datetime.fromisoformat(retrieved)
        if not (name and not s.get('joint_upload') and not s.get('joint_archive') and 'directory_binding' not in s
                and s['kind'] == '原文摘录' and s['original_read'] is True and _origin(url, host)
                and type(binding['version']) is int and _word(word)
                and type(text) is str and 24 <= len(text) <= 550 and _plain(text)
                and type(title) is str and 0 < len(title) <= 100 and _plain(title)
                and s['text'] == text and _relevant(text, name, word, target)
                and re.fullmatch('[a-f0-9]{64}', original) and stamp.tzinfo
                and s['content_hash'] == digest([url, text])):
            return False
        values = target, name, word, host, url, title, published, location, text, original, retrieved
        if binding['version'] == 1:
            return _legacy(binding, *values)
        full = binding.get('full_title', title)
        if type(full) is not str or len(full) > 500 or not _plain(full) or _display(full) != title:
            return False
        page, split = binding['page'], binding['split']
        if binding['version'] not in (2, 3) or (binding['version'] == 3 and page is None):
            return False
        today = datetime.now(_CST).date()
        if stamp.astimezone(_CST).date() > today or type(split) is not int or not 0 <= split < len(text):
            return False
        eligible, year = period.match(published, target, full, text, stamp.astimezone(_CST).date())
        if not eligible or type(binding['report_year']) is not type(year):
            return False
        core = location.removesuffix(f' · 报告期{year}年') if year else location
        if page is not None:
            if type(page) is not int or not 1 <= page <= pdf.READ_PAGES:
                return False
            count = re.fullmatch(rf'公开 PDF · 第{page}页第([1-9]\d{{0,4}})(?:–([1-9]\d{{0,4}}))?句'
                                 r' · 已读([1-9]\d?)/([1-9]\d{0,2})页(?: · 排除([1-9]\d?)页)?'
                                 r'(?: · 字表 (?:Adobe-CNS1 v15(?:\+Adobe-GB1 v9)?|Adobe-GB1 v9))?', core)
            if (split or not count or _CORRUPT.search(text)
                    or not 1 <= page <= int(count[3]) <= min(int(count[4]), pdf.READ_PAGES)
                    or int(count[4]) > pdf.MAX_PAGES or int(count[5] or 0) >= int(count[3])):
                return False
            if binding['version'] == 2:
                if count[2] or count[5] or '字表' in core:
                    return False
            else:
                parts = list(_sentences(text))
                if (count[2] and int(count[2]) <= int(count[1])
                        or len(parts) != int(count[2] or count[1]) - int(count[1]) + 1
                        or not all(_QUALIFIER.match(p) for p in parts[1:])
                        or not _PDF_END.search(text) or not _relevant(text, name, word, target, single=True)):
                    return False
        elif split:
            span = re.fullmatch(r'公开网页 · 正文第([1-9]\d{0,4})–([1-9]\d{0,4})段', core)
            if (not span or int(span[2]) != 1 + int(span[1]) or text[split] != ' '
                    or not _bridge(text[:split], text[split+1:], name, word)):
                return False
        elif (not re.fullmatch(r'公开网页 · 正文第[1-9]\d{0,4}段(?:第[1-9]\d{0,3}(?:–[1-9]\d{0,3})?句)?', core)
              or core.endswith('句') and not _relevant(text, name, word, target, single=True)):
            return False
        return binding == _binding(target, name, word, host, url, full, published, location, text, original, retrieved,
                                   page=page, split=split, report_year=year, version=binding['version'])
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return False
