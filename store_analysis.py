"""Versioned, offline reconciliation of one region and its comparable stores.

Only an explicit user action selects tables. No local or remote model receives
a file here. The caller must separately authorize any use of brief().
"""
from copy import deepcopy
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP
import re
import unicodedata

from independent_panel import digest
from reporting import redact


REGION = ('区域', '币种', '单位', '上年期间', '本期期间', '上年同期销售额', '本期销售额')
DETAIL = REGION + ('门店编号', '营业状态')
HYPOTHESES = dict(capex='假设单店投入', months='假设回收月上限', low='假设谨慎月净现金流',
                  base='假设基准月净现金流', high='假设乐观月净现金流')
STATUS = ('连续营业', '本期前关闭', '本期新开')
LABELS = {'region':'区域销售', 'stores':'同店及门店变动', 'expansion':'扩店测算'}
MAX_VERSIONS = 30


def _tables(p):
    from meeting_files import tables
    return {f['id']:f for f in tables(p)}


def _fmt(number):
    text = format(number, 'f')
    return text.rstrip('0').rstrip('.') if '.' in text else text


def _num(value, label):
    s = str(value).strip()
    if not re.fullmatch(r'-?[0-9]{1,14}(?:\.[0-9]{1,6})?', s):
        raise ValueError(f'{label}须为完整数值，不含单位或千分位。空白不按零计算。')
    return Decimal(s)


def _ratio(old, new):
    if old <= 0:
        return '上期非正，未计算同比'
    ratio = (new - old) * 100 / old
    if 0 < abs(ratio) < Decimal('0.005'):
        return '微增（不足 0.005%）' if ratio > 0 else '微降（不足 0.005%）'
    return _fmt(ratio.quantize(Decimal('.01'), rounding=ROUND_HALF_UP)) + '%'


def _records(table, required):
    columns = table['columns']
    if (len(set(columns))!=len(columns) or any(re.fullmatch(re.escape(k)+r'_\d+',c)
            for k in (*required,*HYPOTHESES.values(),'数据性质') for c in columns)):
        raise ValueError('列名重复，请先核对表头。')
    missing = [c for c in required if c not in columns]
    if missing:
        raise ValueError('缺少列「'+'、'.join(missing)+'」。请参照样表填写。')
    if not table['rows'] or len(table['rows']) != len(table['row_numbers']):
        raise ValueError('没有可完整定位的数据行。')
    for num, row in zip(table['row_numbers'], table['rows']):
        yield num, {c:str(v).strip() for c,v in zip(columns,row)}


def _scope(record):
    region, currency, unit, start, end = [record.get(c,'') for c in REGION[:5]]
    if not region or len(region)>50 or any(ord(c)<32 for c in region):
        raise ValueError('请填写一个明确的区域。')
    if currency not in ('人民币','CNY') or unit not in ('元','万元','亿元'):
        raise ValueError('本表支持人民币，金额单位请填元、万元或亿元。')
    period = re.compile(r'((?:19|20)[0-9]{2})(年|Q[1-4]|-(?:0[1-9]|1[0-2]))?')
    a, b = period.fullmatch(start), period.fullmatch(end)
    if not a or not b or int(b[1])-int(a[1])!=1 or a[2]!=b[2]:
        raise ValueError('请使用相邻两年的相同期间，如 2024Q3 和 2025Q3。')
    kind=record.get('数据性质','')
    if kind not in ('','用户数据','虚构案例'):
        raise ValueError('数据性质请填写「虚构案例」或「用户数据」。')
    return dict(region=redact(region), unit=unit, start=start, end=end, fictional=kind=='虚构案例')


def _amounts(record, num):
    values = [_num(record.get(c,''),f'第 {num} 行{c}') for c in REGION[-2:]]
    if min(values)<0:
        raise ValueError(f'第 {num} 行销售额为负。请先单独核对退货等调整。')
    return values


def _totals(old,new):
    return dict(old=_fmt(old), new=_fmt(new), delta=_fmt(new-old), rate=_ratio(old,new))


def _reference(table):
    sheet=table.get('sheet') or 'CSV'
    return redact(f"{table['name']} · {sheet} · {table['fingerprint'][:12]}")


