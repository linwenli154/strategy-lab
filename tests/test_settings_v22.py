"""Connection guide unit/AppTest coverage; provider responses below are simulated."""
# The retired five-module shell remains an internal compatibility harness only.
from copy import deepcopy
from unittest.mock import Mock, patch
import json
from streamlit.testing.v1 import AppTest
from settings_ui import (DEFAULT_CONFIG, assess_connection, verification_signature, credential_fingerprint,
                         verify_model_connection, verify_search_connection, safe_error)
from providers import ServiceError
from provider_catalog import fetch_models


def conf(**kw):
    value = deepcopy(DEFAULT_CONFIG); value.update(authorized=True, online=True); value.update(kw)
    return value


def test_readiness_binds_actual_record_to_provider_model_endpoint_and_secret():
    c=conf(); keys={'model':'unit-model-secret','search':'unit-search-secret'}
    valid={'status':'已验证','chat_ready':True,'tools_ready':True,'capability':'结构化调度已测试'}
    tests={verification_signature(c, keys['model']): valid}
    search={credential_fingerprint(keys['search']): {'status':'已验证'}}
    assert assess_connection(c, keys, tests, search)['model_ready']
    assert assess_connection(c, keys, tests, search)['search_ready']
    assert not assess_connection(c, dict(keys,model='different'), tests, search)['model_ready']
    assert not assess_connection(conf(model='another'), keys, tests, search)['model_ready']
    assert not assess_connection(conf(provider='DeepSeek'), keys, tests, search)['model_ready']
    assert not assess_connection(conf(endpoint='https://other.example/chat/completions'), keys, tests, search)['model_ready']
    assert not assess_connection(conf(authorized=False), keys, tests, search)['model_ready']
    assert not assess_connection(conf(online=False), keys, tests, search)['search_ready']
    assert 'unit-model-secret' not in repr(tests)


def test_legacy_or_forged_label_alone_never_marks_chain_ready():
    c=conf(); keys={'model':'k','search':'s'}
    tests={verification_signature(c,'k'): {'status':'已验证'}}
    ready=assess_connection(c,keys,tests,{})
    assert not ready['model_ready'] and not ready['search_ready']


def test_empty_response_fails_before_tool_probe():
    adapter=Mock(); adapter.chat.return_value={'content':''}
    with patch('providers.make_model',return_value=adapter):
        result=verify_model_connection(conf(),'unit-key')
    assert result['status']=='不可用'
    assert not result['chat_ready'] and not result['tools_ready']
    adapter.decide.assert_not_called()


def test_response_and_safe_probe_required_no_business_tool_execution():
    adapter=Mock(); adapter.chat.return_value={'content':'OK','usage':{'total_tokens':3}}
    adapter.decide.return_value={'action':'connection_probe','arguments':{'ok':True}}
    with patch('providers.make_model',return_value=adapter):
        result=verify_model_connection(conf(),'unit-key')
    assert result['status']=='已验证' and result['tools_ready']
    assert adapter.chat.call_count==adapter.decide.call_count==1
    assert adapter.decide.call_args.args[1][0]['function']['name']=='connection_probe'
    assert 'unit-key' not in repr(result)


def test_unsupported_tools_stays_chat_only_without_hidden_retry():
    adapter=Mock(); adapter.chat.return_value={'content':'OK'}
    adapter.decide.side_effect=ServiceError('工具格式不支持')
    with patch('providers.make_model',return_value=adapter):
        result=verify_model_connection(conf(),'unit-key')
    assert result['status']=='仅问答可用' and result['chat_ready'] and not result['tools_ready']
    assert adapter.decide.call_count==1
    c=conf(); ready=assess_connection(c,{'model':'unit-key'}, {verification_signature(c,'unit-key'):result},{})
    assert not ready['model_ready'] and ready['chat_ready']


def test_provider_error_is_safe_and_does_not_expose_raw_unknown_error():
    assert 'SECRET' not in safe_error(ServiceError('bad SECRET'), 'SECRET')
    assert 'SECRET' not in safe_error(RuntimeError('upstream SECRET'))
    adapter=Mock(); adapter.chat.side_effect=ServiceError('额度不足')
    with patch('providers.make_model',return_value=adapter):
        result=verify_model_connection(conf(),'unit-key')
    assert result['status']=='不可用' and result['reason']=='额度不足'


def test_search_test_is_independent_and_does_not_claim_source_read():
    search=Mock(); search.search.return_value={'results':[{'url':'https://example.com/doc','title':'Example'}]}
    with patch('providers.TavilySearch',return_value=search), patch('providers.make_model') as model:
        result=verify_search_connection('unit-key')
    model.assert_not_called()
    assert result['status']=='已验证' and '原文读取单独核验' in result['reason']
    assert 'original_read' not in result
    search.search.assert_called_once_with('Streamlit official documentation',max_results=1)


