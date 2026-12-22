"""Small, typed World Bank WDI context lookup. Country and series are closed vocabularies."""

from datetime import date
from decimal import Decimal
from hashlib import sha256
import http.client
import json
import re
import ssl
from urllib.parse import urlencode

from official_transport import _OfficialDeadline
from providers import ServiceError, _DeadlineHTTPSConnection, _read_bounded, now

# Never replace an explicitly foreign market with Chinese national statistics.
_REGIONS = {
    "澳大利亚": "AUS",
    "澳洲": "AUS",
    "新西兰": "NZL",
    "英国": "GBR",
    "美国": "USA",
    "日本": "JPN",
    "新加坡": "SGP",
    "越南": "VNM",
    "马来西亚": "MYS",
    "印度尼西亚": "IDN",
    "印尼": "IDN",
    "德国": "DEU",
    "加拿大": "CAN",
    "意大利": "ITA",
    "法国": "FRA",
    "韩国": "KOR",
    "西班牙": "ESP",
    "印度": "IND",
    "巴西": "BRA",
    "墨西哥": "MEX",
    "泰国": "THA",
    "南非": "ZAF",
    "欧盟": "EUU",
    "全球": "WLD",
    "世界": "WLD",
}
_CONTEXT = re.compile(
    r"^(?:海外|境外|国际|国外|东南亚|欧洲|北美|亚太|拉美|非洲|南美|中东|"
    r"俄罗斯|阿联酋|沙特|菲律宾|柬埔寨|新加坡|土耳其|巴基斯坦|波兰|瑞士|荷兰|"
    r"香港|澳门|台湾|港澳|北京|深圳|广州|上海|重庆|天津|全国以外|华东|华南|"
    r"[\u3400-\u9fff]{2,6}(?:自治区|特别行政区|省|(?<!上)市(?=.{2,})))"
)
_SERIES = (
    ("风电|新能源|储能|光伏|太阳能|可再生能源|电力|发电", "EG.ELC.RNEW.ZS", "可再生能源发电占总发电量", "%"),
    ("制造业?|汽车|半导体|电子|工业机器人|家电|家居|机械", "NV.IND.MANF.CD", "制造业增加值", "现价美元"),
    ("农业|农林牧渔", "NV.AGR.TOTL.CD", "农林渔业增加值", "现价美元"),
    ("服务业", "NV.SRV.TOTL.CD", "服务业增加值", "现价美元"),
    ("出口|外贸", "NE.EXP.GNFS.CD", "货物和服务出口额", "现价美元"),
    ("进口", "NE.IMP.GNFS.CD", "货物和服务进口额", "现价美元"),
    ("互联网|电子商务|电商", "IT.NET.USER.ZS", "互联网用户占总人口", "%"),
)
_HOST = "api.worldbank.org"


def regional(name):
    return name.startswith(tuple(_REGIONS)) or bool(_CONTEXT.match(name))


def select(name):
    for region, code in _REGIONS.items():
        if name.startswith(region):
            sector = name[len(region) :].removeprefix("的")
            for pattern, indicator, label, unit in _SERIES:
                if re.fullmatch(r"[\u3400-\u9fff]{2,20}", sector) and re.search(pattern, sector):
                    return region, code, indicator, label, unit
    return None


def _url(code, series, year):
    query = urlencode({"date": f"{year - 4}:{year}", "format": "json"})
    return f"https://{_HOST}/v2/country/{code}/indicator/{series}?{query}"


def accepts_url(url):
    m = re.fullmatch(
        r"https://api\.worldbank\.org/v2/country/([A-Z]{3})/indicator/([A-Z.]+)\?date=\d{4}%3A(20\d\d)&format=json",
        url or "",
    )
    return bool(
        m
        and m[1] in _REGIONS.values()
        and any(m[2] == s[1] for s in _SERIES)
        and url == _url(m[1], m[2], int(m[3]))
    )


def _fetch(url, *, timeout):
    if not accepts_url(url):
        raise ServiceError("不支持该统计资料地址。", code="official_url")
    budget = _OfficialDeadline(min(timeout, 8))
    conn = None
    try:
        conn = _DeadlineHTTPSConnection(_HOST, budget=budget, context=ssl.create_default_context())
        conn.request(
            "GET",
            url.split(_HOST, 1)[1],
            headers={"User-Agent": "StrategyLab/3.0 public research", "Accept-Encoding": "identity"},
        )
        with conn.getresponse() as res:
            if res.status != 200 or (res.length or 0) > 65000:
                raise ServiceError("世界银行指标未取得。", code="official_http", http_status=res.status)
            raw = _read_bounded(res, budget, 65000)
            if res.length not in (None, 0):
                raise ServiceError("世界银行指标响应不完整。", code="official_incomplete")
            return raw
    except (http.client.HTTPException, OSError):
        raise ServiceError("世界银行指标暂不可用。", code="network_error") from None
    finally:
        if conn:
            conn.close()
        budget.close()


def lookup(name, year, *, request):
    choice = select(name)
    if not choice or type(year) is not int or not 2000 <= year <= date.today().year:
        return []
    region, code, series, label, unit = choice
    url = _url(code, series, year)
    raw = request(_fetch, url)
    try:
        meta, rows = json.loads(raw, parse_float=Decimal)
        if (
            not isinstance(rows, list)
            or not 1 <= len(rows) <= 5
            or meta["pages"] != 1
            or meta["total"] != len(rows)
            or str(meta["sourceid"]) != "2"
        ):
            return []
        pub = date.fromisoformat(meta["lastupdated"])
        if pub > date.today():
            return []
        values = {}
        for row in rows:
            period = int(row["date"])
            if (
                str(period) != row["date"]
                or not year - 4 <= period <= year
                or period in values
                or row["indicator"]["id"] != series
                or row["countryiso3code"] != code
                or row.get("obs_status")
                or row.get("unit")
            ):
                return []
            v = row["value"]
            if v is not None and (
                type(v) not in (int, Decimal)
                or not re.fullmatch(r"\d{1,21}(?:\.\d{1,24})?", str(v))
                or period > pub.year
                or unit == "%"
                and v > 100
            ):
                return []
            values[period] = v
    except (KeyError, AttributeError, ValueError, TypeError, RecursionError, OverflowError):
        return []
    data = [(t, v) for t, v in sorted(values.items(), reverse=True) if v is not None][:2]
    if not data:
        return []
    stamp = "" if data[0][0] == year else f"{year} 年本次未取得数值。仅列历史背景。"
    text = "、".join(f"{t} 年 {v:,}{unit}" for t, v in data)
    return [
        dict(
            title=f"世界银行 WDI · {region} · {label}",
            publisher="世界银行",
            url=url,
            kind="原文摘录",
            original_read=True,
            page=None,
            published=pub.isoformat(),
            location=f"WDI 序列 {series} · {code} · 数据库更新 {pub}",
            text=f"{stamp}{region}{label}，{text}。宏观背景指标，不代表细分市场规模、需求或销量。",
            content_hash=sha256(raw).hexdigest(),
            retrieved_at=now(),
        )
    ]
