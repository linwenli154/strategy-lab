"""Discover annual-report candidates from the public CNInfo announcement index.

The index is used for discovery only. A candidate is not a read original.
Only a dedicated stock abbreviation or code and a publication window leave
the application. No free-text question, model output or document is submitted.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
import re
import unicodedata
from urllib.parse import urlencode

from official_transport import STOCK_DIRECTORY, official_request
from filing_directory import FILINGS
from providers import ServiceError


_INDEX = "https://www.cninfo.com.cn/new/hisAnnouncement/query"
_CST = timezone(timedelta(hours=8))
_CODE = re.compile(r"[0-9]{6}")
_NAME = re.compile(r"\*?[A-Za-z0-9\u3400-\u9fff·-]{2,12}")
_FILE = re.compile(r"finalpage/([0-9]{4}-[0-9]{2}-[0-9]{2})/([0-9]{8,16})\.PDF")
_VERSION = r"(?:\((?:更正后?|修订(?:版|稿|后)?|更新(?:版|后)?|补充后)\))?"


def _compact(value):
    if not isinstance(value, str) or len(value) > 160:
        return ""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value))


def normalize_issuer(value):
    """Validate a stock abbreviation or code before contacting the index."""
    name = _compact(value)
    if _CODE.fullmatch(name):
        return name
    if (_NAME.fullmatch(name) and re.search(r"[\u3400-\u9fff]", name)
            and not re.search(r"请问|年报|年度报告|研究|分析|情况|如何|为什么|多少|20[0-9]{2}年", name)):
        return name
    raise ServiceError("请只填写证券简称或六位股票代码，例如美的集团或 000333。")


def _plain(value):
    return re.sub(r"</?em>", "", _compact(value), flags=re.I)


def _candidate(row, issuer, year, end, *, interim=False):
    if not isinstance(row, dict):
        return None
    name = _plain(row.get("secName"))
    code = row.get("secCode")
    if (not isinstance(code, str) or not _CODE.fullmatch(code)
            or not _NAME.fullmatch(name) or issuer != (code if _CODE.fullmatch(issuer) else name)):
        return None
    title = _plain(row.get("announcementTitle"))
    # SSE titles often repeat the listed issuer, Shenzhen titles often do not.
    prefix = rf"(?:{re.escape(name)}(?:股份有限公司)?[:：-]?)?"
    annual = rf"{year}年年?度报告(?:全文|_?(?P<summary>摘要))?"
    if interim:
        annual = rf"{year}年半年度报告(?:全文)?"
    match = re.fullmatch(prefix + rf"(?P<report>{annual}{_VERSION})", title)
    if not match:
        return None
    path = row.get("adjunctUrl")
    link = _FILE.fullmatch(path) if isinstance(path, str) else None
    stamp = row.get("announcementTime")
    if (not link or row.get("adjunctType", "PDF") != "PDF"
            or str(row.get("announcementId")) != link[2]
            or type(stamp) is not int or not 0 < stamp < 10**13):
        return None
    published = datetime.fromtimestamp(stamp / 1000, _CST).date()
    period_ok = date(year, 7, 1) <= published <= date(year, 12, 31) if interim else year < published.year
    if not (period_ok and published <= end and link[1] == published.isoformat()):
        return None
    return {
        "title": f"{name} {match['report']}",
        "issuer": name, "code": code, "year": year,
        "summary": not interim and bool(match["summary"]), "publisher": "巨潮资讯网",
        "published_at": published.isoformat(), "url": "https://static.cninfo.com.cn/" + path,
    }


def search_by_listing(issuer, year, *, transport=None, timeout=10):
    """Resolve a unique exchange listing on an empty full-text result.

    A spaced abbreviation can be absent from full-text hits. Require the
    exchange directory and the announcement to agree on both name and code.
    The caller meters both requests separately against the original deadline.
    """
    issuer = normalize_issuer(issuer)
    if type(year) is not int or not 1990 <= year < datetime.now(_CST).year:
        raise ServiceError("请选择已结束的会计年度。")
    # Some issuers have spaces in announcements but not in the stock directory.
    # Use a verified organisation ID when available. This saves a large directory
    # download; the live search still takes precedence over historical pointers.
    known = [(key, values) for key, values in FILINGS.items()
             if key[3] == year and issuer in key[:2]]
    if len(known) == 1:
        (code, name, org, _), files = known[0]
        matches = _lookup_listing(code, name, org, year, transport, timeout)
        if matches:
            return matches
        # A missing index hit cannot establish that there is no annual report.
        # Only suggest exact previously located filings. Callers must download
        # and verify the original again. Never bypass HTTP errors or denials.
        records = []
        for day, number, title, digest in files:
            row = _candidate(dict(secName=name, secCode=code, announcementId=number,
                    announcementTitle=title, adjunctUrl=f"finalpage/{day}/{number}.PDF",
                    announcementTime=int(datetime.fromisoformat(day).replace(tzinfo=_CST).timestamp()*1000)),
                    issuer, year, datetime.now(_CST).date())
            if row and re.fullmatch('[a-f0-9]{64}', digest):
                records.append(dict(row, expected_sha256=digest))
        return records
    listing = _stock_directory(transport, timeout)
    candidates = [x for x in listing if isinstance(x, dict) and x.get("category") == "A股"
                  and issuer == (x.get("code") if _CODE.fullmatch(issuer) else _compact(x.get("zwjc")))]
    if len(candidates) != 1:
        return []
    selected = _listing_fields(candidates[0])
    if not selected:
        return []
    return _lookup_listing(*selected, year, transport, timeout)


def _stock_directory(transport, timeout):
    raw, _, final = (transport or official_request)(STOCK_DIRECTORY, timeout=timeout, max_bytes=2_000_000)
    if final != STOCK_DIRECTORY:
        raise ServiceError("证券目录地址发生变化。")
    try:
        listing = json.loads(raw).get("stockList")
    except (AttributeError, ValueError, RecursionError):
        listing = None
    if not isinstance(listing, list) or len(listing) > 30000:
        raise ServiceError("证券目录不可用。")
    return listing


def _listing_fields(row):
    name, code, org = _compact(row.get("zwjc")), row.get("code"), row.get("orgId")
    if (not _NAME.fullmatch(name) or not isinstance(code, str) or not _CODE.fullmatch(code)
            or not isinstance(org, str) or not re.fullmatch("[A-Za-z0-9]{4,32}", org)):
        return None
    return code, name, org


def legal_listing(legal, *, transport, timeout):
    """Select a directory lead only. A label never establishes document ownership.

    The directory request carries no user input. Do not create abbreviations
    from fragments or province lists. A supplied full field must agree exactly.
    """
    from subject_labels import full_company_name
    if not legal or full_company_name(legal) != legal or not legal.endswith("股份有限公司"):
        return None
    stem = legal.removesuffix("股份有限公司")
    exact, same_stem, embedded = [], [], []
    for item in _stock_directory(transport, timeout):
        if not isinstance(item, dict) or item.get("category") != "A股":
            continue
        short = _compact(item.get("zwjc"))
        # Some catalogs carry only the short form. Match the entire
        # trading name literally for discovery, never for citation.
        if item.get("zwqc") not in (None, ""):
            if _compact(item.get("zwqc")) == legal:
                exact.append(_listing_fields(item))
        elif short == stem:
            same_stem.append(_listing_fields(item))
        elif len(short) >= 3 and short in stem:
            embedded.append(_listing_fields(item))
    matches = exact or same_stem or embedded
    if len(matches) > 1:
        raise ServiceError("多条证券记录可能对应此全称，请确认主体与代码。", code="issuer_mismatch")
    return matches[0] if matches else None


def listing_reports(listing, year, *, transport, timeout):
    """Only a complete, single-issuer result can advance a provisional lookup."""
    code, name, org = listing
    return _reports(code, year, transport=transport, timeout=timeout, listing=code + "," + org,
                    strict_name=name)


def _lookup_listing(code, name, org, year, transport, timeout):
    matches = _reports(code, year, transport=transport, timeout=timeout, listing=code + "," + org)
    if any(m["issuer"] != name or m["code"] != code for m in matches):
        raise ServiceError("公告与证券目录中的简称及代码不一致。", code="issuer_mismatch")
    return matches


def search_reports(issuer, year, *, transport=None, timeout=10):
    rows = _reports(issuer, year, transport=transport, timeout=timeout)
    # Plain directory clients have a smaller request budget. They can retry
    # an exact known listing without first fetching the whole stock directory.
    if not rows and sum(k[3] == year and normalize_issuer(issuer) in k[:2] for k in FILINGS) == 1:
        return search_by_listing(issuer, year, transport=transport, timeout=timeout)
    return rows


def search_interim(issuer, year, *, transport=None, timeout=10):
    """A separate index for H1. Never fall back to a previous year's numbers."""
    issuer = normalize_issuer(issuer)
    today = datetime.now(_CST).date()
    if type(year) is not int or not 1990 <= year <= today.year or today < date(year, 7, 1):
        return []
    known = {k[:3] for k in FILINGS if issuer in k[:2]}
    if len(known) == 1:
        code, name, org = known.pop()
        rows = _reports(code, year, transport=transport, timeout=timeout, listing=code+","+org, interim=True)
        return [r for r in rows if r["code"] == code and r["issuer"] == name]
    return _reports(issuer, year, transport=transport, timeout=timeout, interim=True)


