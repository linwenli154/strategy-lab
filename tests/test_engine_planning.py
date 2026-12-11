"""Offline planner fixtures and real validation/calculation, never live AI evidence."""
from copy import deepcopy
import json
from unittest.mock import Mock

import pytest

from engine import (create_run,execute,step_run,confirm_entity,messages)


COMPANY='离线样例家居股份有限公司'
URL='https://example.com/explicit-offline-financial-fixture'


def config(**extra):
    return {'authorized':True,'online':True,'search_authorized':True,
            'provider':'explicit-offline-fixture','model':'scripted-test',
            'max_tools':8,'max_model_calls':12,'max_rounds':3,'max_cost_usd':5,
            'estimated_request_usd':.01,**extra}


def task(tid=1,tools=None,deps=None):
    return {'id':tid,'question':'离线核对财务','evidence':'明确虚构原文测试样本',
            'tools':tools or ['search','read','extract','calculate'],
            'depends_on':deps or [],'expected':'可追溯指标','done_when':'完成原文核验和计算'}


def run(question=None):
    return create_run('待识别企业','',question or '分析'+COMPANY+'近三年财务',config())


@pytest.mark.parametrize('name',['广东顶固集创家居股份有限公司',COMPANY,'示例（中国）有限责任公司'])
def test_full_legal_name_is_matched_from_question_without_inventing_confirmation_or_facts(name):
    r=run('分析'+name+'近3年财务状况以及投资路径')
    execute(r,'plan',{'entity':{'company':name},'tasks':[task()]},None,None)
    assert r['company']==name and r['entity_resolution']['explicit_in_question']
    assert not r.get('entity_confirmed') and not r['facts']
    out=execute(r,'clarify',{'choices':[name]},None,None)
    assert out['skipped'] and r['status']=='running' and r['clarifications']==0


def test_unrelated_or_ambiguous_short_name_is_not_silently_substituted():
    r=run('请分析星辰近三年财务')
    with pytest.raises(ValueError,match='主体未可靠识别'):
        execute(r,'plan',{'entity':{'company':COMPANY},'tasks':[task()]},None,None)
    assert r['company']=='待识别企业' and not r['plan']


def test_integer_alias_and_string_task_references_are_consistent_and_duplicates_rejected():
    r=create_run(COMPANY,'','离线编号测试',config())
    first=task(0,['search']); first['task_id']=first.pop('id')
    execute(r,'plan',{'tasks':[first,task(' 2 ',['read'],[0])]},None,None)
    assert [t['id'] for t in r['plan']]==['0','2'] and r['plan'][1]['depends_on']==['0']
    search=Mock();search.search.return_value={'results':[{'url':URL}]}
    r['pending_action']={'action':'search','arguments':{'task_id':0,'query':'离线'}}
    step_run(r,Mock(),search=search)
    reader=Mock();reader.read.return_value=source('明确离线可读原文。')
    r['pending_action']={'action':'read','arguments':{'task_id':2,'url':URL}}
    step_run(r,Mock(),reader=reader)
    assert search.search.call_count==reader.read.call_count==1
    assert r['plan'][0]['status']=='completed' and r['metrics']['tool_calls']==2
    for bad in ([task(1),task('1')],[task(True)],[{**task(1),'task_id':'different'}]):
        fresh=create_run(COMPANY,'','离线',config())
        with pytest.raises(ValueError):execute(fresh,'plan',{'tasks':bad},None,None)
        assert not fresh['plan']


def test_invalid_plan_and_task_selection_do_not_consume_tools_or_replan_rounds():
    r=create_run(COMPANY,'','离线',config())
    execute(r,'plan',{'tasks':[task()]},None,None)
    snapshot=deepcopy(r)
    for args in ({'tasks':[task(1),task('1')],'reason':'离线重复编号'},
                 {'tasks':[task()],'entity':{'company':'另一家公司'},'reason':'离线换主体'}):
        r['pending_action']={'action':'replan','arguments':args};step_run(r,Mock())
        assert r['rounds']==0 and r['metrics']['tool_calls']==0
        assert r['plan']==snapshot['plan'] and r['plan_history']==snapshot['plan_history']
        assert r['company']==COMPANY
    search=Mock()
    for tid in ('missing',999):
        r['pending_action']={'action':'search','arguments':{'task_id':tid,'query':'离线'}}
        step_run(r,Mock(),search=search)
    search.search.assert_not_called(); assert r['metrics']['tool_calls']==0


