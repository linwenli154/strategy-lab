"""Metered per-reviewer search and explicit selection of public originals.

The model controls its own topical search and chooses by ordinal. It cannot
supply a URL, unreviewed external search strings or an arbitrary transport.
Only public index data and unmodified original bytes are cached for this turn.
"""
from hashlib import sha256
import re
from time import monotonic
from uuid import uuid4

import general_discovery as media
import general_finance_news as finance
import general_sources as originals
import joint_search as search
from providers import ServiceError


_PRIVATE = re.compile(
    r'(?i)住址|电话号|手机号|邮箱|银行卡|账号|账户密码|身份证|个人信息|隐私|别告诉|'
    r'我家|我司|我公司|我的|本公司|该公司|附件|文件内容|合同编号|'
    r'登录|家庭(?:信息|收入|存款|负债|地址|情况|资产)|客户名(?:单|称)|秘密|内部|session|private|confidential|contact|'
    r'\b(?:passcode|password|token|auth|apikey)\b')
_INTRO = re.compile(
    r'^(?:请问|请|如何看待|怎么看待|怎样看待|为什么|为何|如何理解|怎么看|分析|'
    r'如果|假设|假如|什么是|若|在(?=.{2,20}的(?:情况|背景)下)|'
    r'(?:过去|最近|未来|近)[一二两三四五六七八九十\d]{1,3}年|'
    r'帮我|帮忙|预测|研究|评估|了解|看一下|谈谈|梳理|详细|深入|关于|'
    r'(?:19|20)\d{2}年|最近|今年|当前|未来|目前|昨天|今天|一下|\s)+')
_END = re.compile(
    r'[,，、。?？！!；;：:]|(?<=.{2})(?:(?:将会|将|还|会)?(?:如何|怎么|怎样|为何|为什么|是否|能否|有何|'
    r'会不会|有没有|应该|需要|有哪些|意味着|面临|影响|改变|带来|上涨|下跌|增长|'
    r'持续|下降|升值|贬值|退坡|取代|进入|发展趋势|的情况下|的背景下)|'
    r'会?对(?=.{1,32}(?:影响|意味|带来|冲击|作用|机会))|'
    r'的(?:发展|供|客|销|成|经|前景|机会|投|风险|增长|影响|行业|战略|价值|主要|商业|未来|竞争|市场|'
    r'技术|现状|贸易|进出口|境外|渠道|业务|盈利|财务|利润|收入|产品|研发|产能|资本|现金流))')
_UNRESOLVED = re.compile(
    r'我|你|请|哪些|什么|多少|哪个|怎么样|问题|建议|回答|假设|举例|'
    r'怎么办|认为|看待|有何|是否|怎样|如何|为什么|帮忙|谁|如果|假如|多久|'
    r'如有|预算|[0-9]+(?:万|亿|元)|'
    r'^(?:这|那|本次|上轮|按|应该|某家?|企业$|公司$|行业$|市场$|分析$|研究$)')
_TERMS = tuple(dict.fromkeys((
    '供应链','商业化','市场份额','现金流','客户','订单','交付','渠道','技术','研发',
    '产能','成本','定价','价格','销售','融资','财务','产量','销量','出口','出口管制',
    '贸易','就业','消费','关税','降息','产业链','挑战','趋势','重点','发展','竞争',
    '增长','风险','机会','监管','立法','经营','利润','投资','需求','消费','国际',
    '生产','安全','市场','战略','合作','创新','监管','专利','行业','政策','业务',
    '转型','品牌','产值','产品','数据','营收','收入','应用','落地','出货','量产',
    '海外','规模','盈利','标准','竞争力','增速','影响','经济','设备','成本','进展')))
_PATTERN = re.compile('|'.join(map(re.escape, sorted(_TERMS, key=len, reverse=True))))


