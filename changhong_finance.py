"""600839, consolidated FY2023–2025. Frozen disclosure data and reproducible calculations.

Do not reuse data/changhong.json here: its reporting entity is the holding group.
All source money amounts are decimal yuan. Round only for display.
"""

from decimal import Decimal as D, ROUND_HALF_UP, localcontext


_YEARS = ('2023', '2024', '2025')
_HUNDRED_MILLION = D('100000000')
# PDF locators in _sources(). The 2022 closing balances open the first period.
_OPEN_ASSETS = D('85537738104.04')
_OPEN_EQUITY = D('13660368717.81')
_HUAFENG_FV = D('1024003935.36')
_STATEMENTS = {
    'revenue': ('97455828421.45', '103691160979.35', '108815801960.78'),
    'net': ('1798142503.16', '1805277433.09', '1990638249.83'),
    'parent': ('687701603.71', '703522639.00', '988886250.40'),
    'minority': ('1110440899.45', '1101754794.09', '1001751999.43'),
    'recurring': ('392968324.52', '418621884.62', '90641111.23'),
    'inflow': ('105555974846.66', '117782918854.42', '127464895169.89'),
    'outflow': ('102700884846.72', '115098272845.81', '125015460702.79'),
    'cfo': ('2855089999.94', '2684646008.61', '2449434467.10'),
    'assets': ('94400250197.19', '99378402048.64', '100809792240.95'),
    'parent_equity': ('14127769727.24', '14660309715.69', '15396234334.49'),
    'weighted_roe_pct': ('5.1265', '4.8746', '6.5902'),
}

# Signed adjustments in Note 80. FY2023 uses the comparative column in FY2024
# to keep a single starting point (consolidated net income) in all three years.
_ADJUSTMENTS = {
    'asset_impairment': ('590193236.05', '608933902.91', '841014917.87'),
    'credit_loss': ('436749271.36', '143532836.34', '20378570.72'),
    'depreciation': ('883636276.26', '930957657.59', '953519850.63'),
    'amortization': ('408435113.99', '368686031.83', '407443311.63'),
    'deferred_expense': ('21654187.29', '31234061.75', '40028345.12'),
    'disposal': ('1532843.33', '-4866704.55', '-25451133.09'),
    'writeoff': ('9374537.99', '440777.34', '14813789.96'),
    'fair_value': ('-271337426.87', '-99008300.23', '-1153968672.13'),
    'finance_cost': ('-66350757.35', '-30692865.08', '51404550.95'),
    'investment': ('-92337346.69', '-225769566.74', '-360397894.18'),
    'deferred_asset': ('-148308181.95', '-191711985.68', '90669280.95'),
    'deferred_liability': ('133557791.07', '59415190.08', '293282089.52'),
    'inventory': ('-879710819.63', '-3484512541.99', '140617194.39'),
    'receivables': ('-4162426752.67', '-881175003.34', '3398289434.24'),
    'payables': ('4192285524.60', '3653905085.29', '-4252847419.31'),
}


def _sources():
    return [
        dict(
            id='S1',
            title='四川长虹 2025 年年度报告（更正后）',
            url='https://static.cninfo.com.cn/finalpage/2026-05-07/1225280429.PDF',
            locator='PDF 第 7、9 页主要数据及公允价值，第 108–109、111–112、114–115 页合并三表，第 199 页华丰科技，第 247 页供应商融资，第 248–249 页附注 80',
            excerpt='2025 年合并净利润 1,990,638,249.83 元，经营活动现金流量净额 2,449,434,467.10 元。',
        ),
        dict(
            id='S2',
            title='四川长虹 2024 年年度报告',
            url='https://static.cninfo.com.cn/finalpage/2025-04-26/1223330465.PDF',
            locator='PDF 第 7 页主要数据，第 123–124、126–127、129–130 页合并三表，第 269–270 页附注 80，含上年比较数',
            excerpt='2024 年合并净利润 1,805,277,433.09 元，经营活动现金流量净额 2,684,646,008.61 元。',
        ),
        dict(
            id='S3',
            title='四川长虹 2023 年年度报告',
            url='https://group.changhong.com/tzzgx_275/sczh/lsgg/2024_lsgg/202404/P020240426632033304693.pdf',
            locator='按 PDF 页序，第 6 页主要数据，第 119–120、122–123、126–127 页合并三表，第 269 页附注 80（印刷页 268）',
            excerpt='2023 年合并净利润 1,798,142,503.16 元，经营活动现金流量净额 2,855,089,999.94 元。',
        ),
        dict(
            id='S4',
            title='四川长虹关于 2025 年年度报告的更正公告',
            url='https://static.cninfo.com.cn/finalpage/2026-05-07/1225280432.PDF',
            locator='2026 年 5 月 7 日，临 2026-025 号，PDF 第 1 页',
            excerpt='年报披露日前上一月末普通股股东总数更正为 629,922 户。财务数据未调整。',
        ),
    ]


