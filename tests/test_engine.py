"""Simulated adapters only. These tests are not evidence of live AI research."""
from copy import deepcopy
import json
from unittest.mock import Mock
import pytest
from engine import create_run, step_run, execute, cancel_run, resume_run, correct_fact, export_run
from evidence import validate_fact, calculate
from providers import ServiceError

COMPANY='四川长虹电器股份有限公司'
TEXT=COMPANY+' 2025年度报告 合并财务报表 单位：亿元 币种：人民币。2025年营业收入100亿元。2025年营业成本60亿元。以下为仅测试的虚构值，不代表长虹真实财务数据。'
URL='https://example.com/annual-report'


def task(name='t1',tools=None,deps=None):
 return dict(id=name,question='核对本年经营情况',evidence='公司原文',depends_on=deps or [],tools=tools or ['search','read','extract','calculate'],expected='有来源的指标',done_when='证据和计算齐备')

def candidate(value=100,company=COMPANY,source_id='S1',metric='营业收入'):
 return dict(company=company,metric=metric,value=value,unit='亿元',currency='人民币',period='2025',period_type='完整财年',scope='合并',source_id=source_id,locator='合并财务报表',quote=f'2025年{metric}{value}亿元',published_at=None,event_date=None)

def source(text=TEXT):
 return dict(id='S1',url=URL,title='测试虚构财报',text=text,original_read=True,retrieved_at='2026-12-08',content_hash=str(hash(text)),truncated=False,cached=False,pages=[])

def config(**kw):
 return dict(authorized=True,online=True,search_authorized=True,max_tools=30,max_cost_usd=5,estimated_request_usd=.01,provider='mock-test-only',model='scripted-fixture',**kw)


def test_truncated_response_keeps_safe_provenance_without_executing_tools():
 error=ServiceError('输出长度达到限制',code='output_truncated')
 error.diagnostics={'actual_model':'test/free-model','request_id':'gen-test-fixture',
                    'usage':{'total_tokens':3000,'cost':0}}
 model=Mock(); model.decide.side_effect=error
 run=create_run(COMPANY,'1','问题',config())
 step_run(run,model)
 assert run['status']=='failed' and run['error_code']=='output_truncated'
 assert run['actual_models']==['test/free-model']
 assert run['last_model_response']['request_id']=='gen-test-fixture'
 assert run['metrics']['model_calls']==1 and run['metrics']['model_responses']==1
 assert run['metrics']['tokens']==3000 and run['metrics']['cost_reported_responses']==1
 assert run['metrics']['tool_calls']==0 and not run['report']


def test_missing_cost_is_unknown_and_transport_error_is_not_a_model_response():
 from engine import record_model_response,record_service_error
 run=create_run(COMPANY,'1','问题',config())
 record_model_response(run,{'actual_model':'test/free-model','usage':{'total_tokens':15}})
 assert run['metrics']['cost_unknown_responses']==1
 assert 'cost' not in run['last_model_response']['usage']
 assert not run['metrics'].get('cost_reported_responses')
 record_service_error(run,ServiceError('拒绝访问',code='access_denied',http_status=403))
 assert run['error_http_status']==403 and run['error_code']=='access_denied'
 assert run['metrics']['model_responses']==1


class AdaptiveMock:
 """Decision path changes when *actual mock search result* is empty."""
 def __init__(self): self.i=0; self.states=[]
 def decide(self,messages,tools):
  state=json.loads(messages[-1]['content'].split('\n',1)[1]); self.states.append(state)
  if not state['plan']: a={'action':'plan','arguments':{'tasks':[task()],'framework':'利润驱动分解','reason':'核对收入与贡献'}}
  elif state['rounds']==0 and (state['last_result'] or {}).get('needs_followup'): a={'action':'replan','arguments':{'tasks':[task()],'reason':'首轮搜索缺少原始证据，改查公司年报','framework':'利润驱动分解'}}
  elif not state['search_results']: a={'action':'search','arguments':{'task_id':'t1','query':COMPANY+(' 年报原文' if state['rounds'] else ' 经营表现')}}
  elif not state['sources']: a={'action':'read','arguments':{'task_id':'t1','url':URL}}
  elif not state['facts']: a={'action':'extract','arguments':{'task_id':'t1','facts':[candidate()]}}
  elif not state['calculations']: a={'action':'calculate','arguments':{'task_id':'t1','operation':'net_profit_uplift','record_ids':['F1'],'percentage_points':1,'complete_task':True}}
  else: a={'action':'report','arguments':{'answer':'在收入保持不变的假设下，可按公式测算增量净利润。','claims':[{'text':'新增净利润1亿元','kind':'程序测算','refs':['C1']}],'actions':['先核验利润改善路径'],'conditions':['税后路径需要税率等假设'],'gaps':[]}}
  self.i+=1; return a


