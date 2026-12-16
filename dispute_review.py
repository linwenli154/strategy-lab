"""Public-case adjudication. No visitor text, credentials, cloud transport or vote editing."""
from decimal import Decimal, ROUND_HALF_UP, localcontext
import json
import re
from pathlib import Path

from independent_panel import digest


ARCHIVE = Path(__file__).resolve().parent / 'data/public_review.json'
ARCHIVE_HASH = '8cd0026284856108bf50290bccfaa5c66fcccc7bd935ea1854f3d78fe322f4de'


def archive():
    """Only the fixed, redacted public export can stand in for the original local ledger."""
    try:
        if ARCHIVE.stat().st_size <= 100_000:
            data = json.loads(ARCHIVE.read_bytes())
            if digest(data) == ARCHIVE_HASH:
                return data
    except (OSError, ValueError, RecursionError):
        pass
    raise ValueError('无法核对原始会审档案与年报数据，已暂停展示裁决。')


def adjudicate(original, proposed, checks, *, kind='fact', missing='两期同口径的原始披露'):
    """Checks are independently verified, like-for-like facts keyed by distinct source.
    Never pass votes as evidence. Unverified alternative claims cannot overwrite the draft.
    """
    if kind not in ('fact', 'method', 'judgment'):
        raise ValueError('未知争议类型。')
    if kind == 'judgment':
        return dict(outcome='保留判断分歧', value=original, pending=missing)
    if len(checks) < 2 or not all(checks) or None in checks.values() or len(set(checks.values())) > 1:
        return dict(outcome='证据不足或互相冲突', value=original, pending=missing)
    verified = next(iter(checks.values()))
    if verified != original:
        label = '采纳异议并更正原稿' if verified == proposed else '按原始证据更正原稿'
    elif kind == 'method':
        label = '补充口径，保留原数'
    else:
        label = '纠正异议中的事实错误，保留原数'
    return dict(outcome=label, value=verified, pending='')


def _number(value):
    return Decimal(value.replace(',', ''))


def _proof(data):
    first, second = data['sources']
    current, previous = first['cells'], second['cells']
    amounts = {name: _number(row['current']) for name, row in current.items()}
    prior = {name: _number(row['prior']) for name, row in current.items()}
    same = {name: _number(row['current']) for name, row in previous.items()}
    objections = {v['family']: v for v in data['original']['seats'] if v['choice'] != '通过'}
    if set(objections) != {'Claude', 'Kimi'} or prior != same:
        raise ValueError('异议或比较期发生变化，请重新核对。')
    profit, base = amounts['归母净利润'], prior['归母净利润']
    match = re.search(r'精确值([\d,.]+)÷([\d,.]+)=', objections['Kimi']['reason'])
    if not match or _number(match[1]) != profit or _number(match[2]) <= 0:
        raise ValueError('无法从原始异议中确定比较基数。')
    disputed = match[2]
    growth = (profit / base - 1) * 100
    rate = growth.quantize(Decimal('.01'))
    asset, equity = '总资产', '归母净资产'
    assets = (amounts[asset] + prior[asset]) / 2
    capital = (amounts[equity] + prior[equity]) / 2
    revenue = amounts['营业收入']
    margin, turnover, multiplier = profit / revenue * 100, revenue / assets, assets / capital
    simple = profit / capital * 100
    rounded = simple.quantize(Decimal('.01'))
    doc = data['original']['manuscript']['text']
    if (rate != _number(first['growth']) or f'归母净利润增长 {rate}%' not in doc
            or f'归母净利率 {margin:.4f}% × 总资产周转率 {turnover:.4f} × 资产权益比 {multiplier:.4f}' not in doc
            or f'{rounded}%' not in doc):
        raise ValueError('原稿与年报复算不一致。')
    growth_decision = adjudicate(base, _number(disputed), {'S1比较列': base, 'S2本期列': same['归母净利润']})
    roe_decision = adjudicate(rounded, None, {
        '归母净利润除以平均归母权益': rounded,
        '三因素乘积': (margin * turnover * multiplier).quantize(Decimal('.01')),
    }, kind='method')
    row = next(line for line in doc.splitlines() if line.startswith('其中归母净利润 |'))
    shown_base, shown_current = row.split(' | ')[-2:]
    rounded_growth = (_number(shown_current) / _number(shown_base) - 1) * 100
    wrong_growth = (profit / _number(disputed) - 1) * 100
    return [
        dict(vote=objections['Kimi'], topic='归母净利润同比增速', decision=growth_decision,
             evidence=f'[S1] 第 7 页列示 2025 年归母净利润 {profit:,.2f} 元，'
                      f'2024 年比较数 {base:,.2f} 元，与 [S2] 第 7 页的本年数一致。',
             formula=f'({profit:,.2f} − {base:,.2f}) ÷ {base:,.2f} × 100% ≈ {growth:.6f}%，'
                     f'保留两位小数为 {rate}%，与 [S1] 披露值一致。',
             reason=f'按亿元展示值 {shown_current} 与 {shown_base} 反推得到 {rounded_growth:.6f}%，舍入已损失精度。'
                    f'按异议基数 {disputed} 元得到 {wrong_growth:.6f}%，该基数与两份年报均不符。'
                    '修订稿补列两期元值，原增速不变。'),
        dict(vote=objections['Claude'], topic='简化归母 ROE 与年报加权口径', decision=roe_decision,
             evidence='[S1] 第 7 页列示 2024、2025 年末余额，期初数同时与 [S2] 第 7 页相符。'
                      f'2025 年营业收入 {revenue:,.2f} 元，归母净利润 {profit:,.2f} 元。',
             formula=f'平均总资产 = ({prior[asset]:,.2f} + {amounts[asset]:,.2f}) ÷ 2 = {assets:,.3f} 元。\n'
                     f'平均归母净资产 = ({prior[equity]:,.2f} + {amounts[equity]:,.2f}) ÷ 2 = {capital:,.2f} 元。\n'
                     f'归母净利率 = 归母净利润 ÷ 收入 ≈ {margin:.6f}%，总资产周转率 = 收入 ÷ 平均总资产 ≈ {turnover:.6f} 次，'
                     f'权益乘数 = 平均总资产 ÷ 平均归母净资产 ≈ {multiplier:.6f} 倍。\n'
                     f'三项用未舍入值相乘 = 归母净利润 ÷ 平均归母净资产 ≈ {simple:.6f}%，保留两位小数为 {rounded}%。'
                     f'[S1] 第 7 页披露的加权平均净资产收益率为 {amounts["加权平均ROE"]}%。',
             reason='采纳补充平均余额的建议。年末余额用于计算均值，未把期末数直接当分母。'
                    '简化值只用两个时点，加权值还考虑期内权益变动时间。两项分列，未独立复算年报加权值。'),
    ]


