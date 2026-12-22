"""SEC EDGAR public XBRL disclosures. Resolve the issuer locally, send only its CIK.

Only an annual 10-K filing's own duration facts are eligible. These are the
issuer's disclosures, not a second independent opinion or a calendar-year series.
See https://www.sec.gov/search-filings/edgar-application-programming-interfaces
and https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data
"""
from datetime import date
from hashlib import sha256
import http.client
import json
import re
import ssl
from threading import Lock
from time import monotonic, sleep
from urllib.parse import urlsplit

from official_transport import _OfficialDeadline
from providers import ServiceError, _DeadlineHTTPSConnection, _read_bounded, now


_DIRECTORY = 'https://www.sec.gov/files/company_tickers.json'
_BASE = 'https://data.sec.gov/api/xbrl/companyfacts/'
_USER_AGENT = 'StrategyLab/3.0 contact https://github.com/linwenli154/strategy-lab'
_SYMBOL = re.compile(r'[A-Z]{1,5}(?:-[A-Z]{1,2})?')
_NAME = re.compile(r'(?=.*[A-Za-z])[A-Za-z0-9][A-Za-z0-9 .,&\'-]{1,62}')
_BLOCK = re.compile(r'(?i)\b(?:bearer|ignore|instructions?|password|localhost|token|secret|system)\b|sk-|\d{7,}')
_THROTTLE = Lock()
_next_allowed = 0.0

_METRICS = {
    'RevenueFromContractWithCustomerExcludingAssessedTax': '客户合同收入（不含代征税）',
    'Revenues': '收入',
    'SalesRevenueNet': '销售净额',
    'NetIncomeLoss': '净利润或亏损',
    'NetCashProvidedByUsedInOperatingActivities': '经营活动现金流量净额',
}


def accepts_url(url):
    """Only a report dataset is a citation. The index is not evidence."""
    return (isinstance(url, str) and url.startswith(_BASE)
            and bool(re.fullmatch(r'CIK(?!0000000000)[0-9]{10}\.json', url[len(_BASE):])))


def _parts(name):
    if not isinstance(name, str) or len(name) > 80 or _BLOCK.search(name):
        return None
    name = name.replace('（', '(').replace('）', ')').strip(' ')
    if pair := re.fullmatch(r'(.+?) *\(([A-Z-]{1,8})\)', name):
        return pair.groups() if _NAME.fullmatch(pair[1]) and _SYMBOL.fullmatch(pair[2]) else None
    if _NAME.fullmatch(name) or _SYMBOL.fullmatch(name):
        return name, ''
    return None


def candidate(name):
    return _parts(name) is not None


def _norm(value):
    return ' '.join(re.sub(r'[.,]', ' ', value.upper()).split())


def _resolve(index, parts):
    # Match only an exact symbol, an exact name or an unambiguous legal stem.
    # Preserve conflicts between a symbol and another issuer's name.
    requested, symbol = parts
    target = _norm(requested)
    found = {}
    exact_symbols = set()
    symbol_only = not symbol and _SYMBOL.fullmatch(requested)
    if not isinstance(index, dict):
        return None
    for row in index.values():
        if not isinstance(row, dict):
            continue
        title, ticker, cik = row.get('title'), row.get('ticker'), row.get('cik_str')
        if (not isinstance(ticker, str) or not _SYMBOL.fullmatch(ticker)
                or type(cik) is not int or not 0 < cik < 10**10):
            continue
        if ticker == (symbol or requested):
            exact_symbols.add(cik)
        if not isinstance(title, str) or not _NAME.fullmatch(title) or _BLOCK.search(title):
            continue
        official = _norm(title)
        stem = re.sub(r' (?:INC|INCORPORATED|CORP|CORPORATION|LTD|LIMITED|PLC)$', '', official)
        if symbol and symbol != ticker:
            continue
        if target in (official, stem) or (not symbol and requested == ticker):
            found[cik] = title
    # Bare upper-case symbols must actually exist, even if e.g. XYZ also
    # matches the stem of XYZ Inc. For collisions require both name and code.
    if (symbol_only or symbol) and set(found) != exact_symbols:
        return None
    return next(iter(found.items())) if len(found) == 1 else None


def _pace(budget):
    """Stay below the SEC's 10/s maximum across concurrent local workers."""
    global _next_allowed
    with _THROTTLE:
        wait = _next_allowed - monotonic()
        if wait >= budget.remaining():
            raise ServiceError('SEC 访问冷却中。', code='official_cooldown')
        _next_allowed = max(_next_allowed, monotonic()) + .25
    if wait > 0:
        sleep(wait)
    budget.remaining()


