"""Resolve a question's scope locally, before dispatching any model or search.

Names extracted from user text express intent only. They are not verified
identities. The explicit Changhong mapping follows data/changhong.json and
docs/ACCEPTANCE.md; never extrapolate a ticker from a company suffix.
"""
from copy import deepcopy
import re
import unicodedata

from research import COMPANIES
from subject_labels import (_TICKER_NUMBER, bank_sector, code_label, english_label, exchange_conflict, is_sector_label, legal_label,
                            normalise_codes, ordered_filing_subject, short_label)


_GROUP = '四川长虹电子控股集团有限公司'
_LISTED = '四川长虹电器股份有限公司（600839）'
_BOUNDARIES = {
    'company': '按指定企业分析，先核对披露主体与报表范围。',
    'group': '按集团合并口径分析，单家上市子公司的数据不能代替集团。',
    'listed': '按上市公司合并口径分析，不引用母集团合并数据代替上市公司。',
    'industry': '以行业为整体，区分地域、细分品类和统计范围，个别企业数据不能代表全行业。',
    'comparison': '分别核对各主体的披露范围，对齐期间、币种和指标定义后再比较，不合并两方数据。',
    'benchmark': '将企业指标与同口径的行业基准对照，核对样本构成、期间和计算方法。',
    'materials': '仅依据已授权的上传资料，核对表内对象、日期、单位和覆盖范围。',
    'topic': '围绕本次问题分析，不预设具体企业或行业。',
}


def _scope(kind, label, *, origin='explicit', boundary='', subjects=None, options=()):
    if subjects is None:
        subjects = [] if kind in ('materials', 'topic') else [label]
    return dict(kind=kind, label=label, boundary=boundary or _BOUNDARIES[kind],
                subjects=subjects, options=list(options), origin=origin)


# Strip instructions only from the beginning of a candidate phrase. Do not feed
# arbitrary question text (e.g. a follow-up about a metric) back as a legal name.
# Require the verb and 的 together. Never discard a name, ticker, or exchange
# by matching everything up to the last 的 in an upload follow-up.
_UPLOAD_INTRO = (
    r'(?:(?:根据|依据|结合|基于|参考|按照|按|使用|用)\s*)?(?:我们?|本人)?'
    r'(?:刚刚|刚才|刚|本次|这次|最新|新)?(?:补充上传|补充|上传)的\s*'
)
_INTRO = re.compile(
    r'^(?:' + _UPLOAD_INTRO + r'|'
    r'请问|请你|请|能否|能帮我|可否|可以|帮我|从行业角度|帮忙|我们|一下|分别|重点|深入|详细|全面|继续|再|改为|换成|'
    r'如何|为什么|(?:是否|应否|能否|要不要|值得)?进入(?=.{1,14}(?:行业|市场|赛道))|给我一份|给我|希望|想|我|研究|分析|评估|调研|了解|解读|梳理|比较|比一比|对比|对照|对标|看看|关于|针对|'
    r'从(?:银行|制造企业|多元化集团|订阅软件)(?:的)?角度看|以(?=[\w·]{2,36}为例)|'
    r'在|从|对|就|把|拿|将|看|尤其|关注|提取|查询|查找|查阅|查一下|查|检索|搜索|获取|核对|核实|知道|'
    r'给出|列出|告诉我|A股(?=上市公司)|(?:两|2)家(?:企业|公司)|'
    r'结合|综合|回到|考虑|基于|制定|判断|(?:用|采用|通过|做个|做)?(?i:SWOT|TOWS|VRIO|PESTEL|波特五力)(?:模型)?(?=分析|评估|判断|\s)|'
    r'(?:过去|最近|未来|近)[一二三四五六七八九十\d]{1,3}年|20\d\d(?:年?[-—~至到]20\d\d)?年|用[^,。]{1,14}分析|\s)+')
# A new target can be wrapped in a hypothetical. Strip only the switch
# instruction, not ordinary "如果…" follow-ups about the existing company.
_SWITCH = re.compile(
    r'^(?:那|如果|假如|假设|请|再|把|将|研究对象|研究行业|行业|\s)*'
    r'(?:从[\w· ]{1,24})?'
    r'(?:切换到|切换至|改成|改为|改看|换成|换为|换到|转到|转为|转向|而是|只看)\s*')
