"""Metered per-reviewer search and explicit selection of public originals.

The model controls its own topical search and chooses by ordinal. It cannot
supply a URL, unreviewed external search strings or an arbitrary transport.
Only public index data and unmodified original bytes are cached for this turn.
"""
from hashlib import sha256
import re
import socket
from queue import Empty, Queue
from threading import BoundedSemaphore, Thread
from time import monotonic
from typing import NamedTuple
from unicodedata import normalize
from urllib.parse import urlsplit
from uuid import uuid4

import general_discovery as media
import general_finance_news as finance
import general_sources as originals
import joint_search as search
import joint_public_index as public_index
import joint_public_reports as public_reports
import joint_public_scholar as public_scholar
import joint_public_article as article
import joint_query_intent as intent
from original_locator import filing_time_valid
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
    if not text or _PRIVATE.search(intent.check_text(text)) or search._UNSAFE.search(text):
        return ''
    text = normalized_question(text)
    scope = search.resolve_scope(text)
    if (scope.get('options') or scope.get('requires_pair') or scope['kind'] == 'materials'
            or len(scope.get('subjects') or []) > 1):
        return ''
    legal = search.legal_subject(text)
    if legal and '(' in legal:
        # Preserve the parentheses in the subject and in original matching.
        # Only the separated words are allowed into a public text query.
        flat = legal.replace('(', '').replace(')', '')
        if (not media._public_name(flat) or not intent.terms(flat) or _UNRESOLVED.search(flat)
                or _PRIVATE.search(flat) or _PRIVATE_NOUN.search(flat) or search._UNSAFE.search(flat)):
            return ''
        lookup = search._target(text, '')
        if lookup and lookup[0] == legal and (lookup[1] or not re.search(r'\d{6}', text)):
            return legal
        return ''
    # A legal stock code can be a public lookup by itself. It may only be
    # used with the official directory, with exact name matching if supplied.
    if re.search(r'(?<!\d)\d{6}(?!\d)', text):
        ticker = search._target(text, '')
        if ticker and ticker[1]:
            if (re.fullmatch(r'\*ST[A-Za-z\u3400-\u9fff·-]{1,9}', ticker[0])
                    and media._public_name(ticker[0][1:]) and intent.terms(ticker[0][1:])):
                return ticker[0]
            return media._public_name(ticker[0]) if ticker[0] else ticker[1]
        return ''
    guarded = intent.check_text(text)
    if legal.endswith('股份有限公司'):
        # An explicit legal name may contain words like 开发. Do not let
        # the conversational "open a shop" rule below extract a fragment.
        lookup = search._target(text, '')
        if (not lookup or _UNRESOLVED.search(legal) or _PRIVATE_NOUN.search(guarded)
                or _ENGLISH_PRIVATE.search(guarded) or not intent.terms(lookup[0])):
            return ''
        return media._public_name(lookup[0])
    if (not _ENGLISH_PRIVATE.search(guarded) and not _PRIVATE_NOUN.search(guarded)
            and (subject := intent.english_subject(text))):
        return subject
    shop = re.search(r'(?:开办|开设|开|经营)(?:[一二两三四五六七八九十\d]+家)?'
                     r'([\u3400-\u9fff]{1,8}?(?:店|馆|餐厅|超市|工厂|公司))(?=[,，。?？!！\s]|$)', text)
    stem = shop[1] if shop else _END.split(_INTRO.sub('', text), 1)[0].strip()
    # Strip only an explicit question frame and keep the analytical dimension
    # in the original model prompt, separate from the public subject anchor.
    measured = re.fullmatch(r"(?:如何|怎样|怎么)(?:衡量|测量|测算|估算|评价|评估)(.{2,24})", stem)
    if measured:
        stem = measured[1].partition("的")[0].strip()
    if "的" in stem and intent.english_name(stem.partition("的")[0].strip()):
        stem = stem.partition("的")[0].strip()
    if not stem or _UNRESOLVED.search(stem):
        return ''
    # Use the same canonical issuer/industry that the public original verifier
    # expects. A general question can have a broad topic but no legal issuer.
    if not _ENGLISH_PRIVATE.search(guarded) and not _PRIVATE_NOUN.search(guarded):
        if intent.special_subject(stem) and intent.terms(stem):
            return stem
        if organization := intent.english_name(stem):
            return organization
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
    if not isinstance(keywords, str):
        return ''
    guarded = intent.check_text(keywords)
    if (_PRIVATE.search(guarded) or search._UNSAFE.search(keywords)
            or getattr(searcher, 'seat_recovery_version', None) == 1 and _ENGLISH_PRIVATE.search(guarded)
            or re.search(r'(?i)机密|保密|密码|密钥|令牌|api.?key|sk-|bearer|\d{7,}',guarded)):
        return ''
    return keywords[:500]


def _focus(keywords, *, searcher=None, events=None):
    if getattr(searcher, "seat_public_intent", False) is True:
        words = intent.terms(keywords)
        text = intent.check_text(" ".join(words))
        if not words or any(p.search(text) for p in (_PRIVATE, _PRIVATE_NOUN, _ENGLISH_PRIVATE,
                                                     search._UNSAFE)):
            if events is not None:
                events.append("拦截检索式 · 涉及敏感内容、长度或格式不合规 · 未外发")
            return ()
        return words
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

    def metered(func, args, event):
        nonlocal calls
        left = end - monotonic()
        if left < 0.05 or calls >= search.LIMITS['max_search_calls']:
            raise ServiceError('本次公开查阅已到上限。', code='lookup_limit')
        calls += 1
        with search.metered_request('public-originals', searcher._visitor, turn, 'search', search.LIMITS):
            if event:
                searcher.index_events.append(event)
            return func(*args, timeout=min(8, left))

    def request(func, *args, event=''):
        if (not getattr(searcher, "seat_read_recovery", False)
                or func not in (originals.read_article, media._index, public_index.fetch, public_reports.lookup,
                                 public_scholar.lookup, article.read)):
            return metered(func, args, event)
        from joint_recovery import read_public

        # Retry only this idempotent public GET, inside the same time window.
        # Each actual dispatch (including a retry) uses the original meter.
        attempts = 0
        def once():
            nonlocal attempts
            attempts += 1
            return metered(func, args, event if attempts == 1 else "自动重读 · " + event)
        return read_public(once)

    return request


