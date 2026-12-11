"""The public product has exactly two research journeys."""
import hashlib
from uuid import uuid4
import streamlit as st
from research_workspace import (ACTIVE,new_workspace_project,start_research,
                                stop_research,revoke_materials,workspace_report,current_or_retained_report)
from research_tasks import TASKS


def init_workspace():
    defaults={'workspace_projects':{},'workspace_active':{'ai':None,'local':None},
              'workspace_visitor':uuid4().hex,'workspace_mode':'AI 研究',
              'upload_generation':0,'workspace_input_error':''}
    for k,v in defaults.items(): st.session_state.setdefault(k,v)
    # Existing scenario buttons queue numeric + slider updates before widgets render.
    for k,v in st.session_state.pop('set_widgets',{}).items(): st.session_state[k]=v


def current_project(kind):
    return st.session_state.workspace_projects.get(st.session_state.workspace_active[kind])


def save_project(p):
    st.session_state.workspace_projects[p['id']]=p
    st.session_state.workspace_active[p['workspace_kind']]=p['id']


def new_research(kind):
    st.session_state.workspace_active[kind]=None
    st.session_state.workspace_input_error=''
    if kind=='local':
        st.session_state.upload_generation+=1
        for key in ('local_parse_cache','local_draft','local_consent'):
            st.session_state.pop(key,None)


def _read_materials(files):
    from local_materials import parse_material
    if len(files)>5: raise ValueError('每次最多上传 5 份资料。')
    entries=[(f.name,f.getvalue()) for f in files]
    signature=tuple((name,hashlib.sha256(data).hexdigest()) for name,data in entries)
    cached=st.session_state.get('local_parse_cache',{})
    if cached.get('signature')!=signature:
        materials=[parse_material(data,name) for name,data in entries]
        cached={'signature':signature,'materials':materials}
        st.session_state.local_parse_cache=cached
        st.session_state.local_consent=False
        draft=new_workspace_project('local','分析上传资料',materials)
        for name,data in entries:
            if name.lower().endswith(('.csv','.xlsx')):
                draft['upload']={'name':name,'data':data}; break
        st.session_state.local_draft=draft
    return cached['materials']


def begin(kind,question,*,p=None,consent=False):
    p=p or new_workspace_project(kind,question)
    p['question']=question
    if start_research(p,question,consent=consent):
        save_project(p); st.session_state.workspace_input_error=''; st.rerun()
    st.session_state.workspace_input_error=p['workspace_error']


def public_input():
    st.title('AI 研究')
    st.write('提出问题，获取有依据的研究报告。')
    question=st.text_area('你想研究什么？',key='ai_question',height=155,
        placeholder='例如：分析一家企业的增长机会，或研究一个行业的竞争格局。')
    if st.button('开始研究',key='ai_start',type='primary',use_container_width=True):
        if question.strip(): begin('ai',question.strip())
        else: st.session_state.workspace_input_error='请先输入研究问题。'
    st.caption('后台自动分配可用模型、检索公开资料并生成报告。涉及内部资料，请使用「本地研究」。')
    from case_ui import home_entry
    home_entry()


def material_preview(materials):
    for m in materials:
        st.caption(m['name'])
        with st.expander('内容与数据概况 · '+m['name']):
            summary=m['summary']
            if 'rows' in summary:
                a,b,c=st.columns(3)
                a.metric('已读取数据行',summary['rows'])
                b.metric('数据列',summary['columns'])
                c.metric('缺失单元格',summary.get('missing_cells',0))
                rows=[{'字段':name,'有效数值':v.get('count'),'合计':v.get('sum'),
                       '最小值':v.get('min'),'最大值':v.get('max'),'平均值':v.get('mean')}
                      for name,v in summary.get('numeric_stats',{}).items()]
                if rows: st.dataframe(rows,hide_index=True,use_container_width=True)
                st.caption('以上为程序统计，单位与业务口径以原始资料为准。')
            else:
                st.caption('已提取 '+str(summary.get('characters',len(m['text'])))+' 个字符'+
                           (' · '+str(summary['pages'])+' 页' if 'pages' in summary else ''))
            for warning in m.get('warnings',[]): st.warning(warning)
            st.text(m['text'][:2500])