def _year(index):
    d = {k: D(v[index]) for k, v in _STATEMENTS.items()}
    adjustments = {k: D(v[index]) for k, v in _ADJUSTMENTS.items()}
    if d['net'] != d['parent'] + d['minority']:
        raise ValueError(f'{_YEARS[index]} 年净利润归属不平。')
    if d['inflow'] - d['outflow'] != d['cfo']:
        raise ValueError(f'{_YEARS[index]} 年现金收支不平。')
    if d['net'] + sum(adjustments.values()) != d['cfo']:
        raise ValueError(f'{_YEARS[index]} 年现金流补充表与主表不平。')
    d.update(adjustments)
    d['opening_assets'] = D(_STATEMENTS['assets'][index - 1]) if index else _OPEN_ASSETS
    d['opening_equity'] = D(_STATEMENTS['parent_equity'][index - 1]) if index else _OPEN_EQUITY
    avg_assets = (d['opening_assets'] + d['assets']) / 2
    avg_equity = (d['opening_equity'] + d['parent_equity']) / 2
    d['margin'] = d['parent'] / d['revenue']
    d['turnover'] = d['revenue'] / avg_assets
    d['multiplier'] = avg_assets / avg_equity
    d['roe'] = d['margin'] * d['turnover'] * d['multiplier']
    d['recurring_roe'] = d['recurring'] / avg_equity
    d['nonrecurring'] = d['parent'] - d['recurring']
    d['conversion'] = d['cfo'] / d['net']
    d['cash_gap'] = d['cfo'] - d['net']
    d['working'] = d['inventory'] + d['receivables'] + d['payables']
    d['losses'] = d['asset_impairment'] + d['credit_loss']
    d['wear'] = d['depreciation'] + d['amortization'] + d['deferred_expense']
    d['tax'] = d['deferred_asset'] + d['deferred_liability']
    d['misc'] = d['disposal'] + d['writeoff'] + d['finance_cost'] + d['investment']
    d['remaining'] = d['losses'] + d['wear'] + d['tax'] + d['misc']
    return d


def _money(v):
    return f'{v / _HUNDRED_MILLION:,.2f}'


def _pct(v):
    return f'{v * 100:.2f}%'


def _section(title, body, columns, rows, note):
    return dict(title=title, body=body, columns=columns, rows=rows, note=note)


def build():
    """Return a fresh JSON-safe case without performing I/O or model calls."""
    with localcontext() as ctx:
        ctx.prec = 40
        ctx.rounding = ROUND_HALF_UP
        return _report([_year(i) for i in range(len(_YEARS))])


def review_checks():
    """Recalculate from statement lines, independently of the delivered rounded tables."""
    with localcontext() as ctx:
        ctx.prec = 40
        ctx.rounding = ROUND_HALF_UP
        prior, current = ({k: D(v[i]) for k, v in _STATEMENTS.items()} for i in (1, 2))
        growth = (current['parent'] / prior['parent'] - 1) * 100
        equity = (prior['parent_equity'] + current['parent_equity']) / 2
        assets = (prior['assets'] + current['assets']) / 2
        turnover = current['revenue'] / assets
        multiplier = assets / equity
        roe = current['parent'] / equity * 100
        return {
            'growth': f'归母净利润同比增长 {growth:.2f}%',
            'growth_basis': (
                f'（{current["parent"]:,.2f} 元 ÷ {prior["parent"]:,.2f} 元 − 1）× 100% = {growth:.4f}%。'
                '表中按亿元显示的数字经过四舍五入，复算时使用年报原值。'
            ),
            'roe': f'简化归母 ROE 为 {roe:.2f}%，年报加权平均 ROE 为 {current["weighted_roe_pct"]:.4f}%',
            'roe_basis': (
                f'总资产和归母权益均取年初、年末的算术平均，分别为 {assets:,.3f} 元、{equity:,.2f} 元。'
                f'总资产周转率为 {turnover:.4f} 次，资产权益比为 {multiplier:.4f} 倍。'
                f'归母净利润 ÷ 平均归母权益 = {roe:.4f}%。年报加权平均指标另列。'
            ),
            'sources': [dict(title=s['title'], url=s['url'] + '#page=7') for s in _sources()[:2]],
        }


