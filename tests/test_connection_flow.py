"""Real Streamlit widget interactions with all external requests forbidden.

Connection success/failure below is explicitly simulated, never live verification.
"""
# The retired five-module shell remains an internal compatibility harness only.
from unittest.mock import patch

import pytest
from streamlit.testing.v1 import AppTest


@pytest.fixture
def no_external():
    with patch('providers.post_json',side_effect=AssertionError('unexpected model/search request')) as post, \
         patch('settings_ui.fetch_models',side_effect=AssertionError('unexpected model discovery')) as discovery, \
         patch('settings_ui.verify_model_connection',side_effect=AssertionError('unexpected model probe')) as model, \
         patch('settings_ui.verify_search_connection',side_effect=AssertionError('unexpected search probe')) as search, \
         patch('settings_ui.verify_source_read',side_effect=AssertionError('unexpected source read')) as reader:
        yield
        for request in (post,discovery,model,search,reader): request.assert_not_called()


def wizard():
    at=AppTest.from_string('''
import streamlit as st
from settings_ui import render_connection_content
st.session_state.setdefault('projects',{'p':{'id':'p','consent':False,'run':{'facts':['kept'],'report':'kept report'}}})
render_connection_content()
''').run(timeout=30)
    assert not at.exception
    return at


def step(at, number):
    at.radio(key='connection_step_picker').set_value(number).run(timeout=30)
    assert not at.exception
    return at


def next_step(at):
    at.button(key='connection_next').click().run(timeout=30)
    assert not at.exception
    return at


def enter_key(at, value='unit-only-model-key'):
    step(at,2)
    at.text_input(key='model_secret_editor').set_value(value).run(timeout=30)
    assert not at.exception


def test_each_step_has_clear_destination_and_no_premature_finish(no_external):
    at=wizard()
    assert not at.tabs
    assert at.selectbox(key='provider_editor')
    assert not at.text_input
    assert at.button(key='connection_next').label=='下一步：填写 API Key'
    assert not any(b.label in ('完成设置','完成连接') for b in at.button)
    next_step(at)
    assert at.text_input(key='model_secret_editor').label=='模型 API Key'
    assert not any(x.key=='provider_editor' for x in at.selectbox)
    assert at.button(key='connection_next').disabled
    assert at.button(key='connection_back').label=='上一步'
    assert at.button(key='connection_close').label=='关闭，稍后继续'
    assert '个人 API' in '\n'.join(x.value for x in at.caption)


def test_empty_key_blocks_next_and_direct_skip_returns_to_key(no_external):
    at=wizard(); step(at,2)
    assert at.button(key='connection_next').disabled
    at.text_input(key='model_secret_editor').set_value('  ').run(timeout=30)
    assert at.button(key='connection_next').disabled
    step(at,4)
    assert at.session_state['connection_step']==2
    assert not any(b.label=='完成连接' for b in at.button)
    # Text and navigation can arrive in one UI event; the new key must be saved.
    at.text_input(key='model_secret_editor').set_value('unit-only-model-key')
    step(at,3)
    assert at.session_state['connection_step']==3
    assert at.session_state['credentials']['model']=='unit-only-model-key'


def test_back_and_forward_preserve_key_selected_model_and_explicit_authorization(no_external):
    at=wizard()
    at.selectbox(key='provider_editor').set_value('DeepSeek').run(timeout=30)
    enter_key(at); next_step(at)
    at.selectbox(key='model_choice_editor').set_value('deepseek-v4-pro').run(timeout=30)
    next_step(at)
    assert not at.checkbox(key='model_authorized').value
    at.checkbox(key='model_authorized').check().run(timeout=30)
    at.text_input(key='search_secret_editor').set_value('unit-only-search-key').run(timeout=30)
    at.checkbox(key='search_authorized').check().run(timeout=30)
    at.button(key='connection_back').click().run(timeout=30)
    assert at.selectbox(key='model_choice_editor').value=='deepseek-v4-pro'
    at.button(key='connection_back').click().run(timeout=30)
    assert at.text_input(key='model_secret_editor').value=='unit-only-model-key'
    next_step(at); next_step(at)
    assert at.checkbox(key='model_authorized').value
    assert at.checkbox(key='search_authorized').value
    assert at.text_input(key='search_secret_editor').value=='unit-only-search-key'
    assert at.button(key='connection_finish').disabled


def test_return_to_provider_clears_old_model_key_but_keeps_project_and_search(no_external):
    at=wizard(); enter_key(at); step(at,4)
    at.checkbox(key='model_authorized').check().run(timeout=30)
    at.text_input(key='search_secret_editor').set_value('unit-only-search-key').run(timeout=30)
    at.checkbox(key='search_authorized').check().run(timeout=30)
    step(at,1)
    at.selectbox(key='provider_editor').set_value('Kimi').run(timeout=30)
    assert at.session_state['credentials']=={'model':'','search':'unit-only-search-key'}
    assert not at.session_state['connection']['authorized']
    assert at.session_state['connection']['online']
    assert at.session_state['projects']['p']['run']=={'facts':['kept'],'report':'kept report'}
    next_step(at)
    assert at.text_input(key='model_secret_editor').value==''
    assert at.button(key='connection_next').disabled