# A reference to the last turn can look like a legal name ending in 公司.
# Strip only that instruction during entity matching, keeping any new ticker,
# subject or year in the rest of the question.
_PRIOR_REFERENCE = re.compile(
    r'^(?:请|再|继续|仍然|还是|沿用|延续|承接|基于|根据|针对|分析|研究|看|按|就|\s)*'
    r'(?:(?:上|前)一?(?:轮|次|文)|上述|前述|刚才)(?:的|所述的?|提到的?)?'
    r'(?:这家|那家|该)?(?:上市公司|公司|企业|集团|行业|研究对象|标的)'
    r'(?:(?:和|与|及)(?:财年|年份|年度|期间|报告期))?(?![A-Za-z0-9])')
_CATEGORY = re.compile(
    r'^(?:一家|一个|某家?)?(?P<label>(?:中国|国内|全球)?(?:(?:商业)?银行业(?!务|绩)|(?:家电|汽车|装备)?制造业)|'
    r'(?:家电|汽车|装备)?制造企业|多元化集团|(?:商业)?银行(?!间|家)|订阅[式制]?软件|(?i:saas)(?![a-zA-Z]))'
    r'\s*(?P<suffix>行业|市场|赛道|公司|企业)?')
_CODE = re.compile(r'(?<!\d)(?:SH\.?\s*)?600839(?!\d)', re.I)
_CH = re.compile(r'长虹(?!美菱|华意|能源|佳华)')
_TICKER = re.compile(
    r'(?:上市公司)?(\*?[A-Za-z0-9\u3400-\u9fff·-]{2,36}(?:\([\u3400-\u9fff]{2,6}\)\w{1,16})?)\s*'
    r'\(\s*(?:证券代码\s*:?\s*)?(?:SH|SZ|BJ)?([0-9]{6})(?:\.(?:SH|SZ|BJ))?\s*\)', re.I)
_ALIASES = set(COMPANIES) | {
    '美的集团', '海尔智家', '格力电器', '海信家电', '海信视像', 'TCL科技',
    '欧派家居', '欧派', '索菲亚', '尚品宅配', '志邦家居', '顶固集创', '顾家家居',
    '小米', '华为', '美的', '海尔', '格力', '海信', '腾讯', '百度', '京东',
    '小鹏', '蔚来', '特斯拉', '理想汽车', '长虹美菱', '长虹华意', '长虹能源', '蒙牛乳业', '伊利股份', '蒙牛', '伊利',
}
_NAME = re.compile(r'[\w·&-]{1,42}?(?:股份有限公司|有限责任公司|有限公司|集团公司|公司|集团|银行|企业)')
_TRADE = re.compile(r'[\w·&-]{1,12}?(?:家居|科技|智造|家电|电器|精密|实业)')
_INDUSTRY = re.compile(r'[\w·+\-]{1,24}?(?:行业|产业(?!链)|赛道|市场(?!营销|份额))')
_SEPARATOR = re.compile(r'以及|[、与和及跟]|(?i:vs\.?)|对比|相比|对标')
_EXCLUDE = re.compile(r'(?:不要|不看|不混用|别把|并非|而非|不包括|排除|勿|不含|不是)'
                      r'[^,。!?;\n]*?(?=改看|换成|改为|而是|只看|[,。!?;\n]|$)')
_PAIR = re.compile(r'(?:比较|对比|对照|对标|分析).{0,6}(?:两|2)家(?:企业|公司)|(?:两|2)家(?:企业|公司).{0,10}(?:比较|对比|对照|对标|差异)')
_GENERIC = re.compile(r'^(?:某家?|任意|一家非上市|非上市|未上市|该|其|本|它|这|那|同|两|多|上述|目标|其中|一家|另一|另|第一|第二|这些|'
                      r'这家|那家|两家|所在|所属|整个|相关|这个|那个|同名|上市|母|子|所属的|同行|龙头|创业|假设|'
                      r'该家|目前|上市子|分|核心|其他|同类|中小|小型|大型|主要|一家上市|按|仅看|重点|公开|多家|'
                      r'有哪些|同行业|本地|一种|一个|先写|先列|先列出|给出|说明)'
                      r'(?:公司|集团|企业|行业|产业|赛道|市场)$')
