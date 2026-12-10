from io import BytesIO
import pandas as pd
import pytest
from analysis import simulate, financial_bundle, margin_profit_uplift
from financial_import import read_upload, template_bytes, apply_mapping
from demo import BASELINE, demo_financials, scenario_advice


def test_mandatory_price_cut_and_integer_boundary():
    b=simulate(**BASELINE); d=simulate(**{**BASELINE,'price':279},target_profit=b['profit'])
    assert (b['revenue'],b['profit'],b['break_even'])==(2990000,590000,5043)
    assert (d['revenue'],d['profit'],d['break_even'],d['target_volume'])==(2790000,390000,6061,12021)
    assert simulate(**{**BASELINE,'price':279,'volume':12020})['profit']<b['profit']
    assert simulate(**{**BASELINE,'price':279,'volume':12021})['profit']>=b['profit']
    assert '20.21%' in scenario_advice({**BASELINE,'price':279})
    assert demo_financials().iloc[-1]['营业利润']==b['profit']


def test_cost_boundaries_and_expenses_once():
    assert simulate(299,0,180,600000)['margin'] is None
    assert simulate(180,10000,180,600000,target_profit=590000)['target_volume'] is None
    assert simulate(0,0,0,0)['break_even']==0
    assert simulate(**BASELINE, target_profit=590000)['profit']==590000
    assert simulate(**{**BASELINE,'marketing':10000,'other':5000})['profit']==575000
    with pytest.raises(ValueError): simulate(299,1.5,180,0)


def test_percentage_point_is_not_relative_growth():
    assert margin_profit_uplift(100,1,unit='亿元')['value']==1


@pytest.mark.parametrize('kind',['csv','xlsx'])
def test_read_templates_and_unsorted_dates(kind):
    df=read_upload(template_bytes(kind),'data.'+kind)
    assert '营业收入' in df
    raw=pd.DataFrame({'期间':['2025','2023','2024'],'营业收入':[121,100,110],'净利润':[12,10,11]})
    out=financial_bundle(raw)
    assert out['data']['期间'].tolist()==['2023','2024','2025']
    assert out['data'].iloc[-1]['收入增长率']==pytest.approx(.1)


def test_missing_zero_gaps_and_conflicts_are_not_invented():
    raw=pd.DataFrame({'期间':['2023','2025'],'营业收入':[0,100],'营业成本':[None,60]})
    b=financial_bundle(raw)
    assert b['data']['净利率'].isna().all()
    assert b['data']['收入增长率'].isna().all()
    assert any('缺期' in i for i in b['issues'])
    assert any('净利润' in m['reason'] for m in b['metrics'] if m['name']=='净利率')
    for key,vals in [('币种',['CNY','USD']),('单位',['元','万元']),('期间口径',['单期','累计'])]:
        with pytest.raises(ValueError): financial_bundle(raw.assign(**{key:vals}))


def test_mapping_duplicates_and_bad_values():
    df=read_upload('year,revenue\n2024,100\n'.encode(),'a.csv')
    b=financial_bundle(apply_mapping(df,{'期间':'year','营业收入':'revenue'}))
    assert b['data'].iloc[0]['营业收入']==100
    with pytest.raises(ValueError): apply_mapping(df,{'期间':'year','营业收入':'year'})
    with pytest.raises(ValueError): read_upload(b'year,year\n2024,2024','a.csv')
    with pytest.raises(ValueError): financial_bundle(pd.DataFrame({'期间':['2024'],'营业收入':['100万元']}))


def test_ytd_and_dupont_compatible_periods():
    frame=read_upload(template_bytes('csv'),'a.csv')
    b=financial_bundle(frame)
    row=b['data'].iloc[0]
    assert row['ROE']==pytest.approx(row['杜邦ROE'])
    ytd=pd.DataFrame({'期间':['2024-06','2024-09','2025-06'],'营业收入':[100,180,120]})
    out=financial_bundle(ytd,period_basis='累计')['data']
    assert out['收入增长率'].isna().all()
    assert out.iloc[-1]['收入同比增长率']==pytest.approx(.2)


def test_balance_identity_failure_only_blocks_dependent_metrics():
    frame=read_upload(template_bytes('csv'),'a.csv')
    frame.loc[0,'负债总额']=500000
    b=financial_bundle(frame)
    row=b['data'].iloc[0]
    assert row['净利率']==pytest.approx(.1125)
    assert pd.isna(row['ROE']) and pd.isna(row['资产负债率'])
    assert any('勾稽' in m['reason'] or '资产 ≠' in m['reason'] for m in b['metrics'] if m['name']=='ROE')
    assert any('暂停' in issue for issue in b['issues'])


