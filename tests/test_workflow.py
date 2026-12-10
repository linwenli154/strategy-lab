from state import new_project, demo_project, safe_context, reset_project, set_financial, touch
from engine import create_run


def test_modes_entities_and_projects_are_independent():
    a=new_project('甲','1','利润'); b=new_project('甲','1','渠道'); d=demo_project()
    a['chat'].append({'role':'user','content':'甲的问题'})
    assert not b['chat'] and not d['chat']
    a['financial']=d['financial']; reset_project(a)
    assert a['financial'] is None and d['financial'] is not None
    assert a['id']!=b['id'] and a['mode']=='live'


def test_private_metrics_require_current_consent():
    p=demo_project(); p['mode']='live'
    assert 'financial_metrics' not in safe_context(p)
    p['consent']=True
    assert safe_context(p)['financial_metrics']
    p['consent']=False
    assert 'financial_metrics' not in safe_context(p)


def test_data_changes_invalidate_prior_conclusion():
    p=new_project('甲','1','利润'); p['run']={'report':'原判断'}
    touch(p,'财务变化')
    assert p['run']['data_stale'] and p['data_version']==1


def test_followup_model_change_preserves_evidence_but_entity_change_does_not():
    r=create_run('甲','1','利润',{'model':'first'})
    r['sources']=[{'id':'S1','text':'public'}]; r['facts']=[{'id':'F1','status':'verified'}]
    r['report']='原报告'
    next_run=create_run('甲','1','渠道',{'model':'second'},previous=r)
    assert next_run['facts']==r['facts'] and next_run['sources'][0]['cached']
    assert next_run['versions'][0]['report']=='原报告'
    isolated=create_run('乙','2','利润',{},previous=r)
    assert not isolated['facts'] and not isolated['sources']


def test_ingestion_ignores_ratio_groups_and_keeps_source_records():
    from ui import ingest_verified
    p=new_project('测试企业','1','盈利')
    base={'status':'verified','company':'测试企业','period':'2025','period_type':'完整财年','currency':'人民币','scope':'合并'}
    p['run']={'company':'测试企业','facts':[{**base,'id':'F1','metric':'营业收入','value':100,'unit':'亿元'},{**base,'id':'F2','metric':'营业成本','value':60,'unit':'亿元'},{**base,'id':'F3','metric':'毛利率','value':40,'unit':'%'}]}
    ingest_verified(p)
    assert p['financial'] is not None
    metric=next(x for x in p['financial']['metrics'] if x['name']=='毛利率')
    assert metric['value']==.4
    assert metric['inputs'][0]['source_fact_ids']==['F1']


def test_sensitive_history_and_stale_calculations_excluded_after_revocation():
    from engine import messages
    p=new_project('甲','1','利润'); p['run']={'calculations':[{'status':'stale','id':'C1','input_ids':['F1']},{'status':'valid','id':'C2','input_ids':['F2']}]}
    assert [x['id'] for x in safe_context(p)['calculations']]==['C2']
    run=create_run('甲','1','继续',{'authorized':True,'context_authorized':False,'conversation':[{'role':'assistant','content':'private numeric summary','sensitive':True},{'role':'user','content':'public question','sensitive':False}]})
    joined=str(messages(run))
    assert 'private numeric summary' not in joined and 'public question' in joined


def test_conflicting_or_refreshed_sources_remove_old_financial_cache():
 from ui import reconcile_financial,ingest_verified
 p=new_project('甲','1','问题'); p['financial']={'source_fact_ids':['F1'],'metrics':[{'value':100}]}
 p['run']={'facts':[{'id':'F1','status':'conflict'}],'report':'old'}
 reconcile_financial(p)
 assert p['financial'] is None and p['run']['data_stale']
 assert p['status']['财务分析']=='待重新核验'
 # A new empty response cannot reintroduce a stale public dataset.
 p['run']={'facts':[]}; ingest_verified(p)
 assert p['financial'] is None


def test_research_does_not_replace_explicitly_uploaded_financial_data():
 from ui import ingest_verified
 p=new_project('甲','1','问题'); bundle={'source':'用户上传','metrics':[]}
 p['financial']=bundle; p['run']={'facts':[]}
 ingest_verified(p)
 assert p['financial'] is bundle
