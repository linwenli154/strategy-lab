"""Product choices map to actual bounded research settings, never fake model routing."""
from copy import deepcopy

DIRECTIONS = ['综合研究','企业战略','市场洞察','竞争情报','商业分析','经营分析','财务分析','投资分析','增长策略']
DEPTHS = {
    '快速分析': dict(max_tools=8, max_rounds=1, max_model_calls=12, max_tokens=3000, minutes='通常 2–5 分钟', scope='聚焦一个问题，优先核心证据与一项测算'),
    '标准研究': dict(max_tools=24, max_rounds=3, max_model_calls=32, max_tokens=5000, minutes='通常 5–15 分钟', scope='核对多项来源，结合财务或经营工具形成报告'),
    '深度研究': dict(max_tools=48, max_rounds=5, max_model_calls=64, max_tokens=7000, minutes='通常 15–30 分钟以上', scope='扩大对标与证据核验，增加补查和方案比较'),
}
EXAMPLES = [
    ('企业经营', '请分析四川长虹近三个完整财年的经营与盈利表现，并评估未来增长机会。'),
    ('竞争与市场', '请研究美的集团海外业务的主要竞争对手、渠道布局与增长机会。'),
    ('经营决策', '一款产品降价 20 元，需要多卖多少件才能维持原利润？请列出需要的输入。'),
]

def infer_direction(question):
    for direction, words in [('投资分析',('估值','投资','NPV','IRR')),('竞争情报',('竞争','竞品','对标')),('市场洞察',('市场','消费者','用户洞察')),('财务分析',('财报','净利率','现金流','财务')),('经营分析',('盈利','降价','成本','利润','经营')),('增长策略',('增长','渠道','扩张')),('企业战略',('战略','转型'))]:
        if any(w.lower() in question.lower() for w in words): return direction
    return '综合研究'

def bounded_profile(config, depth, direction='综合研究'):
    """Depth never raises an already confirmed personal spending ceiling."""
    c=deepcopy(config); profile=DEPTHS.get(depth,DEPTHS['标准研究'])
    for key in ('max_tools','max_rounds','max_model_calls','max_tokens'):
        c[key]=min(int(c.get(key,profile[key])),profile[key])
    c.update(research_depth=depth,research_direction=direction)
    return c