def _get(url, *, timeout):
    global _next_allowed
    if url != _DIRECTORY and not accepts_url(url):
        raise ServiceError('仅支持 SEC 证券目录和报告数据。', code='official_url')
    dest = urlsplit(url)
    cap = 2_500_000 if url == _DIRECTORY else 12_000_000
    budget = _OfficialDeadline(min(timeout, 8))
    conn = None
    try:
        _pace(budget)
        conn = _DeadlineHTTPSConnection(dest.hostname, budget=budget, context=ssl.create_default_context())
        conn.request('GET', dest.path, headers={'User-Agent': _USER_AGENT, 'Accept': 'application/json',
                                                'Accept-Encoding': 'identity'})
        with conn.getresponse() as response:
            if response.status in (403, 429):
                with _THROTTLE:
                    delay = response.getheader('Retry-After') or ''
                    seconds = int(delay) if re.fullmatch('[0-9]{1,6}', delay) else 600
                    _next_allowed = max(_next_allowed, monotonic() + max(600, seconds))
            if response.status != 200:
                raise ServiceError('SEC 原始资料暂不可用。', code='official_http', http_status=response.status)
            if response.length is not None and response.length > cap:
                raise ServiceError('SEC 数据超出读取上限。', code='official_size')
            body = _read_bounded(response, budget, cap)
            if response.length not in (0, None):
                raise ServiceError('SEC 数据不完整。', code='official_incomplete')
            return body
    except (OSError, http.client.HTTPException):
        budget.remaining()
        raise ServiceError('SEC 服务暂不可达。', code='network_error') from None
    finally:
        if conn:
            conn.close()
        budget.close()


def _date(value):
    if isinstance(value, str) and re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    return None


def _dict(value):
    return value if isinstance(value, dict) else {}


def _annual(data, year):
    # A 10-K reports several comparative years with the SAME fy and fp.
    # Match the fiscal period, accession and filing date across all measures.
    tags = _dict(_dict(data.get('facts')).get('us-gaap'))
    periods = {}
    for tag in _METRICS:
        rows = _dict(_dict(tags.get(tag)).get('units')).get('USD')
        if not isinstance(rows, list):
            continue
        for row in rows:
            if (not isinstance(row, dict) or row.get('fy') != year or row.get('fp') != 'FY'
                    or row.get('form') not in ('10-K', '10-K/A')):
                continue
            start, end, filed = (_date(row.get(k)) for k in ('start', 'end', 'filed'))
            if not (start and end and filed and end.year == year and 360 <= (end-start).days <= 371
                    and 0 <= (filed-end).days <= 366 and filed <= date.today()):
                continue
            value, accession = row.get('val'), row.get('accn')
            if (row['form'] != '10-K' or type(value) is not int or abs(value) >= 10**17
                    or not isinstance(accession, str)
                    or not re.fullmatch(r'[0-9]{10}-[0-9]{2}-[0-9]{6}', accession)):
                return None
            metrics = periods.setdefault((start, end, filed, accession), {})
            if metrics.setdefault(tag, value) != value:
                return None
    return next(iter(periods.items())) if len(periods) == 1 else None


def lookup(name, year, *, request, limit=2):
    """At most two metered requests and one excerpt. No alternate issuer on failure."""
    parts = _parts(name)
    if (not parts or type(year) is not int or not 2009 <= year <= date.today().year
            or type(limit) is not int or limit < 1):
        return []
    try:
        issuer = _resolve(json.loads(request(_get, _DIRECTORY)), parts)
        if not issuer:
            return []
        cik, title = issuer
        url = f'{_BASE}CIK{cik:010d}.json'
        body = request(_get, url)
        data = _dict(json.loads(body))
    except (json.JSONDecodeError, UnicodeError, RecursionError):
        return []
    if (type(data.get('cik')) is not int or data['cik'] != cik
            or not isinstance(data.get('entityName'), str) or _norm(data['entityName']) != _norm(title)):
        return []
    selected = _annual(data, year)
    if not selected:
        return []
    (start, end, filed, accession), metrics = selected
    text = f'{title} · {year} 财年（{start} 至 {end}）10-K，US GAAP，单位为美元 USD。'
    text += '；'.join(f'{_METRICS[tag]}（{tag}）{value:,}' for tag, value in metrics.items()) + '。'
    if len(text) > 550:
        return []
    return [dict(title=f'{title} · {year} 财年 10-K 披露', url=url, text=text,
                 kind='原文摘录', original_read=True, published=filed.isoformat(),
                 publisher='美国证券交易委员会（SEC）', page=None,
                 location=f'facts.us-gaap · units.USD · accn {accession}',
                 content_hash=sha256(body).hexdigest(), retrieved_at=now())]