def _key(target, keywords, leads):
    # Different reviewers can share a normalized topic while receiving
    # different editions or orderings during a live index update.
    from joint_engine import digest
    raw = keywords if type(keywords) is str else _keyword_text(keywords)
    return (sha256(target.encode('utf-8')).hexdigest(),
            sha256(raw.encode('utf-8')).hexdigest(), digest(leads))


def _official_route(target, name, focus, cache):
    """Decide eligibility once for both anonymous admission and directory use."""
    scope = search._target(target, focus)
    if not scope:
        return None
    company, ticker, industry, _ = scope
    if name != (company or ticker):
        return None
    legal = search.legal_subject(target) if not industry else ''
    key = search.directory_key(target, focus, scope, legal)
    if not ticker and not industry and not legal.endswith('股份有限公司'):
        try:
            search.normalize_issuer(company)
        except ServiceError:
            # A legal name can still use the public index. An inapplicable
            # issuer directory is not a failed transport or a restart hazard.
            return None
    parsed = search.resolve_scope(target)
    explicit = (parsed['kind'] == 'company' and parsed['origin'] == 'explicit'
                or industry and (re.search('行业|产业|赛道|统计公报|产量', target)
                                 or search.industry_sources.nbs_topic(name)))
    if not ticker and not explicit and key not in cache:
        return None
    return scope, key


def _directory(searcher, target, name, focus):
    """Reuse the trusted directory. Never forward a hypothetical as an issuer."""
    chosen = _official_route(target, name, focus, searcher._cache)
    if not chosen:
        return []
    (company, _, _, _), key = chosen
    if (company, target) in searcher._media and key not in searcher._cache:
        return []
    if key in searcher._cache:
        searcher.index_events.append(f"本轮索引复用 · 官方目录 · {name}")
    rows = searcher(target, focus or '主营业务', directory_only=True)
    return [dict(title=r['title'], url=r['url'], publisher=r['publisher'], published=r['published_at'])
            for r in rows if originals._plain(r['title']) and search.original_url(r['url'])]


def _binding(target, row):
    from joint_engine import digest, clean
    values = [search._target(target, ''), row['url'],
              clean(row['title'], 100), clean(row['publisher'], 60),
              row.get('published_at') or row.get('published'), clean(row['location'], 90),
              clean(row['text'], 550), row.get('original_hash') or row['content_hash']]
    if 'issuer_identity' in row:
        return digest(['public-filing-v2', search.legal_subject(target), *values,
                       row['issuer_identity'], row['retrieved_at']])
    return digest(['public-directory-v1', *values])


def _filing_bound(row, target, subject):
    """Only a document-level proof may bridge a legal name and a different stock name."""
    proof = row.get('issuer_identity')
    legal = search.legal_subject(target)
    if (row.get('publisher') != '巨潮资讯网'
            or not row['url'].startswith('https://static.cninfo.com.cn/finalpage/' + row['published_at'] + '/')):
        return False
    if not filing_time_valid(row['published_at'], row['retrieved_at']):
        return False
    if 'issuer_identity' not in row:
        return not legal
    if not isinstance(proof, dict) or set(proof) != {'legal', 'issuer', 'code', 'year', 'title', 'pages'}:
        return False
    issuer, code, pages = (proof.get(k) for k in ('issuer', 'code', 'pages'))
    if (not isinstance(issuer, str) or not re.fullmatch(r'\*?[A-Za-z0-9\u3400-\u9fff·-]{2,12}', issuer)
            or not isinstance(code, str) or not re.fullmatch(r'[0-9]{6}', code)
            or not isinstance(pages, list) or not 1 <= len(pages) <= 3 or pages[0] != 1
            or not all(type(n) is int and 1 <= n <= 12 for n in pages) or pages != sorted(set(pages))):
        return False
    title = row['title'].replace(f'{issuer}（{code}） ', issuer + ' ', 1)
    year = proof.get('year')
    if (not isinstance(proof.get('legal'), str) or type(year) is not int
            or not re.match(re.escape(issuer) + rf' +{year} *年', title)):
        return False
    selected = search._target(target, str(year))
    if not selected or selected[3] != year or proof.get('title') != title:
        return False
    if legal and proof.get('legal') != legal:
        return False
    if subject[1]:
        return code == subject[1] and (bool(legal) or not subject[0] or issuer == subject[0])
    return issuer == subject[0] or legal.endswith('股份有限公司')


class _IssuerScope(NamedTuple):
    target: str
    issuer: str
    reason: str
    offline: bool = False


# Source instructions are vetoes, not a list of allowed subjects or directions.
_OFFLINE = re.compile(
    r'(?:无需|不(?:要|得|准|用|允许|能|可|需|必)?|禁止|严禁|勿)(?:再|主动)?'
    r'(?:使用|进行|接入|访问|搜索|查询|检索)?(?:联网|上网|互联网|外部网站|在线检索|在线搜索|网络检索|网络搜索)'
    r'|(?:只|仅|限).{0,10}(?:离线|本地|上传资料|已有资料)|offline.only|(?:do.not|never|don.t).(?:browse|search.online)'
    r'|(?:no|without).(?:internet|network|web.search)', re.I)
_FILING_SOURCE = r'(?:公告|披露|年报|财报|季报|中报|(?:年度|季度|财务|中期|定期|临时)报告|报告原文|交易所|巨潮|法定文件|官方)'
_DISCLOSURES_ONLY = re.compile(
    r'(?:只|仅|限于|限用|限查|限定|唯一|不得超出|不超出|来源限|资料限|数据源限|范围限).{0,18}' + _FILING_SOURCE
    + r'|' + _FILING_SOURCE + r'.{0,8}(?:为限|为唯一|以外.{0,8}(?:禁用|不|勿|禁止))'
    r'|(?:不要|不准|禁止|不用|不使用|不得|排除|勿|不查|不采|不引).{0,12}(?:联网|搜索|新闻|媒体|第三方|网页|外部|其他(?:来源|资料|信息))'
    r'|(?:only|exclusively).{0,24}(?:filings?|annual reports?|disclosures?|official)'
    r'|(?:filings?|annual reports?|disclosures?).{0,12}(?:only|exclusively)'
    r'|(?:no|without|avoid|do not).{0,12}(?:web|news|media|third.party|external)', re.I)
