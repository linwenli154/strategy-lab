"""Pure, deterministic financial and business calculations.

Every unavailable metric carries a reason. No model output is executed and no
missing financial input is substituted with zero.
"""
from __future__ import annotations

from decimal import Decimal, ROUND_CEILING
import hashlib
import json
import math
import re

import numpy as np
import pandas as pd

REQUIRED = ['期间', '营业收入', '营业成本', '净利润']
NUMERIC_FIELDS = [
    '营业收入', '营业成本', '营业利润', '净利润', '归母净利润', '销售费用', '管理费用',
    '研发费用', '财务费用', '资产总额', '期初资产总额', '净资产', '期初净资产',
    '存货', '期初存货', '应收账款', '期初应收账款', '负债总额', '流动资产',
    '流动负债', '经营现金流', '资本开支', '固定费用', '额外营销费用', '其他经营费用',
]
UNIT_ALIASES = {'元': '元', '万元': '万元', '百万元': '百万元', '亿元': '亿元', '千元': '千元'}
CURRENCY_ALIASES = {'人民币': 'CNY', '人民币元': 'CNY', 'RMB': 'CNY', 'CNY': 'CNY', 'USD': 'USD', '美元': 'USD', 'HKD': 'HKD', '港元': 'HKD', 'EUR': 'EUR', '欧元': 'EUR', 'JPY': 'JPY', '日元': 'JPY'}
BASIS_ALIASES = {'单期': '单期', '年度': '单期', '月度': '单期', '季度': '单期', '累计': '累计', '年初至今': '累计', 'YTD': '累计'}


def _none(value):
    return value is None or pd.isna(value)


def _number(value):
    if _none(value):
        return None
    result = float(value)
    return result if math.isfinite(result) else None


def _metadata_column(df, names, expected, aliases=None):
    values = []
    for name in names:
        if name in df:
            vals = df[name].dropna().astype(str).str.strip()
            values += [v for v in vals if v]
    if aliases:
        values = [aliases.get(v, aliases.get(v.upper(), v)) for v in values]
        expected = aliases.get(expected, aliases.get(str(expected).upper(), expected))
    unique = set(values)
    if len(unique) > 1:
        raise ValueError(f'{names[0]}冲突：请统一后再计算（' + '、'.join(sorted(unique)) + '）。')
    if unique and expected and next(iter(unique)) != expected:
        raise ValueError(f'{names[0]}与选择的「{expected}」不一致，请核对文件与设置。')
    return next(iter(unique)) if unique else expected


def _periods(values):
    texts = values.astype(str).str.strip().str.replace(r'^(\d{4})\.0$', r'\1', regex=True)
    kinds, ordinals = [], []
    for text in texts:
        if re.fullmatch(r'\d{4}', text):
            year = int(text)
            if not 1900 <= year <= 2200:
                raise ValueError('年份应在 1900–2200 之间。')
            kinds.append('年度'); ordinals.append(year)
        elif re.fullmatch(r'\d{4}-Q[1-4]', text, re.I):
            year, quarter = text.upper().split('-Q')
            if not 1900 <= int(year) <= 2200:
                raise ValueError('年份应在 1900–2200 之间。')
            kinds.append('季度'); ordinals.append(int(year) * 4 + int(quarter) - 1)
        elif re.fullmatch(r'\d{4}-\d{2}', text):
            try:
                date = pd.to_datetime(text, format='%Y-%m', errors='raise')
                if not 1900 <= date.year <= 2200:
                    raise ValueError('年份应在 1900–2200 之间。')
            except ValueError as exc:
                raise ValueError('期间无效，请检查月份。') from exc
            kinds.append('月度'); ordinals.append(date.year * 12 + date.month - 1)
        else:
            raise ValueError('期间统一使用 YYYY、YYYY-MM 或 YYYY-Q1；不可混合年度、月度和季度。')
    if len(set(kinds)) != 1:
        raise ValueError('不能混合年度、月度和季度数据；请按相同报告期间分别计算。')
    if len(set(ordinals)) != len(ordinals):
        raise ValueError('期间重复：请检查同一主体、同一期间是否重复导入。')
    return texts.str.upper(), kinds[0], ordinals


