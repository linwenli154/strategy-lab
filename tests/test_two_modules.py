"""New public two-module UI; network is forbidden in these interface tests.

Any injected model responses below are explicit test fixtures, not real AI acceptance.
The retired five-module shell is separately covered by compatibility tests.
"""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from streamlit.testing.v1 import AppTest


@pytest.fixture(autouse=True)
def no_external_calls(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError('Two-module UI tests cannot make real external requests')
    monkeypatch.setattr('urllib.request.OpenerDirector.open', forbidden)
    monkeypatch.setattr('providers.post_json', forbidden)
    monkeypatch.setattr('providers.safe_request', forbidden)
    monkeypatch.setattr('streamlit.secrets', {})
    monkeypatch.delenv('STRATEGY_AUTO_CONFIG', raising=False)


def app():
    at=AppTest.from_file('app.py').run(timeout=30)
    assert not at.exception
    return at


def module_selector(at):
    return next(x for x in at.radio if set(x.options)=={'AI 研究','本地研究'})


def public_text(at):
    collections=('title','header','subheader','markdown','caption','info','warning','error')
    values=[str(x.value) for kind in collections for x in getattr(at,kind)]
    values += [x.label for kind in ('button','text_input','text_area','checkbox','selectbox','radio') for x in getattr(at,kind)]
    return '\n'.join(values)


def finish_ui_step(at):
    """An AppTest run does not drive the browser's periodic fragment timer."""
    from research_tasks import TASKS
    visitor=at.session_state['workspace_visitor']
    with TASKS._lock:
        tasks=[task for key,task in TASKS._tasks.items() if key[0]==visitor]
    assert len(tasks)==1
    assert tasks[0].done.wait(3)
    at.run(timeout=30)
    assert not at.exception


def test_public_home_has_only_two_modes_and_no_connection_setup():
    at=app()
    assert module_selector(at).value=='AI 研究'
    text=public_text(at)
    for unwanted in ('API Key','填写 API','连接个人','选择服务商','模型与连接','平台限额体验','免配置快速体验'):
        assert unwanted not in text
    assert len(at.text_area)==1
    assert any(b.label=='开始研究' for b in at.button)
    assert not any(i.type=='password' for i in at.text_input)


def test_switch_to_local_research_is_an_upload_path_without_key_setup():
    at=app()
    module_selector(at).set_value('本地研究').run(timeout=30)
    assert not at.exception
    assert module_selector(at).value=='本地研究'
    assert len(at.get('file_uploader'))==1
    text=public_text(at)
    assert '上传' in text
    assert 'API Key' not in text and '模型与连接' not in text
    module_selector(at).set_value('AI 研究').run(timeout=30)
    assert not at.exception
    assert module_selector(at).value=='AI 研究'


def test_unconfigured_ai_never_substitutes_a_demo_or_fake_report():
    at=app()
    at.text_area[0].input('分析一家测试公司的公开经营信息').run(timeout=30)
    start=next(b for b in at.button if b.label=='开始研究')
    if not start.disabled:
        start.click().run(timeout=30)
    assert not at.exception
    assert not any('模型 API Key'==x.label for x in at.text_input)
    assert not any('下载' in b.label for b in at.get('download_button'))
    text=public_text(at)
    assert any(word in text for word in ('暂不可用','稍后','未连接','尚未','未开放'))
    assert '590,000' not in text and '虚构消费电子' not in text


def runtime(purpose='public', **changes):
    # Explicit, in-memory test runtime. No real model credentials or service record.
    from auto_service import get_service_runtime
    config=deepcopy(get_service_runtime(purpose).config)
    config.update(authorized=True,online=purpose=='public',search_authorized=purpose=='public',**changes)
    return SimpleNamespace(available=True,config=config)


def material():
    from local_materials import parse_material
    return parse_material('业务,收入,成本\n甲,120,70\n乙,180,90\n'.encode(),'测试数据.csv')


def test_local_start_requires_material_permission_and_never_calls_during_preparation():
    from research_workspace import new_workspace_project,start_research
    p=new_workspace_project('local','分析上传数据',[material()])
    with patch('auto_service.get_service_runtime',return_value=runtime('local')) as service,patch('auto_service.make_research_services') as factory:
        assert not start_research(p,consent=False)
        service.assert_not_called(); factory.assert_not_called()
        assert '确认允许' in p['workspace_error']
        assert start_research(p,consent=True)
        assert p['run']['status']=='running' and not p['run'].get('report')
        assert p['run']['metrics']['model_calls']==0
        factory.assert_not_called()
        assert 'model_api_key' not in repr(p) and 'search_api_key' not in repr(p)


def test_local_analysis_then_followup_reuses_authorized_material_and_real_export_functions():
    from io import BytesIO
    from zipfile import ZipFile
    from pypdf import PdfReader
    from research_workspace import new_workspace_project,start_research,advance_research,workspace_report
    from reporting import export_pdf,export_docx
    p=new_workspace_project('local','分析上传数据',[material()])
    model=Mock()
    model.chat.side_effect=[
        {'content':'【模拟响应，仅测试】测试数据.csv 的收入合计为 300，需核对业务口径。','actual_model':'test/fixture-free','usage':{'total_tokens':10,'cost':0}},
        {'content':'【模拟追问，仅测试】成本合计为 160，分析仍基于同一上传文件。','actual_model':'test/fixture-free','usage':{'total_tokens':8,'cost':0}},
    ]
    with patch('auto_service.get_service_runtime',return_value=runtime('local')),patch('auto_service.make_research_services',return_value=(model,None)) as factory:
        assert start_research(p,consent=True)
        advance_research(p,'test-visitor')
        first_id=p['run']['id']
        assert p['run']['status']=='completed' and '300' in p['run']['report']
        assert p['run']['actual_models']==['test/fixture-free']
        assert factory.call_args.args[-1]=='local'
        assert '测试数据.csv' in model.chat.call_args.args[0][1]['content']
        advance_research(p,'test-visitor')
        assert model.chat.call_count==1
        assert start_research(p,'成本是多少？',consent=True)
        advance_research(p,'test-visitor')
        assert model.chat.call_count==2 and p['run']['id']!=first_id
        sent=model.chat.call_args.args[0]
        assert any('300' in m['content'] for m in sent)
        assert sent[-1]['content']=='成本是多少？'
    report=workspace_report(p)
    assert '160' in report['markdown'] and '成本是多少？' in report['markdown']
    assert 'API Key' not in report['markdown']
    pdf=export_pdf(report)
    text=''.join(page.extract_text() for page in PdfReader(BytesIO(pdf)).pages)
    assert '160' in text and '测试数据.csv' in text
    with ZipFile(BytesIO(export_docx(report))) as z:
        xml=z.read('word/document.xml').decode()
        assert '160' in xml and '测试数据.csv' in xml


def test_revoke_local_materials_stops_before_model_and_does_not_mutate_other_project():
    from research_workspace import new_workspace_project,start_research,advance_research,revoke_materials
    p=new_workspace_project('local','分析资料',[material()])
    other=new_workspace_project('ai','只研究公开信息')
    with patch('auto_service.get_service_runtime',return_value=runtime('local')),patch('auto_service.make_research_services') as factory:
        assert start_research(p,consent=True)
        revoke_materials(p)
        advance_research(p,'test-visitor')
        factory.assert_not_called()
    assert not p['material_consent'] and p['run']['status']=='cancelled'
    assert not other['materials'] and other['run'] is None


def test_public_free_route_dispatches_with_zero_budget_and_records_actual_response():
    from research_workspace import new_workspace_project,start_research,advance_research,workspace_report
    p=new_workspace_project('ai','测试公开研究流程')
    model=Mock()
    model.decide.return_value={'action':'report','arguments':{
        'answer':'应核对订单变化。',
        'claims':[{'text':'测试文档指出需求偏弱','kind':'事实','refs':['S1']}],
        'actions':['核对订单'],'conditions':['保持可比口径'],'gaps':[]},
        'actual_model':'test/mock-free-route','usage':{'total_tokens':5,'cost':0}}
    with patch('auto_service.get_service_runtime',return_value=runtime('public')),patch('auto_service.make_research_services',return_value=(model,Mock())):
        assert start_research(p)
        assert p['run']['config']['free_only'] and p['run']['config']['max_cost_usd']==0
        p['run']['sources']=[{'id':'S1','url':'https://example.com/fixture','title':'离线测试证据','text':'测试文档指出需求偏弱','original_read':True,'retrieved_at':'test-fixture-date'}]
        advance_research(p,'test-visitor')
        assert model.decide.call_count==1
        advance_research(p,'test-visitor')
        assert p['run']['status']=='completed'
        assert p['run']['actual_models']==['test/mock-free-route']
        assert p['run']['metrics']['model_calls']==1
    assert '测试文档指出需求偏弱' in workspace_report(p)['markdown']


def test_service_recipient_change_stops_inflight_research_before_transmission():
    from research_workspace import new_workspace_project,start_research,advance_research
    original=runtime('local'); changed=runtime('local',endpoint='https://changed.example/v1/chat/completions')
    p=new_workspace_project('local','分析资料',[material()])
    with patch('auto_service.get_service_runtime',return_value=original):
        assert start_research(p,consent=True)
    with patch('auto_service.get_service_runtime',return_value=changed),patch('auto_service.make_research_services') as factory:
        advance_research(p,'test-visitor')
        factory.assert_not_called()
    assert p['run']['status']=='failed' and '已更新' in p['run']['error']
    assert not p['run'].get('report')


def test_missing_local_material_cannot_start_even_after_permission():
    from research_workspace import new_workspace_project,start_research
    p=new_workspace_project('local','分析资料')
    with patch('auto_service.get_service_runtime') as service:
        assert not start_research(p,consent=True)
        service.assert_not_called()
    assert p['run'] is None and not p['chat']


def test_double_start_keeps_one_run_and_one_question():
    from research_workspace import new_workspace_project,start_research
    p=new_workspace_project('local','分析资料',[material()])
    with patch('auto_service.get_service_runtime',return_value=runtime('local')),patch('auto_service.make_research_services') as factory:
        assert start_research(p,consent=True)
        run_id=p['run']['id']
        assert not start_research(p,'重复点击的问题',consent=True)
        factory.assert_not_called()
    assert p['run']['id']==run_id
    assert [m['content'] for m in p['chat']]==['分析资料']


@pytest.mark.parametrize('upstream',[
    {'content':'','actual_model':'test/empty-fixture'},
    RuntimeError('offline test upstream failure'),
])
def test_local_failure_keeps_materials_and_cannot_export_an_ai_report(upstream):
    from research_workspace import new_workspace_project,start_research,advance_research,workspace_report
    p=new_workspace_project('local','分析资料',[material()])
    model=Mock()
    if isinstance(upstream,Exception): model.chat.side_effect=upstream
    else: model.chat.return_value=upstream
    with patch('auto_service.get_service_runtime',return_value=runtime('local')),patch('auto_service.make_research_services',return_value=(model,None)):
        assert start_research(p,consent=True)
        advance_research(p,'test-visitor')
        advance_research(p,'test-visitor')
    assert p['run']['status']=='failed'
    assert model.chat.call_count==1 and not p['run'].get('report')
    assert p['materials'][0]['name']=='测试数据.csv'
    assert p['chat']==[{'role':'user','content':'分析资料','sensitive':True}]
    with pytest.raises(ValueError,match='尚无研究报告'):
        workspace_report(p)


def test_open_topic_followup_reuses_sources_without_requiring_a_company():
    from research_workspace import new_workspace_project,start_research,advance_research,stop_research
    p=new_workspace_project('ai','分析未来零售渠道的变化')
    model=Mock()
    model.decide.return_value={'action':'plan','arguments':{
        'entity':{},'interpretation':{'goal':'研究渠道变化'},
        'tasks':[{'id':'topic','question':'渠道如何变化','evidence':'公开原文','depends_on':[],
                  'tools':['search','read'],'expected':'可追溯材料','done_when':'取得并核验来源'}],
        'framework':'主题研究','reason':'问题未限定单个企业'},'actual_model':'test/topic-fixture'}
    with patch('auto_service.get_service_runtime',return_value=runtime('public')),patch('auto_service.make_research_services',return_value=(model,Mock())):
        assert start_research(p)
        advance_research(p,'test-visitor')
        advance_research(p,'test-visitor')
        assert p['run']['company']=='主题研究'
        assert p['run']['status']=='running' and not p['run'].get('clarification')
        p['run']['sources']=[{'id':'S1','url':'https://example.com/topic-fixture','title':'离线主题测试材料',
                              'text':'测试渠道资料','original_read':True,'retrieved_at':'test-fixture-date'}]
        stop_research(p)
        assert start_research(p,'同一主题有哪些风险？')
    assert p['run']['sources'][0]['id']=='S1'
    assert p['run']['sources'][0]['cached']


def test_free_only_flag_cannot_skip_a_paid_provider_budget():
    from engine import create_run,step_run
    config=runtime('local').config
    config.update(provider='DeepSeek',model='deepseek-chat',endpoint='https://api.deepseek.com/v1/chat/completions',
                  free_only=True,max_cost_usd=0,estimated_request_usd=0)
    run=create_run('测试企业','测试主体','离线预算测试',config)
    model=Mock()
    step_run(run,model)
    model.decide.assert_not_called()
    assert run['status']=='budget_exhausted'


def finished_local_project(model):
    from research_workspace import new_workspace_project,start_research,advance_research
    p=new_workspace_project('local','测试上传数据的收入',[material()])
    with patch('auto_service.get_service_runtime',return_value=runtime('local')),patch('auto_service.make_research_services',return_value=(model,None)):
        assert start_research(p,consent=True)
        advance_research(p,'test-visitor')
    assert p['run']['status']=='completed'
    return p


def app_with_local_project(p):
    at=AppTest.from_file('app.py')
    at.session_state['workspace_projects']={p['id']:p}
    at.session_state['workspace_active']={'ai':None,'local':p['id']}
    at.session_state['workspace_mode']='本地研究'
    at.run(timeout=30)
    assert not at.exception
    return at


def test_actual_report_and_followup_share_one_page_and_download_real_documents():
    model=Mock()
    model.chat.return_value={'content':'【模拟响应，仅测试】上传收入合计 300。','actual_model':'test/ui-fixture','usage':{'cost':0}}
    p=finished_local_project(model)
    at=app_with_local_project(p)
    assert '上传收入合计 300' in public_text(at)
    assert len(at.chat_input)==1 and not at.chat_input[0].disabled
    assert '下载 Markdown 报告' in [b.proto.label for b in at.get('download_button')]
    next(b for b in at.button if b.label=='生成 PDF / Word 下载').click().run(timeout=30)
    assert not at.exception
    assert {'下载 Markdown 报告','下载 PDF','下载 Word'}<={b.proto.label for b in at.get('download_button')}
    exported=at.session_state['workspace_projects'][p['id']]['workspace_export']
    assert exported['pdf'].startswith(b'%PDF') and exported['docx'].startswith(b'PK')
    for unwanted in ('API Key','填写 API','连接个人','选择服务商','模型与连接','平台限额体验','免配置快速体验'):
        assert unwanted not in public_text(at)


def test_followup_submits_from_the_report_page_and_keeps_module_state_separate():
    model=Mock()
    model.chat.return_value={'content':'【模拟响应，仅测试】初始报告收入 300。','actual_model':'test/ui-fixture','usage':{'cost':0}}
    p=finished_local_project(model)
    at=app_with_local_project(p)
    module_selector(at).set_value('AI 研究').run(timeout=30)
    assert not at.exception
    assert '初始报告收入 300' not in public_text(at)
    assert len(at.text_area)==1 and not at.chat_input
    module_selector(at).set_value('本地研究').run(timeout=30)
    assert not at.exception and '初始报告收入 300' in public_text(at)
    model.chat.return_value={'content':'【模拟追问，仅测试】这些数据的成本 160。','actual_model':'test/ui-fixture','usage':{'cost':0}}
    with patch('auto_service.get_service_runtime',return_value=runtime('local')),patch('auto_service.make_research_services',return_value=(model,None)):
        at.chat_input[0].set_value('成本是多少？').run(timeout=30)
        finish_ui_step(at)
    assert not at.exception
    assert model.chat.call_count==2
    assert model.chat.call_args.args[0][-1]['content']=='成本是多少？'
    assert '这些数据的成本 160' in public_text(at)
    assert at.session_state['workspace_active']['ai'] is None
    assert at.session_state['workspace_active']['local']==p['id']
    assert len(at.chat_input)==1 and not at.chat_input[0].disabled


def test_confirming_company_in_ui_syncs_project_and_keeps_sources_for_followup():
    from research_workspace import new_workspace_project,start_research,advance_research
    p=new_workspace_project('ai','研究同名企业的经营情况')
    model=Mock()
    model.decide.return_value={'action':'clarify','arguments':{'choices':['测试公司甲','测试公司乙']},
                              'actual_model':'test/clarification-fixture'}
    with patch('auto_service.get_service_runtime',return_value=runtime('public')),patch('auto_service.make_research_services',return_value=(model,Mock())):
        assert start_research(p)
        advance_research(p,'test-visitor')
        advance_research(p,'test-visitor')
    assert p['run']['status']=='needs_clarification'
    at=AppTest.from_file('app.py')
    at.session_state['workspace_projects']={p['id']:p}
    at.session_state['workspace_active']={'ai':p['id'],'local':None}
    at.run(timeout=30)
    assert not at.exception
    next(x for x in at.selectbox if x.label=='请选择研究对象').set_value('测试公司乙').run(timeout=30)
    model.decide.return_value={'action':'report','arguments':{
        'answer':'应继续核对公开经营资料。','claims':[{'text':'测试公司乙的离线测试原文','kind':'事实','refs':['S1']}],
        'actions':[],'conditions':[],'gaps':[]},'actual_model':'test/clarification-fixture'}
    with patch('auto_service.get_service_runtime',return_value=runtime('public')),patch('auto_service.make_research_services',return_value=(model,Mock())):
        next(x for x in at.button if x.label=='确认研究对象').click().run(timeout=30)
        finish_ui_step(at)
        assert not at.exception
        current=at.session_state['workspace_projects'][p['id']]
        assert current['company']==current['run']['company']=='测试公司乙'
        assert current['identity']==current['run']['identity']
        current['run']['sources']=[{'id':'S1','url':'https://example.com/confirmed-company-fixture',
                                   'title':'离线确认主体测试原文','text':'测试公司乙的离线测试原文',
                                   'original_read':True,'retrieved_at':'test-fixture-date'}]
        at.run(timeout=30)
        finish_ui_step(at)
        assert not at.exception
        assert at.session_state['workspace_projects'][p['id']]['run']['status']=='completed'
        assert '测试公司乙的离线测试原文' in public_text(at)
        at.chat_input[0].set_value('这家企业还需要关注哪些风险？').run(timeout=30)
        finish_ui_step(at)
    assert not at.exception
    followup=at.session_state['workspace_projects'][p['id']]['run']
    assert followup['company']=='测试公司乙'
    assert followup['sources'][0]['id']=='S1' and followup['sources'][0]['cached']


def test_embedded_scenario_discount_and_restore_sync_numeric_and_slider_inputs():
    model=Mock()
    model.chat.return_value={'content':'【模拟响应，仅测试】上传数据研究。','actual_model':'test/scenario-fixture','usage':{'cost':0}}
    p=finished_local_project(model)
    values={'price':240.0,'volume':1000,'cost':150.0,'fixed':50000.0,'marketing':0.0,'other':0.0}
    p['scenario']={'baseline':deepcopy(values),'current':deepcopy(values),'saved':[],
                   'source':'用户输入的测试假设','confirmed':True}
    at=app_with_local_project(p)
    next(x for x in at.radio if x.label=='数据工具').set_value('经营测算').run(timeout=30)
    assert not at.exception
    number=lambda: next(x for x in at.number_input if x.key=='num_'+p['id']+'_price')
    slider=lambda: next(x for x in at.slider if x.key=='slide_'+p['id']+'_price')
    assert number().value==slider().value==240.0
    next(x for x in at.button if x.label=='降价 20 元').click().run(timeout=30)
    assert not at.exception
    assert number().value==slider().value==220.0
    assert at.session_state['workspace_projects'][p['id']]['scenario']['current']['price']==220.0
    assert any(x.label=='月经营利润' and '20,000' in x.value for x in at.metric)
    next(x for x in at.button if x.label=='恢复基准').click().run(timeout=30)
    assert not at.exception
    assert number().value==slider().value==240.0
    current=at.session_state['workspace_projects'][p['id']]
    assert current['scenario']['current']==values
    assert current['run']['data_stale']
    assert any(x.label=='月经营利润' and '40,000' in x.value for x in at.metric)


def test_failed_followup_keeps_previous_report_downloadable_with_clear_provenance():
    from providers import ServiceError
    model=Mock()
    model.chat.return_value={'content':'【模拟响应，仅测试】此前收入合计 300。',
                             'actual_model':'test/a:free','usage':{'cost':0}}
    p=finished_local_project(model)
    original_id=p['run']['id']
    at=app_with_local_project(p)
    model.chat.side_effect=ServiceError('离线模拟全部候选限流',code='rate_limited',http_status=429,
        diagnostics={'routing':{'attempts':[{'requested_model':'test/a:free','outcome':'rate_limited'},
                                            {'requested_model':'test/b:free','outcome':'rate_limited'}]}})
    with patch('auto_service.get_service_runtime',return_value=runtime('local')),patch('auto_service.make_research_services',return_value=(model,None)):
        at.chat_input[0].set_value('再解释成本').run(timeout=30)
        finish_ui_step(at)
    text=public_text(at)
    assert '此前收入合计 300' in text
    assert '此前成功报告，本次追问尚未生成新报告' in text
    assert '自动切换模型：1 次' in text and '模型请求：2 次' in text
    assert 'test/a:free · 限流' in text and 'test/b:free · 限流' in text
    stored=at.session_state['workspace_projects'][p['id']]
    assert stored['run']['status']=='failed' and not stored['run']['report']
    assert '下载 Markdown 报告' in [b.proto.label for b in at.get('download_button')]
    next(b for b in at.button if b.label=='生成 PDF / Word 下载').click().run(timeout=30)
    assert not at.exception
    cache=at.session_state['workspace_projects'][p['id']]['workspace_export']
    assert cache['stamp'][0]==original_id and cache['stamp'][2] is True
    assert cache['pdf'].startswith(b'%PDF') and cache['docx'].startswith(b'PK')
    assert len(at.chat_input)==1 and not at.chat_input[0].disabled
