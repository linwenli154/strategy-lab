"""Anonymous World Bank Documents & Reports search. A record is never evidence."""
from html import unescape
import re
from unicodedata import normalize
from urllib.parse import urlsplit

import joint_public_index as index
from joint_public_article import _pace
from providers import ServiceError
from reporting import public_text

_HOST = index._JSON_SOURCES["worldbank"][0]
_ORIGINS = frozenset(("documents1.worldbank.org", "documents.worldbank.org"))
_PAGE_SIZE = 20


def _results(raw):
    data = index.json_envelope(raw)
    if data is None or data.get("os", 0) != 0:
        return None
    total, documents = data.get("total"), data.get("documents")
    if type(total) is not int or total < 0 or type(documents) is not dict:
        return None
    rows = []
    for key, row in documents.items():
        if key == "facets" and type(row) is dict:
            continue
        if not re.fullmatch(r"D[0-9]+", key) or type(row) is not dict:
            return None
        rows.append(row)
    return rows if len(rows) == min(_PAGE_SIZE, total) else None


def lookup(query, *, timeout):
    if not index.valid_query(query):
        raise ServiceError("公开检索词不符合要求。", code="joint_search_term")
    params = dict(format="json", qterm=query, fl="docdt,display_title,pdfurl", rows=_PAGE_SIZE)
    return index.fetch_json("worldbank", params, timeout, _results, _pace)


def _candidate(row, name, terms):
    title, url = row.get("display_title"), row.get("pdfurl")
    if type(title) is not str or not index.accepts_url(url):
        return None
    parts = urlsplit(url)
    if (parts.hostname not in _ORIGINS or parts.query or not parts.path.startswith("/curated/")
            or not parts.path.lower().endswith(".pdf")):
        return None
    title = unescape(title).strip()
    visible = normalize("NFKC", title)
    if (not 3 <= len(title) <= 180 or index._UNSAFE.search(title) or index._UNSAFE.search(visible)
            or public_text(visible) != visible or not index._matches(index._text(title), name)):
        return None
    score = sum(index._matches(index._text(title), t) for t in terms)
    day = row.get("docdt")
    return score, dict(title=title, url=url, publisher=parts.hostname,
                       published=index._date(day if isinstance(day, str) else ""))


def parse(raw, name, terms):
    rows = _results(raw)
    if (not rows or type(name) is not str or not 2 <= len(name.strip()) <= 128
            or not isinstance(terms, (tuple, list, set, frozenset)) or len(terms) > 32):
        return []
    facets = {index._text(t) for t in terms if type(t) is str and 1 < len(t) <= 64}
    found = [r for row in rows if (r := _candidate(row, index._text(name), facets))]
    selected = {}
    for _, lead in sorted(found, key=lambda pair: pair[0], reverse=True):
        selected.setdefault(lead["url"], lead)
    return index.authorize(raw, list(selected.values())[:8], channel="worldbank")
