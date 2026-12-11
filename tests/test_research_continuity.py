"""Offline failure injection only; these tests are not live AI acceptance."""
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from engine import (create_run, messages, record_model_response, record_service_error,
                    step_run)
from providers import ServiceError
from research_workspace import (new_workspace_project, start_research, advance_research,
                                current_or_retained_report, workspace_report, _local_messages)


@pytest.fixture(autouse=True)
def forbid_network(monkeypatch):
    def forbidden(*args, **kwargs): raise AssertionError('No real network in offline continuity tests')
    monkeypatch.setattr('urllib.request.OpenerDirector.open', forbidden)


def config():
    return {'authorized':True,'online':True,'search_authorized':True,
            'provider':'OpenRouter','model':'openrouter/free',
            'endpoint':'https://openrouter.ai/api/v1/chat/completions','free_only':True,
            'data_collection':'deny','max_tools':12,'max_model_calls':12,
            'max_cost_usd':0,'estimated_request_usd':0}


def runtime(): return SimpleNamespace(available=True, config=config())


def public_project():
    p=new_workspace_project('ai','最初的离线测试问题')
    p.update(company='离线测试企业',identity='test-entity')
    run=create_run(p['company'],p['identity'],p['question'],config())
    run.update(status='completed',report='【离线模拟A】已有研究指出企业提供软件服务。',
               actual_models=['test/model-a:free'],completed_at='offline-test-time')
    run['metrics']['model_calls']=6
    run['sources']=[{'id':'S1','title':'离线测试来源','url':'https://example.com/offline-source',
                     'text':'离线测试企业提供软件服务。','original_read':True,
                     'retrieved_at':'offline-source-time'}]
    run['facts']=[{'id':'F1','status':'verified','value':300,'source_id':'S1'}]
    p['run']=run
    p['chat']=[{'role':'user','content':p['question']},
               {'role':'assistant','content':run['report']}]
    return p


def test_internal_partial_error_report_is_never_delivered_or_exported():
    p=new_workspace_project('ai','分析完整公司名的真实经营问题')
    p['run']=create_run(p['company'],p['identity'],p['question'],config())
    from engine import stop_partial
    stop_partial(p['run'],'budget_exhausted','离线注入：任务编号无效或重复。')
    assert p['run']['report']  # Historical engine diagnostics remain inspectable.
    assert current_or_retained_report(p) is None
    with pytest.raises(ValueError,match='尚无研究报告'):
        workspace_report(p)


def test_partial_error_preserves_successful_prior_report_with_its_provenance():
    p=public_project(); original=deepcopy(p['run'])
    with patch('auto_service.get_service_runtime',return_value=runtime()):
        assert start_research(p,'失败的离线追问')
    from engine import stop_partial
    stop_partial(p['run'],'budget_exhausted','离线注入内部错误')
    selected=current_or_retained_report(p)
    assert selected['retained'] and selected['run']['id']==original['id']
    assert '离线注入内部错误' not in workspace_report(p)['markdown']