_PREAMBLE = re.compile(
    r'^(?:请问[，,：:]?|请你|请|能不能|可以|能否|帮我|帮忙|我想要?|我希望|我需要|'
    r'(?:你|您)?(?:如何|怎么|怎样)(?:看待|评价|理解|评估|看)|'
    r'(?:当前|现阶段|现如今|当下|现在|目前)(?:的)?|'
    r'(?:结合|参考|依据|根据|基于)\s*(?:(?:最近|过去|近)[一二两三四五六七八九十\d]{1,3}|(?:19|20)\d{2})年'
    r'的?(?:公开|已披露|最新)?(?:信息|资料|数据|报告|年报|财报|财务数据)\s*[，,：:]?\s*'
    r'(?=分析|评估|调研|研究|对|梳理|如何|怎么看)|'
    r'想要?(?=研究|分析|知道|了解|评估|做|看看|用|使用)|'
    r'了解一下|知道|看看|给我|为我|麻烦你?|尝试|'
    r'(?:做|写|出具|生成|撰写|制作|提供)(?:一?[份个]|一篇)|一份|'
    r'分析[，,]\s*看看|关于|有关|针对|'
    r'(?:用|以|采用|使用|结合|运用)\s*(?i:swot|tows|vrio|pestel?|pest|波特五力|五力)'
    r'(?:\s*(?:模型|方法|框架))?(?=\s*(?:分析|评估|调研|研究|对))|'
    r'从(?=[^，,。？！]{0,56}(?:经营|财务|竞争|风险|投资|战略|增长|市场|管理|技术))'
    r'[^，,。？！]{1,56}?(?:角度|维度|方面|视角)(?:出发)?[，,]?)\s*')
_REPORT = re.compile(r'(?:的)?(?:深度|完整|全面|综合|详细)?(?:研究|调研|分析|投资分析|经营分析)报告[。？！!?]?$')
_REGION = re.compile(r'(?:海外|国内|境内|境外|国际|区域|目标)市场')


def normalized_question(text):
    """Normalize only new public subject requests, never a change of subject.

    The original question still goes to the authorized models. This helper
    prevents presentation instructions from becoming part of an issuer name.
    """
    if not isinstance(text, str):
        return ''
    if (not search._text(text, 2048) or _PRIVATE.search(text) or search._UNSAFE.search(text)
            or re.search(r'对比|比较|对标|对照|换成|改为|上轮|上一次|接着|上一轮|继续|这家|上述', text)):
        return text
    initial = search.resolve_scope(text)
    if (initial.get('options') or initial.get('requires_pair') or initial['kind'] == 'materials'
            or len(initial.get('subjects') or []) > 1):
        return text
    candidate = text.strip()
    for _ in range(10):
        shorter = _PREAMBLE.sub('', candidate, count=1)
        if candidate == shorter:
            break
        candidate = shorter
    candidate = _REPORT.sub('', candidate).strip()
    if not candidate:
        return text
    candidate = re.sub(r'(?<=.{2})在(?=(?:过去|近|最近)[一二两三四五六七八九十\d]{1,3}年)', '', candidate)
    # A later regional market reference can hijack an unknown issuer. Keep
    # the region as a focus, along with any supplied period or security code.
    if _REGION.fullmatch(initial.get('label', '')):
        head, sep, tail = candidate.replace('，', ',', 1).partition(',')
        if (sep and search._unlisted(head) and _REGION.search(tail)
                and not re.search(r'行业|产业|赛道|市场|进入|如果|假设|假如', head)):
            candidate = head + '，' + _REGION.sub(lambda m: m[0][:-2], tail)
    return candidate


