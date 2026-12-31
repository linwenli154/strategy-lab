"""Metered per-reviewer search and explicit selection of public originals.

The model controls its own topical search and chooses by ordinal. It cannot
supply a URL, unreviewed external search strings or an arbitrary transport.
Only public index data and unmodified original bytes are cached for this turn.
"""
from hashlib import sha256
import re
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4

import general_discovery as media
import general_finance_news as finance
import general_sources as originals
import joint_search as search
from providers import ServiceError
from subject_labels import _SECTORS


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
    '海外','规模','盈利','标准','竞争力','增速','影响','经济','设备','成本','进展',
    '采购','供应商','零部件','原材料','库存','回款','应收账款','产销','经销商','渠道',
    '产能利用率','毛利率','净利率','净利润','净资产','负债','偿债','资本开支','估值',
    '市场集中度','价格战','渗透率','替代','壁垒','对手','并购','新业务','出海','关税',
    '合规','制裁','反垄断','补贴','进出口','出口限制','认证','招标','中标','合同',
    '试点','产业化','商业模式','制造','自动化','效率','可靠性','性能','测试','研发投入',
    '能源','能耗','减排','环保','碳排放','可持续','人才','薪酬','劳动力','培训',
    '利率','通胀','汇率','利息','零售','消费需求','客流','门店','选址','租金')))
_PATTERN = re.compile('|'.join(map(re.escape, sorted(_TERMS, key=len, reverse=True))))
# Keep the other side of a cross-industry question even if topic_for()
# resolves just the first subject. Never derive a new public search token
# from an arbitrary model-supplied name, private document or user phrase.
_SECTOR_TERMS = _SECTORS | {s[:-1] for s in _SECTORS if s.endswith('业') and len(s) >= 3}
_PUBLIC_TERMS = frozenset(_TERMS) | _SECTOR_TERMS
_SEARCH_PATTERN = re.compile('|'.join(map(re.escape, sorted(_PUBLIC_TERMS, key=lambda t: (-len(t), t)))))
# English aliases only resolve to existing approved terms. Neither arbitrary
# English strings nor newly invented translations can enter an index request.
_ENGLISH = {
    'business': '业务', 'business model': '商业模式', 'operations': '经营',
    'strategy': '战略', 'competition': '竞争', 'market share': '市场份额',
    'market': '市场', 'growth': '增长', 'demand': '需求', 'sales': '销售',
    'overseas': '海外', 'international': '国际', 'trade': '贸易', 'exports': '出口',
    'revenue': '营收', 'income': '收入', 'profit': '利润', 'profitability': '盈利',
    'finance': '财务', 'financial': '财务', 'cash flow': '现金流', 'debt': '负债',
    'gross margin': '毛利率', 'net margin': '净利率', 'net profit': '净利润',
    'capital expenditure': '资本开支', 'investment': '投资', 'valuation': '估值',
    'regulation': '监管', 'regulations': '监管', 'regulatory': '监管',
    'compliance': '合规', 'policy': '政策', 'legislation': '立法', 'antitrust': '反垄断',
    'sanctions': '制裁', 'export controls': '出口管制', 'tariffs': '关税',
    'supply chain': '供应链', 'supply chains': '供应链', 'suppliers': '供应商',
    'production': '生产', 'capacity': '产能', 'manufacturing': '制造',
    'inventory': '库存', 'procurement': '采购', 'raw materials': '原材料',
    'cost': '成本', 'costs': '成本', 'pricing': '定价', 'risk': '风险', 'risks': '风险',
}
_ENGLISH_PATTERN = re.compile(r'(?<![a-z0-9_])(?:' + '|'.join(
    map(re.escape, sorted(_ENGLISH, key=len, reverse=True))) + r')(?![a-z0-9_])', re.I | re.ASCII)
_ENGLISH_PRIVATE = re.compile(
    r'(?i)internal|personal|secret|credential|attachment|customer[ -]+list|phone|e-?mail|address')