_FINANCIAL = re.compile(
    r'公告|披露|年报|半年报|中报|季报|财报|财务|报表|营收|收入|利润|盈利|毛利|净利|现金流|负债|净资产|'
    r'资产总计|总资产|权益合计|每股收益|应收|应付|存货|周转率|周转天数|研发投入|资本开支|折旧|摊销|'
    r'营业成本|营业总成本|费用|资本支出|归母|扣非|净额|股东权益|市盈率|分红|'
    r'(?<![a-z])(?:financials?|earnings|revenues?|profits?|margins?|ebit(?:da)?|eps|roe|roa|roic|debt|assets?|'
    r'cash\s*flows?|balance sheets?|annual reports?|capex|filings?)(?![a-z])', re.I)


def _only(text):
    text = re.sub(r'\s+', ' ', normalize('NFKC', text))
    return _DISCLOSURES_ONLY.search(text) or _DISCLOSURES_ONLY.search(text.replace(' ', ''))


def issuer_scope(run):
    """Derive a non-transferable gate locally. No question or source text goes into the session."""
    j = run['joint']
    if not all(type(j.get(k)) is int and j[k] == 1 for k in
               ('seat_issuer_version', 'seat_loop_version', 'seat_intent_version', 'loop_commercial')):
        return None
    target = j.get('target', '')
    question = normalize('NFKC', run.get('question') or '')
    if _OFFLINE.search(question) or _OFFLINE.search(re.sub(r'\s+', '', question)):
        return _IssuerScope(target, '', '用户要求离线处理', offline=True)
    if _only(question):
        return _IssuerScope(target, '', '用户限定披露来源')
    if not re.search(r'[0-9]{6}', target):
        return None
    subject = search._target(target, '')
    if not subject or not subject[1]:
        return None
    name, code = subject[:2]
    legal = search.legal_subject(target)
    if not name or (legal or name) not in question or name.isdigit():
        return _IssuerScope(target, '', '未提供可确认的企业名称')
    if (intent.protected(question) or _PRIVATE.search(intent.check_text(question))
            or _PRIVATE_NOUN.search(intent.check_text(question)) or _ENGLISH_PRIVATE.search(intent.check_text(question))
            or _UNRESOLVED.search(name) or set(re.findall(r'\d{6}', question)) - {code}):
        return _IssuerScope(target, '', '研究主体或资料范围待核对')
    if not legal:
        # A short name must also match the in-scope, code-checked announcement below.
        return _IssuerScope(target, name, '')
    issuers = {s['issuer_identity']['issuer'] for s in run.get('sources', ())
               if isinstance(s, dict) and s.get('issuer_identity') and s.get('directory_binding')
               and verified(s, target)}
    if len(issuers) != 1:
        return _IssuerScope(target, '', '法定全称须先由选读的披露原件核实')
    return _IssuerScope(target, issuers.pop(), '')


def _issuer_limit(scope, target, terms, leads):
    """A fresh official match and the original direction are necessary on every lookup."""
    if not scope or scope.target != target:
        return '未开通本轮公开扩查'
    if scope.reason:
        return scope.reason
    text = ' '.join(terms)
    if (not text or _only(text) or _OFFLINE.search(text) or _FINANCIAL.search(text)
            or _FINANCIAL.search(text.replace(' ', '')) or re.search(_FILING_SOURCE, text)):
        return '披露或财务方向'
    exact, facets = intent.scoped(topic_for(target).removeprefix('*'), terms)
    if not exact or not facets or re.search(r'\d{6}', re.sub(r'[\W_]+', '', exact)):
        return '检索式含代码或未取得独立方向'
    # _directory only emits a lead after validating its code and year.
    # Recheck the public metadata when the selected row is linked back to that packet.
    official = [r for r in leads if _safe_lead(r) and search.original_url(r['url'])]
    if not official or any(r['publisher'] != '巨潮资讯网' or not r['title'].startswith(scope.issuer + ' ')
                           or not r['url'].startswith('https://static.cninfo.com.cn/finalpage/' + r['published'] + '/')
                           for r in official):
        return '本次公告目录未确认证券与名称'
    return ''


def _issuer_article(row, target, scope, leads, query):
    """A public excerpt is qualitative context. It cannot establish an issuer or a filing."""
    _, terms = _route_terms(intent.terms(query))
    if _issuer_limit(scope, target, terms, leads):
        return False
    name, code = topic_for(target), search._target(target, '')[1]
    _, facets = intent.scoped(name.removeprefix('*'), terms)
    binding = row.get('article_binding')
    if (not isinstance(binding, dict) or binding.get('version') not in (2, 3)
            or not any(_safe_lead(r) and article._candidate(r) and r['url'] == row['url'] for r in leads)):
        return False
    # Two seats may cite the very same bytes for different questions. The
    # original binding remains immutable. Verify this seat's term in place.
    text, split = row['excerpt'], binding['split']
    single = binding['page'] is not None or '句' in row['location']
    if not any(article._relevant(text, name, word, target, single=single)
               and (not split or article._bridge(text[:split], text[split+1:], name, word))
               for word in article._directions(facets, name)):
        return False
    legal = search.legal_subject(target)
    for raw in (row['excerpt'], binding.get('full_title', row['title'])):
        ref = re.sub(r'\s+', '', normalize('NFKC', raw))
        if set(re.findall(r'(?<!\d)[036489]\d{5}(?!\d)', ref)) - {code}:
            return False
        # Treat the verified legal form as a whole before checking suffixes.
        if legal:
            ref = ref.replace(legal, name)
        if re.search(re.escape(name) + r'(?:的?\(?(?:下属|旗下|控股|全资|参股|合资)?'
                     r'(?:子公司|母公司|关联方|关联公司|分公司)|[\u3400-\u9fff]{0,10}有限公司)', ref):
            return False
    return True


