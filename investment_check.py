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


def assess(initial='', cashflows='', years='', rate='', unit='万元'):
    """Inputs are strings. The rate is a percentage, and each cash flow is at year end.

    The horizon is never inferred from the number of entries. A payback is the
    first nonnegative cumulative undiscounted balance, with no interpolation.
    """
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
