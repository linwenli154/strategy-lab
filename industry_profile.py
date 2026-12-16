"""Choose *prospective* metrics for a business. No file reads, model calls or facts.

The explicit segment in the question outranks a company's name. A previous
profile is a hint only within the same research object (checked by the caller).
Return fresh plain data, suitable for both the UI and project snapshots.
"""
import re
import unicodedata


# The third column is a request for evidence. It does not imply that any
# particular statement, record or regulatory disclosure has been retrieved.
_METRICS = {
    'manufacturing': ('制造业', (
        ('在手订单', '按交货期拆分已签未交订单，剔除撤单和重复签约', '订单台账、变更记录、已交付数量'),
        ('产能利用率', '实际产量 ÷ 同期可用产能，分产线核对停产与投产时间', '产线产量、可用产能、停机与投产记录'),
        ('库存周转率', '同期营业成本 ÷ 平均存货，另查原料和成品库龄', '营业成本、期初期末存货、库龄明细'),
        ('单位成本', '同规格完工产品成本 ÷ 合格产量，核对制造费用分摊', '分产品成本、合格产量、分摊依据'),
    )),
    'bank': ('银行业', (
        ('净息差', '统一年化口径，用净利息收入对照平均生息资产', '利息收入与支出、平均生息资产、计息天数'),
        ('资产质量（不良贷款率）', '同一时点不良贷款余额 ÷ 贷款总额，核对分类变化', '贷款分类表、不良贷款余额、贷款总额'),
        ('拨备覆盖率', '贷款损失准备余额 ÷ 不良贷款余额，核对核销与转回', '贷款损失准备、不良贷款、核销和转回明细'),
        ('资本充足率', '资本净额 ÷ 风险加权资产，统一监管口径和合并范围', '资本充足率披露、资本净额、风险加权资产'),
    )),
    'saas': ('订阅软件（SaaS）', (
        ('客户续费率', '实际续费客户数 ÷ 同期到期应续客户数，区分自动续费与试用', '到期合同、续费记录、去重客户编号'),
        ('净收入留存率（NRR）', '期初客户群期末经常性收入 ÷ 该群期初经常性收入，剔除新客户', '同一批客户的期初收入、增购、降配、流失'),
        ('客户获取成本（CAC）', '可归属的获客支出 ÷ 新增付费客户数，校准销售周期', '渠道及销售费用、新增付费客户、签约月份'),
        ('获客成本回收期', '用同期新客每月累计毛利覆盖获客成本的时间衡量，单列尚未收回的批次', '新客分月毛利、获客成本、客户批次'),
    )),
    'group': ('多元化集团', (
        ('业务组合', '分部对外收入 ÷ 合并收入，核对内部交易抵销和范围变化', '分部收入、内部交易抵销、合并收入'),
        ('分部收益', '按相同利润定义逐项对照，列明未分摊费用与合并调整', '分部损益、利润定义、合并调节表'),
        ('资本配置', '比较各分部资本开支占比与投入后的增量现金回报', '分部投资、投产日期、增量现金流'),
        ('分部估值', '各分部按可比口径估值，汇总后核对净债务、少数股东权益和重复持股', '分部经营指标、可比企业、持股结构、净债务'),
    )),
    'retail': ('连锁零售', (
        ('同店销售增速', '按门店编号匹配两期连续营业门店，单列新开和关闭门店', '门店编号、营业状态、两期销售额'),
        ('客流转化率', '同店成交人数 ÷ 到店人数，核对重复进店与退款口径', '客流计数、去重成交人数、退货记录'),
        ('客单价', '销售净额 ÷ 有效交易单数，分线上和线下核对', '交易单、折扣与退货、销售渠道'),
        ('单店回收期', '按开业批次累计增量净现金流，检验何时覆盖前期投入', '装修及设备投入、租金、分月净现金流'),
    )),
    'home': ('家居与定制家具', (
        ('签单额', '区分经销、直营与工程订单，扣除撤单后再与确认收入核对', '渠道订单、撤单记录、验收及收入确认日期'),
        ('同店销售增速', '匹配两期同一批连续营业门店，分清经销商进货与终端零售', '门店编号、开关店日期、同期终端销售额'),
        ('订单客单价', '有效签单净额 ÷ 有效订单数，按品类和套餐拆分', '订单数量、折扣、品类和合同金额'),
        ('交付周期', '按订单核对签约至安装验收天数，单列延期和未完工订单', '签单日期、安装验收日期、未结单明细'),
    )),
    'auto': ('汽车制造', (
        ('交付量', '按车型区分生产、批发与终端交付，避免重复计数', '分车型产销表、交付记录、渠道库存'),
        ('单车毛利', '同口径整车毛利 ÷ 确认收入的车辆数量，剔除其他业务', '整车收入与成本、对应销量、车型结构'),
        ('产能利用率', '按工厂核对实际产量与同期可用产能，区分新线爬坡和成熟产线', '各厂产量、投产月份、有效产能'),
        ('库存周转天数', '平均整车存货 ÷ 同期整车销售成本 × 期间天数，另列经销库存', '期初期末整车存货、整车销售成本、期间天数'),
    )),
    'generic': ('行业口径待确认', (
        ('业务范围', '先区分产品、客户、地区和产业链位置', '主营业务说明、行业分类、分部或样本范围'),
        ('收入变化', '对齐期间、币种和样本，再分解收入变动', '同口径两期收入、统计范围和变更记录'),
        ('盈利来源', '按业务分开核对定价与成本，避免跨模式套用周转率或利润率', '收入确认规则、成本构成、可比业务样本'),
    )),
}