def data_tools(p):
    with st.expander('数据工具：财务指标与经营测算'):
        from ui import financial_page,scenario_page
        choice=st.radio('数据工具',['财务指标','经营测算'],horizontal=True,key='tools_'+p['id'])
        if choice=='财务指标':
            p['show_upload']=True
            company=st.text_input('数据所属企业（用于核对表格企业字段）',value=p['company'],key='company_'+p['id'])
            if company.strip(): p['company']=company.strip()
            financial_page(p,embedded=True)
        else: scenario_page(p,embedded=True)


def local_input():
    st.title('本地研究')
    st.write('上传资料，让 AI 围绕你的数据进行分析。')
    files=st.file_uploader('上传研究资料',type=['csv','xlsx','txt','md','pdf','docx'],
        accept_multiple_files=True,key='local_files_'+str(st.session_state.upload_generation),
        help='每次最多 5 份，每份最多 10 MB；PDF 需要可提取文字。')
    materials=[]
    try:
        materials=_read_materials(files or [])
    except ValueError as exc:
        st.error(str(exc)); st.session_state.pop('local_draft',None)
    if materials: material_preview(materials)
    question=st.text_area('你希望从资料中了解什么？',key='local_question',height=110,
        placeholder='例如：找出收入变化的原因、异常数据以及下一步建议。')
    st.caption('文件在应用服务器解析。勾选下方授权后，必要的文字与统计结果会发送给后台分配的 AI；本模块不主动联网检索。')
    consent=st.checkbox('允许 AI 分析本次上传资料的必要内容',key='local_consent',disabled=not materials)
    if st.button('开始分析',key='local_start',type='primary',use_container_width=True,disabled=not materials or not consent):
        begin('local',question.strip() or '分析上传资料，给出关键发现、证据、风险与建议。',
              p=st.session_state.local_draft,consent=consent)
    if materials: data_tools(st.session_state.local_draft)


def render_running(p):
    if (p.get('run') or {}).get('status')!='running': return

    @st.fragment(run_every=1)
    def tick():
        run=p['run']
        if run.get('status')!='running': st.rerun(scope='app')
        progress=run.get('request_progress') or {}
        st.info('研究进行中 · '+str(progress.get('stage') or run.get('stage') or '规划与分析'))
        if st.button('停止研究',key='stop_'+run['id']):
            stop_research(p)
            TASKS.abandon(p,st.session_state.workspace_visitor)
            st.rerun(scope='app')
        TASKS.poll(p,st.session_state.workspace_visitor)
        if p['run'].get('status')!='running': st.rerun(scope='app')
        progress=p['run'].get('request_progress') or {}
        if progress:
            st.caption('已发出模型请求：'+str(progress.get('model_calls',0))+' 次；'
                       '正在等待的外部请求：'+str(progress.get('in_flight',0))+' 个。')
            if progress.get('requested_models'):
                st.caption('本步骤已尝试：'+' → '.join(progress['requested_models']))
    tick()


def downloads(p):
    report=workspace_report(p); selected=current_or_retained_report(p)
    stamp=(selected['run']['id'],selected['data_version'],selected['retained'])
    a,b=st.columns(2)
    a.download_button('下载 Markdown 报告',report['markdown'],'研究报告.md','text/markdown',use_container_width=True)
    if b.button('生成 PDF / Word 下载',key='export_'+p['id'],use_container_width=True):
        from reporting import export_pdf,export_docx
        try:
            with st.spinner('正在生成报告文件…'):
                p['workspace_export']={'stamp':stamp,'pdf':export_pdf(report),'docx':export_docx(report)}
        except Exception:
            st.error('报告文件生成失败。可以先下载 Markdown，再重试。')
    cached=p.get('workspace_export',{})
    if cached.get('stamp')==stamp:
        a,b=st.columns(2)
        a.download_button('下载 PDF',cached['pdf'],'研究报告.pdf','application/pdf',use_container_width=True)
        b.download_button('下载 Word',cached['docx'],'研究报告.docx',
            'application/vnd.openxmlformats-officedocument.wordprocessingml.document',use_container_width=True)