def test_provider_model_list_is_selected_official_endpoint():
    transport=Mock(return_value=(json.dumps({'data':[{'id':'vendor/model','name':'可读模型','supported_parameters':['tools']}]}).encode(),{},''))
    rows=fetch_models('OpenRouter','unit-key',transport=transport)
    assert transport.call_args.args[0]=='https://openrouter.ai/api/v1/models/user'
    assert rows[0]['name']=='可读模型' and rows[0]['native_tools']
    assert '权限仍需测试' in rows[0]['source']


def wizard():
    return AppTest.from_string('''
import streamlit as st
from settings_ui import render_connection_content
st.session_state.setdefault('projects', {'p': {'id': 'p', 'consent': True, 'run': {'facts': ['retained']}}})
render_connection_content()
''').run(timeout=30)


def show_step(at, number):
    at.radio(key='connection_step_picker').set_value(number).run(timeout=30)
    assert not at.exception


def test_wizard_discovery_authorization_and_provider_isolation():
    with patch('providers.post_json',side_effect=AssertionError('no implicit request')):
        at=wizard()
        assert not at.exception
        assert not at.tabs
        assert not at.session_state['connection']['authorized']
        assert not at.session_state['connection']['online']
        assert not any('此模型支持' in x.label for x in at.checkbox)
        show_step(at,2)
        at.text_input(key='model_secret_editor').set_value('unit-secret').run()
        show_step(at,4)
        at.checkbox(key='model_authorized').check().run()
        at.text_input(key='search_secret_editor').set_value('search-secret').run()
        at.checkbox(key='search_authorized').check().run()
        show_step(at,1)
        at.selectbox(key='provider_editor').set_value('DeepSeek').run()
        assert not at.exception
        assert at.session_state['credentials']['model']==''
        assert at.session_state['credentials']['search']=='search-secret'
        assert not at.session_state['connection']['authorized']
        assert at.session_state['connection']['online']
        assert at.session_state['projects']['p']['run']['facts']==['retained']
        assert not at.session_state['projects']['p']['consent']
        assert not any('Session State API' in x.value for x in at.warning)


def test_probe_reports_actual_tool_mode_and_kimi_cost_cap():
    adapter=Mock(); adapter.chat.return_value={'content':'OK'}
    adapter.decide.return_value={'action':'connection_probe','arguments':{'ok':True},'tool_mode':'structured','actual_model':'actual-routed-model'}
    with patch('providers.make_model',return_value=adapter) as make:
        result=verify_model_connection(conf(provider='Kimi',model='kimi-k3.1-pro',native_tools=True),'unit-key')
    assert make.call_args.args[0]['max_tokens']==2048
    assert make.call_args.args[0]['reasoning_effort']=='low'
    assert result['status']=='已验证' and not result['native_tools']
    assert result['actual_model']=='actual-routed-model'
    adapter.decide.return_value['tool_mode']='native'
    with patch('providers.make_model',return_value=adapter):
        native=verify_model_connection(conf(native_tools=True),'unit-key')
    assert native['native_tools'] and native['capability']=='原生工具调用已测试'


def test_qwen_model_list_uses_workspace_api_path_not_compatible_path():
    transport=Mock(return_value=(json.dumps({'output':{'models':[{'model':'qwen3.7-plus'}]}}).encode(),{},''))
    rows=fetch_models('通义千问','unit-key',endpoint='https://workspace.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/chat/completions',transport=transport)
    assert rows[0]['id']=='qwen3.7-plus'
    assert transport.call_args.args[0]=='https://workspace.cn-beijing.maas.aliyuncs.com/api/v1/models'
    try:
        fetch_models('通义千问','unit-key',endpoint='https://evil.example/compatible-mode/v1/chat/completions',transport=transport)
    except ServiceError:
        pass
    else: raise AssertionError('Unofficial Qwen list URL must be rejected')
    assert transport.call_count==1


def test_domestic_provider_guides_and_clear_all_never_make_requests():
    with patch('providers.post_json',side_effect=AssertionError('no implicit request')):
        at=wizard()
        for provider in ['通义千问','豆包','Kimi','兼容 API']:
            show_step(at,1)
            at.selectbox(key='provider_editor').set_value(provider).run()
            assert not at.exception
            assert not at.session_state['connection']['authorized']
            if provider=='通义千问':
                assert at.session_state['connection']['endpoint']==''
                show_step(at,2)
                at.text_input(key='qwen_api_host').set_value('https://workspace.cn-beijing.maas.aliyuncs.com').run()
                assert at.session_state['connection']['endpoint']=='https://workspace.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/chat/completions'
                at.selectbox(key='qwen_address_mode').set_value('旧版兼容地址').run()
                at.selectbox(key='qwen_region').set_value('国际（新加坡）').run()
                assert at.session_state['connection']['endpoint'].startswith('https://dashscope-intl.aliyuncs.com/')
        show_step(at,2)
        at.text_input(key='model_secret_editor').set_value('unit-secret').run()
        show_step(at,3)
        at.text_input(key='model_id_editor').set_value('unit-model').run()
        at.text_input(key='endpoint_editor').set_value('https://example.com/v1/chat/completions').run()
        show_step(at,4)
        at.text_input(key='search_secret_editor').set_value('search-secret').run()
        show_step(at,2)
        next(x for x in at.button if x.label=='清除密钥').click().run()
        assert not at.exception
        assert at.session_state['credentials']=={'model':'','search':''}
        assert not at.session_state['connection']['authorized']
        assert not at.session_state['connection']['online']