_BROAD = frozenset('行业 市场 业务 重点 经济 影响 趋势 进展 发展 数据'.split())
_GENERAL = frozenset('风险 机会 竞争 挑战'.split())
# The full noun is never invented from suffixes. Only take an exact,
# bounded match from the validated title, not a URL, snippet or saved lead.
_NOUN_END = re.compile(
    r'(?:平台|体系|框架|管理|规则|机制|系统|中心|项目|试点|基地|集群|服务|协议|'
    r'标准|规范|模式|成本|规模|生态|技术|应用|工程|工艺|设备|材料|器件|部件|'
    r'制造|供货|交付|产线|工厂|算法|算力|设施|网络|产业|结构件|组件|租赁|'
    r'产能|产量|出货量|增长率|普及率|占比|储能|测试|协同|效率|产值)$')
_PRIVATE_NOUN = re.compile(
    r'个人|名字|姓名|联系方式|身份|证件|地址|住处|住所|财产|私人|保密|私有|'
    r'口令|密文|编号|档案|花名册|授权码|合同号|验证|指令|敏感|地址|账号|帐户|名单')
_REGULATION = frozenset('监管 立法 合规 反垄断 政策 制裁 关税 出口管制 出口限制 补贴'.split())
_INDUSTRY = frozenset('技术 研发 产能 量产 生产 交付 产量 安全 标准 试点 产业化 应用 落地 '
                      '自动化 认证 可靠性 测试 能源 能耗 减排 环保 碳排放 人才 就业 劳动力'.split())
_CHANNELS = {'cns':'中国新闻网', 'cctv':'央视网', 'finance':'每日经济新闻'}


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


def _keyword_text(keywords, *, searcher=None):
    if isinstance(keywords, (tuple, list)):
        keywords = ' '.join(t[:120] for t in keywords[:8] if isinstance(t, str))
    if (not isinstance(keywords, str) or _PRIVATE.search(keywords)
            or search._UNSAFE.search(keywords)
            or getattr(searcher, 'seat_recovery_version', None) == 1 and _ENGLISH_PRIVATE.search(keywords)
            or re.search(r'(?i)机密|保密|密码|密钥|令牌|api.?key|sk-|bearer|\d{7,}',keywords)):
        return ''
    return keywords[:500]


def _focus(keywords, *, searcher=None, events=None):
    text = re.sub(r'替代(?:解释|假设|论证)', ' ', _keyword_text(keywords, searcher=searcher))
    if _PRIVATE_NOUN.search(text):
        return ()
    mapped = {}
    if getattr(searcher, 'seat_recovery_version', None) == 1:
        def translate(match):
            key = match[0].lower()
            term = _ENGLISH[key]
            if term not in _PUBLIC_TERMS:
                return ' '
            mapped.setdefault(term, key)
            return ' ' + term + ' '
        text = _ENGLISH_PATTERN.sub(translate, re.sub(r'[\s-]+', ' ', text))
    terms = tuple(dict.fromkeys(_SEARCH_PATTERN.findall(text)))[:8]
    if mapped and events is not None:
        pairs = [f"{mapped[t]}→{t}" for t in terms if t in mapped]
        if pairs:
            events.append("英文方向词映射 · " + "、".join(pairs))
    return terms


def _title_term(target, name, keywords, common_leads, *, searcher=None):
    """Allow at most one extra topical term grounded in the current public index."""
    text = _keyword_text(keywords, searcher=searcher)
    if not text or _PRIVATE_NOUN.search(text):
        return '', ''
    explicit = text.replace(name, ' ')
    tokens = re.findall(r'[\u4e00-\u9fff]+', explicit + ' ' + _PATTERN.sub(' ', explicit))
    words = [w for w in dict.fromkeys(tokens) if 4 <= len(w) <= 8 and _NOUN_END.search(w)
             and len(_PATTERN.sub('',w)) >= 2 and not _UNRESOLVED.search(w)
             and w not in name and media._public_name(w)]
    if not words:
        return '', ''
    for item in common_leads:
        route = originals._route(item['url'])
        title = item['title']
        if (not route or not originals._plain(title) or not originals._mentions(title, name)
                or _PRIVATE.search(title) or _PRIVATE_NOUN.search(title)
                or originals.seat_scope(target,route[1]) != name):
            continue
        for word in words:
            start = title.find(word)
            if start >= 0 and media._public_name(f'{name} {word}'):
                return title[start:start+len(word)], route[0]
    return '', ''