def test_original_fact_ids_survive_row_grouping_and_aliases():
    raw=pd.DataFrame([{'期间':'2025','营业收入':100,'营业成本':60,'净利润':10,
                       '净资产':50,'期初净资产':50,'资本开支':2,'经营现金流':15,
                       '字段记录':{'营业收入':['F-1'],'营业成本':['F-2'],'净利润':['F-3'],
                                 '所有者权益':['F-4'],'资本支出':['F-5']}}])
    b=financial_bundle(raw,source='公开原文程序核验')
    gross=next(m for m in b['metrics'] if m['name']=='毛利率')
    assert gross['inputs'][0]['source_fact_ids']==['F-1']
    assert gross['inputs'][1]['source_fact_ids']==['F-2']
    roe=next(m for m in b['metrics'] if m['name']=='ROE')
    assert roe['inputs'][-1]['source_fact_ids']==['F-4']
    fcf=next(m for m in b['metrics'] if m['name']=='自由现金流')
    assert fcf['inputs'][-1]['source_fact_ids']==['F-5']


def test_cumulative_balance_requires_actual_year_opening():
    raw=pd.DataFrame({'期间':['2025-Q1','2025-Q2'],'营业收入':[100,220],
                      '净利润':[10,22],'资产总额':[200,230],'净资产':[100,110]})
    b=financial_bundle(raw,period_basis='累计')
    assert b['data']['ROE'].isna().all()
    assert b['data']['总资产周转率'].isna().all()
    assert b['data']['收入增长率'].isna().all()


def test_quarter_sort_and_same_period_yoy():
    raw=pd.DataFrame({'期间':['2025-Q2','2024-Q2','2025-Q1'],'营业收入':[150,100,120]})
    out=financial_bundle(raw)['data']
    assert out.iloc[-1]['收入同比增长率']==pytest.approx(.5)
    assert out.iloc[-1]['收入增长率']==pytest.approx(.25)
    assert pd.isna(out.iloc[1]['收入增长率'])


def test_excel_repeated_headers_rejected_before_pandas_mangling():
    from openpyxl import Workbook
    book=Workbook(); sheet=book.active
    sheet.append(['期间','营业收入','营业收入']); sheet.append(['2025',100,200])
    buf=BytesIO(); book.save(buf)
    with pytest.raises(ValueError,match='重复列名'):
        read_upload(buf.getvalue(),'duplicate.xlsx')


@pytest.mark.parametrize('period',['0001-Q1','2025-Q5','2025-13'])
def test_invalid_quarter_or_month(period):
    with pytest.raises(ValueError):
        financial_bundle(pd.DataFrame({'期间':[period],'营业收入':[100]}))


def test_bad_currency_and_boolean_values_rejected():
    with pytest.raises(ValueError,match='币种'):
        financial_bundle(pd.DataFrame({'期间':['2025'],'营业收入':[100]}),currency='ABC')
    with pytest.raises(ValueError,match='布尔'):
        financial_bundle(pd.DataFrame({'期间':['2025'],'营业收入':[True]}))


def test_cagr_requires_same_month_or_quarter_and_positive_base():
    different=pd.DataFrame({'期间':['2024-01','2025-12'],'营业收入':[100,120]})
    b=financial_bundle(different)
    metric=next(m for m in b['metrics'] if m['name']=='收入CAGR')
    assert metric['value'] is None and '同一月份' in metric['reason']
    same=pd.DataFrame({'期间':['2023','2025'],'营业收入':[100,121]})
    assert next(m['value'] for m in financial_bundle(same)['metrics'] if m['name']=='收入CAGR')==pytest.approx(.1)


def test_decimal_ceiling_and_negative_profit_target():
    # Decimal arithmetic avoids turning an exact integer threshold into the next item.
    r=simulate(.3,10,.1,.2,target_profit=1.8)
    assert r['target_volume']==10
    assert simulate(100,0,100,100,target_profit=-200)['target_volume']==0


def test_demo_net_profit_is_explicitly_separate_from_operating_profit():
    row=demo_financials().iloc[-1]
    assert row['营业收入']==2990000 and row['营业成本']==1800000
    assert row['销售费用']+row['管理费用']+row['研发费用']==600000
    assert row['营业利润']==590000 and row['净利润']==442500
    assert scenario_advice({**BASELINE,'price':299})!=scenario_advice({**BASELINE,'price':279})


def test_million_yuan_and_safe_aliased_provenance():
    frame=pd.DataFrame([{'期间':'2025','营业收入':100,'净利润':10,
                         '净资产':50,'期初净资产':40,'单位':'百万元',
                         'source_fields':{'所有者权益':['F4',{'secret':'never export'}],
                                          '期初所有者权益':'F5','净利润':['F3']}}])
    b=financial_bundle(frame,unit='百万元',source='公开原文程序核验')
    assert b['metadata']['unit']=='百万元'
    row=b['data'].iloc[0]
    assert row['净利率']==pytest.approx(.1)
    roe=next(m for m in b['metrics'] if m['name']=='ROE')
    assert roe['value']==pytest.approx(10/45)
    assert roe['inputs'][1]['source_fact_ids']==['F5']
    assert roe['inputs'][2]['source_fact_ids']==['F4']
    assert 'secret' not in str(roe['inputs'])
    assert margin_profit_uplift(100,unit='百万元')['value']==1


