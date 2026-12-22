"""Generate a bounded research brief before model dispatch.

These are proposed checks, never evidence, executed actions or model output.
Only explicit scope hints in a question (not file contents) are read here.
"""
import re
import unicodedata

from method_advisor import decision_text
from subject_labels import REGION


_YEAR = (r'(?:(?<!\d)(?:FY\s*)?(?:19|20)\d{2}(?:年[初末度]?|财年|(?!\d|元|万|亿))|今年|去年|明年)'
         r'(?:第?[一二三四1-4]季度|[上下]半年|Q[1-4]|\d{1,2}月)?')
_PERIOD = re.compile(
    rf'{_YEAR}(?:\s*[-—–~至到]\s*{_YEAR})?'
    r'|(?:最近|过去|未来|近|前|上)?[一二两三四五六七八九十\d]{1,3}个?(?:完整)?(?:会计年度|财年|年度|年|季度|月|周)'
    r'|本季度|上季度|(?:最新|上个|本)(?:财年|年度|年报|一期)|[上下]半年',
    re.I,
)
_REGION = re.compile(
    REGION + '|'
    r'(?:北京|上海|深圳|广州|广东|四川|成都|浙江|江苏|山东|重庆)(?=省|市|地区|区域|市场|的?定制家居)'
)
_UNIT = re.compile(
    r'(?:亿|万|千)(?:美元|港元|欧元|元|[台吨件套])|美元|港元|欧元|人民币|平方米|百分点|%'
    r'|(?:(?<=[\d一二三四五六七八九十两以按用为:])|(?<=单位))[元台吨件套]'
)
_BUSINESS = re.compile(
    r'宠物食品|宠物用品|新型储能|电化学储能|新能源汽车|新能源储能|储能系统|工业机器人|智能制造|'
    r'全屋定制|定制家居|定制家具|家装|家电|电视|空调|冰箱|白电|黑电|新能源(?:汽车)?|汽车|'
    r'半导体|光伏|储能|锂电池|电池|手机|智能硬件|电商|零售|经销|直营|门店|跨境|出口|电梯|物流'
)


def _values(pattern, text):
    return '、'.join(dict.fromkeys(match.group() for match in pattern.finditer(text)))[:60]


def _task(title, question, evidence, method, done_when):
    return dict(title=title, question=question, evidence=evidence, method=method, done_when=done_when)


def _boundary_task(scope, local):
    kind = scope['kind']
    label = scope['label'][:80]
    if kind == 'comparison':
        return _task('对齐比较基础', f'{label}哪些业务与指标可以直接比较？',
                     '各方同期间报表与业务拆分', '逐家核对合并范围、币种、期间和指标定义', '列明共同指标，单列不可比项')
    if kind == 'benchmark':
        return _task('确定行业基准', f'{label}应选用什么行业样本？',
                     '企业分部数据、行业样本与统计定义', '限定同地区、同产品和同期样本，区分均值与中位数', '注明样本覆盖与可比边界')
    if kind == 'industry':
        return _task('界定市场', f'{label}应覆盖哪些产品、渠道和地区？',
                     '行业分类、样本覆盖与统计说明', '区分出厂和终端口径，剔除重复统计', '明确市场边界及不可合并的数据')
    if kind == 'group':
        return _task('确认合并范围', f'{label}合并了哪些业务和子公司？',
                     '集团合并报表、合并范围变动与分部附注', '核对并表变化和内部抵销，分开集团与上市公司', '集团数字均可对应至集团披露')
    if kind == 'listed':
        return _task('定位上市主体', f'哪些数据属于{label}？',
                     '证券代码、上市公司定期报告及附注', '核对报告主体、合并范围与归母口径', '排除控股集团及其他主体的数字')
    if local or kind == 'materials':
        return _task('检查资料覆盖', '授权资料能覆盖哪些期间和字段？',
                     '文件、表头、单位及缺失记录', '按表或页核对粒度、重复与截取范围', '标出可用字段和缺口')
    if kind == 'company':
        return _task('界定业务范围', f'{label}哪些业务与问题直接相关？',
                     '主体名称、业务分部与披露范围', '区分企业整体与单项业务，核对指标口径', '明确可归属的业务和数据')
    return _task('明确决策条件', '本次要解决什么问题，现有条件有哪些？',
                 '已知条件、目标及限制', '区分事实、假设和未提供的参数', '列明决策目标及尚缺条件')