def _direction(name, terms, *, title_term='', expanded=False):
    """Route only pre-approved facets, keeping the full public name intact."""
    facets = [title_term] if title_term else []
    broad = _BROAD | {'经营', '战略'} if expanded else _BROAD
    def priority(t):
        return (t not in _SECTOR_TERMS, t in broad, len(terms) > 2 and t in _GENERAL)
    for t in sorted(terms, key=priority):
        if t not in _PUBLIC_TERMS or t in name or any(t in x or x in t for x in facets):
            continue
        if expanded and len(facets) >= 2 and (t in broad or t in _GENERAL):
            continue
        if media._public_name(' '.join((name, *facets, t))):
            facets.append(t)
        if len(facets) == (3 if expanded else 2):
            break
    # Single-facet requests retain their existing business-index route.
    channel = 'finance'
    if len(facets) >= 2:
        if _REGULATION.intersection(facets):
            channel = 'cns'
        elif _INDUSTRY.intersection(facets) or _SECTOR_TERMS.intersection(facets):
            channel = 'cctv'
    return channel, ' '.join((name, *facets)) if facets else ''


def _matching_titles(pages, name, terms):
    """Check beyond the generic shortlist in the same bounded public responses.

    Retain the publisher's article and title checks. No snippet, query supplied
    by a model, or additional network read is used to create these leads.
    """
    found = []
    for channel, raw in pages:
        try:
            rows = media._rows(channel, raw)
            for _, item in media._rank(channel, rows, name, name, terms):
                if any(t in item['title'] for t in terms):
                    found.append(item)
        except (ValueError, RecursionError):
            continue
    return found


def _requester(searcher):
    turn = uuid4().hex
    end, calls = monotonic() + search._MAX_SECONDS, 0

    def request(func, *args, event=''):
        nonlocal calls
        left = end - monotonic()
        if left < 0.05 or calls >= search.LIMITS['max_search_calls']:
            raise ServiceError('本次公开查阅已到上限。', code='lookup_limit')
        calls += 1
        with search.metered_request('public-originals', searcher._visitor, turn, 'search', search.LIMITS):
            if event:
                searcher.index_events.append(event)
            return func(*args, timeout=min(8, left))

    return request


def _key(target, keywords, leads):
    # Different reviewers can share a normalized topic while receiving
    # different editions or orderings during a live index update.
    from joint_engine import digest
    return (sha256(target.encode('utf-8')).hexdigest(),
            sha256(_keyword_text(keywords).encode('utf-8')).hexdigest(), digest(leads))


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
    if ('directory', scope) in searcher._cache:
        searcher.index_events.append(f"本轮索引复用 · 官方目录 · {name}")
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


def _restore_channel(selected, common):
    """Recheck missing selections only via fixed publisher directories.

    An earlier query might have used a second publisher. No persisted query
    text, URL path or field gets sent in this lookup. The selected row still
    has to match a freshly returned candidate before it can be read.
    """
    known = {row['url'] for row in common}
    publishers = {route[0] for url in selected if url not in known
                  and (route := originals._route(url))}
    if len(publishers) == 1:
        return next((key for key, name in _CHANNELS.items() if name in publishers), '')
    return ''


