"""Plan the checks needed for a decision. No provider, data access or generated facts."""

import re
import unicodedata

from industry_profile import profile


def _card(name, goal, why, check, needs, limit, fallback):
    return dict(name=name, goal=goal, why=why, check=check, needs=needs, limit=limit, fallback=fallback)


# An independent question, a way to challenge the hypothesis and an explicit
# fallback are required even when a framework is requested by name.
CARDS = {
    'forces': _card(
        '波特五力',
        '利润会被谁拿走，进入后有机会留住吗？',
        '行业吸引力取决于竞争压力和议价权。行业增长本身不能证明新进入者能赚钱。',
        '限定地域、品类和产业链位置。比较现有竞争者、潜在进入者、替代品、买方和供应商的议价能力。逐项找反例。',
        '同口径市场份额、价格与毛利变化、进入成本、替代方案、上下游集中度',
        '未对齐细分市场和竞争证据前，不能断言行业值得进入，也不能推出某家公司会赢。',
        '先列出压力来源，用公开报价、招投标或渠道访谈交叉核对。',
    ),
    'pestel': _card(
        'PESTEL 宏观环境分析',
        '哪些外部变化会改变可行性？',
        '监管或宏观条件会改变准入、需求和成本，需要先核对生效范围。',
        '逐项检查政治、经济、社会、技术、环境与法律因素，记录变化影响哪项业务假设。',
        '适用地区、政策原文及生效日、需求与成本序列、技术替代节点',
        '缺少适用范围时不能把政策发布当成企业收益。',
        '按生效与未生效两种条件列影响路径。',
    ),
    'groups': _card(
        '战略群组分析',
        '真正争夺同一批客户的是谁？',
        '不同价格带、渠道和产品组合的企业面临的竞争压力不同。',
        '用价格带和渠道覆盖划分同业，检查客户能否在组间切换。',
        '可比产品、成交价格、渠道结构、客群及区域覆盖',
        '不可用单一营收规模代替直接竞争关系。',
        '先按产品用途与销售渠道选可比样本。',
    ),
    'vrio': _card(
        'VRIO 资源能力分析',
        '企业凭什么赢，优势能维持多久？',
        '判断自身优势需要把具体资源与同行比较，再核对组织能否把它转化为收益。',
        '逐项检验价值、稀缺性、模仿难度和组织支撑。寻找同行复制成功或优势未兑现的证据。',
        '资源或能力清单、同业对照、复制成本和周期、组织投入与实际产出',
        '缺少同行对照或组织兑现证据时，不能把资源清单当成持久壁垒。',
        '先沿价值链定位差异，把尚未核实的优势列为假设。',
    ),
    'chain': _card(
        '价值链分析',
        '差异化或成本优势落在哪个环节？',
        '需要将经营结果追溯到采购、生产、交付或服务中的具体活动。',
        '在可比业务中逐段对比投入、耗时、质量与客户价值，排除规模差异。',
        '分环节成本、交付周期、质量与转化数据、可比企业基准',
        '缺环节成本时不能分摊利润贡献。',
        '先画流程，标出可观察的瓶颈及验证办法。',
    ),
    'swot': _card(
        'SWOT 态势分析',
        '内部条件与外部环境怎样匹配？',
        '战略诊断需要分开企业可控的强弱项与外部机会、威胁。',
        '每个优劣势标注对照对象，每个机会或威胁标注外部来源，再核对相反证据。',
        '业务目标、内部能力短板、同业对照、外部需求与竞争变化',
        '未核实内外部事实时不能给策略排优先级。',
        '先把四类判断写成可核实的问题。',
    ),
    'tows': _card(
        'TOWS 策略匹配',
        '应该采取哪些行动，什么条件下停止？',
        '需要把内外部判断转成备选行动，比较执行约束和放弃成本。',
        '组合优势与机会、优势与威胁、短板与机会、短板与威胁，列出责任人、投入、里程碑和停止条件。',
        '经核实的内外部因素、资源约束、执行成本、可选路径和验证指标',
        '未核对预算及关键能力前不能承诺方案可行。',
        '按关键假设设计小范围试点和退出条件。',
    ),
    'volume': _card(
        '量价结构分析',
        '收入变化来自销量、单价还是产品结构？',
        '收入合计会掩盖产品、客户和价格的变化，必须先统一可比范围。',
        '按同一产品和期间配对，分解销量、价格和组合变化，核对分项之和与总额的差异。',
        '两期分产品销量、净销售额、单位、退货折扣及产品映射',
        '仅有收入总额时不能归因于提价或销量。',
        '先比较两期收入和产品构成，列出未解释差额。',
    ),
    'stores': _card(
        '同店对比',
        '是原有门店变弱，还是门店数量变了？',
        '门店开闭会改变合计数，只有两期持续营业的门店可以直接对比。',
        '按门店编号和营业状态匹配两期，同店、新开和关闭三组变动合计须与区域对账。',
        '两期门店编号、营业状态、净销售额、区域和期间',
        '汇总降幅不能直接代表同店表现。',
        '先核对区域合计，在专家会议补充门店表。',
    ),
    'channel': _card(
        '渠道拆分',
        '哪些渠道推动或拖累经营表现？',
        '直营、经销和线上渠道的确认时点与成本不同。',
        '先统一出货和终端口径，再分渠道比较客流、转化、客单价和履约成本。',
        '分渠道同期净收入、订单量、折扣退货、获客与履约成本',
        '缺终端销售记录时不能将经销商进货视作实际需求。',
        '先列各渠道净收入及覆盖范围。',
    ),
    'cash': _card(
        '三表联动',
        '账面利润有多少转化为经营现金流？',
        '利润与收款时点可能不同，需对照利润表、资产负债表和现金流量表。',
        '同一合并范围内由净利润调节至经营现金流，核对非现金项目、营运资本和一次性事项。',
        '同期净利润、经营现金流量净额、现金流量表补充资料和期初期末资产负债表',
        '缺调节表时不能断定回款或存货是差额主因。',
        '先列净利润与经营现金流差额，保留原因待核。',
    ),
    'cycle': _card(
        '现金转换周期',
        '经营周转占用资金多久？',
        '资金会停留在库存与赊销环节，供应商账期可部分抵消占用。',
        '按相同天数口径将存货周转天数与应收周转天数相加，再减应付周转天数。',
        '平均存货、平均应收及应付、同期赊销额、销售成本、赊购额及期间天数',
        '缺少赊购额时不能把销售成本当成真实采购额。',
        '单列可复核的周转天数和代理口径。',
    ),
    'dupont': _card(
        '杜邦分析',
        '净资产收益率变化源自利润、周转还是杠杆？',
        '同样的权益回报可能来自不同的利润率、资产使用效率或杠杆。',
        '用同口径净利率 × 总资产周转率 × 权益乘数复核净资产收益率，分开期初与期末。',
        '净利润、营业收入、期初期末总资产和权益、同一合并口径',
        '缺少平均余额时不能与披露的加权回报直接比较。',
        '先核对净利率与资产结构，说明缺少的时点。',
    ),
    'allocation': _card(
        '投资去向核对',
        '资金实际投向了哪些项目？',
        '项目签约和实际支付可能分属不同期间，需要核对资金去向、控制权和执行进度。',
        '从投资公告回查现金流和长期资产附注，按项目核对累计支出、权益变化和执行进度。',
        '公告、合同、现金流量表、长期资产及股权投资附注',
        '仅有公告金额不能认定已支付或产生投资回报。',
        '先按承诺金额和披露日期建表，单列待核实的款项。',
    ),
    'investment': _card(
        '投资测算',
        '增量现金流能覆盖投入和资本成本吗？',
        '扩产或新项目的回报取决于投入时点、投产进度和增量现金流，历史利润无法替代。',
        '按期初投入和各年末增量净现金流计算静态回收期。给定项目期限与年折现率后计算净现值（NPV），改变关键假设复算。',
        '期初投入、逐年增量净现金流、项目期限、年折现率及统一金额单位',
        '缺期限或折现率时不计算净现值。未提供增量现金流时不能判断回收期。',
        '先核对产能消化、单价、利用率和成本假设。可只比较初始投入或已有期间的现金流。',
    ),
    'unit': _card(
        '单店模型',
        '先试点还是一次开多家？',
        '规模改变总投入，单店回本速度还取决于租金、客流和爬坡期。',
        '从单店初始投入、月净现金流和回收目标比较规模，检验分流和爬坡影响。',
        '单店投入、月净现金流、回收上限、店数、爬坡及分流假设',
        '缺店址与客流证据时不能推断所有门店表现相同。',
        '先比较资金占用，再用试点核对月净现金流。',
    ),
    'bank': _card(
        '银行盈利与风险拆分',
        '息差、信用风险和资本约束怎样影响收益？',
        '银行依靠资产负债配置经营，盈利表现需要和信用风险、资本约束一并核对。',
        '对照净利息收入与平均生息资产，检查不良生成、信用成本和资本消耗。',
        '净利息收入、平均生息资产、贷款分类、减值损失、资本及风险加权资产',
        '缺少资产质量与资本数据时不能单凭利润增速判断风险。',
        '先对齐利息收支和贷款口径，标注风险资料缺口。',
    ),
    'subscription': _card(
        '订阅收入拆分',
        '经常性收入变化来自新客、续费还是流失？',
        '新签合同可能掩盖已有客户群的降级和流失。',
        '以期初客户群为基准，区分扩张、收缩、流失及新签，单独复算净收入留存。',
        '期初订阅收入、续费、扩张、降级、流失、新签与客户群边界',
        '缺期初客户群明细时不能由收入增长推断留存改善。',
        '先核对订阅收入与一次性服务收入的划分。',
    ),
    'portfolio': _card(
        '业务组合分析',
        '集团资本应优先配置到哪些业务？',
        '多元化集团的合并结果会掩盖分部之间的回报差异。',
        '对齐分部收益、投入资本与内部交易抵销，区分协同和独立经营价值。',
        '分部收入、利润、资本占用、内部交易及资金成本',
        '缺分部资本与抵销信息时不能直接相加估值。',
        '先逐项列明可比的分部贡献与范围。',
    ),
    'compare': _card(
        '同口径对标',
        '对象之间有哪些可验证的差异？',
        '要评估差距需先统一主体、期间、业务范围及单位。',
        '对齐原始定义，比较分部结构和同口径指标，单列不可比项。',
        '可比对象、期间、币种、业务分部和指标定义',
        '范围不一致时不能直接排名。',
        '先逐项核对披露边界。',
    ),
    'baseline': _card(
        '经营因素拆解',
        '哪项变化最值得先核实？',
        '需要把业务目标、可观察结果和可能的原因分开。',
        '按业务或客户划分基准与变化，优先检查影响最大的差额和替代解释。',
        '研究范围、经营目标、同期指标、分组明细和口径说明',
        '只有总额时不能推断业务原因。',
        '先确定对象、期间和要解释的指标。',
    ),
}