def _region(table):
    if len(table['rows'])!=1 or '门店编号' in table['columns']:
        raise ValueError('汇总表需有且仅有一行区域合计，门店明细请另选。')
    n, record = next(_records(table,REGION))
    scope=_scope(record)
    old,new=_amounts(record,n)
    unit=scope['unit']
    totals=_totals(old,new)
    trend='下降' if new<old else '增长' if new>old else '持平'
    rate=totals['rate']
    if rate.endswith('%'):
        comparison=f'同比{trend}' + (f" {rate.lstrip('-')}" if old!=new else '')
    else:
        comparison=rate
    return dict(scope=scope, totals=totals,
                text=f"区域销售从 {totals['old']} {unit}变为 {totals['new']} {unit}，"
                     f"净变动 {totals['delta']} {unit}，{comparison}。",
                evidence=[_reference(table)+f' · 第 {n} 行 · 上年同期销售额、本期销售额'],
                charts=[dict(title=f'区域销售（{unit}）',columns=['期间','销售额'],
                             rows=[['上年同期',totals['old']],['本期',totals['new']]])])


def _positions(indices):
    groups=[]
    for n in indices:
        if groups and n==groups[-1][1]+1:
            groups[-1][1]=n
        else:
            groups.append([n,n])
    return '、'.join(str(a) if a==b else f'{a}–{b}' for a,b in groups)


def _stores(table, region):
    if table is None:
        return dict(text='目前仅有区域合计。店数变化和同店表现都需补证，无法判断各自影响。请补齐相同期间的门店编号、营业状态及两期销售额。',
                    evidence=[], charts=[],groups=[])
    scope, totals = region['scope'],region['totals']
    seen=set()
    portions={k:[Decimal(0),Decimal(0),[]] for k in STATUS}
    for num, row in _records(table,DETAIL):
        if _scope(row)!=scope:
            raise ValueError(f'明细第 {num} 行与合计的区域、期间、单位或数据性质不同。')
        shop=unicodedata.normalize('NFKC', row.get('门店编号','')).strip().casefold()
        if not shop or shop in seen:
            raise ValueError(f'第 {num} 行门店编号为空或重复。每个编号只用一行对应两期。')
        seen.add(shop)
        state=row.get('营业状态')
        if state not in STATUS:
            raise ValueError(f'第 {num} 行需明确连续营业、本期前关闭或本期新开。不能用零销售额推断闭店。')
        old,new=_amounts(row,num)
        if (state==STATUS[1] and new!=0) or (state==STATUS[2] and old!=0):
            raise ValueError(f'第 {num} 行营业状态与销售期间冲突。请核对实际开关店日期。')
        part=portions[state]
        part[0]+=old
        part[1]+=new
        part[2].append(num)
    for i, key in enumerate(('old','new')):
        gap=sum(p[i] for p in portions.values())-Decimal(totals[key])
        if gap:
            raise ValueError(f"{('上年同期','本期')[i]}明细合计与汇总相差 {_fmt(gap)} {scope['unit']}（明细减汇总）。保留上一版。")
    unit=scope['unit']
    groups=[]
    evidence=[]
    lines=[]
    for name,(old,new,rows) in portions.items():
        if not rows:
            continue
        count=len(rows)
        g=dict(status=name,count=count,**_totals(old,new))
        groups.append(g)
        evidence.append(_reference(table)+f" · {name} · 第 {_positions(rows)} 行")
        if name==STATUS[0]:
            lines.append(f"{count} 家同店销售额合计由 {g['old']} 到 {g['new']} {unit}，同比 {g['rate']}。"
                         + ('同店合计持平，不代表每家店均持平。' if new==old else ''))
        else:
            lines.append(f"{name}的 {count} 家店，销售额变动 {g['delta']} {unit}。")
            if name==STATUS[1] and old and -old==Decimal(totals['delta']):
                lines.append('关店组上期销售额与区域净降额相等，不能据此推断关店原因。')
    if not portions[STATUS[0]][2]:
        lines.insert(0,'没有可比较的连续营业门店，同店同比无法计算。')
    lines.extend(['按门店编号匹配两期，各组变动之和与区域净变动一致。',
                  '历史销售不等于新增门店现金流，需另核店址、爬坡期与分流。'])
    chart=dict(title=f'按营业状态拆分（{unit}）',columns=['组别','上年同期','本期','变动'],
               rows=[[g['status'],g['old'],g['new'],g['delta']] for g in groups])
    return dict(groups=groups,text=''.join(lines),evidence=evidence,charts=[chart])


def _assume(row):
    if not row:
        return {}
    if set(row)!=set(HYPOTHESES):
        raise ValueError('请完整提供单店投入、回收上限与三种月净现金流。')
    vals={k:_num(row[k],label) for k,label in HYPOTHESES.items()}
    if vals['capex']<=0 or vals['months']<=0 or int(vals['months'])!=vals['months']:
        raise ValueError('单店投入需大于零，回收上限需为正整数月。')
    if not vals['low']<=vals['base']<=vals['high']:
        raise ValueError('月净现金流应按谨慎、基准、乐观从低到高填写。')
    return {k:_fmt(v) for k,v in vals.items()}