def verified(row, target, *, issuer=None, leads=(), query=''):
    """Check stored media and official excerpts after engine._source."""
    from joint_professional import _sources
    if not topic_for(target) or not isinstance(row, dict):
        return False
    if not next(_sources({'joint':{'target':target}, 'sources':[row]}), None):
        return False
    subject = search._target(target, '')
    if row.get("article_binding") or originals.accepts_url(row.get('url')):
        return bool('issuer_identity' not in row and not (issuer and issuer.reason)
                    and originals.verified(row, target)
                    and (not (subject and subject[1]) or _issuer_article(row, target, issuer, leads, query)))
    if (not search.original_url(row.get('url')) or not row.get('retrieved_at')
            or not all(isinstance(row.get(k), str) and row[k] for k in
                       ('published_at', 'location', 'title', 'publisher', 'text'))):
        return False
    if not subject:
        return False
    if 'directory_binding' in row:
        if ((subject[1] or 'issuer_identity' in row or search.legal_subject(target))
                and not _filing_bound(row, target, subject)):
            return False
        return bool(row['directory_binding'] == _binding(target, row))
    if 'issuer_identity' in row:
        return False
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


def _remember(searcher, target, keywords, found):
    key = _key(target, keywords, found)
    if key not in searcher._seat_choices and len(searcher._seat_choices) >= 32:
        searcher._seat_choices.pop(next(iter(searcher._seat_choices)))
    searcher._seat_choices[key] = [dict(r) for r in found]
    return found


_SOURCES = {"学术库": "scholar", "世行库": "worldbank"}
_DIRECT = {"央视库": "cctv", "中新库": "cns"}
_REDIRECTS = (301, 302, 303, 307, 308)
_LABELS = {"bing": "公开网页索引", "scholar": "开放论文目录", "worldbank": "世行报告目录"}
_UNREACHABLE = object()
_DNS_SLOTS = BoundedSemaphore(16)


def _directory_resolve(host):
    return socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)


def _publisher_subject(target):
    # The name-only publisher readers cannot establish a ticker binding.
    if re.search(r'(?<!\d)\d{6}(?!\d)', target) or (search._target(target, '') or ('', ''))[1]:
        return False
    name = topic_for(target)
    return bool(name and media._public_name(name) and len(name) <= 25)


def offer_publishers(run):
    j = run["joint"]
    question = run.get("question") or ""
    return (j.get("seat_direct_version") == 1 and j.get("seat_lookup_version") == 1
            and not _only(question) and not _OFFLINE.search(question)
            and _publisher_subject(j.get("target", "")))


def _initial_hosts(target, restricted):
    """Fixed directory hosts only. No prompt, term, document URL or credential."""
    from stat_search import _ANNUAL, POSTAL_INDEX, POSTAL_METRICS

    route = _official_route(target, topic_for(target), '', ())
    subject = route[0] if route else None
    if re.search(r'(?<!\d)\d{6}(?!\d)', target):
        # A code-bound study always needs the disclosure directory first.
        return (urlsplit(search.STOCK_DIRECTORY).hostname,) if subject and subject[1] else ()
    hosts = [] if restricted else [public_index._HOST, public_reports._HOST, public_scholar._HOST]
    if not restricted and _publisher_subject(target):
        hosts.extend(media._INDEXES[key][0] for key in _DIRECT.values())
    if subject and subject[2] and not search.world_indicators.regional(subject[0]):
        hosts.append(urlsplit(_ANNUAL).hostname)
        if subject[0] in POSTAL_METRICS:
            hosts.append(urlsplit(POSTAL_INDEX).hostname)
    elif subject and not subject[2]:
        hosts.append(urlsplit(search.STOCK_DIRECTORY).hostname)
    return tuple(hosts)


def directory_notice(run, *, timeout=3):
    """Cheap negative check *before* buying six planning calls.

    A clean lookup grants no network access. The transport must resolve again,
    check every address and its peer, verify TLS and meter the actual request.
    Bound outstanding resolver work even if the OS resolver hangs.
    """
    question = normalize('NFKC', run.get('question') or '')
    if _OFFLINE.search(question) or _OFFLINE.search(re.sub(r'\s+', '', question)):
        return '问题要求离线处理，未联网或调用模型。可使用本地研究。'
    hosts = _initial_hosts(run['joint']['target'], bool(_only(question)))
    if not hosts:
        return '当前资料范围没有适用的公开目录，未调用模型。'
    busy = '暂时无法完成公开目录地址检查，未调用模型。请稍后重试。'
    results = Queue()
    deadline = monotonic() + timeout

    def probe(host):
        valid = False
        try:
            rows = _directory_resolve(host)
            valid = bool(rows) and all(
                family in (socket.AF_INET, socket.AF_INET6) and kind == socket.SOCK_STREAM
                and article._checked_ip(address) for family, kind, _, _, address in rows
            )
        except (OSError, ServiceError):
            pass
        finally:
            _DNS_SLOTS.release()
            results.put(valid)

    # One stalled resolver must not hide a usable independent directory.
    started = 0
    for host in hosts:
        if not _DNS_SLOTS.acquire(blocking=False):
            break
        try:
            Thread(target=probe, args=(host,), daemon=True, name="public-directory-check").start()
            started += 1
        except RuntimeError:
            _DNS_SLOTS.release()
            break
    try:
        for _ in range(started):
            if results.get(timeout=max(0, deadline - monotonic())):
                return ''
    except Empty:
        return busy
    if started != len(hosts):
        return busy
    return '研究服务器未能为可用目录核实公网地址。未调用模型，请稍后重试。'


def _route_terms(terms, searcher=None):
    # A separate leading control token is never part of the evidence test.
    if terms and getattr(searcher, 'seat_direct_version', None) == 1:
        if any(t in _DIRECT or t in _SOURCES for t in terms[1:]):
            return "bing", ()
        if terms[0] in _DIRECT:
            return _DIRECT[terms[0]], terms[1:]
    if terms and terms[0] in _SOURCES:
        return _SOURCES[terms[0]], terms[1:]
    return "bing", terms