def test_test_page_requires_real_probe_record_and_has_no_automatic_requests(no_external):
    at=wizard(); enter_key(at); step(at,4)
    assert at.button(key='connection_finish').disabled
    assert not at.success
    at.checkbox(key='model_authorized').check().run(timeout=30)
    assert at.button(key='connection_finish').disabled
    failure={'status':'不可用','chat_ready':False,'tools_ready':False,'reason':'模拟测试：连接失败'}
    with patch('settings_ui.verify_model_connection',return_value=failure) as probe:
        next(x for x in at.button if x.label=='测试模型连接').click().run(timeout=30)
    probe.assert_called_once()
    assert at.button(key='connection_finish').disabled and not at.success
    success={'status':'已验证','chat_ready':True,'tools_ready':True,'native_tools':False,'reason':'模拟测试记录','actual_model':'simulated-model'}
    with patch('settings_ui.verify_model_connection',return_value=success) as probe:
        next(x for x in at.button if x.label=='测试模型连接').click().run(timeout=30)
    probe.assert_called_once()
    assert not at.button(key='connection_finish').disabled
    at.checkbox(key='model_authorized').uncheck().run(timeout=30)
    assert at.button(key='connection_finish').disabled


def test_custom_endpoint_and_qwen_workspace_survive_navigation(no_external):
    at=wizard()
    at.selectbox(key='provider_editor').set_value('兼容 API').run(timeout=30)
    enter_key(at); next_step(at)
    at.text_input(key='model_id_editor').set_value('account-model').run(timeout=30)
    at.text_input(key='endpoint_editor').set_value('https://example.com/v1/chat/completions').run(timeout=30)
    next_step(at); step(at,2); next_step(at)
    assert at.text_input(key='model_id_editor').value=='account-model'
    assert at.text_input(key='endpoint_editor').value=='https://example.com/v1/chat/completions'
    step(at,1); at.selectbox(key='provider_editor').set_value('通义千问').run(timeout=30)
    enter_key(at)
    assert at.button(key='connection_next').disabled
    at.text_input(key='qwen_api_host').set_value('https://workspace.cn-beijing.maas.aliyuncs.com').run(timeout=30)
    next_step(at); step(at,2)
    assert at.text_input(key='qwen_api_host').value=='https://workspace.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/chat/completions'
    assert not at.button(key='connection_next').disabled


def test_personal_edits_do_not_revoke_existing_hosted_project(no_external):
    at=wizard()
    projects=at.session_state['projects']; projects['p']['consent']=True
    hosted={'id':'hosted','route':'平台限额体验','hosted_consent':True,'consent':True,
            'consent_binding':('平台限额体验','DeepSeek','hosted-model',''),
            'run':{'facts':['hosted kept'],'report':'hosted report'}}
    projects['hosted']=hosted
    at.selectbox(key='provider_editor').set_value('DeepSeek').run(timeout=30)
    assert not projects['p']['consent']
    assert hosted['consent'] and hosted['hosted_consent']
    assert hosted['consent_binding']==('平台限额体验','DeepSeek','hosted-model','')
    assert hosted['run']=={'facts':['hosted kept'],'report':'hosted report'}


def test_successful_completion_selects_personal_home_without_changing_projects(no_external):
    at=wizard(); enter_key(at); step(at,4)
    at.checkbox(key='model_authorized').check().run(timeout=30)
    success={'status':'已验证','chat_ready':True,'tools_ready':True,'reason':'模拟测试记录'}
    with patch('settings_ui.verify_model_connection',return_value=success):
        next(x for x in at.button if x.label=='测试模型连接').click().run(timeout=30)
    at.session_state['research_route']='平台限额体验'
    at.session_state['home_hosted_consent']=True
    at.session_state['projects']['p']['route']='平台限额体验'
    at.button(key='connection_finish').click().run(timeout=30)
    assert not at.exception
    assert at.session_state['research_route']=='个人模型'
    assert at.session_state['next_page']=='工作台'
    assert not at.session_state['home_hosted_consent']
    assert at.session_state['projects']['p']['route']=='平台限额体验'


def test_real_app_dialog_close_unmounts_and_reopening_restores_input(no_external):
    at=AppTest.from_file('internal_legacy_app.py').run(timeout=30)
    at.button(key='home_connect').click().run(timeout=30)
    enter_key(at)
    at.button(key='connection_close').click().run(timeout=30)
    assert not at.exception and at.session_state['active_dialog'] is None
    assert not any(r.key=='connection_step_picker' for r in at.radio)
    at.button(key='home_connect').click().run(timeout=30)
    assert at.text_input(key='model_secret_editor').value=='unit-only-model-key'


def test_real_app_dialog_completion_unmounts_and_uses_personal_route(no_external):
    at=AppTest.from_file('internal_legacy_app.py').run(timeout=30)
    at.button(key='home_advanced').click().run(timeout=30)
    enter_key(at); step(at,4)
    at.checkbox(key='model_authorized').check().run(timeout=30)
    success={'status':'已验证','chat_ready':True,'tools_ready':True,'reason':'模拟测试记录'}
    with patch('settings_ui.verify_model_connection',return_value=success):
        next(x for x in at.button if x.label=='测试模型连接').click().run(timeout=30)
    at.button(key='connection_finish').click().run(timeout=30)
    assert not at.exception and at.session_state['active_dialog'] is None
    assert not any(r.key=='connection_step_picker' for r in at.radio)
    assert at.session_state['research_route']=='个人模型'