def test_actual_gap_replan_search_read_calculate_report_and_followup(tmp_path):
 model=AdaptiveMock(); search=Mock(); search.search.side_effect=[{'results':[]},{'results':[{'url':URL,'title':'原文'}]}]; reader=Mock(); reader.read.return_value=source()
 run=create_run(COMPANY,'600839.SH','研究盈利并计算净利率提高1个百分点',config())
 for _ in range(40):
  step_run(run,model,search,reader)
  if run['status']!='running': break
 assert run['status']=='completed',run
 assert search.search.call_count==2 and reader.read.call_count==1
 assert '年报原文' in search.search.call_args.args[0]
 assert run['rounds']==1 and run['plan'][0]['status']=='completed'
 assert run['calculations'][0]['value']==1 and '新增净利润1亿元' in run['report']
 assert run['calculations'][0]['input_ids']==['F1']
 assert 'replan' in [x['action'] for x in run['log']]
 trace=export_run(run)
 assert 'private_context' not in trace and 'config' not in trace
 # A distinctly named simulated trace is part of the acceptance evidence.
 from pathlib import Path
 path=Path('output/verification/simulated-research-trace.json'); path.parent.mkdir(parents=True,exist_ok=True)
 path.write_text(json.dumps({'test_kind':'模拟接口，非真实AI调用','trace':trace},ensure_ascii=False,indent=2))
 follow=create_run(COMPANY,'600839.SH','保持基期收入不变，净利率提高1个百分点',config(),previous=run)
 assert follow['sources'][0]['cached'] and follow['facts'][0]['id']=='F1'
 assert calculate('net_profit_uplift',follow['facts'])['value']==1
 other=create_run('另一家未内置企业','9988','相同问题',config(),previous=run)
 assert not other['sources'] and not other['facts'] and COMPANY not in json.dumps(other,ensure_ascii=False)


def test_question_specific_plan_and_dependency_validation():
 r=create_run('新企业','1','海外渠道扩张',config()); execute(r,'plan',{'tasks':[task('channel',['search','read']),task('unit',['calculate'],['channel'])],'framework':'渠道单位经济性','reason':'渠道问题'},None,None)
 assert r['framework']=='渠道单位经济性' and '海外渠道' in r['question']
 r['pending_action']={'action':'calculate','arguments':{'task_id':'unit','record_ids':[],'operation':'growth'}}
 step_run(r,Mock())
 assert '依赖任务' in r['last_result']['error']
 assert not r['calculations']


def test_conflicting_value_invalidates_dependent_calculation():
 r=create_run(COMPANY,'600839','问题',config()); r['sources']=[source()]
 f=validate_fact(candidate(),r['sources'],COMPANY,'600839'); f['id']='F1'; r['facts']=[f]
 c=calculate('net_profit_uplift',[f]); c['id']='C1'; r['calculations']=[c]
 s=source(TEXT.replace('收入100','收入110')); s['id']='S2'; r['sources'].append(s)
 execute(r,'extract',{'facts':[candidate(110,source_id='S2')]},None,None)
 assert all(x['status']=='conflict' for x in r['facts'])
 assert r['calculations'][0]['status']=='stale'
 with pytest.raises(ValueError): calculate('net_profit_uplift',[r['facts'][0]])


