"""Local exports only; these tests do not represent external AI validation."""
from io import BytesIO
from zipfile import ZipFile
import json

import pytest
from reporting import build_report, export_pdf, export_docx, chart_svg, report_manifest, safe_url


def project(price=279):
    base = dict(price=299,volume=10000,cost=180,fixed=600000,marketing=0,other=0)
    return {'id':'TEST-DEMO','mode':'demo','company':'虚构消费电子企业','data_version':2,
            'scenario':{'baseline':base,'current':dict(base,price=price),'saved':[]}}


def test_current_inputs_drive_report_without_model(monkeypatch):
    import urllib.request
    monkeypatch.setattr(urllib.request,'urlopen',lambda *a,**k: pytest.fail('Demo performed network request'))
    first=build_report(project())
    assert '390,000' in first['markdown']
    assert '12,021' in first['markdown']
    assert '20.21%' in first['markdown']
    assert '无。联网来源：无' in first['markdown']
    changed=build_report(project(289))
    assert '490,000' in changed['summary']
    assert changed['summary']!=first['summary']
    assert changed['scenario']['base_result']['profit']==590000


def test_no_fabricated_research_when_no_sources():
    report=build_report({'id':'LIVE','mode':'live','company':'未内置企业','run':{'status':'failed'},'data_version':0})
    assert '尚无可列示的原始公开资料' in report['markdown']
    assert '尚未载入经核对' in report['markdown']
    assert report['scenario'] is None
    assert report['chart_png'] is None


def test_secrets_and_private_inputs_never_exported():
    p=project()
    p.update(mode='live',question='PRIVATE QUESTION',chat=[{'content':'PRIVATE CHAT'}],upload=b'PRIVATE FILE',
             config={'api_key':'secret-value-1234'},
             run={'provider':'test','model':'mock-only','status':'failed','report':'secret-value-1234 sk-or-v1-123456789xyz',
                  'sources':[{'id':'S1','url':'https://example.com/a?api_key=SECRET&year=2024','title':'Annual report','original_read':True}]})
    report=build_report(p)
    data=report_manifest(report).decode()
    for token in ['PRIVATE QUESTION','PRIVATE CHAT','PRIVATE FILE','secret-value-1234','sk-or-v1-123456789xyz','api_key=SECRET']:
        assert token not in data
    assert 'year=2024' in data
    assert safe_url('javascript:alert(1)')==''
    assert safe_url('https://user:pass@example.com')==''


def test_facts_and_calculations_traceable():
    p=project();p['mode']='live'
    p['run']={'report':'分析引用 [F1] 和 [C1]。',
              'facts':[{'id':'F1','metric':'营业收入','value':10000000000,'unit':'元','currency':'CNY','period':'2025','company':'A公司','scope':'合并','source_id':'S1','locator':'第10页','quote':'测试原文','status':'verified'}],
              'calculations':[{'id':'C1','formula':'F1 × 0.01','input_ids':['F1'],'value':100000000,'unit':'元','status':'valid'}],
              'sources':[{'id':'S1','title':'模拟测试财报','url':'https://example.com/report.pdf','original_read':True,'retrieved_at':'2026-12-07'}]}
    text=build_report(p)['markdown']
    assert 'F1 × 0.01' in text and '100000000' in text and '第10页' in text
    assert '已读取原文' in text and 'verified' in text


def test_pdf_docx_and_chart_are_real_readable_artifacts():
    from pypdf import PdfReader
    from PIL import Image
    report=build_report(project())
    pdf=export_pdf(report)
    assert pdf.startswith(b'%PDF-')
    reader=PdfReader(BytesIO(pdf))
    assert len(reader.pages)>=2
    text=''.join(page.extract_text() for page in reader.pages)
    assert '12,021' in text and '20.21%' in text and '经营决策报告' in text
    docx=export_docx(report)
    with ZipFile(BytesIO(docx)) as z:
        body=z.read('word/document.xml').decode()
        assert '12,021' in body and '20.21%' in body
        assert 'word/media/image1.png' in z.namelist()
        assert 'Noto Sans SC' in z.read('word/styles.xml').decode()
    image=Image.open(BytesIO(report['chart_png']))
    assert image.size==(1400,620)
    svg=chart_svg(report).decode()
    assert '<svg' in svg and '390,000' in svg