# A question can involve several disciplines. Keep analysis and actions separate.
_TOPICS = {
    '财务分析': r'财务|财报|报表|现金流|利润|净利|毛利|负债|偿债|回款|营收|盈利|收入|ROE|杜邦|现金转换周期|净息差|资本充足|拨备|不良贷款',
    '投资分析': r'投资|估值|并购|扩产|扩建|扩店|开店|开.{1,5}家|建厂|产线|生产线|新增产能|加产能|净现值|折现|回本|回报|回收期|资本开支|NPV|IRR',
    '战略规划': r'战略|竞争|护城河|转型|进入|布局|扩张|优势|五力|SWOT|吸引力|凭什么|值得进|优劣势|VRIO|TOWS|PESTEL',
    '经营分析': r'经营(?!现金流)|运营|渠道|订单|客流|成交|转化|门店|销售|续费|留存|流失|试点|价格|成本|降价|退货|销量|质检',
    '市场分析': r'市场规模|行业规模|市场份额|需求|渗透率|景气',
}


def _analysis(focus, text, kind):
    if focus == '财务分析':
        if re.search('偿债|负债|杠杆', text):
            return _task('核对偿债能力', '债务到期与可用现金是否匹配？',
                         '负债期限、受限资金与现金流', '用同一时点资产负债复算负债率，按到期日对比现金缺口', '区分期末杠杆和偿付压力')
        if re.search('现金流|回款|盈利质量', text):
            return _task('核对现金转化', '利润和经营现金流的差额来自哪里？',
                         '利润表、现金流量表与营运资本变动', '同期间净利润调节至经营现金流，单列非现金项', '标出差额贡献与未解释余额')
        return _task('拆解盈利变化', '收入、毛利和费用如何影响利润？',
                     '同期收入、营业成本、费用与净利润', '逐期复算毛利率和净利率，分开非经常性项目', '分清主要变动项及其金额')
    if focus == '投资分析':
        if re.search('投资路径|投资去向|对外投资|并购|投资布局', text):
            return _task('追踪资金投向', '资本流向哪些项目，实际投入与目标是否匹配？',
                         '投资公告、长期资产附注及投资现金流', '逐项对齐公告金额、支付时点、持股变化和项目进度', '区分拟投资、已支付和已产生收益的项目')
        return _task('评估投资回报与风险', '在什么条件下投入才值得？',
                     '初始投入、增量现金流、折现率与期限', '按同一时点折现，对关键假设做敏感性分析', '列出回报转负的临界条件和待补参数')
    if focus == '战略规划':
        return _task('判断竞争条件', '哪些能力或行业壁垒会改变战略选择？',
                     '同类对手、客户选择与渠道成本', '对比替代方案的成本、差异化和进入门槛', '每条路径列出成立条件和反例')
    if focus == '市场分析':
        household = re.search('家居|家具|全屋定制', text)
        return _task('拆解需求变化', '新增装修和存量翻新分别贡献多少需求？' if household else '哪些细分市场推动规模变化？',
                     '交付量、翻新需求、渗透率与客单价' if household else '细分市场销量、价格和覆盖率',
                     '统一样本和单位，按量、价及结构拆分', '列明变化来源与统计盲区')
    if re.search('最多|最少|最高|最低|排名|排序', text):
        return _task('核对排序', '按什么指标排序，是否有并列？',
                     '分组字段、指标值与单位', '先核对重复、缺失和汇总方式，再比较同口径数值', '列出对应类别、数值和并列情况')
    if re.search('门店|客流|成交|转化', text):
        return _task('定位门店瓶颈', '客流、转化和客单价哪一项更值得改善？',
                     '各店同期客流、成交单数与销售额', '按门店分解客流 × 成交率 × 客单价', '标出试点对象与验证指标')
    if re.search('退货|质检', text):
        return _task('核查质量问题', '问题对应哪道工序，出货前如何识别？',
                     '退货原因、生产批次与检验记录', '按批次比对缺陷类型和检验要求', '列出优先检查项与判定标准')
    if focus == '资料分析':
        return _task('验证资料线索', '哪些记录可以回答问题，哪些地方相互矛盾？',
                     '相关字段、原文片段和出处', '对照文件位置逐条复核，区分原值和推断', '给出可追溯的记录及不确定项')
    if kind in ('comparison', 'benchmark'):
        return _task('解释表现差距', '哪些差距来自业务结构，哪些可能来自经营效率？',
                     '同类业务收入、销量及成本', '用同期增速和利润率比较，拆分结构影响', '列出可能改变排序的因素')
    return _task('定位经营因素', '哪些因素最可能影响经营结果？',
                 '业务量、单价、单位成本与固定费用', '按业务分解量、价、成本影响，核对期间差异', '区分可验证的变化和待查原因')


