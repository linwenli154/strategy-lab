"""Offline transport/planner fixtures; never claim these are live web results.

SourceReader itself parses the supplied HTML. Source transport and model outputs
are explicitly test doubles, and real network access is forbidden.
"""
from copy import deepcopy
import json
from unittest.mock import Mock

import pytest

from engine import create_run, execute, messages, step_run
from evidence import SourceReader
from providers import ServiceError

GOOD='https://example.com/offline-readable-source'
BAD='https://example.com/offline-missing-source'
HTML=('''<html><title>离线测试原文</title><body><p>离线测试企业提供软件服务。</p>
<p>本段是明确标注的离线测试资料，用于验证原文解析与失败恢复流程，不是真实企业研究结果。
测试资料说明客户可以通过软件完成信息整理、业务记录以及流程协作。</p></body></html>''').encode()


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def forbidden(*args,**kwargs): raise AssertionError('Offline read tests cannot access the network')
    monkeypatch.setattr('urllib.request.OpenerDirector.open',forbidden)


def config(**extra):
    return {'authorized':True,'online':True,'search_authorized':True,
            'provider':'offline-test','model':'scripted-fixture',
            'max_tools':12,'max_model_calls':12,'max_cost_usd':5,
            'estimated_request_usd':0.01,**extra}


def task():
    return {'id':'t1','question':'取得可读公开原文','evidence':'原文正文',
            'tools':['search','read'],'depends_on':[],'expected':'来源',
            'done_when':'成功读取一份可核对正文'}


class RecoveryPlanner:
    """An explicit fake planner that reacts to the actual fixture tool result."""
    def __init__(self,bad): self.bad=bad; self.seen=[]
    def decide(self,sent,tools):
        state=json.loads(sent[-1]['content'].split('\n',1)[1]); self.seen.append(state)
        if not state['plan']:
            result={'action':'plan','arguments':{'tasks':[task()]}}
        elif not state['search_results']:
            result={'action':'search','arguments':{'task_id':'t1','query':'离线测试来源'}}
        elif not state['sources']:
            failed=bool(state.get('read_failures'))
            result={'action':'read','arguments':{'task_id':'t1','url':GOOD if failed else self.bad,
                                                  'complete_task':True}}
        else:
            result={'action':'report','arguments':{'answer':'【离线模拟结论】可以基于已读取的测试原文继续研究。',
                'claims':[{'text':'离线测试企业提供软件服务。','kind':'事实','refs':['S1']}],
                'actions':[],'conditions':[],'gaps':[]}}
        return {**result,'actual_model':'test/offline-planner'}


@pytest.mark.parametrize('bad_url,error',[
    (BAD,ServiceError('离线注入404',code='model_unavailable',http_status=404)),
    ('http://example.com/offline-insecure-source',None),
])
def test_bad_original_returns_to_planner_then_real_parser_reads_another_fixture(bad_url,error):
    calls=[]
    def transport(url,**kwargs):
        calls.append(url)
        if url==BAD: raise error
        assert url==GOOD
        return HTML,{'Content-Type':'text/html; charset=utf-8'},url
    reader=SourceReader(transport=transport)
    search=Mock(); search.search.return_value={'results':[{'url':bad_url,'title':'失败测试来源'},
                                                        {'url':GOOD,'title':'可读测试来源'}]}
    planner=RecoveryPlanner(bad_url)
    run=create_run('离线测试企业','test','离线读取恢复测试',config())
    failed_snapshot=None
    for _ in range(12):
        step_run(run,planner,search,reader)
        if failed_snapshot is None and run.get('read_failures') and not run['sources']:
            failed_snapshot=deepcopy(run)
        if run['status']!='running': break
    assert failed_snapshot is not None
    assert failed_snapshot['status']=='running' and failed_snapshot['pending_action'] is None
    assert not failed_snapshot['sources'] and not failed_snapshot['facts']
    assert failed_snapshot['last_result']['needs_followup']
    assert not failed_snapshot['read_failures'][0]['original_read']
    assert failed_snapshot['plan'][0]['status']!='completed'
    assert 'read' not in failed_snapshot['plan'][0]['actions_done']
    assert run['status']=='completed' and run['plan'][0]['status']=='completed'
    assert run['sources'][0]['url']==GOOD and run['sources'][0]['original_read']
    assert run['sources'][0]['text'].find('离线测试企业提供软件服务')>=0
    assert len(run['sources'])==1 and run['metrics']['tool_calls']==3  # search + failed read + good read; controls are not tools.
    assert sum(run['attempts'].values())==1
    assert calls==([BAD,GOOD] if error else [GOOD])
    assert 'https://example.com/offline-insecure-source' not in calls
    after_failure=next(s for s in planner.seen if s.get('read_failures'))
    assert after_failure['last_result']['recoverable']
    assert '公开HTTPS' in after_failure['last_result']['error']