def _expansion(inputs, unit):
    a=inputs['values']
    if not a:
        return dict(text='先试两家需要另核单店投入、月经营净现金流和可接受回收期限。尚无完整假设，未推算投资回报。',
                    evidence=[],charts=[])
    cash=Decimal(a['capex'])
    months=Decimal(a['months'])
    limit=(cash/months).quantize(Decimal('.000001'),rounding=ROUND_CEILING)
    rounding='（向上取到 6 位小数）' if limit*months!=cash else ''
    lines=[f"情景假设为单店投入 {a['capex']} {unit}，静态回收上限 {a['months']} 个月。"
           f"要达标，单店月净现金流至少为 {_fmt(limit)} {unit}{rounding}。",
           '静态回收期 = 初始投入 ÷ 每月净现金流。']
    cases=[]
    for label,k in zip(('谨慎','基准','乐观'),('low','base','high')):
        flow=Decimal(a[k])
        result='无法回收' if flow<=0 else _fmt((cash/flow).quantize(Decimal('.01'),rounding=ROUND_HALF_UP))
        if result=='0':
            result='不足 0.01'
        within=flow*months>=cash
        cases.append([label,a[k],result])
        verdict=('回收期 '+result+' 个月，'+('达标' if within else '未达标')) if flow>0 else result
        lines.append(f"{label}月净现金流 {a[k]} {unit}，{verdict}。")
    scale=[['先试 2 家',_fmt(2*cash),_fmt(2*Decimal(a['base']))],
           ['一次开 10 家',_fmt(10*cash),_fmt(10*Decimal(a['base']))]]
    for label,cost,monthly in scale:
        lines.append(f"{label}需投入 {cost} {unit}，基准月净现金流 {monthly} {unit}。")
    lines.append(f'初始资金相差 {_fmt(8*cash)} {unit}。按相同单店假设，规模不改变单店回收表现。'
                 '应先核实店址、租金、爬坡及分流。静态测算未折现，不构成扩店决策。')
    return dict(text=''.join(lines),evidence=[inputs['origin']],
                charts=[dict(title=f'单店情景（{unit}）',columns=['情景','月净现金流','静态回收期（月）'],rows=cases),
                        dict(title=f'方案比较（{unit}）',columns=['方案','初始投入','基准月净现金流'],rows=scale)])


def _archive(p):
    return p.get('council',{}).get('analysis') or {}


def _valid(row, tables):
    return (row.get('digest')==digest({k:v for k,v in row.items() if k!='digest'})
            and all(i in tables and digest(tables[i])==fp for i,fp in row['bindings'].items()))


def history(p):
    """Old drafts cannot be reopened after removal of a supporting document."""
    versions=_archive(p).get('versions',[])
    if not versions:
        return []
    tables=_tables(p)
    return [deepcopy(row) for row in versions if _valid(row,tables)]


def prune(p):
    archive=_archive(p)
    if not archive:
        return False
    rows=history(p)
    changed=len(rows)!=len(archive['versions'])
    archive['versions']=rows
    return changed


def current(p):
    archive=_archive(p)
    versions=archive.get('versions')
    if not versions or versions[-1]['version']!=archive['serial']:
        return None
    row=versions[-1]
    return deepcopy(row) if _valid(row,_tables(p)) else None


def _inputs(table, assumptions):
    if assumptions is not None:
        return dict(values=_assume(assumptions), origin='用户填写的扩店情景假设，未经核实。')
    n,row=next(_records(table,REGION))
    vals={k:row.get(col,'') for k,col in HYPOTHESES.items()}
    given=_assume(vals) if all(vals.values()) else {}
    return dict(values=given,origin=_reference(table)+f' · 第 {n} 行 · 假设单店投入、假设回收月上限与三项月净现金流')


def _node(previous, entry, deps, build, changed):
    dependency=digest(deps)
    if previous.get(entry,{}).get('dependency')==dependency:
        return previous[entry]
    changed.append(LABELS[entry])
    return dict(build(),dependency=dependency)