def result_view(p):
    local=p['workspace_kind']=='local'; run=p.get('run') or {}
    st.subheader(p.get('submitted_question',p['question']))
    render_running(p)
    run=p.get('run') or {}
    running=run.get('status') in ACTIVE
    if run.get('status')=='needs_clarification':
        from engine import confirm_entity
        candidates=run.get('entity_choices',[])
        if candidates:
            chosen=st.selectbox('请选择研究对象',candidates,format_func=lambda x:str(x),key='entity_'+p['id'])
            if st.button('确认研究对象'):
                confirm_entity(run,chosen)
                p['company']=run['company']; p['identity']=run['identity']
                st.rerun()
    selected=current_or_retained_report(p)
    if selected:
        shown=selected['run']
        if selected['retained']:
            st.info('以下保留此前成功报告，本次追问尚未生成新报告。')
            st.caption('此前研究问题：'+selected['question'])
        if shown.get('status') not in ('completed','complete'):
            st.warning('以下为有来源支持的部分结果，尚未完成全部研究；缺口已列在报告中。')
        if shown.get('data_stale'): st.warning('数据或经营假设已变化，下面的 AI 判断基于之前的数据；请继续追问以更新分析。')
        st.markdown(shown['report'])
        downloads(p)
    elif not running:
        st.warning('本次研究尚未生成报告。资料与问题已保留。')
    if p.get('workspace_error'): st.error(p['workspace_error'])
    if run.get('async_request_outcome_unknown'):
        st.caption('本页已停止等待；上游请求可能仍在执行。迟到结果不会覆盖当前研究，也不会自动重试。')
    if run.get('error'):
        with st.expander('查看本次研究状态'):
            st.write(run['error'])
            if run.get('error_code'): st.caption('错误类型：'+run['error_code'])
            if run.get('error_http_status'): st.caption('服务响应状态：'+str(run['error_http_status']))
            request_id=(run.get('last_model_response') or {}).get('request_id')
            if request_id: st.caption('服务请求编号：'+request_id)
    if not running and run.get('status') not in ('completed','complete','needs_clarification'):
        if st.button('重试研究',key='retry_'+p['id']):
            if start_research(p,p.get('submitted_question'),consent=p.get('material_consent',False)): st.rerun()
    with st.expander('资料来源与研究记录'):
        if local:
            material_preview(p['materials'])
            if p.get('material_consent') and st.button('撤销资料分析授权',key='revoke_'+p['id']):
                revoke_materials(p)
                TASKS.abandon(p,st.session_state.workspace_visitor)
                st.rerun()
        else:
            from reporting import safe_url
            for source in run.get('sources',[]):
                url=safe_url(source.get('url',''))
                if url: st.link_button(source.get('title') or url,url)
        st.caption('实际响应模型：'+('、'.join(run.get('actual_models',[])) or '尚无模型响应'))
        progress=run.get('request_progress') or {}
        calls=max(run.get('metrics',{}).get('model_calls',0),progress.get('model_calls',0))
        st.caption('模型请求：'+str(calls)+' 次')
        if run.get('status') not in ('completed','complete') and run.get('gaps'):
            st.caption('未完成的原因（研究诊断，不是分析报告）：')
            for gap in run['gaps'][-8:]:
                st.caption(str(gap))
        if run.get('metrics',{}).get('model_responses'):
            st.caption('已收到模型响应：'+str(run['metrics']['model_responses'])+' 次；响应成功不代表研究动作已完成。')
        if run.get('routing_events'):
            st.caption('自动切换模型：'+str(run.get('metrics',{}).get('model_switches',0))+' 次；切换时沿用当前问题、前文与证据。')
            outcomes={'rate_limited':'限流','response':'已收到响应','model_unavailable':'不可用',
                      'upstream_unavailable':'服务暂不可用','platform_rate_limited':'共享额度受限',
                      'free_quota_exhausted':'免费额度用尽','timeout':'超时','network_error':'连接失败',
                      'request_deadline_exceeded':'本地等待已超时，上游结果未知'}
            for event in run['routing_events'][-12:]:
                for attempt in event.get('attempts',[]):
                    result=outcomes.get(attempt.get('outcome'),'请求未完成')
                    st.caption(str(attempt.get('requested_model',''))+' · '+result)
        elif progress.get('events'):
            states={'started':'已发出，响应尚未确认','completed':'已返回响应','failed':'请求未完成'}
            for event in progress['events']:
                if event.get('kind')=='model':
                    st.caption(str(event.get('requested_model') or '型号未确认')+' · '+
                               states.get(event.get('state'),'结果未知'))
        if run.get('plan'): st.json(run['plan'])
        if run.get('calculations'): st.json(run['calculations'])
    if local and not p.get('material_consent'):
        st.info('资料分析授权已撤销。重新授权后才能继续追问。')
        if st.button('重新允许 AI 分析这些资料',key='reauthorize_'+p['id']):
            p['material_consent']=True; st.rerun()
    if len(p['chat'])>2:
        with st.expander('查看之前的对话'):
            for m in p['chat']:
                with st.chat_message(m['role']): st.markdown(m['content'])
    question=st.chat_input('继续追问这个研究…',key='followup_'+p['id'],
                           disabled=running or (local and not p.get('material_consent')))
    if question:
        if start_research(p,question,consent=p.get('material_consent',False)): st.rerun()
        st.error(p['workspace_error'])
    if local and not running: data_tools(p)