def discover(searcher, target, keywords, *, _restore=()):
    """A fresh topic-specific index search plus reusable general index pages."""
    if not isinstance(searcher, search.SearchSession) or not searcher._public_search:
        return []
    searcher.index_events = []
    name = topic_for(target)
    if not name:
        return []
    terms = _focus(keywords, searcher=searcher, events=searcher.index_events)
    recovery = getattr(searcher, 'seat_recovery_version', None) == 1
    expanded = recovery or getattr(searcher, 'seat_action_version', None) == 1
    pages, specific_pages = [], []
    focus = ' '.join(terms)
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
            searcher._seat_denials = set()

        def query(func, *args, mode):
            channel = _CHANNELS['finance' if len(args)==1 else args[0]]
            host = finance._HOST if len(args)==1 else media._INDEXES[args[0]][0]
            if host in searcher._blocked_addresses:
                searcher.index_events.append(f"地址未通过校验 · {channel} · 本轮暂停")
                raise ServiceError('目录地址不可用。',code='network_error')
            if channel in searcher._seat_denials:
                searcher.index_events.append(f"本轮该目录暂停查阅 · {channel}")
                raise ServiceError('本轮该公共目录暂不可用。', code='network_error')
            event = f"{mode} · {channel} · {args[-1]}"
            start = len(searcher.index_events)
            try:
                return request(func, *args, event=event)
            except ServiceError as exc:
                if exc.code == 'official_address':
                    searcher._blocked_addresses.add(host)
                    searcher.index_events[start:] = [f"地址未通过校验 · {channel} · 本轮暂停"]
                    # Treat this provider as unavailable, not the whole
                    # discovery. Do not retry or connect to another address.
                    raise ServiceError('目录地址不可用。',code='network_error') from exc
                if len(searcher.index_events) > start and searcher.index_events[start] == event:
                    searcher.index_events[start] = event + ' · 未取得目录'
                if exc.http_status in (401,403,429,451):
                    searcher._seat_denials.add(channel)
                raise

        def common(func, *args):
            key = (func, args)
            channel = _CHANNELS['finance' if len(args)==1 else args[0]]
            if key not in searcher._seat_indexes:
                if searcher._seat_index_errors.get(key, 0) >= 2:
                    searcher.index_events.append(f"本轮该目录暂停查阅 · {channel}")
                    raise ServiceError('本轮该公共目录暂不可用。', code='network_error')
                try:
                    raw = query(func, *args, mode='检索')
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
            if expanded and func is media._index:
                pages.append((args[0], searcher._seat_indexes[key]))
            return searcher._seat_indexes[key]

        def specific(func, *args):
            # The index must see this reviewer's actual intent. Parse its
            # response against the subject, not an exact multi-word title.
            raw = query(func, *args[:-1], scoped, mode=mode)
            if expanded and func is media._index:
                specific_pages.append((args[0], raw))
            return raw

        domestic = (not name.startswith('中国') and re.search('中国|国内|全国', target)
                    and re.search('行业|产业|市场|赛道', target))
        qualified = ('中国' if domestic else '') + name
        # Media results alone cannot establish a ticker/name pair.
        targeted, basic, other = [], [], []
        completed = missed = False
        if not code:
            # Ground a possible extra term only in public, same-subject titles
            # resolved by this turn's authorized publisher requests. Reuse the
            # original dispatch budget even if none of the static terms match.
            basic = media.discover(name, focus, request=common, limit=10)
            _, preset = _direction(name, terms, expanded=expanded)
            if preset or (finance._index, (qualified,)) in searcher._seat_indexes:
                other = finance.discover(qualified, focus, request=common, limit=8)
            extra, publisher = _title_term(target, name, keywords, basic + other, searcher=searcher)
            if extra:
                searcher.index_events.append(f"题名核对 · {publisher} · {extra}")
            channel, scoped = _direction(name, terms, title_term=extra, expanded=expanded)
            mode = '定向检索'
            # Reuse the single index slot only when a subsequent independent
            # query would repeat a known-empty search. A refusal, timeout or
            # transport error is never a reason to dispatch another search.
            empty = getattr(searcher, '_seat_empty_directions', None)
            if empty is None:
                searcher._seat_empty_directions = empty = {}
            tried = empty.get(scoped, set())
            previous = _restore_channel(_restore, basic + other) if _restore else ''
            if scoped and previous and previous != channel:
                channel = previous
                mode = '恢复核对定向检索'
            elif scoped and channel in tried:
                channel = next((c for c in ('cctv', 'finance', 'cns')
                                if c not in tried and _CHANNELS[c] not in searcher._seat_denials), '')
                if not channel:
                    searcher.index_events.append('本轮同式目录已无匹配 · 不重复外发')
                mode = '换源定向检索'
            if scoped and channel:
                trace = {}
                if channel == 'finance':
                    targeted = finance.discover(name, focus, request=specific, limit=8, trace=trace)
                else:
                    targeted = media.discover(name, focus, request=specific, limit=8, channel=channel, trace=trace)
                if any('条，匹配' in status for status in trace.values()):
                    completed = True
                    searcher.index_events.append(f"定向目录匹配 · {_CHANNELS[channel]} · {len(targeted)} 条")
                    missed = not targeted
                    if expanded and not recovery:
                        facets = scoped[len(name):].split()
                        matches = sum(any(t in row['title'] for t in facets) for row in targeted)
                        searcher.index_events.append(f"定向候选标题含方向词 {matches} 条")
                        missed = not matches
                elif '页面格式变化' in trace.values():
                    searcher.index_events.append(f"定向目录格式变化 · {_CHANNELS[channel]}")
            elif not preset and not other:
                other = finance.discover(qualified, focus, request=common, limit=8)
        else:
            extra = ''
        ranking_terms = (*terms,extra) if extra else terms
        directions = [t for t in ranking_terms if t not in name]
        additional = []
        if expanded and directions:
            basic.extend(_matching_titles(pages, name, directions))
            additional = _matching_titles(specific_pages, name, directions)
            basic.extend(additional)
            ranking_terms = directions
        pool = {}
        for group, bonus in ((targeted, 1), (basic, 0), (other, 0)):
            for pos, lead in enumerate(group):
                title, url = lead['title'], lead['url']
                route = originals._route(url)
                if (not route or url in pool or not originals._plain(title)
                        or not originals.seat_scope(target, route[1])):
                    continue
                score = (sum(t in title for t in ranking_terms), bonus, -pos, route[1])
                pool[url] = (score, dict(title=title, url=url, publisher=route[0],
                                         published=route[1].isoformat()))
        # A generic annual bulletin is only a lead. Rank it below a specific
        # article until a matching indicator is known to occur in its text.
        delayed = [item for item in official if item['publisher'] == '国家统计局'
                   and name not in item['title']
                   and name not in searcher._cache.get(item['url'], {}).get('text', '')]
        early = [item for item in official if item not in delayed]
        ranked = [row for _,row in sorted(pool.values(), key=lambda pair: pair[0], reverse=True)]
        # Keep a representative of each publisher, then fill by relevance.
        representatives = {}
        for item in ranked:
            representatives.setdefault(item['publisher'],item)
        room = max(0, 8-len(official))
        kept = list(representatives.values())[:room]
        if expanded:
            # Do not let many stories about one facet displace the only
            # indexed title for another explicit aspect of this query.
            for term in directions:
                if len(kept) == room:
                    break
                if term in _BROAD or any(term in item['title'] for item in kept):
                    continue
                match = next((item for item in ranked if term in item['title']), None)
                if match:
                    kept.append(match)
        kept.extend([item for item in ranked if item not in kept][:room-len(kept)])
        found = early + [item for item in ranked if item in kept] + delayed
        if recovery and completed:
            # Count the actual directional response, including deeper title
            # matches, but never attribute a different title from a shared
            # index to this request just because its URL happens to match.
            facets = scoped[len(name):].split()
            initial = {(r['url'], r['title']) for r in targeted + additional
                       if any(t in r['title'] for t in facets)}
            legal = initial.intersection((r['url'], r['title']) for r in ranked)
            visible = legal.intersection((r['url'], r['title']) for r in kept)
            searcher.index_events.append(
                f"定向候选标题含方向词 {len(visible)} 条 · 初筛 {len(initial)} 条 · 合规 {len(legal)} 条")
            missed = not visible
        if missed:
            if len(empty) >= 32 and scoped not in empty:
                empty.pop(next(iter(empty)))
            empty.setdefault(scoped, set()).add(channel)
        if directions:
            matches = sum(any(t in item['title'] for t in directions) for item in found)
            searcher.index_events.append(f"候选 {len(found)} 条 · 标题含方向词 {matches} 条")
            if expanded:
                hits = [t for t in directions if any(t in item['title'] for item in found)]
                searcher.index_events.append("候选标题方向词 · " + ("、".join(hits) or "未命中"))
        key = _key(target, keywords, found)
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
    key = _key(target, keywords, leads)
    choices = getattr(searcher, '_seat_choices', {})
    current = choices.get(key)
    if current is None:
        if not getattr(searcher, '_seat_restored', False) and (
                any(k[:2] == key[:2] for k in choices) or leads in choices.values()):
            return []
        # After a restart, repeat only the bounded public directory lookup.
        # Even an in-domain saved URL is never fetched on its own authority.
        current = discover(searcher, target, keywords,
                           _restore=tuple(leads[i-1]['url'] for i in indices))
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
            host = urlsplit(url).hostname
            if host in searcher._blocked_addresses:
                searcher.index_events.append(f"地址未通过校验 · {host} · 本轮暂停")
                return None
            start = len(searcher.index_events)
            try:
                raw = request(originals.read_article, url, event=f"选读原文 · {url}")
            except ServiceError as exc:
                if exc.code != 'official_address':
                    raise
                searcher._blocked_addresses.add(host)
                searcher.index_events[start:] = [f"地址未通过校验 · {host} · 本轮暂停"]
                return None
            if len(cache) >= 18:
                cache.pop(next(iter(cache)))
            cache[url] = raw
        else:
            searcher.index_events.append(f"本轮原文复用 · {url}")
        return originals.parse_article(url, cache[url], target, focus, seat=True)
    finally:
        searcher._lock.release()