_COHORT = re.compile(
    r'^(?:一家|一个|某家?)?(?P<kind>非上市|未上市|民营|中小型|小型|大型|初创)的?'
    r'(?P<sector>[\u3400-\u9fffA-Za-z]{0,12}?)(?:公司|企业)')
_SECTOR_TERM = re.compile(
    r'^[\u3400-\u9fffA-Za-z]{2,18}?(?=$|\s|的|近[\d一二三四五]|过去|未来|20\d{2}|'
    r'产量|销量|出口额|进口额|竞争格局|市场规模|同比|发展趋势|发展前景|走势|投资机会|供需|增速)')


def _changhong(text, previous):
    """Distinguish a known parent/subsidiary collision from an ordinary alias."""
    group = bool(re.search(r'长虹的?(?:电子)?(?:控股)?集团|长虹控股|集团(?:合并)?口径|长虹\s*\(集团\)', text))
    listed = bool(_CODE.search(text) or re.search(
        r'长虹电器(?:股份)?|长虹股份|上市公司|上市主体|上市子公司|股价|市盈率|股票|每股收益|长虹\s*\(上市\)', text))
    if group and listed and not _CODE.search(text) and re.search(
            r'长虹(?:电子)?(?:控股)?集团(?:旗下|下属|有|的|控股的|包括|包含)', text):
        listed = False
    if group != listed:
        return _scope('group', _GROUP) if group else _scope('listed', _LISTED)
    if not group:
        known = [label for label in previous.get('subjects', []) if label in (_GROUP, _LISTED)]
        if len(known) == 1:
            return _scope('group' if known[0] == _GROUP else 'listed', known[0], origin='inherited')
    return _scope('company', '四川长虹', boundary='集团与上市公司的合并范围不同，请选择本次研究口径。',
                  options=[_scope('group', _GROUP, origin='confirmed'),
                           _scope('listed', _LISTED, origin='confirmed')])


def _listed(match, previous):
    """Keep both user-supplied identifiers. The disclosure index must confirm them."""
    name, code = match.groups()
    if code == '600839' and name in ('四川长虹', '长虹', '四川长虹电器股份有限公司',
                                        '四川长虹集团', '长虹集团', _GROUP):
        return _changhong(match[0], previous)
    return _scope('listed', f'{name}（{code}）')