# Deliberately keep the company-name hints separate from the user's business
# description. They are never used as evidence of a current business mix.
_NAMES = {
    'manufacturing': r'美的集团|格力电器|海尔智家|海信家电|长虹电器|宁德时代',
    'home': r'顶固集创|索菲亚|欧派家居|尚品宅配|志邦家居|顾家家居',
    'auto': r'比亚迪|理想汽车|蔚来|小鹏汽车|特斯拉',
}
_SECTORS = {
    'bank': r'银行(?!贷款|借款|授信|账户|存款|融资|利率|流水|余额|支付|卡|客户)|城商行|农商行|股份行',
    'saas': r'(?<![a-z])saas(?![a-z])|订阅(?:制|型|式)?(?:服务)?软件|软件(?:即服务|订阅)|云端?订阅服务',
    'group': r'多元(?:化)?(?:经营|业务)?集团|多业务集团|综合性集团|集团(?:层面|整体)?(?:的)?(?:业务组合|资本配置|分部)|分部估值|分部收益',
    'retail': r'连锁(?:零售|店|门店|商超|餐饮)|零售(?:业|行业|企业|公司|市场|赛道|商)|超市|便利店|实体零售',
    'home': r'定制家居|全屋定制|家具|家装|家居|橱柜',
    'auto': r'汽车(?!贷款|保险|金融|零部件|配件|经销|维修|租赁)|整车|车企|造车|新能源车',
    'manufacturing': r'制造|工厂|工业设备|汽车零部件|家电|电器|智能装备|半导体|光伏|锂电池|智能硬件|手机(?:硬件|业务|行业|市场)|空调|冰箱|白电|黑电',
}
_PROXIES = {
    'manufacturing': r'产能利用率|产线|扩产|单位制造成本',
    'bank': r'不良贷款率|净息差|拨备覆盖率|资本充足率',
    'saas': r'经常性收入|净收入留存|(?<![a-z])nrr(?![a-z])',
    'retail': r'零售|门店|同店|开店|扩店|单店|开(?:两|二|\d+)家店',
    'group': r'分部利润|分部投资|分部损益|分部回报|业务组合',
}
_EXCLUDE = re.compile(r'(?:不要看|不再看|不看|不再分析|不含|忽略|排除|而非|不是|不分析|别看)[^,。!?;]*?(?=改看|换成|改为|而是|只看|[,。!?;]|$)')
_SWITCH = re.compile(r'(?:改看|改成|改为|换成|换为|换到|切换[至到]|只看|专看|转向|聚焦)(?:了|一下)?')
_OTHER = re.compile(r'(?:保险|房地产|生物医药|医疗|证券|餐饮|教育|旅游|矿业|建筑|物流|航空|电商)(?:行业|业务|市场|业|板块|分部|领域|赛道)')
_INCOMPATIBLE = '涉及多类业务，先分别确定各方的主营和分部范围，再选择可比较的指标。'


def _text(value):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(value)[:4096])).lower()


def _hits(text, rules):
    return {code for code, pattern in rules.items() if re.search(pattern, text)}