def render_workspace():
    init_workspace()
    # This maintenance panel exists only while the owner explicitly enables
    # one-time initialization in server Secrets. It cannot enable billing.
    from showcase_service import get_showcase_setup_status, initialize_showcase_ledger
    setup=get_showcase_setup_status()
    if setup['initialize_ledger']:
        with st.expander('限时展示维护',expanded=True):
            st.caption('只初始化当前实例的预算记录，不发送模型请求。之后须由维护者在后台关闭初始化并启用服务。')
            if setup.get('ledger_state')=='ready':
                st.success('预算记录已建立；已有记录不会重置。')
            elif setup.get('can_initialize'):
                if st.button('建立本次展示预算记录'):
                    try:
                        initialize_showcase_ledger(); st.rerun()
                    except Exception:
                        st.error('预算记录未能建立，请检查后台配置。已有额度不会重置。')
            else: st.info('后台配置或已有预算记录需要检查，当前不会启用付费调用。')
    st.markdown('**◈ Strategy Lab**')
    st.radio('研究模块',['AI 研究','本地研究'],horizontal=True,key='workspace_mode',label_visibility='collapsed',
             on_change=lambda: st.session_state.update(workspace_input_error=''))
    kind='local' if st.session_state.workspace_mode=='本地研究' else 'ai'
    p=current_project(kind)
    if p:
        st.button('开始新的研究',on_click=new_research,args=(kind,))
        if p.get('research_case'):
            from case_ui import render_case
            render_case(p)
        else: result_view(p)
    elif kind=='local': local_input()
    else: public_input()
    if st.session_state.workspace_input_error: st.error(st.session_state.workspace_input_error)
    with st.sidebar:
        st.subheader('本次会话的研究')
        for item in reversed(list(st.session_state.workspace_projects.values())):
            if item['workspace_kind']!=kind: continue
            if st.button(item['question'][:40],key='history_'+item['id'],use_container_width=True):
                st.session_state.workspace_active[kind]=item['id']; st.rerun()
        st.caption('重要报告请及时下载。刷新、断连或服务重启可能清空本次会话。')