def ready_run(**extra):
    run=create_run('离线测试企业','test','离线测试',config(**extra))
    execute(run,'plan',{'tasks':[task()]},None,None)
    run['search_results']=[{'url':BAD},{'url':GOOD}]
    return run


def select_read(run,url=BAD,**extra):
    run['pending_action']={'action':'read','arguments':{'task_id':'t1','url':url,**extra}}


def test_failed_url_is_not_retried_with_identical_action_or_changed_locator():
    run=ready_run(); reader=Mock()
    reader.read.side_effect=ServiceError('离线网页不可读',code='service_error')
    select_read(run); step_run(run,Mock(),reader=reader)
    assert run['metrics']['tool_calls']==1
    select_read(run); step_run(run,Mock(),reader=reader)
    assert run['metrics']['tool_calls']==1  # existing exact-action deduplication remains
    select_read(run,contains='试图改变定位词'); step_run(run,Mock(),reader=reader)
    assert run['metrics']['tool_calls']==2
    assert reader.read.call_count==1 and len(run['read_failures'])==1
    assert run['read_failures'][0]['attempts']==1
    assert run['read_failures'][0]['repeat_requests']==2
    assert run['last_result']['skipped'] and run['last_result']['needs_followup']
    assert sum(run['attempts'].values())==1 and not run['sources']


@pytest.mark.parametrize('url',['http://example.com/test','https://127.0.0.1/test',
                                'https://localhost/test','https://example.com/test?api_key=PRIVATE'])
def test_url_security_rejections_remain_enforced_before_any_transport(url):
    run=ready_run(); run['search_results']=[{'url':url},{'url':GOOD}]
    transport=Mock(side_effect=AssertionError('Rejected URL must never reach transport'))
    select_read(run,url); step_run(run,Mock(),reader=SourceReader(transport=transport))
    transport.assert_not_called()
    assert run['status']=='running' and not run['sources']
    assert run['last_result']['recoverable'] and not run['last_result']['original_read']
    assert 'PRIVATE' not in repr(run['read_failures'])


@pytest.mark.parametrize('code,status',[
    ('authentication_failed',401),('quota_exhausted',402),('free_quota_exhausted',403),
    ('platform_rate_limited',429),('free_cost_anomaly',None),('free_rate_limit',None),
    ('free_request_limit',None),('research_cancelled',None),('background_timeout',None),
    ('routing_timeout',None),('service_changed',None),
])
def test_system_auth_account_budget_and_cancel_failures_still_stop(code,status):
    run=ready_run(); reader=Mock()
    reader.read.side_effect=ServiceError('明确的离线系统错误',code=code,http_status=status)
    select_read(run); step_run(run,Mock(),reader=reader)
    assert run['status']=='failed' and run['error_code']==code
    assert run['pending_action'] is not None and not run.get('read_failures')
    assert run['metrics']['tool_calls']==1 and sum(run['attempts'].values())==1


def test_source_recovery_does_not_apply_to_search_or_unknown_account_limit():
    run=ready_run(); search=Mock()
    search.search.side_effect=ServiceError('离线检索失败',code='model_unavailable',http_status=404)
    run['pending_action']={'action':'search','arguments':{'task_id':'t1','query':'离线测试'}}
    step_run(run,Mock(),search=search)
    assert run['status']=='failed' and not run.get('read_failures')
    run=ready_run(); reader=Mock()
    reader.read.side_effect=ServiceError('离线账户限制',code='rate_limited',http_status=429,
                                        diagnostics={'limit_source':'openrouter_key_limit'})
    select_read(run); step_run(run,Mock(),reader=reader)
    assert run['status']=='failed' and not run.get('read_failures')


def test_recoverable_read_still_consumes_budget_and_never_promotes_search_snippets():
    run=ready_run(max_tools=1); reader=Mock()
    reader.read.side_effect=ServiceError('PRIVATE-UPSTREAM-BODY',code='service_error')
    select_read(run); step_run(run,Mock(),reader=reader)
    assert run['status']=='running' and run['metrics']['tool_calls']==1
    assert 'PRIVATE-UPSTREAM-BODY' not in repr(run)
    model=Mock(); model.decide.return_value={'action':'report','arguments':{
        'answer':'明确离线替身：资料不足，不能判断实际表现。','claims':[],
        'gaps':['未取得可读原文，无法核验财务字段。']}}
    step_run(run,model,reader=reader); step_run(run,model,reader=reader)
    model.decide.assert_called_once()
    assert run['status']=='partial' and not run['report_supported']
    assert run['metrics']['tool_calls']==1 and reader.read.call_count==1
    assert not run['sources'] and not run['facts']
    assert '现有证据不足' in run['report']
