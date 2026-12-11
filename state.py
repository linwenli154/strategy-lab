"""Per-session, per-mode, per-entity projects. No credentials enter projects."""
from copy import deepcopy
from datetime import datetime
from uuid import uuid4

PAGES = ['工作台', '企业研究', '财务分析', '战略推演', '决策报告']
LIVE_QUESTION = '请研究四川长虹近三个完整财年的经营表现，找出制约盈利能力的主要因素，并评估未来三年的增长机会。'


def new_project(company, identity, question, mode='live'):
    return dict(id=uuid4().hex[:12], mode=mode, company=company.strip(), identity=identity.strip(),
                question=question.strip(), created=datetime.now().isoformat(timespec='seconds'),
                run=None, financial=None, scenario=None, reports=[], chat=[], chats=[],
                data_version=0, stale=[], consent=False, upload=None, draft='', status={},
                direction='综合研究', depth='标准研究', route='个人模型', hosted_consent=False)


def demo_project():
    from demo import BASELINE, DEMO_COMPANY, DEMO_QUESTION, RESEARCH_TEXT, demo_financials
    from analysis import financial_bundle
    p = new_project(DEMO_COMPANY, '虚构消费电子企业 · 月度经营案例', DEMO_QUESTION, 'demo')
    p['research_text'] = RESEARCH_TEXT
    p['financial'] = financial_bundle(demo_financials(), source='虚构示例', period_basis='单期', scope='产品业务')
    p['scenario'] = {'baseline':deepcopy(BASELINE), 'current':deepcopy(BASELINE), 'saved':[], 'source':'虚构示例 · 月度 · 元 / 件', 'confirmed':True}
    p['status'] = {'企业研究':'已载入预置案例', '财务分析':'已载入样例', '战略推演':'已测算', '决策报告':'已生成本地报告'}
    return p


def touch(project, reason):
    project['data_version'] += 1
    if project['mode']!='demo' and reason not in project['stale']:
        project['stale'].append(reason)
    if project.get('run') and project['run'].get('report'):
        project['run']['data_stale'] = True


def set_financial(project, bundle):
    project['financial'] = bundle
    project['status']['财务分析'] = '已测算' if bundle is not None else '待补充'
    touch(project, '财务输入已更新；旧研究中的相关数值需重新核验')


def set_scenario(project, params):
    if project['scenario']['current'] != params:
        project['scenario']['current'] = deepcopy(params)
        touch(project, '经营假设已变化；旧 AI 方案判断需重新确认')
    project['status']['战略推演'] = '已测算'
    project['status']['决策报告'] = '已同步计算'


def reset_project(project):
    replacement = demo_project() if project['mode']=='demo' else new_project(project['company'],project['identity'],project['question'])
    project.clear(); project.update(replacement)


def safe_context(project):
    """Only explicitly authorized local figures can join an external request."""
    result={'company':project['company'], 'identity':project['identity'], 'question':project['question']}
    run=project.get('run') or {}
    result['verified_facts']=[f for f in run.get('facts',[]) if (f.get('status')=='verified' or f.get('verified') is True) and (not f.get('sensitive') or project.get('consent'))]
    result['calculations']=[c for c in run.get('calculations',[]) if c.get('status')=='valid' and c.get('input_ids') and (not c.get('sensitive') or project.get('consent'))]
    if project.get('consent'):
        if project.get('financial'):
            result['financial_metrics']=project['financial'].get('metrics',[])
        if project.get('scenario'):
            result['scenario']=project['scenario']
    return result
