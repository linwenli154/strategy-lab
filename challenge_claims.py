"""Find reviewable claims in a sealed panel without creating a dissenting voice.

A counterexample always comes from another member's original submission.
Matching a figure says nothing about agreement on its interpretation.
"""
from decimal import Decimal
import re

from independent_panel import verify


_NAMES = '甲乙丙'
_PRIORITY = {'rate_conflict': 0, 'misattribution': 1, 'unsupported_difference': 2, 'check': 3}
_PERCENT = re.compile(r'(?<![.\d+−-])([+−-]?\d+(?:\.\d+)?)\s*[%％]')
_MISSING = re.compile(
    r'([甲乙丙])(?:的)?(?:回答|答案|回复|原文|结论)?(?:中|里)?(?:并未|没有|未|没)'
    r'(?:明确|直接)?(?:保留|写出|列出|给出|提到|注明|提供|标明|写明|包含|出现)'
    r'(?:了)?(?:原表|原始|具体|原文中)?(?:的)?(?:百分比|百分数|同比增速|同比增长率)$')
_DIFFERENCE = re.compile(
    r'^(?:[甲乙丙](?:[、和与及][甲乙丙]){1,2}|三人|三方|三份|三个模型)(?:的)?'
    r'(?:回答|答案|回复|数值|百分比|同比增速)(?:并)?(?:不一致|不同|有分歧)[，,。]')
_DIRECTION = re.compile(
    r'同比(?:增速|增长率|增长幅度|变化率)?(?:为|是)?'
    r'(增长|增加|上升|提高|上涨|增|下降|减少|下滑|降低|下跌|降)?(?:了|为|是)?$')
_DOWN = {'下降', '减少', '下滑', '降低', '下跌', '降'}


def _number(text):
    return Decimal(text.replace('−', '-').rstrip('%％'))


def _table(item):
    # Only use the printed field of a generated financial exhibit. A percentage
    # inside a quotation or in a calculation (e.g. × 100%) is not the field.
    label = item['label'].split(' · ')
    if len(label) != 4 or not re.fullmatch(r'\d{4}', label[1]):
        return None
    match = re.search(r'^原表数值　[^\n]+\n原表 ' + label[1] + r' 同比 ([−+-]?\d+(?:\.\d+)?%)$',
                      item['excerpt'], re.M)
    return (label[0], label[1], label[2], match[1]) if match else None


def _claim(text, table):
    """Only compare one explicit, dated, same-metric year-on-year claim."""
    entity, year, metric, _ = table
    text = re.sub(r'[\s*]', '', text)
    hits = list(_PERCENT.finditer(text))
    if len(hits) != 1 or re.search(r'假设|如果|预计|预测|可能|目标|约|并非|不是|否认|尚未|有误|错误|不实|[?？]', text):
        return None
    hit = hits[0]
    if not re.match(r'(?:$|[，,。；;！])', text[hit.end():]):
        return None  # Ranges, caveats, and partial claims are not exact figures.
    clause = re.split(r'[，,。；;：:！]', text[:hit.start()])[-1]
    clause = clause.replace(entity, '', 1)
    head = re.match(re.escape(year) + '年(?:的)?' + re.escape(metric), clause)
    if not head:
        return None
    direction = _DIRECTION.fullmatch(clause[head.end():])
    if not direction:
        return None
    value = _number(hit[1])
    if direction[1] in _DOWN:
        return -abs(value)
    if direction[1] and value < 0:
        return None  # Contradictory wording; no safe normalization.
    return value


def _witness(panel, index):
    event = panel['events'][index+3]
    return dict(sequence=event['sequence'], family=panel['roster'][index]['family'],
                exhibit_id=event['exhibits'][0], text=event['answer'])


def _challenge(row, panel, kind, witnesses, question, reason, correction):
    quotes = [_witness(panel, i) for i in witnesses]
    if not quotes:
        return
    row.update(kind=kind, disputed=True, question=question, reason=reason,
               correction=correction, witnesses=quotes,
               counterexample='\n'.join(
                   f"{_NAMES[w['sequence']-4]} · {w['family']} · 第 {w['sequence']} 条 · "
                   f"{w['exhibit_id']}　「{w['text']}」" for w in quotes))