def _public_query(searcher, target, name, terms):
    """Keep the research jurisdiction on the wire, outside the evidence facets.

    The domestic statistical directory uses a shorter noun. Only recover the
    exact jurisdiction stripped from a single industry by _industry_name.
    Reopening an older study must still recheck its original query.
    """
    anchor = name.removeprefix('*')
    if getattr(searcher, "seat_lookup_version", None) == 1:
        scope = search.resolve_scope(target)
        subjects = scope.get('subjects') or []
        if scope['kind'] == 'industry' and len(subjects) == 1:
            label = subjects[0]
            region = next((p for p in ('中国', '全国', '国内') if label.startswith(p)), '')
            local = search._industry_name(label.removesuffix('市场').removesuffix('赛道').removesuffix('产业链'))
            if not label.startswith(region + name) and search._ALIASES.get(local) != name:
                region = ''
            if region:
                anchor = region + name
                if search._ALIASES.get(local) != name:
                    local = name
                # Ignore repeated whole subject labels, including the model's
                # spaced version. Never strip a qualifier from a direction.
                parts = tuple(t for t in terms if t not in (region, name, anchor, label, local, region + local))
                if parts and parts[0].startswith(name):
                    parts = (parts[0][len(name):], *parts[1:])
                if not parts:
                    return anchor, ()
                terms = parts
    return intent.scoped(anchor, terms)


def _lookup_issue(searcher, reason):
    if getattr(searcher, "seat_lookup_version", None) == 1:
        searcher.seat_lookup_problem = reason


def _lookup_source(searcher, request, name, scoped, facets, restore, source):
    """Only pre-response transport failures allow a separate directory attempt."""
    events = searcher.index_events
    channel = _LABELS[source]
    module = {"bing": public_index, "scholar": public_scholar, "worldbank": public_reports}[source]
    fetch = public_index.fetch if source == "bing" else module.lookup
    if channel in searcher._seat_denials:
        _lookup_issue(searcher, "目录限制访问或响应异常，本轮已暂停查阅")
        events.append("本轮该目录暂停查阅 · " + channel)
        return None
    if module._HOST in searcher._blocked_addresses:
        _lookup_issue(searcher, "检索地址未通过公网校验，未取得目录")
        events.append("地址未通过校验 · " + channel + " · 本轮暂停")
        return _UNREACHABLE
    key = (fetch, (scoped,))
    pages = searcher._seat_indexes
    expression = public_scholar.search_expression(scoped) if source == "scholar" else scoped
    if key not in pages or restore:
        mode = "恢复核对定向检索" if restore else "定向检索"
        event = f"{mode} · {channel} · {expression}"
        start = len(events)
        try:
            raw = request(fetch, scoped, event=event)
        except ServiceError as exc:
            if exc.code not in ("network_error", "joint_search_http", "official_address",
                                "joint_search_partial", "timeout", "service_error"):
                raise
            if exc.code == "official_address":
                searcher._blocked_addresses.add(module._HOST)
                _lookup_issue(searcher, "检索地址未通过公网校验，未取得目录")
                if getattr(searcher, "seat_lookup_version", None) == 1:
                    events[start:] = [f"地址未通过校验 · {channel} · 拟查 {expression}"]
            elif exc.http_status in _REDIRECTS and getattr(searcher, 'seat_direct_version', None) == 1:
                searcher._seat_denials.add(channel)
                _lookup_issue(searcher, "目录要求跳转，未跟随，本轮已暂停查阅该目录")
            elif exc.http_status in (401, 403, 429, 451):
                _lookup_issue(searcher, "目录限制访问，本轮已暂停查阅")
            elif exc.http_status is not None or exc.code == "joint_search_partial":
                _lookup_issue(searcher, "目录未返回可核验的完整响应")
            else:
                _lookup_issue(searcher, "检索连接未完成，未取得目录")
            if exc.http_status in (401, 403, 429, 451) or exc.code == "joint_search_partial":
                searcher._seat_denials.add(channel)
            events.append(f"未取得目录 · {channel} · {exc.http_status or exc.code}")
            if exc.http_status is None and exc.code in ("official_address", "network_error", "timeout"):
                events.append("未确认外发或响应 · " + channel)
                return _UNREACHABLE
            return None
        events.append("取得目录响应 · " + channel)
        if key not in pages and len(pages) >= 12:
            lookups = (public_index.fetch, public_scholar.lookup, public_reports.lookup)
            oldest = next((k for k in pages if k[0] in lookups), next(iter(pages)))
            pages.pop(oldest)
        pages[key] = raw
    else:
        events.append(f"本轮索引复用 · {channel} · {expression}")
    # A successful independent directory (including a genuine empty result)
    # supersedes the first transport error. The per-source trace retains both.
    _lookup_issue(searcher, "")
    hits = module.parse(pages[key], name, facets)
    rows = [r for r in hits if article._candidate(r) and _safe_lead(r)]
    events.append(f"定向目录匹配 · {channel} · {len(rows)} 条")
    return rows


def _open_leads(searcher, request, name, scoped, facets, restore, source):
    rows = _lookup_source(searcher, request, name, scoped, facets, restore, source)
    if rows is _UNREACHABLE and not restore:
        # One independent directory at most, charged against the original
        # deadline and meter. Never re-route a denial or a bad response.
        source = "worldbank" if source == "bing" else "bing"
        searcher.index_events.append("程序换源 · 连接未完成 · " + _LABELS[source])
        rows = _lookup_source(searcher, request, name, scoped, facets, restore, source)
        if not rows:
            return None, source
    return (None if rows is _UNREACHABLE else rows), source


def _route_key(target, keywords, found):
    from joint_engine import digest
    return digest(_key(target, keywords, found))


def _visible(searcher, rows, official, facets):
    # Diversify by publisher while retaining the original relative rank.
    # These are choices, never a list of pages automatically read.
    representatives = {}
    for r in rows:
        representatives.setdefault(r["publisher"], r)
    ranked = list(representatives.values())
    ranked.extend(r for r in rows if r not in ranked)
    found = []
    for item in [*ranked[:1], *official[:2], *ranked[1:], *official[2:]]:
        if not any(r["url"] == item["url"] for r in found):
            found.append(item)
        if len(found) == 8:
            break
    hits = [w for w in facets if any(w.casefold() in r["title"].casefold() for r in found)]
    if found or getattr(searcher, "seat_lookup_version", None) != 1:
        searcher.index_events.append("候选标题方向词 · " + ("、".join(hits) or "未命中"))
    return found


