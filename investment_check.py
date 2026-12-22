"""Screen an explicitly entered year-end investment scenario without imputing inputs."""
from decimal import Decimal
from fractions import Fraction
import re


_WIDTH = str.maketrans('０１２３４５６７８９，．＋－％−', '0123456789,.+-%-')
_LIMIT = 100


def _read(value, label, size=48):
    if not isinstance(value, str) or len(value) > size:
        raise ValueError(f'{label}须为长度不超过 {size} 的文本。')
    return value.translate(_WIDTH).strip()


def _number(value, label):
    if not re.fullmatch(r'[+-]?(?:[0-9]{1,14}(?:\.[0-9]{1,6})?|\.[0-9]{1,6})', value):
        raise ValueError(f'{label}须为完整数值，整数最多 14 位、小数最多 6 位。请勿填写单位或千分位。')
    return Decimal(value)


def _plain(value):
    if not value:
        return '0'
    s = format(value, 'f')
    return s.rstrip('0').rstrip('.') if '.' in s else s


def _money(value):
    """Round the exact discounted value half up, only at the display boundary."""
    scaled = abs(value) * 100
    cents, remainder = divmod(scaled.numerator, scaled.denominator)
    if 2 * remainder >= scaled.denominator:
        cents += 1
    sign = '-' if value < 0 and cents else ''
    return f'{sign}{cents // 100}.{cents % 100:02d}'


def _parse(initial, cashflows, years, rate, unit):
    if unit not in ('元', '万元', '亿元'):
        raise ValueError('金额须统一使用元、万元或亿元。')
    initial = _read(initial, '期初投入')
    years = _read(years, '项目期限')
    rate = _read(rate, '年折现率')
    cashflows = _read(cashflows, '逐年现金流', 32 * _LIMIT)

    if years and (not re.fullmatch(r'[0-9]{1,3}', years) or not 1 <= int(years) <= _LIMIT):
        raise ValueError(f'项目期限须为 1 至 {_LIMIT} 的整数年。')
    cost = _number(initial, '期初投入') if initial else None
    if cost is not None and cost <= 0:
        raise ValueError('期初投入须填正数，程序会将它列为第 0 年的支出。')
    discount = _number(rate.removesuffix('%').strip(), '年折现率') if rate else None
    if discount is not None and discount <= -100:
        raise ValueError('年折现率必须大于 -100%。')
    entries = cashflows.split(',') if cashflows else []
    if len(entries) > _LIMIT:
        raise ValueError(f'最多核对 {_LIMIT} 年现金流。')
    flows = [_number(s.strip(), f'第 {i} 年末净现金流') for i, s in enumerate(entries, 1)]
    if years and flows and len(flows) != int(years):
        raise ValueError(f'期限为 {int(years)} 年，收到 {len(flows)} 项现金流。每年填一项，零值请写 0，金额不加千分位。')
    return cost, flows, years, discount, unit


def assess(initial='', cashflows='', years='', rate='', unit='万元'):
    """Inputs are strings. The rate is a percentage, and each cash flow is at year end.

    The horizon is never inferred from the number of entries. A payback is the
    first nonnegative cumulative undiscounted balance, with no interpolation.
    """
    return _screen(*_parse(initial, cashflows, years, rate, unit))


def _screen(cost, flows, years, discount, unit):
    needs = [(cost is None, '期初投入'), (not flows, '各年末增量净现金流'),
             (not years, '项目期限（年）'), (discount is None, '年折现率（%）')]
    gaps = [name for missing, name in needs if missing]
    status = 'missing' if len(gaps) == len(needs) else 'partial' if gaps else 'complete'
    rows = []
    notes = []
    npv = payback = None
    if cost is not None:
        rows.append(['0', _plain(cost.copy_negate()), '—'])
    rows.extend([str(i), _plain(amount), '—'] for i, amount in enumerate(flows, 1))

    if cost is not None and flows:
        balance = -Fraction(cost)
        shortfall = False
        for i, flow in enumerate(flows, 1):
            balance += Fraction(flow)
            if payback is None and balance >= 0:
                payback = f'第 {i} 年末'
            elif payback and balance < 0:
                shortfall = True
        if payback:
            notes.append(f'按未折现增量现金流累计，{payback}首次收回期初投入。')
            if shortfall:
                notes.append('此后累计余额再次为负，需复核追加投入和后续支出。')
        else:
            notes.append('截至已填的最后一个年末，累计未折现现金流尚未收回期初投入。')

    if gaps:
        notes.append('暂不计算净现值。请补充' + '、'.join(gaps) + '。')
        if not flows or cost is None:
            notes.append('可先按订单与闲置产能核对扩产需求，暂不能判断项目能否收回投入。')
    else:
        # Decimal inputs become exact fractions. Never sum rounded table entries.
        factor = 1 + Fraction(discount) / 100
        total = -Fraction(cost)
        rows[0][2] = _money(total)
        for i, flow in enumerate(flows, 1):
            present = Fraction(flow) / factor ** i
            rows[i][2] = _money(present)
            total += present
        npv = _money(total)
        notes.append(f'按 {int(years)} 年、年折现率 {_plain(discount)}% 复算，'
                     f'净现值 = 各年末增量净现金流折现值之和 − 期初投入 = {npv} {unit}。')
        if total and npv == '0.00':
            notes.append('净现值绝对值小于 0.005 个金额单位，显示值已舍入。')
        notes.append('逐年折现值 = 当年净现金流 ÷ (1 + 年折现率)^年序号，合计后再舍入。')
    notes.append('仅按所填假设进行程序核算，不额外计入残值，不构成投资建议。')
    return dict(status=status, gaps=gaps, text=''.join(notes), npv=npv, payback=payback, rows=rows)