def _specific(text):
    hits = _hits(text, _SECTORS)
    if 'group' in hits and len(hits) > 1:
        if re.search(r'业务组合|资本配置|配置资本|分部估值|分部收益|跨业务', text):
            return {'group'}
        if re.search(r'集团(?:下属|旗下)|集团(?:公司|的)?[^,。]{1,10}(?:业务|板块|分部)', text):
            hits.remove('group')
    # Auto and furniture production share generic manufacturing terms.
    if hits & {'auto', 'home'} and not re.search(r'制造(?:业|企业)?[与和、]|[与和、]制造|家电|半导体|光伏|手机', text):
        hits.discard('manufacturing')
    return hits


def _result(code, reason):
    label, metrics = _METRICS[code]
    return dict(code=code, label=label, reason=reason,
                metrics=[dict(name=name, check=check, needs=needs) for name, check, needs in metrics])


def _resolve(hits, reason):
    if len(hits) > 1:
        return _result('generic', _INCOMPATIBLE)
    return _result(next(iter(hits)), reason)


def profile(question, scope, brief, previous=None):
    """Select a metric family. The caller passes history only for an unchanged subject."""
    scope = scope or {}
    prior = (previous or {}).get('code')
    text = _text(question)
    excluded = _EXCLUDE.findall(text)
    text = _EXCLUDE.sub('', text)
    subjects = [_text(name) for name in scope.get('subjects', []) if name]
    label = _text(scope.get('label', ''))
    if scope.get('options') or scope.get('requires_pair'):
        return _result('generic', '研究主体尚待确认，暂不预设适用行业。')
    candidates = [_specific(name) or _hits(name, _NAMES) for name in subjects]
    if scope.get('kind') in ('comparison', 'benchmark') and len(candidates) >= 2:
        if len(set().union(*candidates)) > 1:
            return _result('generic', _INCOMPATIBLE)

    # Suppress incidental matches in legal names when a different target
    # segment is explicit, e.g. a bank's software subscription business.
    segment = text
    if scope.get('kind') in ('company', 'group', 'listed'):
        for name in subjects:
            if len(name) >= 3 and not name.endswith('的银行'):
                segment = segment.replace(name, '')
    target = _SWITCH.split(segment)[-1]
    if scope.get('kind') == 'group' and re.search(r'分部(?:收益|利润|估值|对比)|业务组合|配置资本|资本配置|板块间', target):
        return _result('group', '问题涉及集团内不同业务的比较或配置，请核对分部披露以及并表和抵销范围。')
    direct = _specific(target)
    if _OTHER.search(target) and not direct:
        return _result('generic', '该业务尚无专用指标，请先核对产品、服务和收入模式。')
    if direct:
        return _resolve(direct, '本轮问题已点明业务范围，按该业务选择指标，仍须核对样本和披露口径。')
    if _SWITCH.search(segment) and re.search(r'行业|产业|赛道|业务|板块|分部|市场|[\u4e00-\u9fff]业$', target):
        return _result('generic', '研究范围已切换，尚未匹配该业务的专用指标，请补充产品和收入模式。')
    omitted = _specific('、'.join(excluded))
    if scope.get('kind') == 'industry':
        matched = _specific(label) - omitted
        if matched:
            return _resolve(matched, '按本次研究的行业范围选取指标，还需核对样本、地区和统计口径。')
        return _result('generic', '此行业尚无专用指标，先确认细分市场、业务模式和样本边界。')
    if isinstance(prior, str) and prior in _METRICS and prior != 'generic' and prior not in omitted:
        return _result(prior, '沿用同一对象上轮的业务口径，若本轮涉及新分部，请明确其收入模式。')
    named = (set().union(*candidates) if candidates else _specific(label) or _hits(label, _NAMES)) - omitted
    if '银行' in text and 'bank' not in _specific(text):
        named.discard('bank')
    if named:
        return _resolve(named, '根据研究对象名称暂选指标，需以主营业务及分部披露确认，不能由名称认定业务构成。')
    hints = (_specific(_text((brief or {}).get('business', ''))) or _hits(target, _PROXIES)) - omitted
    if hints:
        return _resolve(hints, '根据问题中的经营线索暂选指标，请先核对业务模式和数据口径。')
    return _result('generic', '缺少足以确定行业的线索，先确认产品、主要客户及收入模式。')