def discover(searcher, target, keywords, *, _restore=(), _resume_source=None):
    """A fresh topic-specific index search plus reusable general index pages."""
    if not isinstance(searcher, search.SearchSession) or not searcher._public_search:
        return []
    searcher.index_events = []
    if getattr(getattr(searcher, 'seat_issuer_scope', None), 'offline', False):
        searcher.index_events.append('用户要求离线处理 · 未发送目录或网页请求')
        return []
    name = topic_for(target)
    flexible = getattr(searcher, "seat_public_intent", False) is True
    ticker_period = name.isdigit() and re.fullmatch(
        r'[036489][0-9]{5} +(?:19|20)[0-9]{2}年(?:、(?:19|20)[0-9]{2}年){0,9}', target)
    if not name or flexible and (_PRIVATE_NOUN.search(intent.check_text(target))
                                  or _ENGLISH_PRIVATE.search(intent.check_text(target))
                                  or not ticker_period and intent.protected(target)):
        if flexible:
            searcher.index_events.append("拦截检索主体 · 未能安全确定公开对象 · 未外发")
        return []
    terms = _focus(keywords, searcher=searcher, events=searcher.index_events)
    direct = ''
    if flexible:
        source, terms = _route_terms(terms, searcher)
        if not terms:
            searcher.index_events.append("未取得安全方向词 · 未外发")
            return []
        if source in _DIRECT.values():
            direct = source
            searcher.index_events.append("本席指定目录 · " + _CHANNELS[direct] + " · 移除目录标记")
        elif _restore and _resume_source in _LABELS:
            source = _resume_source
            searcher.index_events.append("复核原候选所在目录 · " + _LABELS[source])
        elif source != "bing":
            searcher.index_events.append("本席指定目录 · " + _LABELS[source] + " · 移除目录标记")
        # Code-only studies never go to a general search service. The exact
        # ticker remains usable solely in the approved disclosure directory.
        exact, facets = (name, ()) if name.isdigit() else _public_query(searcher, target, name, terms)
        if not exact:
            searcher.index_events.append("拦截检索式 · 合并主体后不符合公开查询要求 · 未外发")
            return []
        if exact != " ".join(terms):
            searcher.index_events.append("按研究主体合并检索式，保留方向词 · " + exact)
    recovery = getattr(searcher, 'seat_recovery_version', None) == 1
    expanded = recovery or getattr(searcher, 'seat_action_version', None) == 1
    pages, specific_pages = [], []
    if flexible and not facets and not re.search(r"(?<!\d)\d{6}(?!\d)", target):
        searcher.index_events.append("缺少独立方向词 · 未外发 · 由本席决定改查")
        return []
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

        # Recovery may recheck exactly one legacy publisher by its fixed
        # directory. No saved path is used for the request. This also avoids
        # repeating unrelated web searches at the expense of the remaining seats.
        recheck = (_restore_channel(_restore, []) if flexible and _restore
                   and all(originals._route(url) for url in _restore) else "")
        scope = getattr(searcher, 'seat_issuer_scope', None) if flexible else None
        if _restore and all(search.original_url(url) for url in _restore):
            searcher.index_events.append("恢复选读 · 仅复查所选官方目录")
            return _remember(searcher, target, keywords, official[:8])
        if scope and scope.reason and not code:
            searcher.index_events.append(scope.reason + " · 仅采用官方目录")
            return _remember(searcher, target, keywords, official[:8])
        if code:
            if direct:
                searcher.index_events.append("带代码主体仅从可核实证券身份的目录选读 · 未向报道目录外发")
                return _remember(searcher, target, keywords, official[:8])
            reason = _issuer_limit(scope, target, terms, official)
            if _restore and (_resume_source not in _LABELS or recheck):
                reason = "不恢复未知的公开渠道"
            if reason:
                searcher.index_events.append(reason + " · 仅采用官方目录")
                return _remember(searcher, target, keywords, official[:8])
            searcher.index_events.append("已核对证券主体 · 按企业名称查阅公开背景资料")
        if direct and (not _publisher_subject(target) or recheck and direct != recheck or not media._public_name(exact)):
            searcher.index_events.append("指定目录无法核实该主体或完整检索式 · 未向该目录外发")
            return _remember(searcher, target, keywords, official[:8])
        if flexible and not recheck and not direct:
            opened, used = _open_leads(searcher, request, name, exact, facets, _restore, source)
            if code or opened is None or opened or source != "bing" or _restore or not media._public_name(name):
                found = _visible(searcher, opened or [], official, facets)
                if opened:
                    # Persist only a digest and the fixed adapter name. After
                    # restart no stored URL, text or permission is trusted.
                    routes = getattr(searcher, "_seat_routes", {})
                    key = _route_key(target, keywords, found)
                    if key not in routes and len(routes) >= 32:
                        routes.pop(next(iter(routes)))
                    routes[key] = used
                    searcher._seat_routes = routes
                return _remember(searcher, target, keywords, found)
            searcher.index_events.append("公开索引未返回可选网页 · 程序回退到出版机构目录")

        def query(func, *args, mode):
            channel = _CHANNELS['finance' if len(args)==1 else args[0]]
            host = finance._HOST if len(args)==1 else media._INDEXES[args[0]][0]
            if host in searcher._blocked_addresses:
                if direct:
                    _lookup_issue(searcher, "指定目录地址未通过校验，本轮已暂停查阅")
                searcher.index_events.append(f"地址未通过校验 · {channel} · 本轮暂停")
                raise ServiceError('目录地址不可用。',code='network_error')
            if channel in searcher._seat_denials:
                if direct:
                    _lookup_issue(searcher, "指定目录限制访问或响应异常，本轮已暂停查阅")
                searcher.index_events.append(f"本轮该目录暂停查阅 · {channel}")
                raise ServiceError('本轮该公共目录暂不可用。', code='network_error')
            event = f"{mode} · {channel} · {args[-1]}"
            start = len(searcher.index_events)
            try:
                return request(func, *args, event=event)
            except ServiceError as exc:
                if exc.code == 'official_address':
                    if direct:
                        _lookup_issue(searcher, "指定目录地址未通过校验，本轮已暂停查阅")
                    searcher._blocked_addresses.add(host)
                    searcher.index_events[start:] = [f"地址未通过校验 · {channel} · 本轮暂停"]
                    # Treat this provider as unavailable, not the whole
                    # discovery. Do not retry or connect to another address.
                    raise ServiceError('目录地址不可用。',code='network_error') from exc
                if len(searcher.index_events) > start and searcher.index_events[start] == event:
                    searcher.index_events[start] = event + ' · 未取得目录'
                if exc.http_status in (401,403,429,451) or direct and exc.http_status in _REDIRECTS:
                    searcher._seat_denials.add(channel)
                if direct:
                    _lookup_issue(searcher, '指定目录未返回可核验响应')
                    searcher.index_events.append(f"未取得目录 · {channel} · {exc.http_status or exc.code}")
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
            full_args = (*args[:-1], scoped)
            key = (func, full_args)
            cached = searcher._seat_indexes
            if direct and not _restore and key in cached:
                raw = cached[key]
                searcher.index_events.append(f"本轮索引复用 · {_CHANNELS[direct]} · {scoped}")
            else:
                raw = query(func, *full_args, mode=mode)
                if direct:
                    if key not in cached and len(cached) >= 12:
                        cached.pop(next(iter(cached)))
                    cached[key] = raw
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
            if not recheck and not direct:
                basic = media.discover(name, focus, request=common, limit=10)
            preset = exact if flexible else _direction(name, terms, expanded=expanded)[1]
            if not direct and not recheck and (preset or (finance._index, (qualified,)) in searcher._seat_indexes):
                other = finance.discover(qualified, focus, request=common, limit=8)
            extra, publisher = ("", "") if flexible else _title_term(
                target, name, keywords, basic + other, searcher=searcher)
            if extra:
                searcher.index_events.append(f"题名核对 · {publisher} · {extra}")
            channel, scoped = (direct, exact) if direct else _direction(name, terms, title_term=extra, expanded=expanded)
            if flexible:
                # The legacy routing hints choose a form only. They must never
                # shorten, translate, or silently substitute a seat's query.
                scoped = media._public_name(exact)
                if not scoped:
                    searcher.index_events.append("出版机构目录不支持完整检索式 · 未截短或发送定向请求")
            mode = '定向检索'
            # Reuse the single index slot only when a subsequent independent
            # query would repeat a known-empty search. A refusal, timeout or
            # transport error is never a reason to dispatch another search.
            empty = getattr(searcher, '_seat_empty_directions', None)
            if empty is None:
                searcher._seat_empty_directions = empty = {}
            tried = empty.get(scoped, set())
            previous = _restore_channel(_restore, basic + other) if _restore else ''
            if direct:
                # A publisher selected by the seat is not a fallback. Never
                # replace it on a miss or reconstruct a broader search on restart.
                if _restore:
                    mode = '恢复核对定向检索'
            elif scoped and previous and (recheck or previous != channel):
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
        if recheck and not direct and (completed or not scoped) and any(
                url not in {r['url'] for r in targeted} for url in _restore):
            # A background headline may have come from this publisher's
            # generic directory, rather than the seat-specific result page.
            if recheck == "finance":
                other = finance.discover(qualified, focus, request=common, limit=8)
            else:
                basic = media.discover(name, focus, request=common, limit=10, channel=recheck)
        ranking_terms = (facets if flexible and getattr(searcher, "seat_lookup_version", None) == 1
                         else (*terms, extra) if extra else terms)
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
            if not flexible or getattr(searcher, "seat_lookup_version", None) != 1:
                facets = scoped[len(name):].split()
            initial = {(r['url'], r['title']) for r in targeted + additional
                       if any(t in r['title'] for t in facets)}
            legal = initial.intersection((r['url'], r['title']) for r in ranked)
            visible = legal.intersection((r['url'], r['title']) for r in kept)
            searcher.index_events.append(
                f"定向候选标题含方向词 {len(visible)} 条 · 初筛 {len(initial)} 条 · 合规 {len(legal)} 条")
            missed = not visible
        if missed and not direct:
            if len(empty) >= 32 and scoped not in empty:
                empty.pop(next(iter(empty)))
            empty.setdefault(scoped, set()).add(channel)
        if directions:
            matches = sum(any(t in item['title'] for t in directions) for item in found)
            searcher.index_events.append(f"候选 {len(found)} 条 · 标题含方向词 {matches} 条")
            if expanded:
                hits = [t for t in directions if any(t in item['title'] for item in found)]
                searcher.index_events.append("候选标题方向词 · " + ("、".join(hits) or "未命中"))
        return _remember(searcher, target, keywords, found)
    finally:
        searcher._lock.release()