def test_zero_and_negative_contribution_export_without_fake_threshold():
    p=project(0)
    r=build_report(p)
    assert r['scenario']['target_volume'] is None
    assert '不为正' in r['summary']
    assert '不适用' in r['markdown']
    assert export_pdf(r).startswith(b'%PDF-')


def test_financial_latest_period_ignores_cagr_range_and_units_are_clear():
    p=project()
    p['financial']={'metadata':{'unit':'元','currency':'CNY'},'metrics':[
        {'name':'净利率','period':'2025','value':.1,'unit':'比率','formula':'净利润 / 收入'},
        {'name':'流动比率','period':'2025','value':2,'unit':'比率','formula':'流动资产 / 流动负债'},
        {'name':'收入CAGR','period':'2025—2025','value':None,'unit':'比率','reason':'不足一年'}]}
    report=build_report(p)
    table=next(s['table'] for s in report['sections'] if s['title']=='财务诊断')
    assert table['rows'][0][1]=='10.0%'
    assert table['rows'][1][1:3]==['2.00','倍']


def test_stale_model_conclusions_are_excluded_but_current_calculation_remains():
    p=project();p['mode']='live';p['stale']=['原始数据已修正']
    p['run']={'report':'OLD INVALID JUDGMENT','data_stale':True}
    r=build_report(p)
    assert 'OLD INVALID JUDGMENT' not in r['markdown']
    assert '旧模型结论已失效' in r['markdown']
    assert '390,000' in r['summary']
    assert r['metadata']['stale']


def test_target_calculation_matches_shared_decimal_engine_on_edges():
    from analysis import simulate
    p=project()
    p['scenario']['current'].update(price=0.3,cost=0.1,fixed=0.1,volume=1)
    p['scenario']['baseline'].update(price=0.3,cost=0.1,fixed=0.1,volume=1)
    r=build_report(p)
    assert r['scenario']['target_volume']==1
    p['scenario']['baseline'].update(price=0,cost=1,fixed=10,volume=20)
    p['scenario']['current'].update(price=0,cost=1,fixed=10,volume=20)
    r=build_report(p)
    assert r['scenario']['target_volume']==simulate(**p['scenario']['current'],target_profit=-30)['target_volume']==0
    assert '零销量已达到目标' in r['summary']
    assert '先改善售价' in r['markdown']


def test_missing_scenario_parameter_is_not_imputed_as_zero():
    p=project()
    del p['scenario']['current']['cost']
    r=build_report(p)
    assert '不能按零填补' in r['markdown']
    assert r['chart_png'] is None


def test_unbacked_real_model_conclusions_are_not_exported():
    p={'id':'TEST','mode':'live','company':'未内置企业','run':{
        'report':'UNSUPPORTED CERTAIN CLAIM','sources':[],'calculations':[]}}
    r=build_report(p)
    assert 'UNSUPPORTED CERTAIN CLAIM' not in r['markdown']
    assert '暂不将其作为经营结论导出' in r['summary']


def test_source_links_survive_pdf_and_word_exports_as_links():
    from pypdf import PdfReader
    p={'id':'LINK-TEST','mode':'live','company':'模拟来源测试','run':{
        'report':'模拟来源结构测试，不代表实际公司研究。',
        'sources':[{'id':'S1','url':'https://example.com/report.pdf','title':'模拟财报','original_read':True,'published_at':None}]}}
    r=build_report(p)
    assert '发布日期：待核实' in r['markdown']
    reader=PdfReader(BytesIO(export_pdf(r)))
    uris=[str(ref.get_object().get('/A',{}).get('/URI','')) for page in reader.pages for ref in page.get('/Annots',[])]
    assert 'https://example.com/report.pdf' in uris
    with ZipFile(BytesIO(export_docx(r))) as z:
        assert b'https://example.com/report.pdf' in z.read('word/_rels/document.xml.rels')


def test_negative_contribution_does_not_claim_more_sales_always_reach_target():
    from demo import scenario_advice
    baseline=dict(price=90,volume=10,cost=100,fixed=0,marketing=0,other=0)
    current={**baseline,'price':80}
    advice=scenario_advice(current,baseline)
    assert '当前利润未达到基准' in advice and '至少' not in advice
    p=project(); p['scenario'].update(baseline=baseline,current=current)
    summary=build_report(p)['summary']
    assert '不适用至少销量门槛' in summary and '月销量至少达到' not in summary