def financial_bundle(raw, *, currency='CNY', unit='元', period_basis='单期', source='用户上传', scope='合并'):
    """Normalize a single entity/currency/unit dataset and compute auditable metrics.

    ``data`` is a DataFrame for plotting. ``metrics`` has one record per metric
    per period with formula, input record references and an unavailable reason.
    All ratios refer to the displayed period, not silently annualized values.
    """
    df = raw.copy()
    df.columns = df.columns.astype(str).str.strip()
    if df.columns.duplicated().any():
        raise ValueError('存在重复列名，请确保每个字段只有一列。')
    if '期间' not in df:
        raise ValueError('缺少必填列：期间。请使用字段映射。')
    if df.empty or len(df) > 10000:
        raise ValueError('请提供 1–10,000 行数据。')
    if not any(c in df for c in NUMERIC_FIELDS):
        raise ValueError('未找到可计算的财务字段，请先映射营业收入等字段。')
    currency = _metadata_column(df, ['币种'], currency, CURRENCY_ALIASES)
    unit = _metadata_column(df, ['单位', '金额单位'], unit, UNIT_ALIASES)
    basis = _metadata_column(df, ['期间口径', '期间类型'], period_basis, BASIS_ALIASES)
    scope = _metadata_column(df, ['合并范围', '报表口径'], scope)
    entity = _metadata_column(df, ['企业', '公司'], None)
    if currency not in set(CURRENCY_ALIASES.values()):
        raise ValueError('币种请选择 CNY、USD、HKD、EUR 或 JPY；不同币种不能直接相加。')
    if unit not in UNIT_ALIASES:
        raise ValueError('金额单位请使用元、千元、万元、百万元或亿元；不要在数值里混入单位。')
    if basis not in {'单期', '累计'}:
        raise ValueError('期间口径请选择单期或累计。')
    texts, period_kind, ordinals = _periods(df['期间'])
    if period_kind == '年度' and basis == '累计':
        basis = '单期'  # A complete fiscal year is an independent annual observation.
    df['期间'] = texts
    df['_period_ordinal'] = ordinals
    issues = []
    for field in NUMERIC_FIELDS:
        if field not in df:
            continue
        original = df[field]
        if original.map(lambda x: isinstance(x, (bool, np.bool_))).any():
            raise ValueError(f'{field}不能使用布尔值，须填写数值或留空。')
        numbers = pd.to_numeric(original, errors='coerce')
        blanks = original.isna() | original.astype(str).str.strip().isin(['', '—', '-', 'N/A', 'NA', 'nan', 'None'])
        bad = numbers.isna() & ~blanks
        if bad.any() or np.isinf(numbers.astype(float)).any():
            raise ValueError(f'{field} 含非有效数字；请用纯数字，缺失值留空。')
        df[field] = numbers.astype(float)
        if numbers.isna().any():
            issues.append(f'{field} 有 {int(numbers.isna().sum())} 个缺失值；依赖这些值的指标暂停计算。')
        if field in ['营业收入', '营业成本', '资产总额', '净资产', '存货', '应收账款', '资本开支'] and field != '净资产' and (numbers < 0).any():
            raise ValueError(f'{field}不能为负数；资本开支以正的流出金额填列。')
    df = df.sort_values('_period_ordinal').reset_index(drop=True)
    if '记录编号' in df:
        if df['记录编号'].isna().any() or df['记录编号'].astype(str).duplicated().any():
            raise ValueError('记录编号不能为空或重复。')
        df['记录编号'] = df['记录编号'].astype(str)
    else:
        def record_id(row):
            material = {k: (v if isinstance(v, (dict, list, tuple)) else (None if pd.isna(v) else v)) for k, v in row.items()}
            material.update({'来源': source, '币种': currency, '单位': unit, '合并范围': scope})
            return 'F-' + hashlib.sha256(json.dumps(material, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:12]
        df['记录编号'] = df.apply(record_id, axis=1)
    if len(df) > 1 and (df['_period_ordinal'].diff().dropna() > 1).any():
        issues.append('存在缺期记录：相邻记录跨期时不计算标准环比；同比只比较完整匹配的上年同期。')
    if basis == '累计':
        issues.append('当前为年初至今累计值：不将相邻累计值视为单期，不计算环比；同比仅比较上年相同截止期。')
    blocked = {}
    for i, row in df.iterrows():
        balances = [_number(row.get(f)) for f in ['资产总额', '负债总额', '净资产']]
        if all(v is not None for v in balances):
            assets, debt, equity = balances
            delta = abs(assets - debt - equity)
            if delta > max(abs(assets)*.001, .01):
                reason = f'{row["期间"]} 资产 ≠ 负债 + 净资产（差额 {delta:,.2f} {unit}）；依赖这些余额的测算暂停。'
                blocked[i] = {field: reason for field in ['资产总额', '负债总额', '净资产']}
                issues.append(reason)
    metrics, formulas = [], {}
    periods_per_year = {'年度': 1, '季度': 4, '月度': 12}[period_kind]
    ordinal_index = {int(row['_period_ordinal']): i for i, row in df.iterrows()}

    # Explicit opening balances must reconcile with the preceding closing
    # balance before average-balance ratios may use them. A restatement can be
    # legitimate, but requires reconciliation rather than silently mixing bases.
    for i, row in df.iterrows():
        ordinal = int(row['_period_ordinal'])
        prior_ordinal = ordinal-1 if basis == '单期' else (ordinal // periods_per_year)*periods_per_year-1
        prior_i = ordinal_index.get(prior_ordinal)
        if prior_i is None:
            continue
        for closing, opening in [('资产总额', '期初资产总额'), ('净资产', '期初净资产'), ('存货', '期初存货'), ('应收账款', '期初应收账款')]:
            previous = _number(df.iloc[prior_i].get(closing))
            beginning = _number(row.get(opening))
            if previous is None or beginning is None or closing in blocked.get(prior_i, {}):
                continue
            tolerance = max(abs(previous)*.001, abs(beginning)*.001, .01)
            if abs(previous-beginning) > tolerance:
                reason = (f'{row["期间"]} {opening}（{beginning:,.2f} {unit}）与 '
                          f'{df.iloc[prior_i]["期间"]} 期末{closing}（{previous:,.2f} {unit}）冲突；'
                          '请核对重述、合并范围及期间，依赖平均余额的指标暂停。')
                blocked.setdefault(i, {})[opening] = reason
                issues.append(reason)

    for i, row in df.iterrows():
        rid, period = str(row['记录编号']), str(row['期间'])
        ordinal = int(row['_period_ordinal'])
        prev_i = ordinal_index.get(ordinal - 1)
        year_i = ordinal_index.get(ordinal - periods_per_year)
        def value(field, at=i):
            return _number(df.iloc[at].get(field)) if at is not None and field not in blocked.get(at, {}) else None
        def ref(field, at=i):
            if at is None:
                return None
            current = df.iloc[at]
            entry = {'record_id': str(current['记录编号']), 'field': field, 'value': _number(current.get(field))}
            aliases = {'净资产': '所有者权益', '期初净资产': '期初所有者权益', '资本开支': '资本支出'}
            fact_ids = []
            for provenance_key in ('字段记录', 'source_fields'):
                provenance = current.get(provenance_key, {})
                if not isinstance(provenance, dict):
                    continue
                for candidate_field in dict.fromkeys((field, aliases.get(field, field))):
                    ids = provenance.get(candidate_field, [])
                    if isinstance(ids, str):
                        ids = [ids]
                    if isinstance(ids, (list, tuple)):
                        fact_ids.extend(item for item in ids if isinstance(item, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}', item))
            if fact_ids:
                entry['source_fact_ids'] = list(dict.fromkeys(fact_ids))
            if field in blocked.get(at, {}):
                entry['unavailable_reason'] = blocked[at][field]
            return entry
        def add(name, formula, fields=(), result=None, reason='', metric_unit='比率', input_refs=None):
            absent = [f for f in fields if value(f) is None]
            if absent:
                reason = reason or '缺少字段或数值：' + '、'.join(absent)
                result = None
            if result is not None and not math.isfinite(float(result)):
                result, reason = None, '结果不是有限数值。'
            refs = input_refs if input_refs is not None else [ref(f) for f in fields]
            invalid = [r['unavailable_reason'] for r in refs if r and r.get('unavailable_reason')]
            if invalid:
                result, reason = None, '；'.join(dict.fromkeys(invalid))
            entry = {'id': f'{rid}:{name}', 'name': name, 'value': result, 'unit': metric_unit,
                     'period': period, 'formula': formula, 'inputs': [r for r in refs if r is not None],
                     'reason': reason if result is None else '', 'precision': 6, 'source': source,
                     'currency': currency, 'scope': scope, 'period_basis': basis}
            metrics.append(entry); formulas[name] = formula
            df.at[i, name] = result if result is not None else np.nan
            return result
        def ratio(name, numerator, denominator, formula=None, multiplier=1.0, positive_denominator=True):
            a, b = value(numerator), value(denominator)
            result, reason = None, ''
            if a is not None and b is not None:
                if b == 0: reason = f'{denominator}为零，不能作为分母。'
                elif positive_denominator and b < 0: reason = f'{denominator}不为正，常规比率口径不适用。'
                else: result = a / b * multiplier
            return add(name, formula or f'{numerator} ÷ {denominator}', (numerator, denominator), result, reason)
        def change(name, field, at, label):
            a, b = value(field), value(field, at)
            reason = ''
            if at is None: reason = f'缺少完整匹配的{label}数据。'
            elif b is None: reason = f'{label}{field}缺失。'
            elif b <= 0: reason = f'{label}{field}不为正，增长率不适用。'
            result = a / b - 1 if a is not None and b is not None and b > 0 else None
            return add(name, f'本期{field} ÷ {label}{field} − 1', (field,), result, reason,
                       input_refs=[ref(field), ref(field, at)])
        for field, name in [('营业收入', '收入增长率'), ('净利润', '利润增长率')]:
            if basis == '累计':
                add(name, f'本期{field} ÷ 上一单期{field} − 1', (field,), reason='累计值不能直接用于单期环比。')
            else:
                change(name, field, prev_i, '上一年' if period_kind == '年度' else '上一期')
        change('收入同比增长率', '营业收入', year_i, '上年同期')
        change('利润同比增长率', '净利润', year_i, '上年同期')
        r, c = value('营业收入'), value('营业成本')
        gp = r - c if r is not None and c is not None else None
        add('毛利润', '营业收入 − 营业成本', ('营业收入', '营业成本'), gp, metric_unit=unit)
        add('毛利率', '（营业收入 − 营业成本）÷ 营业收入', ('营业收入', '营业成本'), gp/r if gp is not None and r else None, '营业收入为零。' if r == 0 else '')
        ratio('营业利润率', '营业利润', '营业收入')
        net_margin = ratio('净利率', '净利润', '营业收入')
        ratio('归母净利率', '归母净利润', '营业收入')
        expenses = ['销售费用', '管理费用', '研发费用', '财务费用']
        expense_values = [value(f) for f in expenses]
        expense_sum = sum(expense_values) if all(v is not None for v in expense_values) else None
        add('费用率', '（销售费用 + 管理费用 + 研发费用 + 财务费用）÷ 营业收入', ['营业收入'] + expenses,
            expense_sum/r if expense_sum is not None and r else None, '营业收入为零。' if r == 0 else '')
        for field in expenses:
            ratio(field + '率', field, '营业收入')

        averages = {}
        for field, opening in [('资产总额', '期初资产总额'), ('净资产', '期初净资产'), ('存货', '期初存货'), ('应收账款', '期初应收账款')]:
            end, begin = value(field), value(opening)
            open_ref = ref(opening)
            if begin is None and opening not in blocked.get(i, {}) and basis == '单期' and prev_i is not None:
                begin, open_ref = value(field, prev_i), ref(field, prev_i)
            averages[field] = (None if end is None or begin is None else (end + begin)/2, [open_ref, ref(field)])
        def average_ratio(name, flow, balance, formula):
            numerator = value(flow)
            denominator, references = averages[balance]
            reason = ''
            if denominator is None: reason = f'缺少{balance}的期初或期末值；不以期末余额替代平均余额。'
            elif denominator <= 0: reason = f'平均{balance}不为正。'
            result = numerator / denominator if numerator is not None and denominator is not None and denominator > 0 else None
            return add(name, formula, (flow,), result, reason,
                       metric_unit='次' if '周转' in name else '比率', input_refs=[ref(flow)] + references)
        roe = average_ratio('ROE', '净利润', '净资产', '本期净利润 ÷ 平均净资产（期初与期末均值，不年化）')
        average_ratio('ROA', '净利润', '资产总额', '本期净利润 ÷ 平均资产总额（不年化）')
        average_ratio('存货周转率', '营业成本', '存货', '本期营业成本 ÷ 平均存货（不年化）')
        average_ratio('应收账款周转率', '营业收入', '应收账款', '本期营业收入 ÷ 平均应收账款（营业收入替代赊销收入，不年化）')
        asset_turnover = average_ratio('总资产周转率', '营业收入', '资产总额', '本期营业收入 ÷ 平均资产总额（不年化）')
        ratio('资产负债率', '负债总额', '资产总额')
        ratio('流动比率', '流动资产', '流动负债')
        ca, inv, cl = value('流动资产'), value('存货'), value('流动负债')
        add('速动比率', '（流动资产 − 存货）÷ 流动负债（简化口径）', ('流动资产', '存货', '流动负债'),
            (ca-inv)/cl if all(v is not None for v in [ca, inv, cl]) and cl > 0 else None, '流动负债不为正。' if cl is not None and cl <= 0 else '')
        ocf, capex = value('经营现金流'), value('资本开支')
        add('经营现金流净额', '经营活动现金流量净额（原始字段）', ('经营现金流',), ocf, metric_unit=unit)
        add('自由现金流', '经营现金流 − 资本开支（正的现金流出）', ('经营现金流', '资本开支'),
            ocf-capex if ocf is not None and capex is not None else None, metric_unit=unit)
        ratio('现金流利润比', '经营现金流', '净利润')
        avg_asset, asset_refs = averages['资产总额']; avg_equity, equity_refs = averages['净资产']
        multiplier = avg_asset/avg_equity if avg_asset is not None and avg_equity is not None and avg_equity > 0 else None
        add('权益乘数', '平均资产总额 ÷ 平均净资产', result=multiplier,
            reason='缺少可用的平均资产或平均净资产。', input_refs=asset_refs + equity_refs)
        dupont = net_margin * asset_turnover * multiplier if all(v is not None for v in [net_margin, asset_turnover, multiplier]) else None
        add('杜邦ROE', '净利率 × 总资产周转率 × 权益乘数（全部使用相同期间与平均余额）', result=dupont,
            reason='杜邦分析需净利润、收入及期初期末资产、净资产。', input_refs=[ref('净利润'), ref('营业收入')] + asset_refs + equity_refs)
        if roe is not None and dupont is not None and not math.isclose(roe, dupont, rel_tol=1e-8, abs_tol=1e-10):
            issues.append(f'{period} 杜邦恒等关系未通过，请核对数据。')

    first, last = df.iloc[0], df.iloc[-1]
    for field, name in [('营业收入', '收入CAGR'), ('净利润', '利润CAGR')]:
        a, b = _number(first.get(field)), _number(last.get(field))
        years = (int(last['_period_ordinal']) - int(first['_period_ordinal']))/periods_per_year
        result, reason = None, ''
        if basis == '累计': reason = '累计中期数据不计算CAGR。'
        elif years < 1: reason = '可比跨度不足一年，不计算年复合增长率。'
        elif period_kind != '年度' and (int(last['_period_ordinal'])-int(first['_period_ordinal'])) % periods_per_year:
            reason = '非年度数据的首末期不是同一月份或季度，不计算可比CAGR。'
        elif a is None or b is None: reason = '起点或终点数值缺失。'
        elif a <= 0 or b <= 0: reason = '起点或终点不为正，CAGR不适用。'
        else: result = (b/a)**(1/years)-1
        formula = f'（末期{field} ÷ 首期{field}）^(1 ÷ 年数) − 1'
        metrics.append({'id': f'{last["记录编号"]}:{name}', 'name': name, 'value': result, 'unit': '比率',
                        'period': f'{first["期间"]}—{last["期间"]}', 'formula': formula, 'precision': 6,
                        'inputs': [ref(field, 0), ref(field, len(df)-1)],
                        'reason': reason, 'source': source, 'currency': currency, 'scope': scope, 'period_basis': basis})
        formulas[name] = formula
    df = df.drop(columns=['_period_ordinal'])
    return {'data': df, 'metrics': metrics, 'issues': list(dict.fromkeys(issues)), 'formulas': formulas,
            'metadata': {'currency': currency, 'unit': unit, 'period_basis': basis, 'period_kind': period_kind,
                         'source': source, 'scope': scope, 'entity': entity, 'net_profit_basis': '净利润为合并净利润；归母净利润单列，不混用',
                         'annualized': False}}


def analyze_financials(raw):
    """Backward-compatible four-column strict import; new UI uses financial_bundle."""
    missing = set(REQUIRED) - set(raw.columns)
    if missing:
        raise ValueError('缺少必填列：' + '、'.join(sorted(missing)))
    for field in REQUIRED[1:]:
        if raw[field].isna().any():
            raise ValueError(f'{field} 含空值；请补齐或使用带缺口说明的财务分析。')
    return financial_bundle(raw)['data']


def _decimal(value):
    if isinstance(value, bool):
        raise ValueError('参数必须为数字。')
    try:
        result = Decimal(str(value))
    except Exception as exc:
        raise ValueError('参数必须为非负有限数值。') from exc
    if not result.is_finite() or result < 0:
        raise ValueError('参数必须为非负有限数值。')
    return result


def simulate(price, volume, cost, fixed, marketing=0, other=0, target_profit=None):
    """Operating model. Marketing/other must exclude amounts already in fixed/cost."""
    p, v, c, f, m, o = map(_decimal, (price, volume, cost, fixed, marketing, other))
    if v != v.to_integral_value():
        raise ValueError('销量按整件填写，不能为小数。')
    contribution, expenses = p-c, f+m+o
    revenue, variable_cost = p*v, c*v
    profit = contribution*v-expenses
    breakeven = int((expenses/contribution).to_integral_value(rounding=ROUND_CEILING)) if contribution > 0 else (0 if expenses == 0 and contribution == 0 else None)
    target, target_reason = None, ''
    if target_profit is not None:
        try: requested = Decimal(str(target_profit))
        except Exception as exc: raise ValueError('基准利润必须为有限数值。') from exc
        if not requested.is_finite(): raise ValueError('基准利润必须为有限数值。')
        if contribution > 0:
            target = max(0, int(((requested+expenses)/contribution).to_integral_value(rounding=ROUND_CEILING)))
        elif -expenses >= requested:
            target = 0
            target_reason = '零销量已达到目标；非正贡献毛利下扩量不改善利润。'
        else:
            target_reason = '单位贡献毛利不为正，增加销量无法达到目标利润。'
    return {'revenue': float(revenue), 'variable_cost': float(variable_cost), 'contribution': float(contribution),
            'contribution_margin': float(contribution*v), 'expenses': float(expenses),
            'profit': float(profit), 'margin': float(profit/revenue) if revenue else None,
            'break_even': breakeven, 'target_volume': target, 'target_reason': target_reason,
            'inputs': {'price': float(p), 'volume': int(v), 'cost': float(c), 'fixed': float(f), 'marketing': float(m), 'other': float(o)},
            'formulas': {'revenue': '售价 × 销量', 'profit': '（售价 − 单位变动成本）× 销量 − 固定费用 − 额外营销费用 − 其他经营费用',
                         'break_even': '向上取整［（固定费用 + 额外营销费用 + 其他经营费用）÷ 单位贡献毛利］',
                         'target_volume': '向上取整［（基准利润 + 当前固定费用 + 额外营销费用 + 其他经营费用）÷ 当前单位贡献毛利］'},
            'unit': '元', 'period_basis': '月度单期', 'precision': 2}


def scenario_comparison(scenarios, baseline):
    base = simulate(**baseline)
    rows = []
    for name, params in scenarios.items():
        r = simulate(**params, target_profit=base['profit'])
        rows.append({'方案': name, **r['inputs'], '营业收入': r['revenue'], '经营利润': r['profit'], '经营利润率': r['margin'],
                     '利润较基准变化': r['profit']-base['profit'], '盈亏平衡销量': r['break_even'], '维持基准利润销量': r['target_volume']})
    return pd.DataFrame(rows)


def sensitivity(params, parameter, values):
    if parameter not in {'price', 'volume', 'cost', 'fixed', 'marketing', 'other'}:
        raise ValueError('不支持的敏感性参数。')
    return pd.DataFrame([{'参数': float(value), '经营利润': simulate(**{**params, parameter: value})['profit']} for value in values])


def margin_profit_uplift(revenue, percentage_points=1, *, record_id='', period='', unit='元'):
    """An increase in percentage points, explicitly not relative percent growth."""
    amount = _decimal(revenue)
    points = Decimal(str(percentage_points))
    if not points.is_finite(): raise ValueError('百分点须为有限数值。')
    return {'value': float(amount*points/100), 'formula': '基期营业收入 × 净利率提高百分点 ÷ 100',
            'inputs': [{'record_id': record_id, 'field': '营业收入', 'value': float(amount)}],
            'percentage_points': float(points), 'period': period, 'unit': unit, 'precision': 2,
            'assumptions': '营业收入保持不变；净利率提高 1 个百分点不同于净利率增长 1%。'}