def valid_codes(codes):
    return (
        isinstance(codes, list)
        and 1 <= len(codes) <= 4
        and all(isinstance(c, str) and c in CARDS for c in codes)
        and len(codes) == len(set(codes))
    )


def decision_text(question):
    text = re.sub(r'\s+', '', unicodedata.normalize('NFKC', question[:4096])).lower()
    return re.sub(
        r'(?:(?<!要)不要|(?<!用)不用|不再|不想|不做|不采用|不使用|别用|排除|不看|不考虑|不讨论|不分析|而非|(?<!是)不是)[^,。!?;但]*?(?=[,。!?;]|改为|改用|改看|只看|只想|只需|而是|但|$)',
        '',
        text,
    )


def recommend(question, scope, brief, previous=None):
    """Choose lenses from the current decision. A scope change drops old assumptions."""
    previous = previous or {}
    text = decision_text(question)
    business = profile(question, scope, brief, previous.get('profile'))
    sector = business['code']
    specific = scope['kind'] not in ('industry', 'topic', 'materials') or sector == 'group'
    industry = scope['kind'] == 'industry' and sector != 'group'
    selected = []

    def add(*codes):
        for code in codes:
            if code not in selected:
                selected.append(code)

    def has(pattern):
        return bool(re.search(pattern, text))

    external = has(
        r'吸引力|行业空间|行业压力|值得(?:进|入局|做)|赛道.{0,6}(?:如何|怎样|机会)|进入.{0,12}(?:行业|市场|壁垒|门槛)|进入门槛|准入|竞争格局|行业竞争|竞争压力|议价|替代品|潜在进入|赛道前景|市场前景|五力|porter'
    )
    internal = has(r'自身优势|凭什么|能否赢|靠什么|优势|护城河|稀缺|模仿|核心竞争力|资源能力|能力差距|vrio')
    action = has(
        r'tows|行动(?:路径|方案|计划|建议)|策略组合|战略选择|战略路径|战略落地|战略建议|战略对策|应对策略|怎么做|如何取舍|(?:如何|怎么)(?:行动|应对|落地|布局|制定)|采取.*策略|有什么对策'
    )
    investing = has(
        r'扩产|扩建|建厂|(?:新建|再建|增设|新上|追加).{0,8}(?:工厂|产线|生产线)|(?:新增|增加|加|扩大|扩充)产能|投资.{0,8}收回|项目回报|投资(?:收益|回报|测算|可行性|是否|值得)|投资.*值不值|回收期|回本|折现|净现值|npv|资本开支|irr'
    )
    store = has(r'扩店|开(?:设|出|办)?(?:新店|分店|店|[0-9一二两三四五六七八九十]+家)|单店模型|门店投资')
    if sector == 'saas' and has('获客.{0,6}回收期|cac回收期') and not has('项目|投资|折现|净现值|npv'):
        investing = False
        add('subscription')
    explicit = has('五力|vrio|swot|tows|pestel|杜邦|现金转换周期|价值链|战略群组|净现值|npv')
    # A comparison of frameworks follows the decision being asked, not the order of the examples.
    dilemma = explicit and has('还是|哪种|哪个|怎么选|如何选|更合适')
    if dilemma:
        if has('吸引力|进入|准入|行业压力|竞争格局'):
            add('forces')
        elif has('自身|优势|护城河|凭什么'):
            add('vrio')
        elif has('扩产|回报|建厂'):
            add('investment')
    if has('pestel|宏观环境|宏观政策|政策影响|监管环境|政策变化'):
        add('pestel')
    if external and not (dilemma and selected and selected[0] != 'forces'):
        add('forces')
    if has('战略群组|价格带|竞争对手|对手分组'):
        add('groups')
    prefer_other = dilemma and selected and selected[0] != 'vrio'
    explicit_swot = has('swot') and not dilemma and not has('vrio')
    if internal and not prefer_other and not explicit_swot and (not industry or has('企业|我们|vrio')):
        add('vrio')
    if has('价值链|价值环节|成本优势|供应链优势'):
        add('chain')
    if has('优劣势|内外部|战略诊断|机会.{0,5}(?:威胁|风险)|风险.{0,5}机会') or (has('swot') and not dilemma):
        add('swot')
    if action and not (investing or store) and (not industry or has('我们|企业|tows')):
        if not selected and not has('tows'):
            add('swot')
        add('tows')
    if store:
        add('unit')
    if investing or (store and not has('先开|先试')):
        add('investment')
    if has('同店|关店|闭店|店效|门店.{0,10}(下滑|下降|减少|变动)') or (
        sector == 'retail' and has('销售|业绩|收入|客流')
    ):
        add('stores')
    if has('渠道|经销|直营|客流|客单价|转化率|成交转化') and not investing and sector not in ('bank', 'saas'):
        add('channel')
    if has('收入|营收|销量|销售|业绩|量价|单价|价量|产品结构|续费|流失|留存'):
        if sector == 'bank':
            add('bank')
        elif sector == 'saas':
            add('subscription')
        elif sector == 'group':
            add('portfolio')
        elif not (industry and external):
            add('volume')
    if has('杜邦|roe|净资产收益|权益回报'):
        add('dupont')
    if sector == 'bank' and has('财务|利润|现金|风险|资产质量|资本充足|经营|息差|不良'):
        add('bank')
    elif has('含金量|利润质量|盈利质量|现金流|三表|财务状况|财务分析|回款|净利|利润与现金') and not (
        investing or store
    ):
        add('cash')
    if sector != 'bank' and has('现金转换周期|周转天数|资金占用|应收账款|营运资本'):
        add('cycle')
    if sector == 'group' and has('分部|多元化|组合|协同|资本配置'):
        add('portfolio')
    if has('投资路径|投资去向|并购|对外投资|投资布局'):
        add('allocation')
    if (
        not selected
        and has('经营分析|成本变化|产能利用率|订单|库存|经营状况')
        and sector not in ('bank', 'group', 'saas')
    ):
        add('baseline')
    if not selected:
        if scope['kind'] in ('comparison', 'benchmark'):
            add('compare')
        elif has('战略|转型|布局|综合评估'):
            if industry:
                add('forces')
            else:
                add('swot', 'tows')
        elif (
            previous.get('profile', {}).get('code') == sector
            and valid_codes(previous.get('methods'))
            and text
            and not has('换个方法|换个角度|其他方法')
            and (scope.get('origin') == 'inherited' or has('继续|刚才|上轮|之前|补充|进一步'))
        ):
            add(*previous['methods'])
        elif sector in ('bank', 'group', 'saas'):
            add({'bank': 'bank', 'group': 'portfolio', 'saas': 'subscription'}[sector])
        elif industry:
            add('forces')
        else:
            add('baseline')
    if industry and selected == ['forces'] and has('政策|宏观'):
        add('pestel')
    if 'forces' in selected and 'vrio' in selected and 'tows' in selected and 'swot' in selected:
        selected.remove('swot')
    if 'investment' in selected and selected.index('investment') >= 4:
        selected.remove('investment')
        selected.insert(3, 'investment')
    methods = selected[:4]
    return dict(
        methods=methods,
        profile=business,
        changed=bool(previous and methods != previous.get('methods')),
        prior=(previous.get('methods') or [])[:4],
        company_needed=bool(not specific and any(k in methods for k in ('vrio', 'swot', 'tows'))),
    )