def test_public_report_and_evidence_survive_repeated_failed_followups_and_model_change():
    p=public_project(); original=deepcopy(p['run'])
    model=Mock(); model.decide.side_effect=ServiceError('离线注入429',code='rate_limited',http_status=429)
    with patch('auto_service.get_service_runtime',return_value=runtime()),\
         patch('auto_service.make_research_services',return_value=(model,Mock())):
        for index in range(13):
            assert start_research(p,f'离线失败追问 {index}')
            advance_research(p,'offline-visitor')
            assert p['run']['status']=='failed' and not p['run']['report']
        selected=current_or_retained_report(p)
        assert selected['retained'] and selected['run']['id']==original['id']
        assert selected['run']['actual_models']==['test/model-a:free']
        assert selected['question']=='最初的离线测试问题'
        exported=workspace_report(p)
        assert exported['metadata']['retained']
        assert exported['metadata']['run_id']==original['id']
        assert '当前追问尚未生成新报告' in exported['markdown']
        assert '模型请求：6 次' in exported['markdown']
        model.decide.side_effect=None
        model.decide.return_value={'action':'report','arguments':{
            'answer':'【离线模拟B】继续核对软件服务业务。',
            'claims':[{'text':'企业提供软件服务','kind':'事实','refs':['S1']}],
            'actions':[],'conditions':[],'gaps':[]},'actual_model':'test/model-b:free'}
        assert start_research(p,'沿用已有研究，说明业务重点')
        advance_research(p,'offline-visitor')
        snapshot=json.loads(model.decide.call_args.args[0][-1]['content'].split('\n',1)[1])
        assert snapshot['last_successful_report']['run_id']==original['id']
        assert '离线模拟A' in snapshot['last_successful_report']['report']
        assert snapshot['sources'][0]['text']==original['sources'][0]['text']
        assert snapshot['sources'][0]['cached'] and snapshot['facts'][0]['id']=='F1'
        assert any('离线失败追问' in row['content'] for row in snapshot['recent_conversation'])
        advance_research(p,'offline-visitor')
    assert p['run']['status']=='completed'
    assert p['last_successful_report']['run']['actual_models']==['test/model-b:free']
    assert not current_or_retained_report(p)['retained']


def test_create_run_keeps_anchor_through_failed_run_but_never_copies_other_entity():
    p=public_project(); first=p['run']
    second=create_run(p['company'],p['identity'],'追问',config(),previous=first)
    second.update(status='failed',error='离线故障')
    third=create_run(p['company'],p['identity'],'再次追问',config(),previous=second)
    assert third['prior_report']['id']==first['id']
    assert third['sources'][0]['id']=='S1'
    other=create_run('其他企业','other','新的问题',config(),previous=third)
    assert not other.get('prior_report') and not other['sources']


def test_prior_private_report_is_not_added_to_outbound_context_without_authorization():
    p=public_project()
    p['run']['config']['context_authorized']=True
    p['run']['report']='离线测试的私有报告标记'
    following=create_run(p['company'],p['identity'],'未授权私有内容的追问',config(),previous=p['run'])
    assert not following.get('prior_report')
    assert '私有报告标记' not in repr(messages(following))


def test_local_upload_and_last_successful_answer_survive_history_window_and_failure():
    from local_materials import parse_material
    material=parse_material('业务,收入,成本\n甲,120,70\n乙,180,90\n'.encode(),'离线测试数据.csv')
    p=new_workspace_project('local','收入合计是多少？',[material])
    model=Mock(); model.chat.return_value={'content':'【离线模拟A】收入合计 300。',
                                         'actual_model':'test/model-a:free'}
    with patch('auto_service.get_service_runtime',return_value=runtime()),\
         patch('auto_service.make_research_services',return_value=(model,None)):
        assert start_research(p,consent=True); advance_research(p,'offline-local')
        first_id=p['run']['id']
        model.chat.side_effect=ServiceError('离线限流注入',code='rate_limited',http_status=429)
        for index in range(10):
            assert start_research(p,f'未完成的追问 {index}',consent=True)
            advance_research(p,'offline-local')
        assert not any('300' in str(m['content']) for m in p['chat'][-8:])
        assert current_or_retained_report(p)['run']['id']==first_id
        model.chat.side_effect=None
        model.chat.return_value={'content':'【离线模拟B】成本合计 160。','actual_model':'test/model-b:free'}
        assert start_research(p,'结合先前收入结论解释成本',consent=True)
        advance_research(p,'offline-local')
        sent=model.chat.call_args.args[0]
        context=json.loads(sent[1]['content'].split('\n',1)[1])
        assert '300' in context['last_successful_report']['report']
        assert context['last_successful_report']['run_id']==first_id
        assert context['materials'][0]['name']=='离线测试数据.csv'
        assert context['materials'][0]['summary']['numeric_stats']['成本']['sum']==160
        assert sent[-1]['content']=='结合先前收入结论解释成本'
        assert any('最近部分对话' in warning for warning in context['warnings'])
    assert p['run']['status']=='completed' and '160' in p['run']['report']