def _analyses(focuses, text, kind):
    """Keep broad requests within three checks without hiding a discipline."""
    tracks = list(focuses)
    if len(tracks) > 3 and '战略规划' in tracks and '市场分析' in tracks:
        tracks.remove('市场分析')
        tracks[tracks.index('战略规划')] = '市场与战略'
    if len(tracks) > 3:
        tracks.remove('经营分析')
        tracks[tracks.index('财务分析')] = '经营与财务'
    for track in tracks:
        if track == '市场与战略':
            yield _task('评估市场与竞争战略', '哪些细分市场有空间，哪些壁垒会限制进入？',
                        '细分规模、价格、竞争者和渠道成本', '对比同口径市场增速与进入成本', '说明目标市场、进入条件及反例')
        elif track == '经营与财务':
            yield _task('追溯经营与财务变化', '哪些经营变化能解释利润和现金流变化？',
                        '业务量价、成本、利润和经营现金流', '按业务拆分量价成本，核对利润到现金流的差额', '区分经营贡献与会计口径影响')
        else:
            yield _analysis(track, text, kind)


def build_brief(question, scope, *, local=False, previous=None):
    """Plan a single turn; callers pass history only for an unchanged scope."""
    previous = previous or {}
    text = unicodedata.normalize('NFKC', question)
    kind = scope['kind']
    brief = {}
    location = text
    if kind not in ('industry', 'materials', 'topic'):
        for subject in scope.get('subjects', []):
            if len(subject) >= 3 and not subject.endswith(('行业', '产业', '赛道')):
                name = unicodedata.normalize('NFKC', subject).split('(')[0]
                location = location.replace(name, ' ')
    for key, pattern in (('period', _PERIOD), ('region', _REGION), ('business', _BUSINESS), ('unit', _UNIT)):
        source = location if key == 'region' else text
        brief[key] = _values(pattern, source) or previous.get(key) or ('未指定' if key == 'period' else '')
    decision = decision_text(text)
    focuses = [name for name, pattern in _TOPICS.items() if re.search(pattern, decision, re.I)]
    if kind == 'industry' and re.search('规模|增速|走势|趋势|增长', text) and '市场分析' not in focuses:
        focuses.insert(0, '市场分析')
    if not focuses:
        focuses = [name for name in re.split('[、与]', previous.get('focus', '')) if name in _TOPICS]
    if not focuses:
        if kind == 'industry':
            focuses = ['市场分析', '战略规划']
        else:
            focuses = ['资料分析'] if local or kind == 'materials' else ['经营分析']
    tasks = [_boundary_task(scope, local)]
    tasks.extend(_analyses(focuses, decision + brief['business'], kind))
    if len(tasks) < 4:
        tasks.append(_task('检验决策', '什么证据会改变判断，应先验证什么？',
                           '备选解释、反例与执行约束', '对照关键假设，明确可接受的结果范围', '给出下一步、验证指标与停止条件'))
    if local:
        for task in tasks:
            task['evidence'] = '仅核对授权资料中的' + task['evidence']
    return dict(**brief, focus='、'.join(focuses[:-1]) + '与' + focuses[-1] if len(focuses) > 1 else focuses[0], tasks=tasks)
