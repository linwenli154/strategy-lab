"""Live, permissionless corporate sources outside listed-company portals.

The directory pins paths and reviewed passage digests, never an answer or a
cached quote. Each study must read its own originals. No search text, request
headers or destinations come from a model, a user or a previous visitor.
"""
from dataclasses import dataclass
from datetime import date, datetime
from hashlib import sha256
import http.client
from io import BytesIO
import re
import ssl
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from evidence import PlainHTML
from official_transport import _OfficialDeadline
from providers import ServiceError, _DeadlineHTTPSConnection, _read_bounded, now


@dataclass(frozen=True)
class Passage:
    start: str
    sentences: int
    sha: str
    topics: str
    location: str
    event: bool = True


@dataclass(frozen=True)
class Document:
    url: str
    publisher: str
    title: str
    published: str
    heading: str
    stamp: str
    passages: tuple[Passage, ...]
    # Dated, company-specific reporting can ground qualitative opinions.
    # An undated brand page and a counterparty's sale are context only.
    evidence: bool = False
    page: int = 0


_INTERVIEW = Document(
    'https://eu.36kr.com/zh/p/3618135018112260', '36氪',
    '36氪专访 · 唯迹科技海外经营与收购（2025年）', '2025-12-31',
    '深圳头部大卖营收破10亿后的海外战事', '2025-12-31 13:07',
    (Passage('2025年，唯迹科技除了', 2, 'b7c385fa33831e447adad7375d6cdf713f1f519cee9f78ffa866dea35e87a343',
             '投资|战略|收购|布局|业务|项目|海外', '导言 · 设立公司及品牌收购'),
     Passage('JOBY有着', 1, '0aad44c65d8e657537e3e254ed4882b773a78a880ae9443545b339acc9e7f910',
             '渠道|竞争|量价|战略|线下|产品', '收购与借船出海 · 渠道'),
     Passage('唯迹科技是跨境', 1, 'd1ae0a1ea6df78157fff409c812965101b3dcf0cfb3a9bde061708e59e406826',
             '收入|经营|规模|成本|利润|区域|占比', '抓住每次红利 · 收入分布', False)),
    evidence=True)
_NEWS = Document(
    'https://finance.sina.com.cn/tech/roll/2025-09-05/doc-infpmqqh2467242.shtml',
    '新浪科技转载 IT桔子', 'IT桔子 · JOBY 收购报道（2025年9月）', '2025-09-05',
    'JOBY收购落定', '2025年09月05日 14:25',
    (Passage('近日，优篮子', 1, 'c679c406b6f23f1e313b72b6e8a3160cbf95d8420670edebb1b47556f3b24203',
             '并购|日期|投资|收购|风险|品牌', '国外并购事件 · 优篮子母公司'),), evidence=True)
_BRAND = Document(
    'https://www.ulanzi.cn/list-about_us.html', '优篮子官网',
    '优篮子官网 · 现有品牌与业务自述（未标日期）', '',
    '关于我们_深圳市唯迹科技', 'About us JOBY GROUP',
    (Passage('深圳市唯迹科技有限公司（JOBY', 3, '75da52e85a73950be851d82b428de77a2cf1ebee31f63588e6772876e7f34a65',
             '产品|业务|核心|优势|量价|经营|品牌', '关于我们 · JOBY GROUP'),))
_SELLER = Document(
    'https://videndum.com/media/4371/videndum-fy-2025-rns.pdf', 'Videndum plc',
    '卖方 Videndum 2025 年业绩 · JOBY 品牌对价（非买方财报）', '2026-03-31',
    'Videndum plc 2025 Full Year Results', '31 March 2026',
    (Passage('On 3 September 2025', 1, 'cabaf4009671873abea22f7af51ad48f37240d024594cebcad1ca7a868e4d9dc',
             '交易|投资|财务|现金|回报|收购|资本', '第 23 页 · JOBY 品牌出售'),), page=23)


@dataclass(frozen=True)
class Collection:
    aliases: frozenset[str]
    event_year: int
    documents: tuple[Document, ...]


_DIRECTORY = (
    Collection(frozenset({'深圳唯迹科技', '唯迹科技', '深圳市唯迹科技', '深圳市唯迹科技有限公司',
                          '深圳市唯迹科技股份有限公司'}), 2025, (_INTERVIEW, _NEWS, _BRAND, _SELLER)),
)
_DOCS = {d.url: d for entry in _DIRECTORY for d in entry.documents}
_CST = ZoneInfo('Asia/Shanghai')


def collection(name, target, as_of=None):
    """Only explicit published aliases, never a fuzzy match or model-supplied year."""
    entry = next((e for e in _DIRECTORY if name in e.aliases), None)
    if not entry:
        return None
    years = {int(x) for x in re.findall(r'(?<!\d)20\d{2}(?!\d)', target)}
    span = re.search(r'(?:近|过去)([1-5一二两三四五])年', target)
    if span:
        end = as_of or datetime.now(_CST).year
        years.update(range(end - int(span[1].translate(str.maketrans('一二两三四五', '122345'))), end))
    if years and entry.event_year not in years:
        return None
    return entry


def accepts_url(url):
    return isinstance(url, str) and url in _DOCS


