"""Small fixed public archive client. Never handles arbitrary links or credentials."""
import http.client
from ipaddress import ip_address, ip_network
import os
import re
import ssl
from urllib.parse import urlsplit

from providers import ServiceError, _DeadlineHTTPSConnection, _RequestDeadline, _read_bounded


STOCK_DIRECTORY = 'https://www.cninfo.com.cn/new/data/szse_stock.json'
_QUERY = 'https://www.cninfo.com.cn/new/hisAnnouncement/query'
_PDF = r'https://static\.cninfo\.com\.cn/finalpage/[0-9]{4}-[0-9]{2}-[0-9]{2}/[0-9]{1,20}\.(?:PDF|pdf)'
_STATS = r'https://www\.stats\.gov\.cn/sj/(?:tjgb/ndtjgb/|zxfb/(?:[0-9]{6}/t[0-9]{8}_[0-9]+\.html)?)'
POSTAL_INDEX = 'https://www.spb.gov.cn/gjyzj/c100276/common_list.shtml'
_POSTAL_ARTICLE = re.compile(r'https://www\.spb\.gov\.cn/gjyzj/c100276/[0-9]{6}/[0-9a-f]{32}\.shtml')


def postal_article(url):
    return isinstance(url, str) and bool(_POSTAL_ARTICLE.fullmatch(url))


def original_url(url):
    return isinstance(url, str) and bool(re.fullmatch(_PDF, url) or postal_article(url) or
        (re.fullmatch(_STATS, url) and url.endswith('.html')))


class _OfficialDeadline(_RequestDeadline):
    def resolve_addresses(self, host, port):
        # Validate the exact addresses consumed by connect_socket. Some local
        # macOS TUN resolvers use synthetic addresses for public DNS entries.
        addresses = super().resolve_addresses(host, port)
        synthetic = (os.getenv('STRATEGY_OFFICIAL_PROXY_DNS') == '1'
                     and os.getenv('STRATEGY_LOCAL_MLX') == '1')
        for *_, addr in addresses:
            ip = ip_address(addr[0])
            if (ip.is_global and not ip.is_multicast) or (synthetic and ip in ip_network('198.18.0.0/15')):
                continue
            raise ServiceError('官方来源地址不可用。', code='official_address')
        return addresses


def official_request(url, data=None, headers=None, timeout=10, max_bytes=8_000_000):
    """Fixed paths, no redirects/proxy headers/cookies, system trust and SNI."""
    if not isinstance(url, str) or not (
            (url == _QUERY and isinstance(data, bytes) and 0 < len(data) <= 4096) or
            (data is None and (url in (POSTAL_INDEX, STOCK_DIRECTORY) or postal_article(url)
                               or re.fullmatch(_PDF, url) or re.fullmatch(_STATS, url)))):
        raise ServiceError('仅支持指定的公开资料目录和原文。', code='official_url')
    dest = urlsplit(url)
    allowed = {'User-Agent': 'StrategyLab/3.0 public research', 'Accept-Encoding': 'identity'}
    if data is not None:
        allowed.update({'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
                        'Referer': 'https://www.cninfo.com.cn/',
                        'X-Requested-With': 'XMLHttpRequest'})
    budget = _OfficialDeadline(min(timeout, 18))
    conn = None
    try:
        conn = _DeadlineHTTPSConnection(dest.hostname, budget=budget, context=ssl.create_default_context())
        conn.request('POST' if data is not None else 'GET', dest.path, body=data, headers=allowed)
        with conn.getresponse() as response:
            if response.status != 200:
                raise ServiceError('官方原文或目录暂时不可用。', code='official_http', http_status=response.status)
            limit = min(max_bytes, 15_000_000)
            if response.length is not None and response.length > limit:
                raise ServiceError('官方原文过大，超过读取上限。', code='official_size')
            body = _read_bounded(response, budget, limit)
            if response.length not in (0, None):
                raise ServiceError('官方来源返回不完整，请稍后补查。', code='official_incomplete')
            return body, dict(response.headers), url
    except (OSError, http.client.HTTPException):
        budget.remaining()
        raise ServiceError('无法连接官方公开资料服务。', code='network_error') from None
    finally:
        if conn:
            conn.close()
        budget.close()


def research_original(url):
    """Provenance for already-read joint research. Never widens official_request."""
    if not isinstance(url, str):
        return False
    from industry_sources import accepts_url as energy
    from sec_sources import accepts_url as sec
    from world_indicators import accepts_url as wdi
    from company_originals import accepts_url as company
    return original_url(url) or energy(url) or sec(url) or wdi(url) or company(url)