def test_history_anchor_is_bounded_and_truncation_is_disclosed_without_mutating_report():
    p=public_project(); full='【离线长报告】'+('历史资料' * 4000)
    p['run']['report']=full
    with patch('auto_service.get_service_runtime',return_value=runtime()):
        assert start_research(p,'继续分析')
    snapshot=json.loads(messages(p['run'])[-1]['content'].split('\n',1)[1])
    anchor=snapshot['last_successful_report']
    assert anchor['truncated'] and anchor['original_characters']==len(full)
    assert len(anchor['report'])<8100 and '其余内容未发送' in anchor['report']
    assert p['last_successful_report']['run']['report']==full
    assert len(json.dumps(snapshot,ensure_ascii=False))<=82000


def test_local_anchor_is_bounded_and_current_question_remains_last_message():
    from local_materials import parse_material
    material=parse_material(('资料内容\n' * 10000).encode(),'离线文本.txt')
    p=new_workspace_project('local','继续解释',[material]); p['material_consent']=True
    p['run']={'prior_report':{'id':'old','report':'历史报告' * 5000,'question':'原问题','sources':[]}}
    p['chat']=[{'role':'assistant','content':'过长历史' * 2000} for _ in range(10)]
    p['chat'].append({'role':'user','content':'本次问题'})
    sent=_local_messages(p)
    context=json.loads(sent[1]['content'].split('\n',1)[1])
    assert context['last_successful_report']['truncated']
    assert any('截取' in warning for warning in context['warnings'])
    assert sent[-1]['content']=='本次问题'
    assert len(json.dumps(sent,ensure_ascii=False))<=90000


def test_routing_counts_actual_attempts_but_only_final_answer_is_a_response():
    run=create_run('测试','test','问题',config()); run['metrics']['model_calls']=1
    routing={'attempts':[
        {'requested_model':'test/a:free','outcome':'rate_limited','http_status':429},
        {'requested_model':'test/b:free','outcome':'success','actual_model':'test/b:free','request_id':'gen-offline'}],
        'switches':1}
    record_model_response(run,{'actual_model':'test/b:free','usage':{'total_tokens':12,'cost':0},'routing':routing})
    assert run['metrics']['model_calls']==2 and run['metrics']['model_switches']==1
    assert run['metrics']['model_responses']==1 and run['metrics']['tokens']==12
    assert run['actual_models']==['test/b:free']
    assert run['routing_events'][0]['attempts'][0]['http_status']==429
    failed=create_run('测试','test','问题',config()); failed['metrics']['model_calls']=1
    error=ServiceError('离线测试429',code='rate_limited',http_status=429)
    error.diagnostics={'routing':routing}
    record_service_error(failed,error)
    assert failed['metrics']['model_calls']==2 and not failed['metrics'].get('model_responses')
    assert failed['error_http_status']==429
    empty=create_run('测试','test','问题',config()); empty['metrics']['model_calls']=1
    record_model_response(empty,{'routing':{'attempts':[],'switches':0}})
    assert empty['metrics']['model_calls']==0


def test_one_model_switch_only_registers_one_action_and_search_executes_once():
    run=create_run('测试企业','test','查询资料',config())
    model=Mock(); search=Mock(); search.search.return_value={'results':[]}
    model.decide.side_effect=[
        {'action':'plan','arguments':{'tasks':[{'id':'t1','question':'查资料','evidence':'原文',
            'tools':['search'],'depends_on':[],'expected':'来源','done_when':'取得材料'}]},
         'actual_model':'test/b:free','routing':{'attempts':[
             {'requested_model':'test/a:free','outcome':'rate_limited','http_status':429},
             {'requested_model':'test/b:free','outcome':'success'}],'switches':1}},
        {'action':'search','arguments':{'task_id':'t1','query':'离线测试企业'},'actual_model':'test/b:free'},
    ]
    for _ in range(4): step_run(run,model,search=search)
    assert model.decide.call_count==2 and search.search.call_count==1
    assert run['metrics']['model_calls']==3 and run['metrics']['model_switches']==1
    assert len(run['done_actions'])==2  # plan plus one search, no replay after routing