SCHEDULE_COLUMNS = ('年序号', '净现金流', '折现值', '累计净现金流', '累计折现净额')
SENSITIVITY_COLUMNS = ('单项变动', '净现值', '较基准变动')
_SENSITIVITY = (
    '每次只改一项，其余假设不变。现金流压力情形将各年净流入减少 10%、净流出增加 10%，'
    '改善情形反向调整，零值不变。各情形均为试算，未估计发生概率。'
)


def _sign(value):
    return int(value > 0) - int(value < 0)


def _irr(cost, flows):
    """Unique conventional annual IRR, rounded using exact polynomial signs.

    Let x = 1 + r > 0. Multiplying NPV by x**n gives a polynomial
    [-cost, CF1, ..., CFn]. Exactly one sign change gives exactly one
    positive root. Never select a convenient root in the multi-change case.
    """
    if not any(value > 0 for value in flows):
        return None, 'absent', '各年现金流均不为正，折现率大于 -100% 时不存在使净现值为零的解。'
    first_positive = next(i for i, value in enumerate(flows) if value > 0)
    if any(value < 0 for value in flows[first_positive + 1:]):
        return None, 'nonconventional', (
            '现金流多次变号，内部收益率可能有多个解或无解。不选取单一数值，请比较同一折现率下的净现值。'
        )

    # All inputs are exact millionths or multiples thereof. Integer Horner
    # evaluation avoids loss of precision near a rounding threshold.
    principal = int(cost * 10**6)
    values = [int(amount * 10**6) for amount in flows]

    def balance(n, d):
        result, power = -principal, 1
        for cash in values:
            power *= d
            result = result * n + cash * power
        return result

    # For x >= 1, all positive discounted receipts together are <= sum(CF+)/x.
    # Search for the bounding pair of integer basis points, then test the exact
    # midpoint. In a tie the half-cent convention applies to the signed rate.
    low = 0
    high = 10_000 * (1 + sum(x for x in values if x > 0) // principal)
    while high - low > 1:
        middle = (high + low) // 2
        if balance(middle, 10_000) >= 0:
            low = middle
        else:
            high = middle
    half = balance(low * 2 + 1, 20_000)
    bp = low - 10_000 + int(half > 0 or (half == 0 and low >= 10_000))
    if bp == -10_000:
        value = '大于 -100% 且不高于 -99.995%'
    elif bp == 0 and (direction := _sign(sum(values) - principal)):
        value = ('大于 0% 且小于 0.005%' if direction > 0 else '大于 -0.005% 且小于 0%')
    else:
        value = _money(Fraction(bp, 100)) + '%'
    detail = '按年末现金流求使净现值为零的年折现率。忽略零值后仅一次变号，在大于 -100% 的区间内有唯一解。'
    return value, 'unique', detail


def _present(flows, rate):
    factor = 1 + rate / 100
    return [value / factor**i for i, value in enumerate(flows, 1)]


def _sensitivity(cost, flows, rate, discounted):
    """Single-variable shocks, with signs and differences before rounding."""
    base = sum(discounted) - cost
    cases = []
    note = _SENSITIVITY

    def add(label, npv):
        cases.append(dict(label=label, npv=_money(npv), delta=_money(npv - base), sign=_sign(npv)))

    for direction, caption in ((1, '增加'), (-1, '减少')):
        add('期初投入' + caption + ' 10%', base - direction * cost / 10)
    exposure = sum(abs(x) for x in discounted)
    add('现金流压力情形', base - exposure / 10)
    add('现金流改善情形', base + exposure / 10)
    for change, caption in ((2, '上调'), (-2, '下调')):
        if rate + change <= -100:
            note += '下调 2 个百分点后折现率不大于 -100%，已跳过该情形。'
            continue
        add('折现率' + caption + ' 2 个百分点', sum(_present(flows, rate + change)) - cost)
    return cases, note


def _condition(total, cases):
    if total > 0:
        downsides = [c['label'] for c in cases if c['sign'] <= 0]
        if downsides:
            return '以下每项变化都能单独令净现值降到零或以下。请优先核对' + '、'.join(downsides) + '。'
        return '各单项测试下净现值仍为正。还应核实订单、实际支出及多个不利因素同时发生的影响。'
    if not total:
        return '折现后恰好收回投入。应核实延期、成本超支与资金占用对项目的影响。'
    upsides = [c['label'] for c in cases if c['sign'] > 0]
    if upsides:
        return '基准净现值为负。可逐项核实能使净现值转正的条件，包括' + '、'.join(upsides) + '。'
    return '基准与各单项测试的净现值均未转正。应重新核实投入规模、现金流与资金成本。'


def _report(result):
    lines = [
        result['summary'], result['assumption'], result['irr_detail'], result['text'],
        f"逐年折现表（{result['unit']}）", '　'.join(SCHEDULE_COLUMNS),
        *('　'.join(row) for row in result['schedule']),
        f"单因素敏感性（{result['unit']}）", result['sensitivity_note'], '　'.join(SENSITIVITY_COLUMNS),
        *('　'.join([row['label'], row['npv'], row['delta']]) for row in result['sensitivity']),
    ]
    return '\n'.join(lines)


def analyze(initial='', cashflows='', years='', rate='', unit='万元'):
    """Detailed, JSON-safe scenario. Does not access the network or shared state.

    All inputs are explicit, with the same conventions and validation as assess.
    Sensitivity shocks are labelled scenarios, not company cash flow estimates.
    """
    parsed = _parse(initial, cashflows, years, rate, unit)
    result = _screen(*parsed)
    result.update(
        unit=unit, irr=None, irr_status='missing', irr_detail='', discounted_payback=None,
        npv_sign=None, sensitivity=[], sensitivity_note='', schedule=[], assumption='',
        summary=result['text'], report=result['text'],
    )
    if result['status'] != 'complete':
        return result

    cost_value, entries, years, rate_value, unit = parsed
    cost, flows, rate_number = Fraction(cost_value), list(map(Fraction, entries)), Fraction(rate_value)
    pv = _present(flows, rate_number)
    cumulative = discounted = -cost
    schedule = [result['rows'][0] + [_money(-cost), _money(-cost)]]
    first = None
    shortfall = False
    for i, (flow, present) in enumerate(zip(flows, pv), 1):
        cumulative += flow
        discounted += present
        schedule.append(result['rows'][i] + [_money(cumulative), _money(discounted)])
        if first is None and discounted >= 0:
            first = f'第 {i} 年末'
        elif first and discounted < 0:
            shortfall = True

    irr, status, detail = _irr(cost, flows)
    cases, note = _sensitivity(cost, flows, rate_number, pv)
    assumption = (
        f'假设期初投入 {_plain(cost_value)} {unit}，期限 {int(years)} 年，年折现率 {_plain(rate_value)}%。'
        '只计输入的年末增量净现金流。回收期按累计净额首次非负的年末计算，未在年内插值。'
    )
    irr_label = irr or ('无解' if status == 'absent' else '多次变号，暂不列单值')
    summary = (
        f"按输入假设，净现值（NPV）{result['npv']} {unit}，内部收益率（IRR）{irr_label}。"
        f"静态回收期 {result['payback'] or '期内未收回'}，折现回收期 {first or '期内未收回'}。"
    )
    if result['payback'] and '再次为负' in result['text']:
        summary += '静态回收后累计余额再次为负。'
    if shortfall:
        summary += '折现回收后累计折现净额再次为负。'
    if discounted and result['npv'] == '0.00':
        summary += '显示值已舍入，实际净现值' + ('略高于零。' if discounted > 0 else '略低于零。')
    summary += _condition(discounted, cases)
    result.update(
        assumption=assumption, npv_sign=_sign(discounted), schedule=schedule,
        irr=irr, irr_status=status, irr_detail=detail, discounted_payback=first, summary=summary,
        sensitivity=cases, sensitivity_note=note,
    )
    result['report'] = _report(result)
    return result
