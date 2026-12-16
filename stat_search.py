"""Find national statistical publications without sending a query or a key.

Only fixed public indexes are read. The annual bulletin is a *candidate*
for its reporting year. The reader must still locate the keyword in its body.
"""
from datetime import date
from html.parser import HTMLParser
import re
from time import monotonic
from urllib.parse import urljoin

from official_transport import POSTAL_INDEX, postal_article
from providers import ServiceError

_ANNUAL = "https://www.stats.gov.cn/sj/tjgb/ndtjgb/"
_RECENT = "https://www.stats.gov.cn/sj/zxfb/"
_ARTICLE = re.compile(re.escape(_RECENT) + r"[0-9]{6}/t[0-9]{8}_[0-9]+\.html")
POSTAL_METRICS = {
    '快递': '快递业务量', '快递业务量': '快递业务量', '快递业务收入': '快递业务收入',
    '邮政行业业务收入': '邮政行业业务收入', '邮政行业寄递业务量': '邮政行业寄递业务量',
}

# A previously verified official directory entry is a discovery hint only.
# No values or extracts are cached here. A fresh article read still has to
# pass the title, publisher, date and national-scope checks in original_locator.
_POSTAL_LINKS = {
    2025: ('2026-05-22', 'https://www.spb.gov.cn/gjyzj/c100276/202605/ee4b41eb6db14e2ca8b5950626585fe0.shtml'),
}


def postal_reference(keyword, year):
    if keyword not in POSTAL_METRICS or year not in _POSTAL_LINKS:
        return None
    published, url = _POSTAL_LINKS[year]
    if postal_article(url):
        return dict(title=f'{year}年邮政行业发展统计公报', url=url, published_at=published,
                    publisher='国家邮政局', year=year, keyword=keyword)


class _Index(HTMLParser):
    """Use the date printed alongside the title, not a possibly older URL slug."""

    def __init__(self):
        super().__init__()
        self.entries = []
        self.href = None

    def handle_starttag(self, tag, attrs):
        if tag == "li":
            self.href, self.title, self.published, self.field = "", "", "", None
        elif self.href is not None:
            if tag == "a" and not self.href:
                attrs = dict(attrs)
                self.href = attrs.get("href") or ""
                self.title = attrs.get("title") or ""
                self.field = None if self.title else "title"
            elif tag == "span" and self.href and not self.field:
                self.field = "published"

    def handle_data(self, data):
        if self.href and self.field == "title":
            self.title += data
        elif self.href and self.field == "published":
            self.published += data

    def handle_endtag(self, tag):
        if self.href is None:
            return
        if tag == "li":
            self.entries.append((self.href, self.title.strip(), self.published.strip()))
            self.href = None
        # Postal bulletins nest a title paragraph and a date span in the same anchor.
        elif tag == "a" or (tag == "p" and self.field == "title") or (tag == "span" and self.field == "published"):
            self.field = None


def _candidates(index_url, body, keyword, year):
    parser = _Index()
    parser.feed(body.decode("utf-8"))
    for href, title, published in parser.entries:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", published):
            continue
        try:
            url = urljoin(index_url, href)
            published = date.fromisoformat(published)
        except ValueError:
            continue
        if index_url == POSTAL_INDEX:
            if (postal_article(url) and title == f"{year}年邮政行业发展统计公报"
                    and published.year > year):
                yield dict(title=title, url=url, published_at=published.isoformat(),
                           publisher="国家邮政局", year=year, keyword=keyword)
            continue
        if not _ARTICLE.fullmatch(url) or published.year < year:
            continue
        if index_url == _ANNUAL:
            if title != f"{year}年":
                continue
            title = f"中华人民共和国{year}年国民经济和社会发展统计公报"
        elif f"{year}年" not in title or keyword.casefold() not in title.casefold():
            continue
        yield dict(title=title[:250], url=url, published_at=published.isoformat(),
                   publisher="国家统计局", year=year, keyword=keyword)


def search_statistics(keyword, year, *, transport=None, timeout=10, publisher=None):
    """Look up a year in the national bulletin index and recent releases."""
    if not isinstance(keyword, str) or not re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9]{2,28}", keyword.strip()):
        raise ServiceError("请输入简短的统计关键词。")
    if type(year) is not int or not 1900 <= year <= 2099:
        raise ServiceError("请输入四位统计年度。")
    if publisher not in (None, '国家统计局', '国家邮政局') or (publisher == '国家邮政局'
            and keyword.strip() not in POSTAL_METRICS):
        raise ServiceError("该指标无法在指定的公开统计目录中核对。")
    if transport is None:
        from official_transport import official_request
        transport = official_request

    deadline = monotonic() + min(timeout, 20)
    found, failed = {}, False
    postal = keyword.strip() in POSTAL_METRICS and publisher != '国家统计局'
    indexes = (POSTAL_INDEX,) if postal else ()
    if publisher != '国家邮政局':
        indexes += (_ANNUAL, _RECENT)
    for index_url in indexes:
        # Reserve room for both article reads within the per-search HTTP budget.
        if postal and index_url == _RECENT and any(r['publisher'] == '国家统计局' for r in found.values()):
            break
        remaining = deadline - monotonic()
        if remaining <= 0:
            failed = True
            break
        try:
            # Keep part of the shared discovery deadline for the NBS fallback.
            timeout_left = min(remaining, timeout / 2) if index_url == POSTAL_INDEX and not publisher else remaining
            body, _, final = transport(index_url, timeout=timeout_left, max_bytes=600_000)
            if final != index_url or len(body) > 600_000:
                raise ServiceError("统计目录地址或大小异常。")
            for candidate in _candidates(index_url, body, keyword.strip(), year):
                found.setdefault(candidate["url"], candidate)
        except ServiceError as exc:
            if exc.code.startswith(("usage_", "free_", "lookup_")):
                raise
            failed = True
        except (OSError, UnicodeError):
            failed = True
    if postal and not any(r['publisher'] == '国家邮政局' for r in found.values()):
        hint = postal_reference(keyword.strip(), year)
        if hint:
            found[hint['url']] = hint
    if not found and failed:
        raise ServiceError((publisher or ('统计' if postal else '国家统计局')) + "目录暂时无法完整读取，请稍后补查。")
    return sorted(found.values(), key=lambda row: (row['publisher'] == '国家邮政局', row["published_at"]),
                  reverse=True)[:5]