def topic_for(question):
    """Return a short public entity or noun phrase, never an unconstrained query."""
    text = search._text(question, 2048)
    if not text or _PRIVATE.search(text) or search._UNSAFE.search(text):
        return ''
    text = normalized_question(text)
    scope = search.resolve_scope(text)
    if (scope.get('options') or scope.get('requires_pair') or scope['kind'] == 'materials'
            or len(scope.get('subjects') or []) > 1):
        return ''
    # A legal stock code can be a public lookup by itself. It may only be
    # used with the official directory, with exact name matching if supplied.
    if re.search(r'(?<!\d)\d{6}(?!\d)', text):
        ticker = search._target(text, '')
        if ticker and ticker[1]:
            return media._public_name(ticker[0]) if ticker[0] else ticker[1]
        return ''
    shop = re.search(r'(?:开办|开设|开|经营)(?:[一二两三四五六七八九十\d]+家)?'
                     r'([\u3400-\u9fff]{1,8}?(?:店|馆|餐厅|超市|工厂|公司))(?=[,，。?？!！\s]|$)', text)
    stem = shop[1] if shop else _END.split(_INTRO.sub('', text), 1)[0].strip()
    if not stem or _UNRESOLVED.search(stem):
        return ''
    # Use the same canonical issuer/industry that the public original verifier
    # expects. A general question can have a broad topic but no legal issuer.
    resolved = search._target(stem, '')
    if not resolved or resolved[1]:
        return ''
    name = resolved[0]
    if (not name or len(name) > 24 or len(name.split()) > 5
            or _UNRESOLVED.search(name) or re.search(r'吗$|呢$|吧$|的$|了$|还会|\b(?:is|are|will|can)\b', name, re.I)):
        return ''
    return media._public_name(name)


def _focus(keywords):
    if isinstance(keywords, (tuple, list)):
        keywords = ' '.join(t[:120] for t in keywords[:8] if isinstance(t, str))
    if not isinstance(keywords, str):
        return ()
    return tuple(dict.fromkeys(_PATTERN.findall(keywords[:500])))[:8]


def _requester(searcher):
    turn = uuid4().hex
    end, calls = monotonic() + search._MAX_SECONDS, 0

    def request(func, *args):
        nonlocal calls
        left = end - monotonic()
        if left < 0.05 or calls >= search.LIMITS['max_search_calls']:
            raise ServiceError('本次公开查阅已到上限。', code='lookup_limit')
        calls += 1
        with search.metered_request('public-originals', searcher._visitor, turn, 'search', search.LIMITS):
            return func(*args, timeout=min(8, left))

    return request


def _key(target, terms, leads):
    # Different reviewers can share a normalized topic while receiving
    # different editions or orderings during a live index update.
    from joint_engine import digest
    return sha256(target.encode('utf-8')).hexdigest(), terms, digest(leads)


def _directory(searcher, target, name, focus):
    """Reuse the trusted directory. Never forward a hypothetical as an issuer."""
    scope = search._target(target, '')
    if not scope:
        return []
    company, ticker, industry, _ = scope
    if name != (company or ticker):
        return []
    parsed = search.resolve_scope(target)
    explicit = (parsed['kind'] == 'company' and parsed['origin'] == 'explicit'
                or industry and (re.search('行业|产业|赛道|统计公报|产量', target)
                                 or search.industry_sources.nbs_topic(name)))
    if not ticker and not explicit and ('directory', scope) not in searcher._cache:
        return []
    if (company, target) in searcher._media and ('directory', scope) not in searcher._cache:
        return []
    rows = searcher(target, focus or '主营业务', directory_only=True)
    return [dict(title=r['title'], url=r['url'], publisher=r['publisher'], published=r['published_at'])
            for r in rows if originals._plain(r['title']) and search.original_url(r['url'])]


def _binding(target, row):
    from joint_engine import digest, clean
    return digest(['public-directory-v1', search._target(target, ''), row['url'],
                   clean(row['title'], 100), clean(row['publisher'], 60),
                   row.get('published_at') or row.get('published'), clean(row['location'], 90),
                   clean(row['text'], 550), row.get('original_hash') or row['content_hash']])