def _commit(p, summary_id, detail_id, assumptions, *, expansion):
    tables=_tables(p)
    if summary_id not in tables or (detail_id is not None and detail_id not in tables):
        raise ValueError('资料已移除或未完整读入，请重新选择。')
    if detail_id==summary_id:
        raise ValueError('请分别选择汇总表与门店明细。')
    archive=_archive(p)
    old=current(p)
    previous=old['nodes'] if old else {}
    changed=[]
    ids=[summary_id] if detail_id is None else [summary_id,detail_id]
    bindings={i:digest(tables[i]) for i in ids}
    table=tables[summary_id]
    region=_node(previous,'region',bindings[summary_id],lambda:_region(table),changed)
    stores=_node(previous,'stores',bindings,lambda:_stores(tables.get(detail_id),region),changed)
    nodes=dict(region=region,stores=stores)
    if expansion or assumptions is not None or 'expansion' in previous:
        # A manual edit remains in force when only store rows change.
        if (assumptions is None and 'expansion' in previous
                and old['bindings'].get(summary_id)==bindings[summary_id]):
            inputs=old['inputs']
        else:
            inputs=_inputs(table,assumptions)
        unit=region['scope']['unit']
        nodes['expansion']=_node(previous,'expansion',[inputs,unit],lambda:_expansion(inputs,unit),changed)
    else:
        inputs=None
    if not changed:
        return False
    serial=archive.get('serial',0)+1
    if len(archive.get('versions',[]))>=MAX_VERSIONS:
        raise ValueError('版本已达上限，请先下载并另建项目。')
    row=dict(version=serial,file_ids=ids,bindings=bindings,nodes=nodes,inputs=inputs,
             changed=changed+['摘要','图表'])
    row['digest']=digest(row)
    p.setdefault('council',{})['analysis']=dict(serial=serial,versions=archive.get('versions',[])+[row])
    return True


def update(p, summary_id, detail_id=None, *, assumptions=None):
    """Commit a complete version or leave all prior versions untouched."""
    return _commit(p,summary_id,detail_id,assumptions,expansion=False)


def pilot_question(question):
    return bool(re.search(r'(?:开|试点|试|增设|扩|做|设|上)(?:设|业|出|办|到)?(?:先|仅|只)?(?:2|两|二)家',
                          re.sub(r'\s+','',unicodedata.normalize('NFKC',question))))


def pilot_check(row):
    """Derive both denominators from this exact revision, including for previously saved runs."""
    if not row or 'expansion' not in row['nodes']:
        return ''
    a=row['inputs']['values']
    if not a:
        return '尚无完整的单店投入和现金流假设，无法比较两种规模的回收期。'
    cash,flow=Decimal(a['capex']),Decimal(a['base'])
    unit=row['nodes']['region']['scope']['unit']
    lower=f'按相同的单店假设，先开 2 家比一次开 10 家少投入 {_fmt(8*cash)} {unit}。'
    if flow<=0:
        return lower+'基准月净现金流不为正，两种方案均无法靠这笔现金流回收初始投入。'
    months=(cash/flow).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
    span=(_fmt(months) if months else '不足 0.01')+' 个月'
    equations='，'.join(f"{n} 家为 {_fmt(n*cash)} ÷ {_fmt(n*flow)}" for n in (2,10))
    return (lower+f'按投入和基准月净现金流计算，{equations}，静态回收期相同，均为{span}。'
            '试点可先验证店址、爬坡期与分流影响，再决定是否扩大。')


def followup(p, question, *, assumptions=None):
    """Route the two-store pilot question without guessing arbitrary parameters."""
    row=current(p)
    if not row or not pilot_question(question):
        return False
    ids=row['file_ids']
    return _commit(p,ids[0],ids[1] if len(ids)>1 else None,assumptions,expansion=True)


def _title(row):
    return ('虚构案例' if row['nodes']['region']['scope']['fictional'] else '用户上传资料')+' · 区域与门店分析'


def _text(row, *, anonymized):
    region=row['nodes']['region']
    scope=region['scope']
    stores=row['nodes']['stores']
    lines=[_title(row)]
    if not anonymized:
        lines.append(f"{scope['region']} · {scope['start']} 至 {scope['end']} · 人民币{scope['unit']}")
    if anonymized and any(g['count']==1 for g in stores['groups']):
        # Do not let a small group be identified directly or by subtraction.
        lines.append('分组含单店。为防止反推，未提供销售额及其分组。')
    else:
        lines.extend([region['text'],stores['text']])
        if not anonymized:
            lines.append('同比 =（本期销售额 − 上年同期销售额）÷ 上年同期销售额 × 100%。基数为零时不计算。')
    if 'expansion' in row['nodes']:
        lines.append(row['nodes']['expansion']['text'])
    return '\n'.join(lines)


def brief(p):
    """Aggregate only. Callers must still check a separate project grant."""
    row=current(p)
    return _text(row,anonymized=True) if row else ''


def export(p):
    """Internal, file-bound results. Never auto-send this payload to a model."""
    row=current(p)
    if not row:
        return {}
    result={k:row[k] for k in ('digest','file_ids','version','changed')}
    nodes=row['nodes'].values()
    result.update(title=_title(row),text=_text(row,anonymized=False),
                  charts=[c for node in nodes for c in node['charts']],
                  evidence=[e for node in nodes for e in node['evidence']])
    return result