def _assess(row, panel, index, picks, table):
    _, year, metric, rate = table
    label = f'{year} 年{metric}同比'
    row['rate'] = rate
    submissions = panel['events'][3:6]
    values = [_claim(e['answer'], table) if picks[i] == row['exhibit_id'] else None
              for i, e in enumerate(submissions)]
    agrees = [i for i, value in enumerate(values) if value == _number(rate)]
    peers = [i for i in agrees if i != index]
    if not peers:
        return
    if row['phase'] == 'submit':
        if values[index] is not None and index not in agrees:
            _challenge(row, panel, 'rate_conflict', peers,
                       f'{label}的数值和增减方向与原表一致吗？',
                       f'同一条材料中原表列示 {rate}。本条按增减方向读取为 {values[index]}%，另一份独立回答与原表相符。',
                       f'建议将{label}修订为 {rate}，并按原表核对增减方向。')
        return
    # A claim about omission must name the person and the missing percentage.
    # Do not infer whether a model actually calculated a value from its answer.
    note = row['text']
    if re.search(r'是否|如果|假设|不确定|可能|据说|有人说|并非|[?？]', note):
        return
    literal = [i for i in agrees if re.search(
        r'(?<![.\d+−-])' + re.escape(rate), submissions[i]['answer'].replace('％', '%'))]
    for clause in re.split(r'[，,。；;！]', note):
        match = _MISSING.fullmatch(clause.strip())
        if match and _NAMES.index(match[1]) in peers and _NAMES.index(match[1]) in literal:
            other = _NAMES.index(match[1])
            _challenge(row, panel, 'misattribution', [other],
                       f'{match[1]}的独立回答是否写明了{label}的原始百分比？',
                       f'互读称{match[1]}未列出百分比，但第 {other+4} 条独立回答明确写出 {rate}，与原表对应。',
                       f'更正互读中的遗漏判断。{match[1]}已写出 {rate}。是否自行复算无法据此认定。')
            return
    # A general claim of disagreement needs more than a shared number. Avoid
    # treating differences in wording, scope or reasoning as numeric disputes.
    if len(literal) == 3 and _DIFFERENCE.match(note) and (
            re.search(r'因为[^。！？]{0,20}(?:都|均)(?:保留|重复|写出|给出|提到|列出)', note)
            or re.search(r'(?:数值|百分比|同比增速)(?:并)?(?:不一致|不同|有分歧)', note)
    ) and not re.search(r'措辞|表述|侧重|口径|格式|原因不同|立场|[?？]', note):
        _challenge(row, panel, 'unsupported_difference', peers,
                   f'原始回答中的{label}有何不同？是否存在第二个可定位的数值？',
                   f'三份独立回答都写出 {rate}，对应同一条材料。现有证据不足以认定该同比数字存在分歧。',
                   f'将互读中的数值分歧限定为尚无依据。三份原答均列明 {rate}，不据此推断其他判断一致。')


def targets(panel):
    """Return original statements in review priority order, or no rows on invalid input."""
    if not verify(panel, complete=True):
        return []
    evidence = {item['id']:item for item in panel['evidence']}
    picks = [event['exhibits'][0] for event in panel['events'][3:6]]
    rows = []
    for i, event in enumerate(panel['events'][3:]):
        index = i % 3
        item = evidence[picks[index]]
        phase = event['phase']
        subject = '这份独立判断' if phase == 'submit' else '这份互读对他人观点的描述'
        row = dict(sequence=event['sequence'], phase=phase, family=panel['roster'][index]['family'],
                   text=event['answer'], exhibit_id=item['id'], disputed=False, kind='check',
                   counterexample='', correction='', witnesses=[], rate='',
                   question=f"对照 {item['id']}「{item['label']}」及独立原答，{subject}有何依据？",
                   reason='尚未定位到可核实的反例。可复核原文，不推定存在分歧或共识。')
        if table := _table(item):
            _assess(row, panel, index, picks, table)
        rows.append(row)
    return sorted(rows, key=lambda x: (_PRIORITY[x['kind']], x['sequence']))