def test_explicit_and_implicit_unmapped_financial_columns_are_excluded():
    raw=pd.DataFrame({'期间':['2025'],'营业收入':[100],'营业成本':[60],
                      '净利润':[10],'单位':['元'],'币种':['CNY']})
    mapped=apply_mapping(raw,{'期间':'期间','营业收入':'不映射','营业成本':'营业成本'})
    assert '营业收入' not in mapped and '净利润' not in mapped
    assert mapped['单位'].tolist()==['元']
    b=financial_bundle(mapped)
    assert b['data']['毛利率'].isna().all()
    metric=next(m for m in b['metrics'] if m['name']=='毛利率')
    assert '营业收入' in metric['reason']


def test_english_metadata_cannot_bypass_currency_or_unit_checks():
    raw=read_upload('year,revenue,currency,unit\n2024,100,CNY,元\n2025,200,USD,元\n'.encode(),'foreign.csv')
    assert '币种' in raw and '单位' in raw
    frame=apply_mapping(raw,{'期间':'year','营业收入':'revenue'})
    with pytest.raises(ValueError,match='币种冲突'):
        financial_bundle(frame)
    # apply_mapping is safe even when the caller did not call read_upload first.
    raw=pd.DataFrame({'year':['2024','2025'],'revenue':[100,200],
                      'currency':['CNY','CNY'],'unit':['元','万元']})
    frame=apply_mapping(raw,{'期间':'year','营业收入':'revenue','单位':'不映射'})
    with pytest.raises(ValueError,match='单位冲突'):
        financial_bundle(frame)


@pytest.mark.parametrize('metadata_pair',[('币种','currency'),('单位','unit'),('company','企业'),('scope','合并范围')])
def test_metadata_alias_ambiguity_is_rejected(metadata_pair):
    raw=pd.DataFrame({'期间':['2025'],'营业收入':[100],metadata_pair[0]:['A'],metadata_pair[1]:['B']})
    with pytest.raises(ValueError,match='歧义别名'):
        apply_mapping(raw,{'期间':'期间','营业收入':'营业收入'})
    with pytest.raises(ValueError,match='歧义别名'):
        read_upload(raw.to_csv(index=False).encode(),'duplicate_metadata.csv')


def test_metadata_alias_mapping_still_accepts_explicit_original_column_names():
    raw=pd.DataFrame({'year':['2025'],'sales':[100],'currency':['CNY'],'unit':['百万元'],
                      'company':['企业甲'],'period_basis':['单期']})
    frame=apply_mapping(raw,{'期间':'year','营业收入':'sales','币种':'currency','单位':'unit'})
    out=financial_bundle(frame,unit='百万元')
    assert out['metadata']['entity']=='企业甲'
    assert out['data'].iloc[0]['营业收入']==100


def test_conflicting_opening_balance_pauses_only_average_balance_metrics():
    raw=pd.DataFrame({'期间':['2024','2025'],'营业收入':[100,200],'净利润':[10,20],
                      '净资产':[100,200],'期初净资产':[80,1000]})
    b=financial_bundle(raw)
    assert b['data'].iloc[-1]['净利率']==pytest.approx(.1)
    assert pd.isna(b['data'].iloc[-1]['ROE'])
    roe=next(m for m in b['metrics'] if m['name']=='ROE' and m['period']=='2025')
    assert '冲突' in roe['reason'] and '重述' in roe['reason']
    assert any('期初净资产' in issue for issue in b['issues'])
    # A missing opening can still use a consistent immediately preceding close.
    raw.loc[1,'期初净资产']=None
    assert financial_bundle(raw)['data'].iloc[-1]['ROE']==pytest.approx(20/150)


def test_cumulative_opening_check_uses_prior_year_end_not_previous_quarter():
    raw=pd.DataFrame({'期间':['2024-Q4','2025-Q1','2025-Q2'],'营业收入':[100,30,70],
                      '净利润':[10,3,7],'净资产':[100,110,120], '期初净资产':[80,100,100]})
    b=financial_bundle(raw,period_basis='累计')
    assert b['data'].iloc[-1]['ROE']==pytest.approx(7/110)
    assert not any('冲突' in issue for issue in b['issues'])
    raw.loc[2,'期初净资产']=110  # Q1 end is not the start of the YTD interval.
    assert pd.isna(financial_bundle(raw,period_basis='累计')['data'].iloc[-1]['ROE'])