def packet():
    from cloud_review import brief, messages

    data = archive()
    original = data['original']
    if original['manuscript'] != brief() or original['prompt_sha256'] != digest(messages()):
        raise ValueError('当前公开摘要已变化，请重新核对后再提交。')
    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 40, ROUND_HALF_UP
        issues = _proof(data)
    # The independent reviewers see only the revised manuscript. No prior votes or objections.
    lines = ['修订说明 · 金额按人民币元计算，亿元展示值和比率均在计算后舍入。']
    for item in issues:
        lines.extend((item['topic'], item['evidence'], item['formula']))
    lines.append('简化值只用期初、期末余额。年报加权值考虑期内权益变动时间，仅按披露列示。')
    text = original['manuscript']['text'] + '\n\n' + '\n'.join(lines)
    version = digest(dict(parent=original['manuscript']['version'], text=text, sources=data['sources']))
    return dict(**data, issues=issues, revised=dict(version=version, text=text))


def _literal(text):
    """Treat model prose as inert text in both the Markdown preview and the download."""
    fence = '```'
    while fence in text:
        fence += '`'
    return fence + 'text\n' + text + '\n' + fence


def report(revision_record=None):
    """One source for the on-screen decision, the full manuscript, and the download."""
    from cloud_review import public_result

    data = packet()
    old, new = data['original'], data['revised']
    review = public_result(revision_record) if revision_record else None
    if review and review['manuscript'] != new:
        raise ValueError('复审稿版本不符。')
    totals = review['totals'] if review else {}
    approved = totals.get('unanimous') and not any(i['decision']['pending'] for i in data['issues'])
    status = '正式稿 · 同版六席全部通过' if approved else '阶段稿 · 未签发'
    count = f"复审收到 {totals.get('valid', 0)} / 6 票，通过 {totals.get('agreed', 0)} 票"
    if not totals.get('attempts'):
        count += '，尚未提交新一轮会签'
    elif totals.get('unpriced'):
        count += f"，另有 {totals['unpriced']} 笔费用待核"
    blocks = [
        f"### 四川长虹公开财务摘要 · {status}",
        f"{count}。原稿 {old['totals']['agreed']} / 6 票通过，历史投票只读，不计入复审。",
        '本次只核对两项争议。投票不作为数据来源，裁决不代表模型改票。',
    ]
    for item in data['issues']:
        vote, decision = item['vote'], item['decision']
        blocks.extend((
            f"#### {item['topic']} · {decision['outcome']}",
            f"**{vote['family']} 原话 · {vote['choice']}**",
            _literal(vote['reason']),
            '**证据**　' + item['evidence'],
            '**复算**　' + item['formula'].replace('\n', '  \n'),
            '**处理理由**　' + item['reason'],
        ))
        if decision['pending']:
            blocks.append('**待补资料**　' + decision['pending'])
    blocks.append('#### 核对原表')
    for index, src in enumerate(data['sources'], 1):
        blocks.append(f"S{index}　[{src['title']} · 第 7 页]({src['url']})")
    if review:
        blocks.append('#### 修订稿独立复审')
        needs = {
            'B': '请补充有差异的原表、页码和同口径数值。',
            'C': '请补充两期原值、计算公式与舍入规则。',
            'D': '请补充判断所依赖的原始资料及统计口径。',
            'E': '请补充情景假设、适用条件和可验证的反例。',
            'F': '请明确尚不能判断的事项与所需原始资料。',
        }
        for seat, vote in zip(review['seats'], revision_record['votes']):
            blocks.append(f"**{seat['family']} · {seat.get('choice', seat['status'])}**")
            if 'reason' in seat:
                blocks.append(_literal(seat['reason']))
                blocks.append(f"{seat['model']} · {seat['provider']} · {seat['at']}")
                if vote['choice'] in needs:
                    blocks.append('**保留异议**　尚未独立核实，原值不变。' + needs[vote['choice']])
    blocks.extend(('原稿版本　`' + old['manuscript']['version'] + '`',
                   '修订稿版本　`' + new['version'] + '`'))
    counter = '\n\n'.join(blocks)
    manuscript = '#### 复审用完整修订稿\n\n' + _literal(new['text'])
    return dict(status=status, count=count, decisions=counter, manuscript=manuscript,
                download=counter + '\n\n' + manuscript + '\n', review=review)