def _candidate(phrase, previous, *, paired, infer_short=True):
    text = _INTRO.sub('', _SWITCH.sub('', phrase.strip(' :“”「」"'))).strip()
    if not text:
        return None
    if match := _TICKER.match(text):
        return _listed(match, previous)
    if _CH.search(text) or _CODE.search(text):
        return _changhong(text, previous)
    if label := code_label(text):
        # A bare number does not by itself establish listed status.
        return _scope('company' if label.isdigit() else 'listed', label)
    # A caveat about uploaded assumptions is not the name of another business.
    # Apply clause by clause so an explicit switch in a later clause still wins.
    if re.match(r'^(?:这|此|本次|以上|上述|这些|该)?(?:仅为假设|假设|试算|测算|结果|数字|数据|项目)?'
                r'(?:并不|不|未必|不能|无法)(?:代表|等于|等同于|视为|当作|说明|反映|证明)'
                r'(?:这家|该|本|上述|上市)?(?:公司|企业|集团|行业)(?:的|实|真|已|业|经|当|财|整|项|收|利|$)', text):
        return None
    if bank := bank_sector(text):
        return _scope('industry', bank[0])
    if name := legal_label(text):
        return _scope('company', name)
    if cohort := _COHORT.match(text):
        return _scope('industry', cohort['kind'] + cohort['sector'] + '企业',
                      boundary='按同类企业分析，不预设某家公司的名称、业绩或报表。需要单家结论时请提供企业全称或授权资料。')
    if re.match(r'(?:公司|企业|集团)(?:所处|所在|所属|自身|本身)?的?(?:行业|市场|赛道)', text):
        return None
    if re.match(r'银行(?:贷款|借款|授信|账户|存款|融资|利率|流水|余额|支付|卡|客户)', text):
        return None
    # A generic type such as "订阅软件公司" is not a new named enterprise.
    # A longer legal name, however, takes precedence over a category prefix.
    category, legal = _CATEGORY.match(text), _NAME.match(text)
    if category and (not legal or legal.end() <= category.end()):
        label = category['label'] + (category['suffix'] or '')
        return _scope('industry', label,
                      boundary='按同类企业分析，先核对业务模式、地区和样本口径。未指定单家企业。')
    if _GENERIC.match(text) or re.match(r'(?:这|那|所在|所处|该|其|它|本|两家|同名|母|子|同一|整个|其他|上次|两者|假设|如果|注意|旗下)', text):
        return None
    if name := english_label(text):
        return _scope('listed' if '(' in name or name.isupper() else 'company', name)
    if term := _SECTOR_TERM.match(text):
        if is_sector_label(term[0]) and re.match(r'\s*(?:20\d\d|近|未来|过去|的)', text[term.end():]):
            return _scope('industry', term[0])
    listed = text.startswith('上市公司')
    text = text.removeprefix('上市公司').strip()
    legal = _NAME.match(text)
    market = _INDUSTRY.match(text)
    alias = max((x for x in _ALIASES if text.startswith(x)), key=len, default='')
    if alias and re.match(r'(?:两家|所在|所处|在|的|近|过去|进入|拟进入|应否进入|是否应?进入)', text[len(alias):]):
        name = alias
    elif market and not _GENERIC.match(market[0]) and (not legal or market.end() < legal.end()):
        # A cross-sector modifier describes the inquiry. It is not
        # itself an industry, and question text is not an issuer name.
        if re.search(r'跨(?:行业|产业|市场|赛道)$', market[0]):
            return None
        # A question about frameworks or policy does not name a new market.
        if re.search(r'(?:分析|判断|研究|评估|看|对|这个|该|本|所在|所处)(?:行业|市场|赛道)$', market[0]):
            return None
        return _scope('industry', market[0])
    elif (legal and not _GENERIC.match(legal[0]) and '两家' not in legal[0]
          and not re.fullmatch(r'(?:中小|家电|家居|定制家居|中国|国内|制造|民营|小微)企业', legal[0])):
        name = legal[0]
    elif paired and not alias and (trade := _TRADE.match(text)):
        name = trade[0]
    else:
        name = alias
    if not name:
        if (term := _SECTOR_TERM.match(text)) and is_sector_label(term[0]):
            return _scope('industry', term[0])
        if infer_short and (short := short_label(text)):
            return _scope('listed' if listed else 'company', short, origin='inferred')
        return None
    kind = 'listed' if listed else 'group' if name.endswith(('集团', '集团公司')) else 'company'
    return _scope(kind, name)


def _compare(first, second, *, origin='explicit'):
    if first['kind'] == 'industry':
        first, second = second, first
    kind = 'benchmark' if second['kind'] == 'industry' else 'comparison'
    names = [first['label'], second['label']]
    if first['options'] or second['options']:
        # A question comparing the parent to its listed subsidiary is already
        # unambiguous when the opposite party fixes one of the two identities.
        choices = [_compare(a, b, origin='confirmed')
                   for a in first['options'] or [first] for b in second['options'] or [second]
                   if a['label'] != b['label']]
        if len(choices) == 1:
            return dict(choices[0], origin='inferred')
        return _scope(kind, ' vs '.join(names), subjects=names, options=choices,
                      boundary='请确认比较双方，集团与上市公司可能采用不同合并范围。')
    return _scope(kind, ' vs '.join(names), subjects=names, origin=origin)


