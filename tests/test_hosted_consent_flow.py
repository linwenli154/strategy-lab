"""Hosted consent recovery with synthetic public configs; no external calls allowed."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from streamlit.testing.v1 import AppTest

from engine import create_run
from providers import ServiceError
from settings_ui import DEFAULT_CONFIG
from state import new_project
import ui


@pytest.fixture(autouse=True)
def no_external_calls(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError('This consent test must not make any external request')
    monkeypatch.setattr('urllib.request.OpenerDirector.open', forbidden)
    monkeypatch.setattr('providers.post_json', forbidden)
    monkeypatch.setattr('providers.safe_request', forbidden)
    monkeypatch.setattr('hosted.RedisRest.command', forbidden)
    monkeypatch.setattr('hosted._read_config', lambda: {})


def config(**changes):
    return {**DEFAULT_CONFIG, 'provider':'DeepSeek', 'model':'verified-model',
            'authorized':True, 'online':True, 'region':'', 'endpoint':'',
            'max_model_calls':20, **changes}


def project(c=None, *, status='completed', bound=True):
    c=config() if c is None else c
    p=new_project('测试企业','已确认主体','原研究问题')
    p.update(route='平台限额体验', hosted_consent=True, run_config=deepcopy(c))
    if bound: p['hosted_consent_binding']=ui._hosted_recipient(c)
    p['run']=create_run(p['company'],p['identity'],p['question'],c)
    p['run'].update(status=status, report='已保留的历史报告',
        sources=[{'id':'S1','url':'https://example.com/report','title':'离线测试证据','text':'public fixture'}],
        facts=[{'id':'F1','status':'verified','value':100}],
        pending_action={'action':'search','arguments':{'query':'old-pending-query'}})
    return p


def test_recipient_binding_contains_only_public_fields_and_legacy_flag_is_rejected():
    c=config(); p=project(c,bound=False)
    assert ui._hosted_recipient(c)==('DeepSeek','verified-model','','')
    with patch('hosted.get_hosted_runtime',return_value=SimpleNamespace(config=c)):
        assert not ui.launch(p)
    assert not p['hosted_consent'] and p['hosted_restart_required']
    assert p['run']['sources'][0]['id']=='S1'
    assert p['run']['report']=='已保留的历史报告'


@pytest.mark.parametrize('changes', [
    {'provider':'Kimi'}, {'model':'new-model'},
    {'endpoint':'https://api.deepseek.com/v1/chat/completions'}, {'region':'different-region'},
])
def test_changed_recipient_pauses_before_adapter_or_dispatch(changes):
    old=config(); p=project(old,status='running'); current={**old,**changes}
    with patch('hosted.get_hosted_runtime',return_value=SimpleNamespace(config=current)), \
         patch('hosted.guarded_model') as model, patch('hosted.guarded_search') as search:
        with pytest.raises(ServiceError,match='接收方'):
            ui._research_services(p,p['run'])
        model.assert_not_called(); search.assert_not_called()
        assert not ui.launch(p)
    assert p['run']['status']=='paused'
    assert not p['hosted_consent'] and 'hosted_consent_binding' not in p
    assert p['run']['sources'][0]['id']=='S1'


def test_confirmation_rechecks_the_displayed_recipient_and_cannot_follow_a_race():
    p=project(); displayed=ui._hosted_recipient(config())
    with patch('hosted.get_hosted_runtime',return_value=SimpleNamespace(config=config(model='changed-between-render-and-click'))):
        assert not ui._confirm_hosted_recipient(p,displayed)
    assert not p['hosted_consent']
    assert '再次确认' in p['start_error']


def test_revoke_reauthorize_requires_new_explicit_run_and_preserves_history():
    old=config(); current=config(provider='Kimi',model='new-model',region='cn')
    p=project(old); old_id=p['run']['id']
    p['consent']=True; p['consent_binding']=ui._consent_binding(p,old)
    p['run']['facts'].append({'id':'F-private','status':'verified','sensitive':True,'value':99})
    ui._revoke_hosted(p)
    assert p['run']['status']=='cancelled' and p['hosted_restart_required']
    with patch.object(ui.st,'session_state',{}), \
         patch('hosted.get_hosted_runtime',return_value=SimpleNamespace(config=current)), \
         patch('hosted.guarded_model') as model:
        assert ui._confirm_hosted_recipient(p,ui._hosted_recipient(current))
        assert p['run']['id']==old_id and p['run']['status']=='cancelled'
        assert p['hosted_restart_required'] and not p['consent']
        with pytest.raises(ServiceError,match='旧待处理动作'):
            ui._research_services(p,p['run'])
        model.assert_not_called()
        assert ui.launch(p)
    assert p['run']['id']!=old_id and not p['hosted_restart_required']
    assert p['run_config']['provider']=='Kimi' and p['run_config']['region']=='cn'
    assert p['run']['pending_action'] is None
    assert p['run']['sources'][0]['id']=='S1' and p['run']['sources'][0]['cached']
    assert [f['id'] for f in p['run']['facts']]==['F1']
    assert p['run_history'][-1]['id']==old_id
    assert p['run_history'][-1]['report']=='已保留的历史报告'
    assert any(f['id']=='F-private' for f in p['run_history'][-1]['facts'])


def test_current_recipient_has_to_be_confirmed_again_if_old_update_button_is_used():
    p=project(); current=config(provider='Kimi',model='new-model')
    with patch('hosted.get_hosted_runtime',return_value=SimpleNamespace(config=current)):
        assert not ui.launch(p)
    assert p['run_config']['provider']=='DeepSeek'
    assert p['run']['config']['provider']=='DeepSeek'
    assert not p['hosted_consent']


def test_unavailable_platform_cannot_grant_or_dispatch():
    p=project()
    with patch('hosted.get_hosted_runtime',side_effect=ServiceError('平台额度已用尽')):
        assert not ui._confirm_hosted_recipient(p,ui._hosted_recipient(config()))
        assert not ui.launch(p)
    assert not p['hosted_consent'] and p['hosted_restart_required']
    assert p['run']['sources'][0]['id']=='S1'


APP = '''
import streamlit as st
from settings_ui import init_config
from ui import research_page, assistant_panel, running_research
init_config()
st.session_state.setdefault('page','企业研究')
p=st.session_state['project']
running_research(p)
research_page(p)
if st.session_state.get('pinned'):
    assistant_panel(p)
'''


def test_project_page_can_reauthorize_and_continue_without_auto_running_old_action():
    c=config(); p=project(c)
    ui._revoke_hosted(p); old_id=p['run']['id']
    model=Mock(); model.max_tokens=5000
    with patch('hosted.get_hosted_runtime',return_value=SimpleNamespace(config=c)), \
         patch('hosted.guarded_model',return_value=model), patch('hosted.guarded_search',return_value=Mock()), \
         patch('engine.step_run') as step:
        at=AppTest.from_string(APP); at.session_state['project']=p; at.run(timeout=30)
        assert not at.exception
        assert any('当前平台接收方：DeepSeek / verified-model' in x.value for x in at.caption)
        assert next(b for b in at.button if b.label=='按当前平台设置继续研究').disabled
        at.button(key='authorize_hosted_'+p['id']+'_research').click().run(timeout=30)
        assert not at.exception and p['hosted_consent']
        assert p['run']['id']==old_id and p['run']['status']=='cancelled'
        step.assert_not_called()
        assert not any(b.label=='从失败节点继续' for b in at.button)
        next(b for b in at.button if b.label=='按当前平台设置继续研究').click().run(timeout=30)
        assert not at.exception and p['run']['id']!=old_id
        assert p['run']['pending_action'] is None
        assert p['run']['sources'][0]['id']=='S1'
        assert step.call_count==1


def test_current_receiver_in_pinned_assistant_and_research_page_has_separate_controls():
    c=config(provider='Kimi',model='new-model'); p=project()
    with patch('hosted.get_hosted_runtime',return_value=SimpleNamespace(config=c)), patch('engine.step_run') as step:
        at=AppTest.from_string(APP); at.session_state['project']=p; at.session_state['pinned']=True; at.run(timeout=30)
        assert not at.exception and not p['hosted_consent']
        assert at.button(key='authorize_hosted_'+p['id']+'_research')
        assert at.button(key='authorize_hosted_'+p['id']+'_assistant')
        assert 'Kimi / new-model' in at.checkbox(key='consent_'+p['id']).label
        at.button(key='authorize_hosted_'+p['id']+'_assistant').click().run(timeout=30)
        assert not at.exception and p['hosted_consent']
        assert p['run']['config']['provider']=='DeepSeek'
        step.assert_not_called()
