"""Fictional 5-year expansion, incremental pre-tax cash flows in CNY 10,000.
Every view uses the same inputs and the Day 16 cash flow engine.
"""

from decimal import Decimal as D, ROUND_HALF_UP, localcontext

from investment_check import assess

# label, lower bound, upper bound, default, step. Whole units, no silent imputation.
FIELDS = {
    'util': ('达产利用率（%）', 0, 100, 80, 1),
    'rate': ('年折现率（%）', 0, 50, 9, 1),
    'price': ('单价（元/件）', 1, 2000, 160, 1),
    'variable': ('单位变动成本（元/件）', 0, 2000, 100, 1),
    'capex': ('设备投入（万元）', 1, 50000, 1100, 10),
    'fixed': ('年固定现金支出（万元）', 0, 5000, 120, 10),
    'wc': ('营运资金（万元）', 0, 10000, 100, 10),
    'capacity': ('年新增产能（万件）', 1, 100, 10, 1),
}
BASE = {k: v[3] for k, v in FIELDS.items()}
RAMPS = (60, 85, 100, 100, 100)
PRESETS = {
    '基准': BASE.copy(),
    '需求放缓': dict(BASE, util=60),
    '订单充足': dict(BASE, util=92),
}


def validate(params):
    if not isinstance(params, dict) or set(params) != set(FIELDS):
        raise ValueError('请完整填写八项假设。')
    for k, (label, low, high, _, _) in FIELDS.items():
        if type(params[k]) is not int or not low <= params[k] <= high:
            raise ValueError(f'{label}须为 {low} 至 {high} 的整数。')
    return dict(params)


def _fmt(value):
    return str(D(value).quantize(D('0.01'), rounding=ROUND_HALF_UP))


def _scenario(p):
    initial = p['capex'] + p['wc']
    margin = p['price'] - p['variable']
    terminal = p['wc'] + D(p['capex']) * D('0.05')
    qty = [D(p['capacity'] * p['util'] * r) / 10000 for r in RAMPS]
    op = [v * margin - p['fixed'] for v in qty]
    flows = op.copy()
    flows[-1] += terminal
    # Operating amounts retain four decimal places at most. Round only on display.
    result = assess(str(initial), ','.join(format(x, 'f') for x in flows), '5', str(p['rate']))
    net = [-D(initial)] + flows
    factor = 1 + D(p['rate']) / 100
    # Bring flows to year 5 before dividing. Rounding separate repeating
    # fractions can move an exact half cent across the display boundary.
    npv = sum(v * factor ** (5 - t) for t, v in enumerate(net)) / factor**5
    if D(result['npv']) != D(_fmt(npv)):
        raise ArithmeticError('折现复算不一致。')
    return dict(
        net=net,
        qty=qty,
        op=op,
        margin=margin,
        initial=initial,
        terminal=terminal,
        factor=factor,
        npv=npv,
        result=result,
    )