def resolve_pair(first, second, previous=None):
    """Names entered explicitly need no guessing about unknown company suffixes."""
    pair = []
    for raw in (first, second):
        name = unicodedata.normalize('NFKC', str(raw or '')).strip()
        if exchange_conflict(name):
            raise ValueError('股票代码与交易所标记不一致，请核对后重填。')
        name = normalise_codes(name)
        if not re.fullmatch(r"[\w· &'().,\-]{1,80}", name) or not re.search(r'\w', name):
            raise ValueError('请分别填写两家企业名称，每个名称不超过 80 个字符。')
        if match := _TICKER.fullmatch(name):
            pair.append(_listed(match, previous or {}))
        elif _CH.search(name) or _CODE.search(name):
            pair.append(_changhong(name, previous or {}))
        else:
            pair.append(_scope('company', name))
    if pair[0]['label'].casefold() == pair[1]['label'].casefold() or _duplicate_identity(*pair):
        raise ValueError('请输入两家不同的企业。')
    return _compare(*pair, origin='confirmed')


def _duplicate_identity(first, second):
    a, b = [re.fullmatch(r'(.+)（([0-9]{6})）', x['label']) for x in (first, second)]
    return bool(a and b and (a[1] == b[1] or a[2] == b[2]))


def _coded_scope(text, previous):
    """Resolve a ticker pair before splitting at 与 or 和 inside an issuer's name."""
    for clause in re.split(r'[,。!?;:\n](?=(?:请)?(?:改为|换成|改看|换为|只看))', text):
        phrase = _INTRO.sub('', _SWITCH.sub('', clause.strip())).strip()
        phrase = ordered_filing_subject(phrase)
        first = _TICKER.match(phrase)
        if not first:
            continue
        rest = phrase[first.end():].lstrip()
        separator = re.match(r'以及|[、与和及跟,]|(?i:vs\.?)|对比|相比', rest)
        a = _listed(first, previous)
        if a.get('label') == _LISTED and re.search(r'集团(?:合并)?口径', rest):
            return _changhong(phrase, previous)
        if separator:
            other = re.sub(r'^' + _UPLOAD_INTRO, '', rest[separator.end():].lstrip())
            second = _TICKER.match(other)
            if not second:
                continue
            b = _listed(second, previous)
            if _duplicate_identity(a, b):
                return dict(_scope('comparison', '两家企业对比', subjects=[],
                                   boundary='证券简称或代码重复，请确认两个不同主体。'), requires_pair=True)
            return _compare(a, b)
        if not re.search(r'比较|对比|与|跟|对标|两家|哪家', rest):
            return a
    return None


# Recover short trading names on both sides of an explicit comparison. Do
# not promote measures, time windows or business questions to companies.
def _short_pair(text, previous):
    clause = _INTRO.sub('', text.split(',')[0].strip()).strip()
    parts = re.split(r'与|和|跟|、|相比|对比|(?i:vs\.?)', clause)
    if len(parts) != 2 or not all(parts):
        return None
    pair = []
    for part in parts:
        name = re.split(r'的|谁|哪[一家个]|近[一二两三四五六七八九十\d]|20\d\d|过去|未来|'
                        r'经营|财务|利润|现金流|营收|盈利|市场份额|相比|竞争力|有何|有什么|[?。!]', part.strip())[0]
        if (not re.fullmatch(r'[\w·&-]{2,20}', name) or _GENERIC.fullmatch(name)
                or re.search(r'(?i:ROE|ROA|ROIC|EPS)|期初|期末|净资产|归母|扣非|加权平均|同比|环比', name)
                or re.match(r'(?i:SWOT|TOWS|VRIO|PESTEL|NPV|IRR)|(?:波特)?五力|价值链|扩产|分期扩产|一次性扩产', name)
                or re.search(r'集团口径|行业|市场|渠道|业务|产品|品牌|税率|负债|规模|费用|成本|毛利|收入|销售|'
                             r'增长|季度|报表|战略|水平|能力|趋势|同行|龙头|公司[甲乙]方|效率|现金|情况|率$|^\d+$|两家|研发投入|路线|风险|技术|优势|劣势', name)):
            return None
        parsed = _candidate(part, previous, paired=True)
        if parsed and parsed['kind'] == 'industry':
            return None
        if not parsed or (parsed['kind'] == 'company' and not parsed['options']
                          and name.startswith(parsed['label']) and name != parsed['label']):
            parsed = _scope('company', name)
        pair.append(parsed)
    if pair[0]['label'] == pair[1]['label']:
        return None
    return _compare(*pair, origin='inferred')