def read(searcher, target, keywords, leads, indices, *, max_choices=2):
    """Read selected positions only. Revalidate an interrupted turn against the index."""
    from joint_engine import _excerpt

    if (not isinstance(searcher, search.SearchSession) or not searcher._public_search
            or not isinstance(leads, list) or not isinstance(indices, (tuple, list))
            or type(max_choices) is not int or max_choices not in (2,3)
            or not 1 <= len(indices) <= max_choices or not 1 <= len(leads) <= 8
            or not all(type(i) is int and 1 <= i <= len(leads) for i in indices)
            or len(set(indices)) != len(indices) or not topic_for(target)
            or not all(_safe_lead(r) for r in leads)
            or len({r['url'] for r in leads}) != len(leads)):
        return []
    selected = _chosen(searcher,target,keywords,leads,indices)
    terms = _focus(keywords, searcher=searcher)
    focus = ' '.join(terms)
    directions = []
    if selected and (getattr(searcher, 'seat_action_version', None) == 1
                     or getattr(searcher, 'seat_recovery_version', None) == 1):
        name = topic_for(target)
        extra, _ = _title_term(target, name, keywords, selected, searcher=searcher)
        directions = [t for t in (*terms, extra) if t and t not in name]
    request = _requester(searcher)
    results = []
    for lead in selected:
        url = lead['url']
        try:
            if search.original_url(url):
                cached = url in searcher._cache
                row = next(iter(searcher(target, focus or '主营业务', limit=1, selected_url=url)), None)
                if row and row['url'] == url:
                    mode = '本轮原文复用' if cached else '选读原文'
                    searcher.index_events.append(f"{mode} · {url}")
                    row['directory_binding'] = _binding(target,row)
            else:
                row = _article(searcher,request,target,focus,url)
        except ServiceError as exc:
            if exc.code not in ('network_error', 'official_http', 'official_incomplete',
                                'request_deadline_exceeded', 'timeout', 'joint_search_http',
                                'joint_search_partial'):
                raise
            searcher.index_events.append(f"原文读取失败 · {exc.code} · {url}")
            continue
        if not row and url in searcher._seat_originals:
            searcher.index_events.append(f"原文未通过核验 · {url}")
        if (row and row.get('url') == url
                and not any(other['content_hash'] == row['content_hash'] for other in results)):
            results.append(row)
            if directions:
                excerpt = _excerpt(row)
                hits = [t for t in directions if t in excerpt]
                searcher.index_events.append(
                    f"原文摘录方向词 · {'、'.join(hits) or '未命中'} · {url}")
    return results