def _fetch(url, *, timeout):
    if not accepts_url(url):
        raise ServiceError('企业资料地址不在目录内。', code='official_url')
    addr = urlsplit(url)
    pdf = bool(_DOCS[url].page)
    cap = 2_000_000 if pdf else 400_000
    budget = _OfficialDeadline(min(timeout, 8 if pdf else 5))
    conn = None
    try:
        conn = _DeadlineHTTPSConnection(addr.hostname, budget=budget, context=ssl.create_default_context())
        conn.request('GET', addr.path, headers={'Accept-Encoding':'identity',
                                              'User-Agent':'StrategyLab/3.0 public research'})
        with conn.getresponse() as response:
            if response.status != 200:
                raise ServiceError('企业原文暂不可读。', code='official_http', http_status=response.status)
            if (response.headers.get_content_type() != ('application/pdf' if pdf else 'text/html')
                    or response.length is not None and response.length > cap):
                raise ServiceError('企业原文格式不符。', code='official_size')
            body = _read_bounded(response, budget, cap)
            if response.length not in (0, None):
                raise ServiceError('企业原文不完整。', code='official_incomplete')
            return body
    except (OSError, http.client.HTTPException):
        raise ServiceError('企业原文读取失败。', code='network_error') from None
    finally:
        if conn:
            conn.close()
        budget.close()


def _parse(doc, body):
    if doc.page:
        from pypdf import PdfReader
        if not body.startswith(b'%PDF-') or len(body) > 2_000_000:
            return '', ''
        reader = PdfReader(BytesIO(body))
        if reader.is_encrypted or not doc.page <= len(reader.pages) <= 100:
            return '', ''
        return tuple(' '.join(reader.pages[i].extract_text().split()) for i in (0, doc.page - 1))
    if len(body) > 400_000:
        return '', ''
    page = PlainHTML()
    page.feed(body.decode('utf8'))
    page.close()
    return ''.join(page.title), ' '.join(''.join(page.parts).split())


def _text_digest(s):
    return sha256(s.encode('utf8')).hexdigest()


def extract(url, body):
    if not accepts_url(url) or not isinstance(body, bytes):
        return []
    doc = _DOCS[url]
    if doc.published and date.fromisoformat(doc.published) > datetime.now(_CST).date():
        return []
    try:
        heading, text = _parse(doc, body)
    except Exception:
        # A changed or unreadable source never becomes evidence.
        return []
    if doc.heading not in heading or doc.stamp not in (heading if doc.page else text):
        return []
    rows = []
    for part in doc.passages:
        if text.count(part.start) != 1:
            continue
        paragraph = text[text.index(part.start):][:560]
        endings = list(re.finditer(r'\.(?= |$)' if doc.page else '。', paragraph))
        if len(endings) < part.sentences:
            continue
        quotation = paragraph[:endings[part.sentences-1].end()]
        if len(quotation) > 550 or _text_digest(quotation) != part.sha:
            continue
        rows.append(dict(url=url, publisher=doc.publisher, title=doc.title, kind='原文摘录',
                         original_read=True, text=quotation, published_at=doc.published,
                         location=part.location, content_hash=sha256(body).hexdigest(), retrieved_at=now()))
    return rows


def verified(source, target):
    """Only dated direct reporting, not context, third-party accounts or uploads."""
    if not isinstance(source, dict) or not accepts_url(source.get('url')) or not isinstance(target, str):
        return False
    from joint_engine import digest
    from joint_search import _target
    from subject_scope import resolve_scope
    doc = _DOCS[source['url']]
    if not doc.evidence or source.get('joint_upload') or source.get('joint_archive'):
        return False
    scope = _target(target, '')
    if not scope or scope[1] or scope[2] or len(resolve_scope(target).get('subjects') or []) > 1:
        return False
    try:
        as_of = datetime.fromisoformat(source['retrieved_at']).astimezone(_CST).year
    except (TypeError, KeyError, ValueError, OverflowError):
        return False
    entry = collection(scope[0], target, as_of)
    s = source.get('excerpt')
    return bool(entry and doc in entry.documents and source.get('original_read') is True
                and source.get('kind') == '原文摘录' and isinstance(s, str) and s == source.get('text')
                and source.get('title') == doc.title and source.get('publisher') == doc.publisher
                and source.get('published_at') == doc.published
                and date.fromisoformat(doc.published) <= datetime.now(_CST).date()
                and re.fullmatch('[0-9a-f]{64}', str(source.get('original_hash')))
                and source.get('content_hash') == digest([doc.url, s])
                and any(p.event and p.sha == _text_digest(s) and p.location == source.get('location')
                        for p in doc.passages))


def lookup(entry, query, *, cached, request, limit):
    """Fetch in a fixed order independent of the query, then rank checked passages locally."""
    rows = []
    for doc in entry.documents:
        try:
            items = cached(('corporate', doc.url), lambda: extract(doc.url, request(_fetch, doc.url)))
        except ServiceError as exc:
            if exc.code.startswith(('usage_', 'free_', 'lookup_')):
                break
            continue
        for row in items:
            p = next(x for x in doc.passages if x.location == row['location'])
            rows.append((len(set(re.findall(p.topics, query))), doc, row, doc.evidence and p.event))
    if not any(item[3] for item in rows):
        return []
    ranked = sorted(rows, key=lambda x: (-x[0], not x[3]))
    first = next(x for x in ranked if x[3])
    # Always include a dated event, then the most relevant supplementary perspective.
    ordered = [first] + sorted((v for v in ranked if v is not first),
                              key=lambda x: (-x[0], x[1] == first[1]))
    return [dict(x[2]) for x in ordered[:limit]]