def refine_tasks(brief, advice, *, local=False):
    """Replace generic checks only. Preserve comparisons, file constraints and explicit targets."""
    codes = advice['methods']
    sector = advice['profile']['code']
    commercial = {'bank': 'bank', 'saas': 'subscription', 'group': 'portfolio'}
    candidates = {
        '判断竞争条件': ('forces', 'vrio', 'swot', 'tows', 'pestel', 'groups', 'chain'),
        '定位经营因素': ('volume', 'stores', 'channel', 'bank', 'subscription', 'portfolio'),
        '拆解盈利变化': ('bank', 'subscription', 'portfolio', 'dupont', 'cycle', 'cash', 'volume'),
        '核对现金转化': ('bank',),
    }
    for task in brief['tasks']:
        eligible = candidates.get(task['title'], ())
        chosen = next((code for code in codes if code in eligible), None)
        if sector in commercial and task['title'] == '拆解需求变化':
            task.update(
                question='哪些客户群、业务和地区的同口径需求发生了变化？',
                method='分开核对客群规模、业务渗透和客户贡献。剔除样本变化的影响。',
                evidence=('仅核对授权资料中的' if local else '')
                + '同期客户量、产品使用和客户贡献、样本范围及覆盖率',
            )
        if task['title'] == '评估投资回报与风险' and sector == 'saas' and codes == ['subscription']:
            task.update(
                title='核对获客投入回收',
                question='同批新客的增量毛利何时覆盖获客投入？',
                method='按同批次实收及毛利逐月累计，扣除流失，核对首次覆盖投入的月份。',
                evidence=('仅核对授权资料中的' if local else '')
                + '分批次获客成本、新客数、实收、毛利及流失记录',
                done_when='列出实际覆盖月份或截至观察期仍未收回的投入。',
            )
        if not chosen:
            continue
        card = CARDS[chosen]
        task.update(
            question=card['goal'],
            method=card['check'],
            evidence=('仅核对授权资料中的' if local else '') + card['needs'],
            done_when='列明可复核的判断、反例和资料缺口。' + card['limit'],
        )
        if chosen in commercial.values() or task['title'] == '拆解盈利变化':
            task['title'] = card['name']
    # Two tracks (e.g. bank operations and earnings) can collapse to one check.
    unique = []
    for task in brief['tasks']:
        if task not in unique:
            unique.append(task)
    if len(unique) >= 3:
        brief['tasks'] = unique