def _build(p):
    v = _scenario(p)
    net, rate, util = v['net'], p['rate'], p['util']
    amount, pay = v['result']['npv'], v['result']['payback'] or '期内未回收'
    # Break-even utilisation is a continuous threshold under the same linear
    # volume curve. It is not a forecast of orders.
    zero = _scenario(dict(p, util=0))['npv']
    full = _scenario(dict(p, util=100))['npv']
    if full <= zero or full < 0:
        threshold = '无可行值'
        condition = (
            '即使达产利用率达到 100%，当前单位贡献和投入仍不足以覆盖资本成本。需先调整价格、成本或投资规模。'
        )
    else:
        boundary = -zero * 100 / (full - zero)
        threshold = _fmt(boundary) + '%'
        condition = f'其他条件不变时，净现值为零对应的达产利用率约 {threshold}。将已签订单折成可交付件数，再核对客户集中度与取消条件。'
    if abs(v['npv']) < D('0.005'):
        decision = '接近盈亏平衡，先验证订单和成本，不立即承诺整线投入'
    elif v['npv'] > 0:
        decision = '可进入订单与设备报价核验阶段，先锁定需求，再决定是否下单'
    else:
        decision = '暂缓整线投入，先比较外协、分期购置和小规模试产'
    pay_line = (
        f'按未折现现金流，{pay}首次回本。' if pay.startswith('第 ') else '五年内累计未折现现金流未回正。'
    )
    schedule = [['0', '—', '—', str(-v['initial']), str(-v['initial']), v['result']['rows'][0][2]]]
    for i, qty in enumerate(v['qty'], 1):
        schedule.append(
            [
                str(i),
                str(qty),
                str(v['op'][i - 1]),
                str(v['terminal'] if i == 5 else 0),
                str(net[i]),
                v['result']['rows'][i][2],
            ]
        )
    changes = []
    for value in sorted({max(0, util - 15), util, min(100, util + 15), 60, 80, 92}):
        row = _scenario(dict(p, util=value))
        changes.append(
            [
                f'{value}%' + (' · 当前' if value == util else ''),
                str(row['qty'][-1]),
                str(row['op'][-1]),
                row['result']['npv'],
                row['result']['payback'] or '期内未回收',
            ]
        )

    def fmt_flow(i):
        return f'({net[i]}) ÷ {v["factor"]}^{i}'

    checks = [
        ['期初现金流', f'−设备投入 − 营运资金 = −{p["capex"]} − {p["wc"]}', f'−{v["initial"]} 万元'],
        ['首年销量', f'{p["capacity"]} 万件 × {util}% × 60%', f'{v["qty"][0]} 万件'],
        [
            '达产年经营净流入',
            f'{v["qty"][2]} × ({p["price"]} − {p["variable"]}) − {p["fixed"]}',
            f'{v["op"][2]} 万元',
        ],
        [
            '第 5 年现金流',
            f'{v["op"][4]} + 营运资金 {p["wc"]} + 设备投入 {p["capex"]} × 5%',
            f'{net[5]} 万元',
        ],
        ['净现值', f'−{v["initial"]} + ' + ' + '.join(fmt_flow(i) for i in range(1, 6)), amount + ' 万元'],
        [
            '回收期',
            '期初至各年末未折现现金流累计（万元）依次为 '
            + '、'.join(str(sum(net[: i + 1])) for i in range(6)),
            pay,
        ],
        [
            '利用率临界点',
            f'以净现值为零求解，0% 与 100% 利用率下净现值分别为 {_fmt(zero)} 和 {_fmt(full)} 万元。按未舍入值线性插算。',
            threshold,
        ],
    ]
    name = next((name for name, pack in PRESETS.items() if p == pack), '自定义')
    base = _scenario(BASE)['result']['npv']
    return {
        'subject': '虚构制造企业 · 新增产线',
        'title': '订单能支撑这条新产线吗？',
        'period': f'期初至第 5 年末 · {name}方案',
        'question': '制造业扩产是否值得投入，销量降到什么水平会改变决策？',
        'summary': f'在达产利用率 {util}%、年折现率 {rate}% 下，项目净现值为 {amount} 万元。{decision}。{pay_line}{condition}',
        'kpis': [
            ['项目净现值', amount + ' 万元', f'基准方案 {base} 万元'],
            ['静态回收期', pay, '年末口径，含期末收回款'],
            ['保本利用率', threshold, '以净现值为零求解'],
        ],
        'sections': [
            dict(
                title='每年能收回多少现金',
                body='先扣除设备和营运资金。销量按达产销量的 60%、85%、100%、100%、100% 爬坡，假设当年产量全部售出并收款。经营净流入为销量乘单位贡献再减固定现金支出。',
                columns=['年末', '销量（万件）', '经营净流入', '投入或收回', '净现金流', '折现值'],
                rows=schedule,
                note='金额均为万元。期初记作 0。末年回收全部营运资金和设备投入的 5%。先合计后舍入，逐行显示值可能存在尾差。',
            ),
            dict(
                title='需求变化会不会推翻判断',
                body=condition,
                columns=['达产利用率', '达产销量（万件）', '达产经营净流入', '净现值', '静态回收期'],
                rows=changes,
                note='只改变达产利用率，沿用本次其余七项输入。表内金额为万元，固定利用率情景用于横向比较。',
            ),
            dict(
                title='测算依据与范围',
                body='虚构项目演练。采用增量、税前、无杠杆现金流和同口径年折现率，不含利息、所得税、通胀和追加设备投入。回收期为累计净现金流首次非负的年末，不进行年内插值。',
                columns=['输入假设', '本次采用', '基准值'],
                rows=[[f[0], str(p[k]), str(BASE[k])] for k, f in FIELDS.items()],
                note='所有参数均为情景假设，未引用真实企业内部资料。正净现值不等于已获订单或项目已获批准。',
            ),
        ],
        'chart': {
            'title': '逐年增量现金流与折现值（万元）',
            'labels': ['期初'] + [f'第 {i} 年' for i in range(1, 6)],
            'series': {
                '净现金流': [float(x) for x in net],
                '折现值': [float(x[2]) for x in v['result']['rows']],
            },
        },
        'checks': checks,
        'sources': [],
        'gaps': [
            '拿到客户承诺量、取消条款和验收进度，区分意向与不可撤销订单。',
            '以设备报价、良率、停机和物料消耗实测单位成本，核对固定支出是否含维护。',
            '补齐税率、回款账期、追加营运资金及残值证据，再做实际立项评估。',
        ],
    }


def build(params=None):
    with localcontext() as ctx:
        ctx.prec = 48
        return _build(validate(BASE if params is None else params))