def test_offline_budget_cancel_resume_and_idempotence():
 r=create_run(COMPANY,'1','问题',config()); execute(r,'plan',{'tasks':[task()]},None,None)
 r['config']['online']=False; search=Mock()
 r['pending_action']={'action':'search','arguments':{'query':'abc'}}
 revision=r['revision']; step_run(r,Mock(),search=search,expected_revision=revision)
 search.search.assert_not_called(); assert '联网关闭' in r['last_result']['error']
 calls=r['metrics']['tool_calls']; step_run(r,Mock(),search=search,expected_revision=revision)
 assert r['metrics']['tool_calls']==calls
 cancel_run(r); step_run(r,Mock(),search=search); assert r['status']=='cancelled'
 assert resume_run(r)
 r['config']['max_cost_usd']=0; r['pending_action']=None
 m=Mock(); step_run(r,m); m.decide.assert_not_called(); assert r['status']=='budget_exhausted'


def test_failure_retry_preserves_results_and_is_bounded():
 r=create_run(COMPANY,'1','问题',config()); execute(r,'plan',{'tasks':[task()]},None,None)
 r['pending_action']={'action':'search','arguments':{'query':'abc'}}
 search=Mock(); search.search.side_effect=ServiceError('超时')
 step_run(r,Mock(),search); assert r['status']=='failed' and r['pending_action']
 assert resume_run(r); step_run(r,Mock(),search)
 assert not resume_run(r) and search.search.call_count==2


def test_question_only_entity_resolution_and_untraceable_numbers_rejected():
 r=create_run('待识别企业','','请研究四川长虹电器股份有限公司利润',config())
 execute(r,'plan',{'entity':{'company':COMPANY,'identity':'600839','matched_text':COMPANY},'interpretation':{'goal':'盈利','periods':['2025'],'benchmarks':[],'decision_metrics':['净利率']},'tasks':[task()]},None,None)
 assert r['company']==COMPANY and r['interpretation']['goal']=='盈利'
 r['sources']=[source()]
 execute(r,'report',{'answer':'利润将达999亿元','claims':[{'text':'利润999亿元','kind':'事实','refs':['S1']}],'actions':['增长888%']},None,None)
 assert '999' not in r['report'] and '888' not in r['report']


def test_manual_correction_rechecks_source_and_invalidates_old_output():
 r=create_run(COMPANY,'600839','问题',config()); r['sources']=[source(TEXT+'2025年营业收入110亿元（更正值）。')]
 f=validate_fact(candidate(),r['sources'],COMPANY); f['id']='F1'; r['facts']=[f]
 c=calculate('net_profit_uplift',[f]); c['id']='C1'; r['calculations']=[c]
 revised=correct_fact(r,'F1',candidate(110),'采用同表更正值')
 assert revised['status']=='verified' and r['facts'][0]['status']=='superseded'
 assert c['status']=='stale' and r['data_stale']


def test_model_retry_is_bounded_even_though_revision_advances():
 r=create_run(COMPANY,'1','问题',config()); model=Mock(); model.decide.side_effect=ServiceError('超时')
 step_run(r,model); assert resume_run(r)
 step_run(r,model)
 assert r['revision']==2 and not resume_run(r)
 assert model.decide.call_count==2


def test_ordinary_chat_uses_research_budget_and_does_not_repeat_automatically():
 from engine import bounded_chat
 r=create_run(COMPANY,'1','问题',config()); model=Mock(); model.chat.return_value={'content':'非实时分析','usage':{'total_tokens':10}}
 r['config']['max_cost_usd']=.01
 assert bounded_chat(r,model,[])['content']=='非实时分析'
 with pytest.raises(ServiceError): bounded_chat(r,model,[])
 assert model.chat.call_count==1 and r['metrics']['model_calls']==1
 assert r['metrics']['tokens']==10 and not r['busy']


def test_sensitive_simulations_do_not_cross_revoked_consent():
 r=create_run(COMPANY,'1','问题',{**config(),'context_authorized':True})
 execute(r,'simulate',{'price':299,'volume':10000,'cost':180,'fixed':600000},None,None)
 assert r['calculations'][0]['sensitive']
 next_run=create_run(COMPANY,'1','公开资料研究',config(),previous=r)
 assert not next_run['calculations']
