"""Conservative joins between prose numbers and frozen exhibits.

Recognise common explicit conflicts. A match is a navigation aid, not a proof
of the sentence around it. Do not assign arbitrary ties or partial matches.
"""
from collections import defaultdict
import re

from audit_trail import decimal_cell

_NUMBER = re.compile(r'(?<![\w.,+−-])[-−+]?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?[％%]?(?![0-9%％]|[.,][0-9])', re.ASCII)
_UNIT = re.compile(r'(百万元|万亿元|亿元|万元|千元|元|万辆|辆|万吨|吨|万台|台|万人|万户|亿千瓦时|亿件|万件|件)')
_METRICS = {'营收':'营业收入', '营业收入':'营业收入', '归母净利润':'归母净利润',
            '扣非归母净利润':'扣非归母净利润', '归属于上市公司股东的净利润':'归母净利润',
            '净利润':'净利润', '利润总额':'利润总额', '经营活动产生的现金流量净额':'经营现金流',
            '经营现金流':'经营现金流', '产量':'产量', '保有量':'保有量', '销量':'销量'}
_METRIC = re.compile('|'.join(sorted(_METRICS, key=len, reverse=True)))


def _index(rows):
    index = defaultdict(set)
    for i, row in enumerate(rows):
        for year, value in row['values'].items():
            index[decimal_cell(value), False].add((i, year))
        for value in (row.get('result'), row.get('growth')):
            if value:
                try:
                    index[decimal_cell(value.rstrip('%')), True].add((i, 'rate'))
                except ValueError:
                    pass
    return index


def _applicable(row, cell, unit, prefix, refs, entities):
    if refs and row['source_id'] not in refs:
        return False
    if unit and unit != row['unit']:
        return False
    years = set(re.findall(r'(?<!\d)((?:19|20)\d{2})\s*年', prefix))
    period = row['year'] if cell=='rate' else cell
    if years and period[:4] not in years:
        return False
    labels = {_METRICS[m] for m in _METRIC.findall(prefix)}
    if len(labels)==1:
        label = next(iter(labels))
        if (row['metric'] != label and not (label in ('产量', '销量', '保有量') and
                                           row['metric'].endswith(label))):
            return False
    if entities and not any(row['entity'] in name or name in row['entity'] for name in entities):
        return False
    if '母公司单体' in prefix and '与合并报表一致' in row['scope']:
        return False
    return True


def _subjects(prefix):
    from subject_scope import resolve_scope
    text = re.sub(r'\[[A-Z]\d+\]|\*\*', '', prefix).strip()
    if not text or not re.search(r'年|公司|集团|营业收入|营收|利润', text):
        return []
    study = resolve_scope(text)
    if study['kind'] in {'company','listed','group'}:
        return study['subjects']
    return []


def resolve_figures(text, rows):
    """Return display fragments and the first explicit contradiction, if found."""
    if not rows or len(text) > 16000:
        return [], ''
    index = _index(rows)
    parts, end, issue = [], 0, ''
    for hit in _NUMBER.finditer(text):
        value = hit[0]
        percent = value.endswith(('%', '％'))
        try:
            number = decimal_cell(value.rstrip('%％'))
        except ValueError:
            continue
        after = text[hit.end():].lstrip('* \t')
        if after.startswith(('页', '年', '月', '日', '个', '次', '季度')):
            continue
        unit = _UNIT.match(after)
        if not percent and not unit and (abs(number)<1000 or
                                       re.fullmatch(r'(?:19|20)[0-9]{2}', value)):
            continue
        left = re.split(r'[；。！？\n]', text[max(0,hit.start()-150):hit.start()])[-1]
        right = re.split(r'[；。！？\n]', text[hit.end():hit.end()+150])[0]
        prefix = left.rsplit('，',1)[-1].replace('**','')
        descending = bool(re.search(r'(?:下降|下滑|减少|降低|下降幅度|降幅)(?:为|了|约|达)?\s*$', prefix))
        if percent and descending and number>0:
            number = -number
        wrong_direction = percent and bool(re.search(r'(?:增长|上升|提升|增加)(?:了|约|达)\s*$', prefix)) and number<0
        keys = index.get((number,percent), set())
        if not keys and not index.get((-number,percent)):
            continue
        refs = set(re.findall(r'\[([SL]\d+)\]',left+right))
        # Resolve unfamiliar short names using the evidence itself. Never join
        # the second issuer's figure to the first simply because both were cited.
        names = {r['entity'] for r in rows if r.get('code') and r.get('entity')}
        explicit = [name for name in names if name in left]
        subjects = [max(explicit, key=lambda n: (left.rfind(n), len(n)))] if explicit else _subjects(prefix)
        valid = [(i,k) for i,k in keys if _applicable(
            rows[i], k, unit[0] if unit else '', prefix, refs, subjects)]
        if not valid or wrong_direction:
            issue = issue or '请核对原表的企业、年份、指标、单位、增减方向与来源编号，原值不得错配。'
            continue
        if len(valid)!=1:
            continue
        i, cell = valid[0]
        parts.extend([text[end:hit.start()], dict(text=value, row=i, cell=cell)])
        end = hit.end()
    return (parts + [text[end:]] if parts else []), issue