def _safe_lead(row):
    return (type(row) is dict and set(row)=={'title','url','publisher','published'}
            and all(type(text) is str and 1 <= len(text) <= 250 for text in row.values())
            and (originals.accepts_url(row['url']) or search.original_url(row['url']) or article._candidate(row))
            and originals._plain(row['title']))


def _chosen(searcher, target, keywords, leads, indices):
    key = _key(target, keywords, leads)
    choices = getattr(searcher, '_seat_choices', {})
    current = choices.get(key)
    expired = current == leads and any(article._candidate(leads[n-1])
        and not public_index.approved(leads[n-1]) for n in indices)
    if current is None or expired:
        if not expired and not getattr(searcher, '_seat_restored', False) and (
                any(k[:2] == key[:2] for k in choices) or leads in choices.values()):
            return []
        # After a restart, repeat only the bounded public directory lookup.
        # Even an in-domain saved URL is never fetched on its own authority.
        hint = getattr(searcher, "_seat_routes", {}).get(_route_key(target, keywords, leads))
        current = discover(searcher, target, keywords,
                           _restore=tuple(leads[i-1]['url'] for i in indices),
                           **({"_resume_source": hint} if hint else {}))
        searcher._seat_restored = True
    elif current != leads:
        return []
    # Reordering the fresh index must not change the model's selection.
    return [r for i in indices for r in current if r == leads[i-1]]