def _phrases(clause, paired):
    """Do not split a registered name at an internal conjunction such as 和."""
    lead = _INTRO.sub('', clause.strip()).strip()
    name = legal_label(lead)
    if name:
        if paired:
            for separator in _SEPARATOR.finditer(name):
                first = name[:separator.start()].strip()
                if first in _ALIASES or _TRADE.fullmatch(first):
                    return [first, lead[separator.end():]]
        rest = lead[lead.index(name) + len(name):].strip()
        if sep := _SEPARATOR.match(rest):
            return [name, rest[sep.end():]]
        return [clause]
    return _SEPARATOR.split(clause)


def resolve_scope(question, previous=None, *, local=False, case=None):
    """Return one serializable scope or a small set of explicit alternatives."""
    scope = _resolve_scope(question, previous, local=local, case=case)
    if (not case and scope['kind'] in ('listed', 'company', 'topic') and not scope.get('options')
            and len(scope['subjects']) <= 1 and re.search(r'\d{6}', str(question)[:4096])):
        text = normalise_codes(_EXCLUDE.sub('', unicodedata.normalize('NFKC', str(question)[:4096])))
        # Two different codes must never silently become a single lookup.
        # Deliberate comparisons and explicit changes of subject have their own gates.
        codes = set(re.findall(r'(?<!\d)' + _TICKER_NUMBER, text))
        if len(codes) > 1 and re.search(r'\d{6}', scope['label']) and not _SWITCH.search(text):
            return dict(scope, options=[dict(scope, origin='confirmed')],
                        boundary='问题含多个证券代码，请先确认本次研究的主体与代码。')
        if (codes and '有限公司' in text and '(' in text and
                (not any(code in scope['label'] for code in codes) or scope['label'].isdigit())):
            # Do not pass a guessed prefix to public search. A code-only
            # lookup needs an explicit new selection, never an automatic fallback.
            return dict(scope, options=[_scope('company', c, origin='confirmed') for c in sorted(codes)],
                        boundary='名称与代码未完整配对。请修正全称和括号，或明确选择仅按证券代码研究。')
    return scope