def names(advice):
    return ' → '.join(CARDS[c]['name'] for c in advice['methods'])


def guidance(advice):
    """Short non-evidentiary instruction for this turn only."""
    if not advice:
        return ''
    sector = advice['profile']
    metrics = '、'.join(m['name'] for m in sector['metrics'])
    first = CARDS[advice['methods'][0]]
    lines = [
        f"建议方法　{names(advice)}。{first['check']}优先核对{first['needs']}。",
        f"条件性指标　{sector['label']} · {metrics}。须按实际范围复核。",
        '方法和指标仅是计划，不作证据。缺资料须列明，不能推断结果。',
    ]
    if 'investment' in advice['methods']:
        lines.append(CARDS['investment']['limit'])
    if advice.get('company_needed'):
        lines.append('须先界定被评估的企业或业务主体。')
    return '\n'.join(lines)


def describe(advice):
    info = advice['profile']
    lines = ['建议方法　' + names(advice), '参考行业　' + info['label'] + '。' + info['reason']]
    if advice.get('company_needed'):
        lines.append('企业内部分析还需明确评估主体和业务边界。')
    for code in advice['methods']:
        c = CARDS[code]
        lines.extend(
            [
                c['name'] + '　' + c['goal'],
                c['why'],
                c['check'],
                '待核资料　' + c['needs'],
                '判断边界　' + c['limit'],
                '替代办法　' + c['fallback'],
            ]
        )
    lines.append('优先核对的指标')
    lines.extend(f"{m['name']}　{m['check']}　需核对{m['needs']}" for m in info['metrics'])
    return '\n'.join(lines)