def test_confirmation_discards_old_entity_work_without_resetting_budgets_and_survives_replan():
    r=create_run('旧的离线公司','OLD','主体有歧义',config())
    execute(r,'plan',{'tasks':[task()],'interpretation':{'goal':'旧主体'}},None,None)
    r['metrics']['tool_calls']=3;r['metrics']['model_calls']=4;r['rounds']=1
    r['sources']=[source('旧主体原文')];r['search_results']=[{'url':URL}]
    r['facts']=[{'id':'F1'}];r['calculations']=[{'id':'C1'}]
    execute(r,'clarify',{'choices':[COMPANY]},None,None)
    confirm_entity(r,COMPANY)
    assert r['entity_confirmed'] and r['company']==COMPANY and r['identity']==''
    assert not any(r[k] for k in ('plan','sources','facts','calculations','search_results'))
    assert (r['metrics']['tool_calls'],r['metrics']['model_calls'],r['rounds'])==(3,4,1)
    execute(r,'plan',{'tasks':[task()],'interpretation':{'goal':'已确认主体财务'}},None,None)
    execute(r,'replan',{'tasks':[task()],'reason':'离线补查证据'},None,None)
    assert r['interpretation']['goal']=='已确认主体财务' and r['rounds']==2
    assert execute(r,'clarify',{'choices':['错误候选']},None,None)['skipped']
    state=json.loads(messages(r)[1]['content'].split('\n',1)[1])
    assert state['entity_confirmed'] and state['entity_resolution']['company']==COMPANY
    follow=create_run(COMPANY,'','继续',config(),previous=r)
    assert follow['entity_confirmed']


def test_replan_retains_proven_progress_but_new_required_tool_is_not_completed():
    r=create_run(COMPANY,'','离线',config())
    execute(r,'plan',{'tasks':[task(1,['read'])]},None,None)
    r['plan'][0].update(status='completed',actions_done=['read'],output_refs=['S1'])
    execute(r,'replan',{'reason':'增加字段核验','tasks':[task('1',['read','extract'])]},None,None)
    current=r['plan'][0]
    assert current['actions_done']==['read'] and current['output_refs']==['S1']
    assert current['status']=='in_progress'


def source(text):
    return {'id':'S1','url':URL,'title':'明确离线虚构样本','text':text,'original_read':True,
            'retrieved_at':'2026-12-11','content_hash':'offline-fixture-hash','truncated':False,
            'cached':False,'pages':[]}


