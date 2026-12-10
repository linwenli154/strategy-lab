import pandas as pd
import pytest
from analysis import analyze_financials, simulate

def frame():
    return pd.DataFrame({'期间':['2024-02','2024-01'],'营业收入':[200,100],'营业成本':[120,70],'净利润':[20,-5]})

def test_sorted_metrics():
    result = analyze_financials(frame())
    assert result.iloc[-1]['收入增长率'] == 1
    assert result.iloc[-1]['毛利率'] == .4
    assert result.iloc[-1]['净利率'] == .1
    assert pd.isna(result.iloc[0]['收入增长率'])

def test_zero_revenue():
    df = frame()
    df['营业收入'] = 0
    result = analyze_financials(df)
    assert result[['收入增长率','毛利率','净利率']].isna().all().all()

@pytest.mark.parametrize('field,value',[('期间','2024-13'),('营业收入',-1),('营业成本','错误'),('净利润',float('inf'))])
def test_invalid(field,value):
    df = frame().astype(object)
    df.loc[0,field] = value
    with pytest.raises(ValueError):
        analyze_financials(df)

def test_duplicate():
    df = frame()
    df['期间'] = '2024'
    with pytest.raises(ValueError):
        analyze_financials(df)

def test_profit_and_break_even():
    result = simulate(299,10000,180,600000)
    assert result['profit'] == 590000
    assert result['break_even'] == 5043
    assert simulate(0,0,0,1)['margin'] is None
    assert simulate(100,500,100,1)['break_even'] is None
    assert simulate(100,500,100,0)['break_even'] == 0
    assert simulate(90,500,100,0)['profit'] == -5000