def verified(row, target):
    """Check stored media and official excerpts after engine._source."""
    from joint_professional import _sources
    if not topic_for(target) or not isinstance(row, dict):
        return False
    if not next(_sources({'joint':{'target':target}, 'sources':[row]}), None):
        return False
    if originals.accepts_url(row.get('url')):
        return originals.verified(row, target)
    if (not search.original_url(row.get('url')) or not row.get('retrieved_at')
            or not all(isinstance(row.get(k), str) and row[k] for k in
                       ('published_at', 'location', 'title', 'publisher', 'text'))):
        return False
    subject = search._target(target, '')
    if not subject:
        return False
    if 'directory_binding' in row:
        return bool(row['directory_binding'] == _binding(target, row))
    # Earlier verified runs predate the marker. Only reuse their originals
    # when issuer/period or industry metric can be checked in the excerpt.
    from joint_factcheck import _source
    prior = _source(row, subject[0])
    return bool(prior and subject[0] and not subject[1] and prior[1] == subject[3]
                and (prior[0] == 'industry' and subject[2] and subject[0] in row['text']
                     or prior[0] in ('filing','composition') and not subject[2]))


def discover(searcher, target, keywords):
    """A fresh topic-specific index search plus reusable general index pages."""
    if not isinstance(searcher, search.SearchSession) or not searcher._public_search:
        return []
    name = topic_for(target)
    if not name:
        return []
    terms = _focus(keywords)
    focus = ' '.join(terms)
    searcher.index_events = []
    official = _directory(searcher, target, name, focus)
    if official:
        searcher.index_events.append(f"官方目录匹配 · {name} · {len(official)} 条")
    code = (search._target(target, '') or ('', ''))[1]
    request = _requester(searcher)
    if not searcher._lock.acquire(timeout=search._MAX_SECONDS):
        return []
    try:
        if not hasattr(searcher, '_seat_indexes'):
            searcher._seat_indexes = {}
            searcher._seat_choices = {}
            searcher._seat_originals = {}
            searcher._seat_index_errors = {}

        def common(func, *args):
            key = (func, args)
            channel = "每日经济新闻" if func is finance._index else ("中国新闻网" if args[0]=="cns" else "央视网")
            if key not in searcher._seat_indexes:
                if searcher._seat_index_errors.get(key, 0) >= 2:
                    raise ServiceError('本轮该公共目录暂不可用。', code='network_error')
                searcher.index_events.append(f"检索 · {channel} · {args[-1]}")
                try:
                    raw = request(func, *args)
                except ServiceError as exc:
                    if exc.code in ('network_error', 'timeout', 'joint_search_partial',
                                    'joint_search_http', 'request_deadline_exceeded', 'service_error'):
                        retry = func is media._index and not exc.http_status and exc.code in (
                            'network_error', 'timeout', 'joint_search_partial')
                        searcher._seat_index_errors[key] = (
                            1 + searcher._seat_index_errors.get(key, 0) if retry else 2)
                    raise
                if len(searcher._seat_indexes) >= 12:
                    searcher._seat_indexes.pop(next(iter(searcher._seat_indexes)))
                searcher._seat_indexes[key] = raw
            else:
                searcher.index_events.append(f"本轮索引复用 · {channel} · {args[-1]}")
            return searcher._seat_indexes[key]

        def specific(func, subject):
            # Only allowlisted terms, never raw model output.
            word = next((w for w in terms if w not in subject), '')
            scoped = media._public_name(f'{subject} {word}'.strip()) or subject
            searcher.index_events.append(f"定向检索 · 每日经济新闻 · {scoped}")
            return request(func, scoped)

        domestic = (not name.startswith('中国') and re.search('中国|国内|全国', target)
                    and re.search('行业|产业|市场|赛道', target))
        qualified = ('中国' if domestic else '') + name
        # Media results alone cannot establish a ticker/name pair.
        targeted, basic, other = [], [], []
        if not code:
            targeted = finance.discover(qualified, focus, request=specific, limit=8)
            basic = media.discover(name, focus, request=common, limit=10)
            other = finance.discover(qualified, focus, request=common, limit=8) if terms else []
        pool = {}
        for group, bonus in ((targeted, 1), (basic, 0), (other, 0)):
            for pos, lead in enumerate(group):
                title, url = lead['title'], lead['url']
                route = originals._route(url)
                if (not route or url in pool or not originals._plain(title)
                        or not originals.seat_scope(target, route[1])):
                    continue
                score = (sum(t in title for t in terms), bonus, -pos, route[1])
                pool[url] = (score, dict(title=title, url=url, publisher=route[0],
                                         published=route[1].isoformat()))
        # A generic annual bulletin is only a lead. Rank it below a specific
        # article until a matching indicator is known to occur in its text.
        delayed = [item for item in official if item['publisher'] == '国家统计局'
                   and name not in item['title']
                   and name not in searcher._cache.get(item['url'], {}).get('text', '')]
        early = [item for item in official if item not in delayed]
        ranked = [row for _,row in sorted(pool.values(), key=lambda pair: pair[0], reverse=True)]
        found = early + ranked[:8-len(official)] + delayed
        key = _key(target, terms, found)
        if len(searcher._seat_choices) >= 32:
            searcher._seat_choices.pop(next(iter(searcher._seat_choices)))
        searcher._seat_choices[key] = [dict(r) for r in found]
        return found
    finally:
        searcher._lock.release()



