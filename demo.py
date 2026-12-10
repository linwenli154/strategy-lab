"""Explicit fictional case: no network or model dependency is imported here."""
from copy import deepcopy
import pandas as pd
from analysis import simulate

DEMO_COMPANY = '星衡消费电子（虚构企业）'
DEMO_QUESTION = '一款产品降价 20 元后，需要多卖多少件才能维持原利润？'
DEMO_LABEL = '预置案例 · 本地实时计算'
BASELINE = {'price': 299, 'volume': 10000, 'cost': 180, 'fixed': 600000, 'marketing': 0, 'other': 0}
RESEARCH_TEXT = '''## 核心判断
先进行小范围降价测试，再决定是否扩大。案例中的市场、产品和策略均为预置内容，未进行联网检索或 AI 调用。

### 企业与商业问题
星衡是一家**虚构**消费电子企业。本案例只分析一个产品的月度经营表现，不代表任何真实公司。研究目标是判断降价能否在覆盖增量费用后维持基准经营利润。

### 分析框架与采用原因
采用单位经济性和贡献毛利框架：把每件价格与变动成本相减，再考察销量能否覆盖月固定费用。该框架适合可量化的定价选择；它不预测需求、品牌影响或竞品反应。

### 行业、用户与竞争假设
待验证的假设是：部分消费者对价格敏感，降价可能带来增量销量。案例未提供真实市场规模、竞品价格或市场总销量，因此不推断市场份额增幅。

### 备选策略
1. 小范围试点降价，观察转化率、增量销量和促销费用。
2. 保持价格，通过改善产品价值、渠道效率与售后服务提升转化。
3. 与供应商协商降本，但需监控品质、退货率与交付稳定性。

### 待财务验证
价格变化带来的利润差额、维持原利润的销量门槛，以及营销费用是否已计入固定费用。全部数量门槛由程序按当前参数重新计算，不能视为市场需求预测。

### 来源
本地预置虚构案例。所有金额为人民币元、月度单期；经营利润未扣所得税和利息，不等于净利润。
'''


def demo_financials():
    # Three months are fictional and use exactly the same unit economics; latest
    # month ties to the 299/10000/180/600000 baseline. No real company association.
    rows = []
    for period, volume in [('2025-10', 9000), ('2025-11', 9500), ('2025-12', 10000)]:
        r = simulate(**{**BASELINE, 'volume': volume})
        tax = max(r['profit'], 0) * .25
        rows.append({'期间': period, '企业': DEMO_COMPANY, '营业收入': r['revenue'], '营业成本': r['variable_cost'],
                     '营业利润': r['profit'], '净利润': r['profit'] - tax,
                     '销售费用': 200000, '管理费用': 250000, '研发费用': 150000, '财务费用': 0,
                     '固定费用': 600000, '额外营销费用': 0, '其他经营费用': 0,
                     '经营现金流': r['profit'] - tax + 30000, '资本开支': 50000,
                     '币种': 'CNY', '单位': '元', '合并范围': '产品业务', '期间口径': '单期'})
    return pd.DataFrame(rows)


def scenario_advice(params, base=None):
    base = BASELINE if base is None else base
    br = simulate(**base)
    current = simulate(**params, target_profit=br['profit'])
    target = current['target_volume']
    change = current['profit'] - br['profit']
    text = f'当前月经营利润 {current["profit"]:,.0f} 元，较基准 {br["profit"]:,.0f} 元变化 {change:+,.0f} 元。'
    if current['contribution'] <= 0:
        text += '单位贡献毛利不为正，扩量不会改善利润。'
        if current['profit'] >= br['profit']:
            text += '当前利润已达到基准，但不能把最小销量当作扩量达标门槛。'
        else:
            text += '当前利润未达到基准，应先改善售价或单位成本。'
        if current.get('target_reason'): text += current['target_reason']
    else:
        additional = target - int(base['volume'])
        text += f'维持基准利润至少需要月销量 {target:,} 件，较基准销量变化 {additional:+,} 件'
        if base['volume']:
            text += f'（{additional/base["volume"]:+.2%}）'
        text += '。'
        if current['profit'] < br['profit']:
            text += '建议先小范围测试，验证增量销量及新增营销、售后费用；达标后再扩大。'
        else:
            text += '当前假设下已达到基准利润，仍需监控销量、单位成本与新增费用。'
    text += '以上是既定假设下的经营利润门槛，不是需求或市场份额预测，也不等于税后净利润。'
    return text


def create_demo():
    return {'company': DEMO_COMPANY, 'identity': 'fictional:starbalance-consumer-electronics',
            'mode': 'demo', 'question': DEMO_QUESTION, 'label': DEMO_LABEL,
            'research': RESEARCH_TEXT, 'financial_raw': demo_financials(),
            'baseline': deepcopy(BASELINE), 'scenario': deepcopy(BASELINE),
            'assumptions': ['全部资料为预置虚构数据；不联网、不调用模型。',
                            '单位成本只包括随销量变化的成本。固定费用已含销售、管理及研发费用共 600,000 元。',
                            '营销与其他费用仅填写未计入单位成本或固定费用的增量。',
                            '净利润样例采用经营利润减 25% 所得税的简化假设，不含利息；模拟页展示税前经营利润。'],
            'source': '预置虚构案例', 'financial_metadata': {'currency': 'CNY', 'unit': '元', 'period_basis': '单期', 'scope': '产品业务'}}
