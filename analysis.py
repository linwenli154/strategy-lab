"""Deterministic, independently testable business calculations."""
import math
import numpy as np
import pandas as pd

REQUIRED = ['期间', '营业收入', '营业成本', '净利润']

def analyze_financials(raw):
    df = raw.copy()
    df.columns = df.columns.astype(str).str.strip()
    if df.columns.duplicated().any():
        raise ValueError('存在重复列名，请确保每个字段只有一列。')
    missing = set(REQUIRED) - set(df.columns)
    if missing:
        raise ValueError('缺少必填列：' + '、'.join(sorted(missing)))
    df = df[REQUIRED].copy()
    if df.empty or len(df) > 10000:
        raise ValueError('请提供 1–10,000 行数据。')
    periods = df['期间'].astype(str).str.strip()
    if not periods.str.fullmatch(r'\d{4}(-\d{2})?').all():
        raise ValueError('期间请统一使用 YYYY 或 YYYY-MM，例如 2024 或 2024-01。')
    if periods.str.len().nunique() != 1:
        raise ValueError('不能混合年度和月度数据。')
    dates = pd.to_datetime(periods, format='%Y' if len(periods.iloc[0]) == 4 else '%Y-%m', errors='coerce')
    if dates.isna().any() or dates.duplicated().any():
        raise ValueError('期间无效或重复，请检查月份和重复记录。')
    df['期间'] = periods
    for col in REQUIRED[1:]:
        df[col] = pd.to_numeric(df[col], errors='coerce')
        if not np.isfinite(df[col]).all():
            raise ValueError(f'{col} 含空值或非有效数字，请使用不带货币符号的数值。')
    if (df[['营业收入', '营业成本']] < 0).any().any():
        raise ValueError('营业收入和营业成本不能为负数；净利润可为负。')
    df = df.sort_values('期间').reset_index(drop=True)
    denominator = df['营业收入'].replace(0, np.nan)
    previous = df['营业收入'].shift().replace(0, np.nan)
    df['收入增长率'] = df['营业收入'].div(previous).sub(1)
    df['毛利润'] = df['营业收入'] - df['营业成本']
    df['毛利率'] = df['毛利润'] / denominator
    df['净利率'] = df['净利润'] / denominator
    return df

def simulate(price, volume, cost, fixed):
    if not all(math.isfinite(x) and x >= 0 for x in (price, volume, cost, fixed)):
        raise ValueError('参数必须为非负有限数值。')
    contribution = price - cost
    revenue = price * volume
    profit = contribution * volume - fixed
    return {'revenue': revenue, 'profit': profit,
            'margin': profit / revenue if revenue else None,
            'break_even': math.ceil(fixed / contribution) if contribution > 0 else (0 if fixed == 0 and contribution == 0 else None)}