def _safe_lead(row):
    return (type(row) is dict and set(row)=={'title','url','publisher','published'}
            and all(type(text) is str and 1 <= len(text) <= 250 for text in row.values())
            and (originals.accepts_url(row['url']) or search.original_url(row['url']))
            and originals._plain(row['title']))


def _chosen(searcher, target, keywords, leads, indices):
    key = _key(target, _focus(keywords), leads)
    choices = getattr(searcher, '_seat_choices', {})
    current = choices.get(key)
    if current is None:
        if not getattr(searcher, '_seat_restored', False) and (
                any(k[:2] == key[:2] for k in choices) or leads in choices.values()):
            return []
        # After a restart, repeat only the bounded public directory lookup.
        # Even an in-domain saved URL is never fetched on its own authority.
        current = discover(searcher, target, keywords)
        searcher._seat_restored = True
    elif current != leads:
        return []
    # Reordering the fresh index must not change the model's selection.
    return [r for i in indices for r in current if r == leads[i-1]]


def _article(searcher, request, target, focus, url):
    if not searcher._lock.acquire(timeout=search._MAX_SECONDS):
        return None
    try:
        cache = searcher._seat_originals
        if url not in cache:
            raw = request(originals.read_article, url)
            if len(cache) >= 18:
                cache.pop(next(iter(cache)))
            cache[url] = raw
        return originals.parse_article(url, cache[url], target, focus, seat=True)
    finally:
        searcher._lock.release()


def read(searcher, target, keywords, leads, indices):
    """Read selected positions only. Revalidate an interrupted turn against the index."""
    if (not isinstance(searcher, search.SearchSession) or not searcher._public_search
            or not isinstance(leads, list) or not isinstance(indices, (tuple, list))
            or not 1 <= len(indices) <= 2 or not 1 <= len(leads) <= 8
            or not all(type(i) is int and 1 <= i <= len(leads) for i in indices)
            or len(set(indices)) != len(indices) or not topic_for(target)
            or not all(_safe_lead(r) for r in leads)
            or len({r['url'] for r in leads}) != len(leads)):
        return []
    selected = _chosen(searcher,target,keywords,leads,indices)
    focus = ' '.join(_focus(keywords))
    request = _requester(searcher)
    results = []
    for lead in selected:
        url = lead['url']
        try:
            if search.original_url(url):
                row = next(iter(searcher(target, focus or '主营业务', limit=1, selected_url=url)), None)
                if row and row['url'] == url:
                    row['directory_binding'] = _binding(target,row)
            else:
                row = _article(searcher,request,target,focus,url)
        except ServiceError as exc:
            if exc.code not in ('network_error', 'official_http', 'official_incomplete',
                                'request_deadline_exceeded', 'timeout', 'joint_search_http',
                                'joint_search_partial'):
                raise
            continue
        if (row and row.get('url') == url
                and not any(other['content_hash'] == row['content_hash'] for other in results)):
            results.append(row)
    return results