def _report(years):
    start, prev, last = years
    diff = {k: last[k] - prev[k] for k in last}

    def pct(key):
        return _pct(diff[key] / prev[key])

    def money(key):
        return _money(last[key])

    def delta(key):
        return _money(diff[key])

    def row(label, key, fmt=_money):
        return [label] + [fmt(y[key]) for y in years]

    columns = ['人民币亿元', *_YEARS]
    income = _section(
        '三年对齐，先区分利润归属',
        f'2025 年收入增长 {pct("revenue")}，归母净利润增长 {pct("parent")}，扣非归母净利润却下降 '
        f'{_pct(-diff["recurring"] / prev["recurring"])}。归母净利润减扣非归母净利润为 {money("nonrecurring")} 亿元，'
        f'占归母利润 {_pct(last["nonrecurring"] / last["parent"])}。[S1][S2][S3]',
        columns.copy(),
        [
            row(label, k)
            for label, k in [
                ('营业收入', 'revenue'),
                ('合并净利润', 'net'),
                ('其中归母净利润', 'parent'),
                ('其中少数股东损益', 'minority'),
                ('扣非归母净利润', 'recurring'),
                ('经营净现金流', 'cfo'),
                ('年末总资产', 'assets'),
                ('年末归母权益', 'parent_equity'),
            ]
        ],
        '采用上市公司合并口径，归母指归属于上市公司股东。扣非归母单列，不重复相加。2025 年报更正项仅为股东户数。[S4]',
    )
    bridge = _section(
        '经营现金为何仍高于合并利润',
        f'2025 年合并净利润为 {money("net")} 亿元，折旧摊销与减值合计调增 '
        f'{_money(last["wear"] + last["losses"])} 亿元。抵消公允价值收益、营运资金占用等影响后，'
        f'经营现金仍多出 {money("cash_gap")} 亿元。三年现金对利润的覆盖程度逐年降低。[S1][S2]',
        columns.copy(),
        [
            row(label, k)
            for label, k in [
                ('合并净利润', 'net'),
                ('折旧摊销', 'wear'),
                ('资产及信用减值', 'losses'),
                ('公允价值损益调节', 'fair_value'),
                ('递延所得税调节', 'tax'),
                ('处置、报废、财务及投资', 'misc'),
                ('存货及经营性往来', 'working'),
                ('经营净现金流', 'cfo'),
                ('现金减利润', 'cash_gap'),
            ]
        ]
        + [row('现金与利润之比', 'conversion', lambda x: f'{x:.2f} 倍')],
        '按附注 80 的现金流方向计正负。按元复算，三年逐项加总均与合并现金流量表相符。按亿元显示会产生尾差。',
    )
    changes = _section(
        '利润增长，现金为何反向变化',
        f'2024 年经营流入增加 {_money(prev["inflow"] - start["inflow"])} 亿元，流出增加 '
        f'{_money(prev["outflow"] - start["outflow"])} 亿元。信用减值损失的加回额减少 '
        f'{_money(start["credit_loss"] - prev["credit_loss"])} 亿元，部分影响由营运资金改善抵消。[S2][S3] '
        f'2025 年经营流入增加 {delta("inflow")} 亿元，流出增加 {delta("outflow")} 亿元，多增的支出使经营净现金流减少 '
        f'{_money(-diff["cfo"])} 亿元。年报指出华丰科技估值上升是非经常性损益增长的主要原因。'
        f'该项公允价值增加 {_money(_HUAFENG_FV)} 亿元，属于非现金变动，不等于税后归母收益。[S1]',
        [*columns, '本年变化'],
        [
            row(label, k) + [delta(k)]
            for label, k in [
                ('合并净利润', 'net'),
                ('公允价值损益调节', 'fair_value'),
                ('其他非营运资金调节', 'remaining'),
                ('存货减少', 'inventory'),
                ('经营性应收减少', 'receivables'),
                ('经营性应付增加', 'payables'),
                ('经营净现金流', 'cfo'),
            ]
        ],
        f'本年变化为 2025 年减 2024 年。应付项转为占用现金，但存货和应收项同步改善，三项净变化只有 '
        f'{delta("working")} 亿元。公允价值调节抵消账面损益，不代表实际付款。[S1][S2]',
    )
    dupont = _section(
        '杜邦拆分，回报改善能否延续',
        '归母净利率上升、资产周转略快，平均总资产相对归母权益的倍数回落。换成扣非归母利润，'
        '回报率反而下降。判断经营改善能否延续，应同时观察扣非利润和经营现金回升情况。[S1][S2][S3]',
        ['指标', *_YEARS],
        [
            row('归母净利率', 'margin', lambda x: f'{x * 100:.4f}%'),
            row('总资产周转率', 'turnover', lambda x: f'{x:.4f} 次'),
            row('总资产与归母权益之比', 'multiplier', lambda x: f'{x:.4f} 倍'),
            row('简化归母 ROE', 'roe', _pct),
            row('简化扣非归母 ROE', 'recurring_roe', _pct),
            row('披露加权平均 ROE', 'weighted_roe_pct', lambda x: f'{x:.4f}%'),
        ],
        '简化净资产收益率（ROE）采用年初与年末余额的算术平均，乘数含少数股东权益影响，不能单独解读为负债杠杆。年报加权口径另列。',
    )
    checks = [
        [
            '2025 年合并利润 [S1]',
            f'归母 {last["parent"]:,.2f} ＋ 少数股东损益 {last["minority"]:,.2f} 元',
            f'{last["net"]:,.2f} 元',
        ],
        [
            '2025 年经营净现金流 [S1]',
            f'流入 {last["inflow"]:,.2f} − 流出 {last["outflow"]:,.2f} 元',
            f'{last["cfo"]:,.2f} 元',
        ],
        [
            '现金同比变化 [S1]',
            '本年与上年差额依次取合并净利润、公允价值调节、其他非营运资金调节、存货和往来（元）　'
            + ' ＋ '.join(f'({diff[k]:,.2f})' for k in ('net', 'fair_value', 'remaining', 'working')),
            f'{diff["cfo"]:,.2f} 元',
        ],
        [
            '2025 年现金利润比 [S1]',
            f'经营净现金流 {last["cfo"]:,.2f} ÷ 合并净利润 {last["net"]:,.2f}（元）',
            f'{last["conversion"]:.4f} 倍',
        ],
        [
            '2025 年简化归母 ROE [S1]',
            f'归母净利率 {last["margin"]*100:.4f}% × 总资产周转率 {last["turnover"]:.4f} × 资产权益比 {last["multiplier"]:.4f}。'
            f'等价于 {last["parent"]:,.2f} ÷ [({last["opening_equity"]:,.2f} ＋ {last["parent_equity"]:,.2f}) ÷ 2]（元）',
            _pct(last['roe']),
        ],
        [
            '2023 年平均余额 [S2][S3]',
            f'平均总资产 = ({start["opening_assets"]:,.2f} ＋ {start["assets"]:,.2f}) ÷ 2 元。'
            f'平均归母权益 = ({start["opening_equity"]:,.2f} ＋ {start["parent_equity"]:,.2f}) ÷ 2 元',
            f'{_money((start["opening_assets"] + start["assets"]) / 2)} 亿元、{_money((start["opening_equity"] + start["parent_equity"]) / 2)} 亿元',
        ],
        [
            '跨年勾稽 [S2][S3]',
            '2023 年原附注的归母利润比合并利润表少 0.01 元，经营性应付调节比次年比较列多 0.01 元。'
            '统一采用 2024 年报的 2023 年比较列复算。',
            '经营净现金流差异 0.00 元',
        ],
    ]
    return dict(
        title='四川长虹 · 利润与现金流',
        subject='四川长虹电器股份有限公司（600839）',
        period='2023–2025 年度 · 上市公司合并口径',
        question='四川长虹电器股份有限公司（600839）2023 至 2025 年归母净利润上升，经营现金流为什么连续回落？',
        summary=f'2025 年归母净利润增长 {pct("parent")}，主要受非经常性损益拉动。同期经营净现金流下降 '
        f'{_pct(-diff["cfo"] / prev["cfo"])}，仍覆盖合并净利润 {last["conversion"]:.2f} 倍。'
        '现金覆盖在走弱，需结合扣非盈利和实际收付款判断改善能否持续。[S1][S2][S3]',
        kpis=[
            ['2025 归母净利润', money('parent') + ' 亿元', '同比 +' + pct('parent') + ' [S1]'],
            ['2025 扣非归母净利润', money('recurring') + ' 亿元', '同比 ' + pct('recurring') + ' [S1]'],
            ['2025 经营净现金流', money('cfo') + ' 亿元', '同比 ' + pct('cfo') + ' [S1]'],
        ],
        sections=[income, bridge, changes, dupont],
        checks=checks,
        chart=dict(
            title='上市公司合并净利润与经营净现金流（亿元）',
            labels=list(_YEARS),
            series={
                name: [float(y[key] / _HUNDRED_MILLION) for y in years]
                for name, key in [('合并净利润', 'net'), ('经营净现金流', 'cfo')]
            },
        ),
        gaps=[
            '应收调节涵盖多种经营性往来。需结合客户账龄、逾期和期后收款，核验改善有多少来自客户回款。',
            '需按供应商核对账期、支付日及融资重分类，才能判断应付项的变化是否会持续。年报披露部分供应商融资款按经营活动列报。[S1]',
            '后续若扣非净利率与同季经营现金同步回升，再评估持续经营回报。仅凭合并数据无法把变化全部归因于某个产品或子公司。',
        ],
        sources=_sources(),
    )