def test_full_three_year_financial_path_fits_original_limits_and_needs_no_complete_task_call():
    facts=[]; sentences=[]
    for year,revenue,profit in [('2023',100,10),('2024',120,9),('2025',150,15)]:
        for metric,value in [('营业收入',revenue),('净利润',profit)]:
            quote=f'{year}年{metric}{value}亿元';sentences.append(quote+'。')
            facts.append({'company':COMPANY,'metric':metric,'value':value,'unit':'亿元','currency':'人民币',
                'period':year,'period_type':'完整财年','scope':'合并','source_id':'S1',
                'locator':'合并财务报表','quote':quote,'published_at':None,'event_date':None})
    text=COMPANY+' 明确虚构离线测试，非企业真实数据。合并财务报表 单位：亿元 币种：人民币。'+''.join(sentences)
    decisions=[{'action':'plan','arguments':{'entity':{'company':COMPANY},'tasks':[task()]}},
        {'action':'search','arguments':{'task_id':1,'query':'离线测试原文'}},
        {'action':'read','arguments':{'task_id':'1','url':URL}},
        {'action':'extract','arguments':{'task_id':1,'facts':facts}}]
    for ids in (['F2','F1'],['F4','F3'],['F6','F5']):
        decisions.append({'action':'calculate','arguments':{'task_id':1,'operation':'net_margin','record_ids':ids}})
    decisions += [{'action':'calculate','arguments':{'task_id':1,'operation':'growth','record_ids':['F3','F5']}},
        {'action':'report','arguments':{'answer':'明确离线样本的利润率先下降后回升。','claims':[
            {'text':'净利率10%','kind':'程序测算','refs':['C1']},
            {'text':'净利率7.5%','kind':'程序测算','refs':['C2']},
            {'text':'净利率10%','kind':'程序测算','refs':['C3']},
            {'text':'收入增长25%','kind':'程序测算','refs':['C4']}],
            'actions':['核查利润率变化原因'],'conditions':[],'gaps':[]}}]
    model=Mock();model.decide.side_effect=deepcopy(decisions)
    search=Mock();search.search.return_value={'results':[{'url':URL}]}
    reader=Mock();reader.read.return_value=source(text)
    r=run()
    for _ in range(24):
        step_run(r,model,search,reader)
        if r['status']!='running':break
    assert r['status']=='completed',r['last_result']
    assert len(r['facts'])==6 and all(f['status']=='verified' for f in r['facts'])
    assert [c['value'] for c in r['calculations']]==[10,7.5,10,25]
    assert r['metrics']['tool_calls']==7<=r['config']['max_tools']==8
    assert r['metrics']['model_calls']==9<=r['config']['max_model_calls']==12
    assert r['plan'][0]['status']=='completed' and r['report_supported']
    assert not r['report_quality']['unresolved_tasks']
    assert model.decide.call_count==9 and search.search.call_count==reader.read.call_count==1


@pytest.mark.parametrize('remaining_model_calls',[0,1])
def test_tool_cap_allows_only_one_report_decision_within_existing_model_budget(remaining_model_calls):
    r=create_run(COMPANY,'','离线预算终结',config())
    r['metrics']['tool_calls']=8;r['metrics']['model_calls']=12-remaining_model_calls
    r['sources']=[source('明确离线事实：企业提供家居服务。')]
    model=Mock();model.decide.return_value={'action':'report','arguments':{'claims':[
        {'text':'企业提供家居服务。','kind':'事实','refs':['S1']}],'gaps':[]}}
    for _ in range(3):step_run(r,model)
    assert model.decide.call_count==remaining_model_calls
    assert r['metrics']['tool_calls']==8 and r['metrics']['model_calls']==12
    assert r['status']==('completed' if remaining_model_calls else 'budget_exhausted')


@pytest.mark.parametrize('action',['search','read','calculate','clarify','plan'])
def test_tool_cap_cannot_execute_another_action_or_repeat_terminal_planning(action):
    r=create_run(COMPANY,'','离线预算边界',config());r['metrics']['tool_calls']=8
    model=Mock();model.decide.return_value={'action':action,'arguments':{}}
    search=Mock();reader=Mock()
    for _ in range(3):step_run(r,model,search,reader)
    assert model.decide.call_count==1 and r['status']=='budget_exhausted'
    assert r['metrics']['tool_calls']==8 and not r['report_supported']
    search.search.assert_not_called();reader.read.assert_not_called()


def test_partial_report_requires_actual_supported_claim_and_keeps_unfinished_work_visible():
    r=create_run(COMPANY,'','离线部分证据',config())
    execute(r,'plan',{'tasks':[task()]},None,None);r['sources']=[source('企业提供家居服务。')]
    execute(r,'report',{'claims':[{'text':'企业提供家居服务。','kind':'事实','refs':['S1']}],
        'gaps':['尚未取得财务字段']},None,None)
    assert r['status']=='partial' and r['report_supported']
    assert r['report_quality']['supported_claims']==1 and r['report_quality']['unresolved_tasks']==['1']
    empty=run()
    execute(empty,'report',{'claims':[],'gaps':['没有原文']},None,None)
    assert empty['status']=='partial' and not empty['report_supported']