def test_missing_actual_model_is_unknown_and_empty_search_never_ready():
    adapter=Mock(); adapter.chat.return_value={'content':'OK'}
    adapter.decide.return_value={'action':'connection_probe','arguments':{'ok':True},'tool_mode':'structured'}
    with patch('providers.make_model',return_value=adapter):
        result=verify_model_connection(conf(),'unit-key')
    assert result['status']=='已验证' and result['actual_model'] is None
    assert result['requested_model']=='openrouter/free'
    search=Mock(); search.search.return_value={'results':[]}
    with patch('providers.TavilySearch',return_value=search):
        result=verify_search_connection('unit-key')
    assert result['status']=='不可用'


def _running_app(hosted=False, pinned=False):
    """All subsequent service dispatches are mocked by the caller."""
    from state import new_project
    from engine import create_run
    from ui import _consent_binding
    at=AppTest.from_file('internal_legacy_app.py').run(timeout=30)
    p=new_project('测试企业甲','公开主体','公开问题')
    p.update(route='平台限额体验' if hosted else '个人模型',hosted_consent=hosted,consent=True)
    c=conf(online=False,context_authorized=True)
    p['run_config']=c; p['run']=create_run(p['company'],p['identity'],p['question'],c)
    p['consent_binding']=_consent_binding(p,c)
    at.session_state['connection']=deepcopy(c)
    at.session_state['credentials']={'model':'unit-model-key','search':''}
    at.session_state['projects']={p['id']:p}
    at.session_state['active_project']=p['id']
    at.session_state['page']='企业研究'
    at.session_state['assistant_pinned']=pinned
    return at,p['id']


def test_hosted_revoke_happens_before_next_dispatch_in_same_rerun():
    with patch('ui._research_services',return_value=(Mock(),None)), patch('engine.step_run') as step:
        at,pid=_running_app(hosted=True)
        at.run(timeout=30); assert not at.exception and step.call_count==1
        step.reset_mock()
        next(x for x in at.button if x.label=='撤销本项目外发授权').click().run(timeout=30)
        assert not at.exception
        assert not at.session_state['projects'][pid]['hosted_consent']
        step.assert_not_called()


def test_private_summary_revoke_happens_before_next_dispatch_in_same_rerun():
    with patch('ui._research_services',return_value=(Mock(),None)), patch('engine.step_run') as step:
        at,pid=_running_app(pinned=True)
        at.run(timeout=30); assert not at.exception and step.call_count==1
        assert at.checkbox(key='consent_'+pid).value
        step.reset_mock()
        at.checkbox(key='consent_'+pid).uncheck().run(timeout=30)
        assert not at.exception
        assert not at.session_state['projects'][pid]['consent']
        step.assert_not_called()


def test_open_connection_pauses_dispatch_and_revocation_clears_binding():
    with patch('ui._research_services',return_value=(Mock(),None)), patch('engine.step_run') as step:
        at,pid=_running_app()
        at.run(timeout=30); assert not at.exception and step.call_count==1
        step.reset_mock()
        next(x for x in at.button if x.key=='research_settings').click().run(timeout=30)
        assert not at.exception
        step.assert_not_called()
        show_step(at,4)
        at.checkbox(key='model_authorized').uncheck().run(timeout=30)
        assert not at.exception
        assert not at.session_state['connection']['authorized']
        assert not at.session_state['projects'][pid]['consent']
        assert not at.session_state['projects'][pid].get('consent_binding')
        step.assert_not_called()


def test_current_recipient_label_and_authorization_replace_old_run_recipient():
    with patch('ui._research_services',return_value=(Mock(),None)), patch('engine.step_run'):
        at,pid=_running_app(pinned=True)
        p=at.session_state['projects'][pid]
        p['run']['status']='completed'
        at.session_state['connection'].update(provider='DeepSeek',model='deepseek-flash')
        at.run(timeout=30)
        field=at.checkbox(key='consent_'+pid)
        assert 'DeepSeek / deepseek-flash' in field.label
        assert not field.value and not p['consent']
        field.check().run(timeout=30)
        assert not at.exception
        assert p['consent_binding']==('个人模型','DeepSeek','deepseek-flash','')


def test_pinned_assistant_and_connection_edits_keep_widgets_and_evidence():
    with patch('ui._research_services',return_value=(Mock(),None)), patch('engine.step_run') as step:
        at,pid=_running_app(pinned=True)
        at.run(timeout=30)
        step.reset_mock()
        next(x for x in at.button if x.key=='research_settings').click().run(timeout=30)
        show_step(at,2)
        at.text_input(key='model_secret_editor').set_value('unit-secret').run(timeout=30)
        show_step(at,1)
        at.selectbox(key='provider_editor').set_value('DeepSeek').run(timeout=30)
        assert not at.exception
        assert not at.session_state['projects'][pid]['consent']
        assert not at.session_state['connection']['authorized']
        step.assert_not_called()