def _resolve_scope(question, previous=None, *, local=False, case=None):
    if case and case.get('entity'):
        entity = case['entity']
        scope = case.get('scope', '')
        kind = 'group' if '集团' in scope else 'listed' if '上市' in scope else 'company'
        return _scope(kind, entity, origin='case', boundary=f'按档案记录的{scope or "主体"}范围分析，仅使用本版档案。')
    original = unicodedata.normalize('NFKC', str(question)[:4096]).strip()
    text = normalise_codes(original)
    if text != original and exchange_conflict(_EXCLUDE.sub('', original)):
        # Do not let stripping conflicting exchange markers silently authorize
        # an otherwise valid directory lookup. Require the existing scope gate.
        candidate = resolve_scope(text, local=local)
        if candidate['subjects'] and not candidate.get('requires_pair'):
            choices = candidate['options'] or [dict(candidate, origin='confirmed')]
            return dict(candidate, options=choices,
                        boundary='股票代码与交易所标记不一致。请核对原问题，确认是否按以下代码继续。')
    text = re.sub(r'(?<!\d)((?:19|20)\d{2})\s+年', r'\1年', text)
    previous = previous if previous and not (previous.get('options') or previous.get('requires_pair')) else {}
    if previous:
        text = _PRIOR_REFERENCE.sub('', text).lstrip(' ,。;:')
        # Follow-up verbs may otherwise become part of the issuer before
        # a ticker ("沿用苏泊尔（002032）" would start an unrelated project).
        text = re.sub(r'^(?:请|继续|仍然|还是|再|\s)*(?:沿用|延续|承接)\s*', '', text)
    if set(previous.get('subjects', [])) & {_GROUP, _LISTED}:
        if re.fullmatch(r'(?:那|再看|改为|换成|改看|看)?(?:上市公司|上市主体|集团)(?:合并)?(?:口径)?(?:呢)?[?。]?', text):
            return _scope('group', _GROUP) if '集团' in text else _scope('listed', _LISTED)
    text, switched = _SWITCH.subn('', _EXCLUDE.sub('', text))
    if coded := _coded_scope(text, previous):
        return coded
    # References to both prior names often precede two *metrics* separated by 和.
    # An explicit replacement pair may still follow a colon or an instruction.
    if (previous.get('kind') in ('comparison', 'benchmark')
            and re.search(r'(?:这|那|上述|刚才|前面)?(?:两家(?:公司|企业)?|两者|双方)(?:的|在|谁|哪|经营|研发|技术|利润|现金流|比较|对比|营收|业务|[,。!?;\s]|$)', text)
            and not _TICKER.search(text)
            and not re.search(r'改为|换成|换为|改看|重新选择|[:：]', text)):
        return dict(deepcopy(previous), origin='inherited')
    paired = bool(re.search(r'比较|对比|对标|相比|(?i:vs)|两家|哪家|谁的|哪个好|区别|差异', text))
    if paired and re.search(r'长虹(?:控股)?集团(?:与|和|跟|对比)(?:旗下)?上市公司(?:的|有|区别|差异|[?。]|$)', text):
        return _compare(_scope('group', _GROUP), _scope('listed', _LISTED))
    # One named company and a qualifier on either side of a comma is one
    # request. Don't turn "四川长虹，证券代码600839" into a parent comparison.
    if _CH.search(text) and not _TICKER.search(text) and not paired and not re.search(r'[与和跟、]', text):
        return _changhong(text, previous)
    candidates = []
    for i, clause in enumerate(re.split(r'[,。!?;:\n]', text)):
        for phrase in _phrases(clause, paired):
            # Never infer a trade name from an upload instruction or a
            # local column label. Explicit names and codes remain available.
            match = _candidate(phrase, previous, paired=paired,
                               infer_short=not local and not i and (not candidates or paired))
            if match and not any(x['label'] == match['label'] for x in candidates):
                candidates.append(match)
                if len(candidates) == 2:
                    break
        # A later instruction such as "请先写公司全名" is not a second name.
        if candidates and (not paired or len(candidates) == 2):
            break
    if paired and (not candidates or not any(c['kind'] == 'industry' for c in candidates)):
        # Only infer missing names. Preserve full legal names, qualifiers and
        # established aliases when the standard resolver already found them.
        if len(candidates) < 2 and (pair := _short_pair(text, previous)):
            return pair
    if len(candidates) == 2 and not all(x['kind'] == 'industry' for x in candidates):
        return _compare(*candidates)
    if _PAIR.search(text) and previous.get('kind') != 'comparison':
        return dict(_scope('comparison', '两家企业对比', subjects=[x['label'] for x in candidates],
                           boundary='请补充要比较的两家企业，以便核对双方的披露口径。'), requires_pair=True)
    if candidates:
        return candidates[0]
    if previous and switched:
        # An unknown new trading name is not consent to reuse the old pair's
        # evidence. Keep metric-only switches in the same scope.
        subject = re.split(r'的|20\d\d年|近[一二两三四五六七八九十\d]|[,。!?;:\s]', text)[0]
        if (re.fullmatch(r'[A-Za-z0-9\u3400-\u9fff·-]{2,12}', subject)
                and not re.search(r'(?i:ROE|EPS|ROIC|ROA|SWOT|NPV|VRIO|IRR)|利润|净利|净资产|现金|'
                                  r'期初|期末|同比|环比|归母|扣非|营收|收入|销售|资产|负债|财务|经营|'
                                  r'研发|盈利|能力|增长|成本|风险|战略|分析|口径|年度|两家|两者|双方|人均|创收|率$', subject)):
            return _scope('company', subject)
    if previous:
        return dict(deepcopy(previous), origin='inherited')
    if local:
        return _scope('materials', '本地资料研究', origin='local')
    return _scope('topic', '主题研究', origin='inferred')