def _article(searcher, request, target, focus, url, *, grounded=(), public=None):
    if not searcher._lock.acquire(timeout=search._MAX_SECONDS):
        return None
    try:
        cache = searcher._seat_originals
        if url not in cache:
            host = urlsplit(url).hostname
            if host in getattr(searcher, "_seat_article_denials", ()):
                _lookup_issue(searcher, "原文来源限制访问，本轮已暂停查阅")
                searcher.index_events.append(f"来源限制访问 · {host} · 本轮暂停")
                return None
            if host in searcher._blocked_addresses:
                _lookup_issue(searcher, "原文地址未通过公网校验，未取得正文")
                searcher.index_events.append(f"地址未通过校验 · {host} · 本轮暂停")
                return None
            start = len(searcher.index_events)
            try:
                if public is not None:
                    raw = request(article.read, public, event=f"选读原文 · {url}")
                else:
                    raw = request(originals.read_article, url, event=f"选读原文 · {url}")
            except ServiceError as exc:
                if getattr(searcher, "seat_flow_version", None) == 1 and exc.http_status in (401, 403, 429, 451):
                    searcher._seat_article_denials = getattr(searcher, "_seat_article_denials", set()) | {host}
                if exc.code != 'official_address':
                    raise
                searcher._blocked_addresses.add(host)
                _lookup_issue(searcher, "原文地址未通过公网校验，未取得正文")
                searcher.index_events[start:] = [f"地址未通过校验 · {host} · 本轮暂停"]
                return None
            while cache and (len(cache) >= 18 or sum(map(len, cache.values())) + len(raw) > 20 * 1024 * 1024):
                cache.pop(next(iter(cache)))
            cache[url] = raw
        else:
            searcher.index_events.append(f"本轮原文复用 · {url}")
        options = {"regional": True} if getattr(searcher, "seat_lookup_version", None) == 1 else {}
        if public is not None:
            return article.parse(public, cache[url], target, topic_for(target), grounded, **options)
        if grounded:
            options["grounded"] = grounded
        if getattr(searcher, 'seat_public_intent', False) is True:
            options["directional"] = True
        return originals.parse_article(url, cache[url], target, focus, seat=True, **options)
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
    flow = getattr(searcher, "seat_flow_version", None) == 1
    flexible = getattr(searcher, "seat_public_intent", False) is True
    if not flexible and any(article._candidate(row) for row in leads):
        return []
    terms = _focus(keywords, searcher=searcher)
    if flexible:
        _, terms = _route_terms(terms, searcher)
    scope = getattr(searcher, 'seat_issuer_scope', None) if flexible else None
    if scope and scope.offline:
        return []
    if any(not search.original_url(leads[i-1]['url']) for i in indices):
        if scope and scope.reason:
            return []
        if (search._target(target, '') or ('', ''))[1]:
            routes = getattr(searcher, '_seat_routes', {})
            if (_issuer_limit(scope, target, terms, leads)
                    or routes.get(_route_key(target, keywords, leads)) not in _LABELS
                    or any(not (article._candidate(leads[i-1]) or search.original_url(leads[i-1]['url']))
                           for i in indices)):
                return []
    selected = _chosen(searcher,target,keywords,leads,indices)
    focus = ' '.join(terms)
    directions = []
    if flexible:
        _, directions = _public_query(searcher, target, topic_for(target), terms)
    elif selected and (getattr(searcher, 'seat_action_version', None) == 1
                     or getattr(searcher, 'seat_recovery_version', None) == 1):
        name = topic_for(target)
        extra, _ = _title_term(target, name, keywords, selected, searcher=searcher)
        directions = [t for t in (*terms, extra) if t and t not in name]
    request = _requester(searcher)
    results = []
    for lead in selected:
        url = lead['url']
        try:
            if flexible and article._candidate(lead):
                if not directions or not public_index.approved(lead):
                    searcher.index_events.append("未取得本轮目录许可或独立方向词 · 跳过该原文")
                    continue
                row = _article(searcher, request, target, focus, url, grounded=directions, public=lead)
            elif search.original_url(url):
                cached = url in searcher._cache
                row = next(iter(searcher(target, focus or '主营业务', limit=1, selected_url=url)), None)
                if row and row['url'] == url:
                    mode = '本轮原文复用' if cached else '选读原文'
                    searcher.index_events.append(f"{mode} · {url}")
                    row['directory_binding'] = _binding(target,row)
            else:
                # These are local ranking hints only, derived from approved
                # facets and selected public titles. Never transmit them to a URL.
                row = _article(searcher, request, target, focus, url,
                               grounded=tuple(directions) if flow else ())
        except ServiceError as exc:
            if flow and exc.code in ("free_rate_limit", "free_request_limit", "lookup_limit"):
                if exc.code == "free_rate_limit":
                    searcher.public_ceiling = True
                searcher.seat_read_limit = (
                    "今日公开查阅已达上限" if exc.code == "free_rate_limit" else "本次公开查阅已达上限"
                )
                searcher.index_events.append(f"原文读取停止 · {exc.code} · {url}")
                break
            if exc.code not in ('network_error', 'official_http', 'official_incomplete',
                                'request_deadline_exceeded', 'timeout', 'joint_search_http',
                                'joint_search_partial'):
                raise
            _lookup_issue(searcher, "原文来源限制访问，本轮已暂停查阅" if exc.http_status in (401, 403, 429, 451)
                          else "未取得完整原文，请核查读取记录")
            searcher.index_events.append(f"原文读取失败 · {exc.code} · {url}")
            continue
        except (TimeoutError, OSError, ValueError) as exc:
            if not flow:
                raise
            searcher.index_events.append(f"原文读取失败 · {type(exc).__name__} · {url}")
            continue
        if not row and url in searcher._seat_originals:
            searcher.index_events.append(f"原文未通过核验 · {url}")
        if (row and row.get('url') == url
                and not any(other['content_hash'] == row['content_hash'] for other in results)):
            results.append(row)
            if directions:
                excerpt = _excerpt(row)
                hits = [t for t in directions if t.casefold() in excerpt.casefold()]
                searcher.index_events.append(
                    f"原文摘录方向词 · {'、'.join(hits) or '未命中'} · {url}")
    return results
