"""Europe PMC open-access directory for public research. No article text here.

Only a validated result identifier can point at the fixed original site. A
selected article must still pass the independent HTTPS and evidence checks.
"""
from html import unescape
import re
from unicodedata import normalize

import joint_public_index as index
from joint_public_article import _pace
from providers import ServiceError
from reporting import public_text

_HOST = index._JSON_SOURCES["scholar"][0]
_ORIGIN = "pmc.ncbi.nlm.nih.gov"
_PAGE_SIZE = 25
_MAX_BYTES = 384_000


def search_expression(query):
    """Pass vetted terms literally, including any words resembling operators."""
    if not index.valid_query(query) or '"' in query or "\\" in query:
        raise ServiceError("公开检索词不符合要求。", code="joint_search_term")
    return "OPEN_ACCESS:Y AND " + " AND ".join(f'"{term}"' for term in query.split())


def _results(raw, expression=None):
    data = index.json_envelope(raw)
    if data is None:
        return None
    if expression is not None:
        request = data.get("request")
        if (type(request) is not dict or request.get("queryString") != expression
                or request.get("resultType", "lite") != "lite"):
            return None
    count = data.get("hitCount")
    result = data.get("resultList")
    if type(count) is not int or count < 0 or type(result) is not dict:
        return None
    rows = result.get("result", [] if count == 0 else None)
    if (type(rows) is not list or len(rows) != min(count, _PAGE_SIZE)
            or any(type(row) is not dict for row in rows)):
        return None
    return rows


def lookup(query, *, timeout):
    """One bounded anonymous GET. The caller controls dispatch and metering."""
    expression = search_expression(query)
    params = dict(query=expression, format="json", resultType="lite", pageSize=_PAGE_SIZE)
    return index.fetch_json("scholar", params, timeout, lambda raw: _results(raw, expression), _pace)


def _candidate(row, name, terms):
    # Never follow an arbitrary URL or DOI from a search record.
    pmcid = row.get("pmcid")
    if (row.get("isOpenAccess") != "Y" or row.get("inPMC") != "Y"
            or row.get("source") not in ("MED", "PMC") or row.get("isRetracted", "N") != "N"
            or "retract" in str(row.get("pubType", "")).casefold()
            or type(pmcid) is not str or not re.fullmatch("PMC[1-9][0-9]{0,9}", pmcid)):
        return None
    url = f"https://{_ORIGIN}/articles/{pmcid}/"
    title = row.get("title")
    if type(title) is not str or len(title) > 1024 or not index.accepts_url(url):
        return None
    title = unescape(title).strip()
    visible = normalize("NFKC", title)
    if (not 3 <= len(title) <= 180 or not title.isprintable()
            or index._UNSAFE.search(title) or index._UNSAFE.search(visible)
            or public_text(visible) != visible):
        return None
    heading = index._text(title)
    if not index._matches(heading, name):
        return None
    stamp = row.get("firstPublicationDate")
    published = index._date(stamp) if type(stamp) is str else "日期待核"
    score = sum(index._matches(heading, term) for term in terms)
    return score, dict(title=title, url=url, publisher=_ORIGIN, published=published)


def parse(raw, name, terms):
    """Return ranked metadata only. Replayed bytes cannot grant permission."""
    rows = _results(raw)
    if not rows or type(name) is not str or not 2 <= len(name.strip()) <= 128:
        return []
    if isinstance(terms, str):
        terms = terms.split()
    if not isinstance(terms, (list, tuple, set, frozenset)) or len(terms) > 32:
        return []
    terms = {index._text(t) for t in terms if type(t) is str and 1 < len(t) <= 64}
    name = index._text(name)
    ranked = [item for row in rows if (item := _candidate(row, name, terms))]
    leads, titles, urls = [], set(), set()
    for _, lead in sorted(ranked, key=lambda item: item[0], reverse=True):
        heading = index._text(lead["title"])
        if heading in titles or lead["url"] in urls:
            continue
        leads.append(lead)
        titles.add(heading)
        urls.add(lead["url"])
        if len(leads) == 8:
            break
    return index.authorize(raw, leads, channel="scholar")
