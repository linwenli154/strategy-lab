"""Product acceptance with real UI execution and mocked external requests only."""
import json
from unittest.mock import patch
from streamlit.testing.v1 import AppTest
from research_options import bounded_profile, infer_direction
from case_library import historical_cases
from engine import create_run, messages


def test_depth_limits_change_execution_without_raising_budget():
    cfg={'max_tools':50,'max_rounds':8,'max_model_calls':80,'max_tokens':8000,'max_cost_usd':.5}
    quick=bounded_profile(cfg,'快速分析','经营分析')
    deep=bounded_profile(cfg,'深度研究','竞争情报')
    assert quick['max_tools']==8 and deep['max_tools']==48
    assert quick['max_cost_usd']==deep['max_cost_usd']==.5
    run=create_run('公司','主体','问题',deep)
    payload=json.loads(messages(run)[1]['content'].split('\n',1)[1])
    assert payload['research_direction']=='竞争情报'
    assert payload['research_depth']=='深度研究'


def test_direction_is_a_hint_and_can_be_overridden():
    assert infer_direction('降价后利润是多少')=='经营分析'
    assert infer_direction('与主要竞争对手对标')=='竞争情报'
    assert bounded_profile({},'标准研究','企业战略')['research_direction']=='企业战略'


def test_example_fill_never_calls_model_or_search():
    with patch('providers.post_json',side_effect=AssertionError('no external calls')):
        at=AppTest.from_file('app.py').run()
        next(b for b in at.button if b.key=='example_企业经营').click().run()
        assert '四川长虹' in at.text_area(key='home_question').value
        assert next(b for b in at.button if b.key=='home_start').disabled
        assert not at.session_state['projects'] and not at.exception


def test_unsupported_history_is_not_presented_as_real(tmp_path):
    (tmp_path/'fake.json').write_text(json.dumps({'title':'四川长虹历史研究','verification':'simulated','report':'虚构'}))
    assert historical_cases(tmp_path)==[]
    assert historical_cases(tmp_path/'absent')==[]


def test_no_key_home_has_no_fake_automatic_model():
    at=AppTest.from_file('app.py').run()
    assert '今天，你想研究什么？' in [t.value for t in at.title]
    assert not any('模型 ID'==x.label for x in at.text_input)
    assert not any('原生工具' in x.label for x in at.checkbox)
    assert '仅本地分析可用' in '\n'.join(x.value for x in at.caption)
    assert not at.exception


def test_same_inflight_submission_is_reused_but_different_scope_is_not():
    from ui import active_submission
    p={'question':'研究问题','route':'个人模型','depth':'标准研究','direction':'综合研究','run':{'status':'running'}}
    assert active_submission({'p':p},'研究问题 ','个人模型','标准研究','综合研究') is p
    assert active_submission({'p':p},'不同问题','个人模型','标准研究','综合研究') is None
    assert active_submission({'p':p},'研究问题','平台限额体验','标准研究','综合研究') is None
    p['submission_identity']=('企业甲','甲代码'); p['submission_service']=('DeepSeek','model-a','')
    assert active_submission({'p':p},'研究问题','个人模型','标准研究','综合研究',company='企业甲',identity='甲代码',service=('DeepSeek','model-a','')) is p
    assert active_submission({'p':p},'研究问题','个人模型','标准研究','综合研究',company='企业乙',identity='乙代码') is None
    assert active_submission({'p':p},'研究问题','个人模型','标准研究','综合研究',company='企业甲',identity='甲代码',service=('Kimi','model-b','')) is None
    p['run']['status']='completed'
    assert active_submission({'p':p},'研究问题','个人模型','标准研究','综合研究') is None


def test_revoked_summary_excludes_sensitive_calculations_and_facts():
    from state import new_project, safe_context
    p=new_project('测试公司','明确主体','问题')
    p['run']={'facts':[{'id':'F1','status':'verified','sensitive':True}, {'id':'F2','status':'verified'}],
              'calculations':[{'id':'C1','status':'valid','input_ids':['F1'],'sensitive':True},
                              {'id':'C2','status':'valid','input_ids':['F2']}]}
    context=safe_context(p)
    assert [f['id'] for f in context['verified_facts']]==['F2']
    assert [c['id'] for c in context['calculations']]==['C2']
    p['consent']=True
    assert len(safe_context(p)['calculations'])==2


def test_hosted_run_uses_guarded_services_without_personal_keys():
    from types import SimpleNamespace
    from unittest.mock import Mock
    import ui
    from settings_ui import DEFAULT_CONFIG
    from state import new_project
    from providers import ServiceError
    import pytest
    cfg={**DEFAULT_CONFIG,'provider':'DeepSeek','model':'verified-model','authorized':True,'online':True,'max_tokens':8000}
    p=new_project('测试','主体','问题'); p.update(route='平台限额体验',hosted_consent=True,depth='快速分析')
    session={'credentials':{'model':'','search':''}}
    model=Mock(); model.max_tokens=8000
    with patch.object(ui.st,'session_state',session),patch('hosted.get_hosted_runtime',return_value=SimpleNamespace(config=cfg)),patch('hosted.guarded_model',return_value=model) as guarded,patch('hosted.guarded_search'):
        assert ui.launch(p)
        assert not any('key' in k or 'secret' in k for k in p['run_config'])
        assert ui._research_services(p,p['run'])[0] is model
        assert model.max_tokens==3000 and guarded.call_count==1
        p['hosted_consent']=False
        with pytest.raises(ServiceError): ui._research_services(p,p['run'])
        assert guarded.call_count==1


def test_model_router_not_recorded_as_actual_without_response_metadata():
    from engine import step_run
    from unittest.mock import Mock
    run=create_run('测试','主体','问题',{'authorized':True,'model':'openrouter/free'})
    step_run(run,Mock(decide=lambda *a:{'action':'report','arguments':{},'usage':{}}))
    assert run.get('actual_models')==[]
    run2=create_run('测试','主体','问题',{'authorized':True,'model':'openrouter/free'})
    step_run(run2,Mock(decide=lambda *a:{'action':'report','arguments':{},'usage':{},'actual_model':'actual/test-model'}))
    assert run2['actual_models']==['actual/test-model']


def test_exhausted_hosted_allowance_does_not_switch_to_personal_account():
    with patch('hosted.hosted_status',return_value={'available':False,'reason':'今日体验额度已用完'}),patch('providers.post_json',side_effect=AssertionError('no external calls')):
        at=AppTest.from_file('app.py').run()
        at.radio(key='research_route').set_value('平台限额体验').run()
        at.text_area(key='home_question').input('研究公开公司').run()
        assert at.radio(key='research_route').value=='平台限额体验'
        assert at.button(key='home_start').disabled
        assert not at.session_state['projects'] and not at.exception