def _reports(issuer, year, *, transport, timeout, listing="", interim=False, strict_name=None):
    """Return matching full reports and summaries in preference order.

    One bounded index call per search. Do not silently use similarly named
    issuers, a different reporting year or an obsolete pre-correction version.
    """
    issuer = normalize_issuer(issuer)
    today = datetime.now(_CST).date()
    if type(year) is not int or not 1990 <= year < today.year + int(interim):
        raise ServiceError("请选择已结束的会计年度。")
    start = date(year, 7, 1) if interim else date(year+1, 1, 1)
    end = min(today, date(start.year, 12, 31))
    payload = urlencode({
        "pageNum": 1, "pageSize": 30, "column": "szse", "tabName": "fulltext",
        "plate": "", "stock": listing, "searchkey": "" if listing else issuer, "secid": "",
        "category": "category_bndbg_szsh;" if interim else "category_ndbg_szsh;", "trade": "",
        "seDate": f"{start.isoformat()}~{end.isoformat()}",
        "sortName": "", "sortType": "", "isHLtitle": "true",
    }).encode("ascii")
    body, _, final = (transport or official_request)(
        _INDEX, data=payload, timeout=timeout, max_bytes=1_000_000)
    if final != _INDEX:
        raise ServiceError("公告查询地址已变化，请稍后补查。")
    try:
        result = json.loads(body)
    except (ValueError, RecursionError):
        result = None
    if not isinstance(result, dict) or not isinstance(result.get("announcements"), list):
        if (isinstance(result, dict) and str(result.get("totalAnnouncement")) == "0"
                and not result.get("hasMore") and result.get("announcements") is None):
            return []
        if strict_name is not None and isinstance(result, dict):
            raise ServiceError("无法确认当期目录是否完整。", code="issuer_mismatch")
        raise ServiceError("无法读取公告索引，请稍后补查。")
    if strict_name is not None:
        rows = result["announcements"]
        total = result.get("totalAnnouncement", len(rows))
        if (result.get("hasMore") or not str(total).isdecimal() or str(total) != str(len(rows))
                or len(rows) > 30 or any(not isinstance(r, dict) or r.get("secCode") != issuer
                    or _plain(r.get("secName")) != strict_name for r in rows)):
            raise ServiceError("公告目录不完整或与所选证券不一致。", code="issuer_mismatch")
    candidates = [item for row in result["announcements"][:30]
                  if (item := _candidate(row, issuer, year, end, interim=interim))]
    if strict_name is not None and result["announcements"]:
        if not candidates or any(
                re.search('更正|修订|更新|补充', _plain(r.get('announcementTitle')))
                and not _candidate(r, issuer, year, end, interim=interim) for r in result["announcements"]):
            raise ServiceError("未能核对当期公告，不能改用旧报告。", code="issuer_mismatch")
    if len({item["code"] for item in candidates}) > 1:
        raise ServiceError("该简称指向多只股票，请改用六位股票代码。")
    by_url = {}
    for item in candidates:
        if by_url.setdefault(item["url"], item) != item:
            raise ServiceError("同一公告出现不同的索引信息，请稍后补查。")
    latest = []
    for summary in (False, True):
        versions = [item for item in by_url.values() if item["summary"] == summary]
        if versions:
            latest.append(max(versions, key=lambda x: (x["published_at"], "(" in x["title"], x["url"])))
    return latest
