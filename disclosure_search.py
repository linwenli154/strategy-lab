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

from official_transport import official_request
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


def _candidate(row, issuer, year, end):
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
    if not (year < published.year and published <= end and link[1] == published.isoformat()):
        return None
    return {
        "title": f"{name} {match['report']}",
        "issuer": name, "code": code, "year": year,
        "summary": bool(match["summary"]), "publisher": "巨潮资讯网",
        "published_at": published.isoformat(), "url": "https://static.cninfo.com.cn/" + path,
    }


def search_reports(issuer, year, *, transport=None, timeout=10):
    """Return matching full reports and summaries in preference order.

    One bounded index call per search. Do not silently use similarly named
    issuers, a different reporting year or an obsolete pre-correction version.
    """
    issuer = normalize_issuer(issuer)
    today = datetime.now(_CST).date()
    if type(year) is not int or not 1990 <= year < today.year:
        raise ServiceError("请选择已结束的会计年度。")
    end = min(today, date(year + 1, 12, 31))
    payload = urlencode({
        "pageNum": 1, "pageSize": 30, "column": "szse", "tabName": "fulltext",
        "plate": "", "stock": "", "searchkey": issuer, "secid": "",
        "category": "category_ndbg_szsh;", "trade": "",
        "seDate": f"{year + 1}-01-01~{end.isoformat()}",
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
        if isinstance(result, dict) and result.get("totalAnnouncement") == 0:
            return []
        raise ServiceError("无法读取公告索引，请稍后补查。")
    candidates = [item for row in result["announcements"][:30]
                  if (item := _candidate(row, issuer, year, end))]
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
