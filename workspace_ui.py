"""One session project registry for public questions, uploads and archives."""
import hashlib
import re
from decimal import Decimal
from html import escape
from uuid import uuid4

import streamlit as st

from research_workspace import (ACTIVE, new_workspace_project, start_research, resume_research,
                                pause_research, confirm_research_entity,
                                stop_research, revoke_materials, workspace_report, current_or_retained_report)
from research_brief import LABELS, choose, pending, study_for
from research_tasks import TASKS
from background_jobs import JOBS, prepare_job
from joint_trace_ui import loop_usage, ordered_calls
from visitor_store import ConflictError, StoreError

from project_library import MODES, VIEWS
from visitor_session import check_access, checkpoint, clear_controls, deadline, prepare_session, visitor_bar

LOCAL_QUESTION = '分析上传资料，给出关键发现、证据、风险与建议。'


def init_workspace():
    defaults = {'workspace_projects': {}, 'workspace_active': {'ai': None, 'local': None},
                'workspace_visitor': uuid4().hex, 'workspace_mode': MODES['ai'],
                'upload_generation': 0, 'workspace_input_error': '',
                'question_drafts': {}, 'project_views': {}, 'project_notes': {}, 'note_drafts': {}, 'analyst_entries': {}}
    for key, value in defaults.items():
        st.session_state.setdefault(key, value)
    if pid := st.session_state.pop('project_to_open', None):
        _open_project(pid)
    # Widget state disappears when a view unmounts. Retain drafts and navigation
    # separately, also keeping private notes outside the worker's project snapshot.
    for key, value in st.session_state.pop('set_widgets', {}).items():
        st.session_state[key] = value


def current_project(kind):
    return st.session_state.workspace_projects.get(st.session_state.workspace_active[kind])


def save_project(p):
    st.session_state.workspace_projects[p['id']] = p
    st.session_state.workspace_active[p['workspace_kind']] = p['id']


def _switch_mode():
    st.session_state.workspace_input_error = ''


def _open_project(pid):
    project = st.session_state.workspace_projects[pid]
    st.session_state.workspace_mode = MODES[project['workspace_kind']]
    st.session_state.workspace_active[project['workspace_kind']] = pid
    _switch_mode()


def new_research(kind):
    st.session_state.workspace_active[kind] = None
    _switch_mode()


def _clear_upload():
    for key in ('local_parse_cache', 'local_draft', 'local_consent'):
        st.session_state.pop(key, None)
    st.session_state.upload_generation += 1


def _files_changed():
    # An explicit removal empties the draft. A temporarily hidden uploader
    # returning empty when the user comes back must not erase parsed files.
    if not st.session_state.get('local_files_' + str(st.session_state.upload_generation)):
        _clear_upload()
    else:
        st.session_state.local_consent = False


def _read_materials(files):
    from local_materials import parse_material
    if len(files) > 5:
        raise ValueError('每次最多上传 5 份资料。')
    entries = [(f.name, f.getvalue()) for f in files]
    signature = tuple((name, hashlib.sha256(data).hexdigest()) for name, data in entries)
    if signature != st.session_state.get('local_parse_cache'):
        materials = [parse_material(data, name) for name, data in entries]
        draft = new_workspace_project('local', LOCAL_QUESTION, materials)
        for name, data in entries:
            if name.lower().endswith(('.csv', '.xlsx')):
                draft['upload'] = {'name': name, 'data': data}
                break
        st.session_state.local_parse_cache = signature
        st.session_state.local_consent = False
        st.session_state.local_draft = draft
    return st.session_state.local_draft['materials']


def _remember_question(kind):
    if kind + '_question' not in st.session_state or 'question_drafts' not in st.session_state:
        return
    st.session_state.question_drafts[kind] = st.session_state[kind + '_question']
    st.session_state.workspace_input_error = ''


def _question(kind, label, placeholder):
    key = kind + '_question'
    st.session_state.setdefault(key, st.session_state.question_drafts.get(kind, ''))
    return st.text_area(label, key=key, height=126 if kind == 'ai' else 94,
                        placeholder=placeholder, on_change=_remember_question, args=(kind,)).strip()


def begin(kind, question, *, p=None, consent=False, submit=True):
    """Create exactly one project even when the external service is unavailable."""
    if not question:
        st.session_state.workspace_input_error = '请先输入研究问题。'
        return
    p = p or new_workspace_project(kind, question)
    p.update(question=question, submitted_question=question, material_consent=bool(submit and consent))
    save_project(p)
    st.session_state.workspace_input_error = ''
    st.session_state.question_drafts.pop(kind, None)
    if kind == 'local':
        # Detach the saved project before any further file selection.
        st.session_state.pop('local_draft', None)
        st.session_state.pop('local_parse_cache', None)
        st.session_state.upload_generation += 1
    if submit:
        start_research(p, question, consent=consent)
    st.rerun()


def _quick_lookup(question):
    """Offer an explicit, bounded action only for dated national or ticker queries."""
    import re
    from public_library import comparison_terms, search_defaults
    from datetime import datetime
    from zoneinfo import ZoneInfo

    years = set(re.findall(r'(?<!\d)((?:19|20)\d{2})(?!\d)', question))
    if len(years) != 1:
        return None
    p = new_workspace_project('ai', question)
    if pending(study_for(p, question)['scope']):
        return None
    kind, term, year = search_defaults(p)
    if not 1990 <= year < datetime.now(ZoneInfo('Asia/Shanghai')).year or str(year) not in years:
        return None
    if kind == 'stats' and re.search(r'全国|中国|国内', question) and re.fullmatch(r'[\u3400-\u9fff]{2,28}', term):
        return (kind, (term,), year)
    pair = comparison_terms(p)
    if pair and all(re.fullmatch(r'[0-9]{6}', t) and t in question for t in pair):
        return (kind, pair, year)
    if (kind == 'reports' and re.fullmatch(r'[0-9]{6}', term)
            and re.findall(r'(?<!\d)[0-9]{6}(?!\d)', question) == [term]
            and len(study_for(p, question)['scope']['subjects']) == 1):
        return (kind, (term,), year)
    return None


def _research_from_originals(question, request, *, analyse):
    from public_library import collect, collect_comparison
    from providers import ServiceError
    kind, terms, year = request
    p = new_workspace_project('ai', question)
    save_project(p)
    checkpoint()
    visitor = st.session_state.workspace_visitor
    try:
        with st.spinner('正在读取官方原文并核对指标…'):
            events = (collect_comparison(p, visitor, year) if len(terms) == 2 else
                      [collect(p, visitor, kind, terms[0], year)])
        if not all(e.get('result') for e in events):
            problem = next((e.get('error') for e in events if e.get('error')), '原文未收齐。')
            p['workspace_error'] = problem + ' 请在资料库核对检索记录并补查，尚未提交模型。'
    except ServiceError:
        p['workspace_error'] = '未能完成官方检索。请在资料库核对检索条件，尚未提交模型。'
    if p.get('workspace_error'):
        st.session_state.question_drafts.pop('ai', None)
        checkpoint()
        st.rerun()
    begin('ai', question, p=p, submit=analyse)


def _download_review():
    from joint_runtime import settings
    import joint_refresh
    if not (settings() or {}).get('auto_review'):
        return
    with st.expander('从已下载的报告继续研究'):
        st.caption('单家上市公司年度报告。新项目只接续你确认的摘要，不继承历史核验与投票。')
        md = st.file_uploader('上版联合研究报告（Markdown）', type=['md'], key='archive_markdown')
        if not md:
            return
        try:
            blob = md.getvalue()
            history = joint_refresh.archive_summary(blob)
        except ValueError as exc:
            st.warning(str(exc))
            return
        st.caption(history['target'] + f" · 导入第 {history['base_version']} 版 · 以下摘要只作背景")
        st.code(history['context'], language=None)
        key = 'archive_' + history['archive_sha256']
        extra = st.file_uploader('上传补充资料（TXT）', type=['txt'], key=key+'_extra')
        if not extra:
            return
        if not 0 < extra.size <= 65536:
            st.warning('请上传不超过 64 KB 的非空文本。')
            return
        try:
            text = extra.getvalue().decode('utf-8-sig').replace('\r\n','\n')
        except UnicodeError:
            st.warning('请用 UTF-8 编码保存补充资料。')
            return
        key += hashlib.sha256(text.encode()).hexdigest()
        st.code(text, language=None)
        selection = st.text_area('本轮交给六席的连续选段', max_chars=540, key=key+'_selection').strip()
        question = st.text_area('补查问题', value=history['target']+'，结合选段复核上版建议，哪些条件会改变判断？',
                                key=key+'_question', max_chars=800).strip()
        if not selection or not question:
            return
        if selection not in text:
            st.warning('请从上方原文中选取连续的一段。')
            return
        from joint_engine import digest
        st.caption('重新查公开原文，主笔修订一次，六席各复审一次。只发送上方摘要、所选片段和问题，选段随报告保存。')
        grant = st.checkbox('允许六家云端模型仅本轮使用以上摘要和选段', key=key+digest([selection, question]))
        from joint_runtime import capacity_message
        blocked = capacity_message(refresh=True)
        if blocked:
            st.info(blocked)
        if st.button('补查并复审上版报告', key=key+'_go', disabled=not grant or bool(blocked)):
            try:
                p = joint_refresh.from_download(blob, question, text, selection, consent=grant)
            except ValueError as exc:
                st.warning(str(exc))
                return
            save_project(p)
            st.session_state.workspace_input_error = ''
            checkpoint()
            st.rerun()


def public_input():
    ready, on_device = _inference_notice(public=True)
    question = _question('ai', '你想研究什么？', '例如，2025 年全国快递行业的快递业务量和同比增速是多少？')
    from joint_runtime import settings, capacity_message
    joint = settings()
    blocked = capacity_message() if joint else ''
    if joint and joint.get('joint_route') == 'cloud':
        from joint_provider import load_config
        config = load_config()
        if getattr(config, 'public_lifetime', False):
            if getattr(config, 'evidence_loop', False) is True:
                st.caption('公开首研计划 31 次基础请求。按需补查选读和再讨论，合计最多 43 次。'
                           '每轮模型费上限 0.075 美元，按实际回执结算。可用额度不足时停止并保留进度。')
            st.caption('每位访客每天可发起 2 次完整研究，含重新研究。首次发送模型请求即计一次，即使未生成报告。'
                       '同一范围的短复审单独计费，不占完整研究次数。北京时间零点重置次数，平台总额度用完即停。')
    if blocked:
        st.info(blocked)
    with st.container(horizontal=True, vertical_alignment='center', key='ai_actions'):
        lookup = None if joint else _quick_lookup(question)
        if lookup:
            kind, terms, year = lookup
            action = ('向巨潮资讯提交证券代码和披露时间范围' if kind == 'reports'
                      else '读取官方统计公报，在服务器匹配指标')
            st.caption(f'{year} 年 · {"、".join(terms)}。{action}。')
        elif joint:
            st.caption('可输入企业名称、证券代码、行业或具体问题。研究中可随时进入专家会议补充资料。')
        else:
            st.caption('想先查年报或官方统计，可选「仅创建项目」后进入资料库。')
        if st.button('仅创建项目', key='ai_save'):
            begin('ai', question, submit=False)
        if lookup and st.button('查原文并开始研究' if ready else '查原文并复算', key='ai_sources',
                                type='primary', icon=':material/search:'):
            _research_from_originals(question, lookup, analyse=ready)
        if (ready or not lookup) and st.button('仅用本机模型' if lookup and on_device else '开始研究', key='ai_start',
                     disabled=not ready or bool(blocked), type='secondary' if lookup else 'primary', icon=':material/arrow_forward:'):
            begin('ai', question)


def material_preview(materials):
    for m in materials:
        st.text(m['name'])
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
                if rows: st.dataframe(rows,hide_index=True,width='stretch')
                st.caption('以上为程序统计，单位与业务口径以原始资料为准。')
            else:
                st.caption('已提取 '+str(summary.get('characters',len(m['text'])))+' 个字符'+
                           (' · '+str(summary['pages'])+' 页' if 'pages' in summary else ''))
            for warning in m.get('warnings',[]): st.warning(warning)
            st.text(m['text'][:2500])


def data_tools(p):
    with st.expander('数据工具：财务指标与经营测算', expanded=bool(p.get('financial') or p.get('scenario'))):
        from ui import financial_page,scenario_page
        key = 'tools_' + p['id']
        st.session_state.setdefault(key, p.get('active_tool', '财务指标'))
        choice = st.radio('数据工具', ['财务指标','经营测算'], horizontal=True, key=key)
        p['active_tool'] = choice
        if choice=='财务指标':
            p['show_upload']=True
            company=st.text_input('数据所属企业（用于核对表格企业字段）',value=p['company'],key='company_'+p['id'])
            if company.strip(): p['company']=company.strip()
            financial_page(p,embedded=True)
        else: scenario_page(p,embedded=True)


def _inference_notice(*, public=False):
    if public:
        from joint_runtime import settings
        if cfg:=settings():
            source='六个本机模型' if cfg['joint_route']=='local' else '六家云端模型，问题将发往外部服务'
            if cfg.get('opinion_protocol') == 1:
                from joint_provider import load_config
                if cfg['joint_route'] == 'cloud' and getattr(load_config(), 'public_lifetime', False):
                    st.caption(source+'。各席独立检索、选择原文并决定是否补查，再交换意见。请勿输入敏感信息。')
                else:
                    st.caption(source+' · 模型拟定检索词，系统查找原文，六席分析和讨论。请勿输入敏感信息。')
                st.caption('系统联网查找年报、行业统计和公开报道，核对研究对象、期间和正文。'
                           '公开来源覆盖有限，未取得可核对原文时会说明原因。')
            else:
                st.caption(source+' · 自动检索公开资料、讨论并会签。问题中请勿包含敏感信息。')
            return True, False
    from auto_service import inference_options
    ready, on_device = inference_options('public' if public else 'local')
    if not ready:
        st.caption('在线 AI 暂不可用。输入年份和全国统计指标或股票代码，仍可实时查原文、复算和下载。'
                   if public else '在线 AI 暂不可用。上传后点「仅创建项目」，可核对表格、测算和下载。')
    elif on_device:
        notice = ('本机 AI · 默认不联网。可在资料库单独检索公开原文。' if public
                  else '本机 AI · 不联网检索，资料仅在这台服务器上处理。')
        st.caption(notice)
    else:
        from auto_service import get_service_status
        state = get_service_status('public' if public else 'local')
        cfg = state['public_config']
        if state['available'] and cfg.get('public_free_v3') is True and cfg.get('free_only') is True:
            if public:
                details = ('可检索公开资料，请勿输入敏感信息。' if cfg['search_authorized']
                           else '可查官方原文。未开启通用搜索，缺少原文时仅提供研究建议。')
            else:
                details = '经你同意后，必要的文字和统计结果可能发送给外部模型。请勿上传敏感资料。'
            from site_inference import warmup
            status = warmup()
            notice = {'preparing': '站内短答准备中。', 'ready': '站内短答已就绪。',
                      'unavailable': '站内短答暂不可用。'}.get(status, '')
            st.caption('在线 AI · 仅限免费模型　' + notice + details)
    return ready, on_device


def local_input():
    ready, _ = _inference_notice()
    files = st.file_uploader('上传研究资料', type=['csv','xlsx','txt','md','pdf','docx'],
        accept_multiple_files=True, key='local_files_' + str(st.session_state.upload_generation),
        on_change=_files_changed, help='每次最多 5 份，每份最多 10 MB。PDF 需要可提取文字。')
    try:
        if files:
            _read_materials(files)
    except ValueError as exc:
        # Never submit the previous valid upload after a failed replacement.
        st.session_state.pop('local_parse_cache', None)
        st.session_state.pop('local_draft', None)
        st.session_state.local_consent = False
        st.error(str(exc))
    draft = st.session_state.get('local_draft')
    if draft:
        if not files:
            st.caption('已保留上次选择的资料。重新上传将替换这些文件。')
            st.button('清除已选资料', on_click=_clear_upload)
        material_preview(draft['materials'])
    question = _question('local', '你希望从资料中了解什么？', '可选，留空将分析关键发现、证据与风险。')
    st.caption('文件在应用服务器解析。建项后加密保存解析内容和用于测算的首份表格。只有授权并开始分析后，AI 才会收到必要的文字与统计结果。')
    consent = st.checkbox('允许 AI 分析本次上传资料的必要内容', key='local_consent', disabled=not draft or not ready)
    with st.container(horizontal=True, horizontal_alignment='right', key='local_actions'):
        if st.button('仅创建项目', key='local_save', disabled=not draft):
            begin('local', question or LOCAL_QUESTION, p=draft, submit=False)
        if st.button('开始分析', key='local_start', type='primary', icon=':material/arrow_forward:',
                     disabled=not ready or not draft or not consent):
            begin('local', question or LOCAL_QUESTION, p=draft, consent=consent)
    if draft:
        data_tools(draft)


def _sync_job(p, library, action=None):
    try:
        return JOBS.sync(p, library, action=action)
    except (StoreError, ValueError):
        st.warning('暂时无法核对后台进度。请刷新后查看，系统不会自动重发请求。')
        st.stop()


def _prepare_background(p):
    """Commit a new dispatch before launch. A reader can only attach to it."""
    state = st.session_state
    library = state.get('_library')
    if not library:
        return
    if pid := state.pop('_withdraw_job', None):
        target = state.workspace_projects[pid]
        try:
            JOBS.detach(target, library)
        except StoreError:
            state['_withdraw_job'] = pid
            checkpoint()
            st.warning('已停止当前任务，暂时无法清除旧进度。请刷新后确认。')
            st.stop()
    if p and (p.get('run') or {}).get('ballot_continuation'):
        from joint_ballot_resume import restore_unclaimed
        try:
            if restore_unclaimed(p, library):
                return
        except (ValueError, StoreError):
            st.warning('暂时无法核对原任务，未发出新的请求。')
            st.stop()
    if not p or (p.get('run') or {}).get('status') != 'running':
        return
    if not prepare_job(p):
        _sync_job(p, library)
        return
    checkpoint()
    if state.get('_save_error'):
        pause_research(p)
        p['workspace_error'] = '进度还无法保存，后台未发送请求。'
        return
    try:
        JOBS.submit(p, library)
    except ConflictError:
        st.warning('工作区已变化，请刷新后查看最新进度。')
        st.stop()
    except (StoreError, ValueError):
        pause_research(p)
        p['workspace_error'] = '后台暂时无法保存进度，请稍后继续。'


_STEP_LABELS = {
    'plan': '制定研究计划', 'clarify': '核对研究对象', 'replan': '调整研究计划',
    'search': '检索公开资料', 'read': '读取原文', 'extract': '核对数据',
    'calculate': '计算财务指标', 'simulate': '测算经营结果', 'compare': '对比测算结果',
    'complete_task': '核对任务结果', 'report': '整理研究报告',
}


def render_running(p):
    run = p.get('run') or {}
    if run.get('status') == 'paused' and run.get('resume_policy'):
        with st.container(border=True):
            st.markdown(f"**研究已暂停**　已保存 {run.get('steps_saved', 0)} 个步骤")
            if (run.get('joint') or {}).get('route') == 'cloud' and re.fullmatch(
                    r'[0-9a-f]{12}', str(run.get('id', ''))):
                st.caption('研究编号 ' + run['id'])
            if p.get('workspace_error'):
                st.warning(p['workspace_error'])
            else:
                st.caption('继续时沿用原问题、已完成的计算与原有额度。')
            left, right = st.columns(2)
            if left.button('继续研究', key='continue_' + run['id'], type='primary', width='stretch'):
                resume_research(p)
                st.rerun()
            if right.button('结束本次任务', key='end_' + run['id'], width='stretch'):
                stop_research(p)
                if run.get('joint'):
                    from joint_runtime import discard
                    discard(run, st.session_state.workspace_visitor)
                p['workspace_error'] = ''
                st.rerun()
    if run.get('status') != 'running':
        return

    @st.fragment(run_every=1)
    def tick():
        check_access()
        run=p['run']
        if run.get('status')!='running': st.rerun(scope='app')
        progress=run.get('request_progress') or {}
        library = st.session_state.get('_library')
        stage = progress.get('stage') or run.get('stage') or '规划与分析'
        stage = _STEP_LABELS.get(stage, stage)
        title = '后台研究中' if library else '研究进行中'
        if run.get('joint'):
            from joint_ui import progress as joint_progress
            joint_progress(run)
        else:
            st.info(f"{title} · {stage}　已完成 {run.get('steps_saved', 0)} 个步骤")
        if run.get('panel_requested'):
            from panel_ui import progress_panel
            progress_panel(run)
        left, right = st.columns(2)
        pause = left.button('暂停研究', key='pause_' + run['id'], width='stretch') if library else False
        stop = right.button('停止研究', key='stop_'+run['id'], width='stretch')
        if library:
            action = 'pause' if pause else 'stop' if stop else None
            if _sync_job(p, library, action):
                checkpoint()
                st.rerun(scope='app')
        elif stop:
            stop_research(p)
            TASKS.abandon(p,st.session_state.workspace_visitor)
            st.rerun(scope='app')
        else:
            TASKS.poll(p,st.session_state.workspace_visitor)
        if p['run'].get('status')!='running':
            checkpoint()
            st.rerun(scope='app')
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
    if (selected["run"].get("joint") or {}).get("line_recount"):
        stamp=(*stamp, "cited1")
    if (selected["run"].get("joint") or {}).get("receipt_reread"):
        stamp=(*stamp, "receipt1")
    if reviews:=selected['run'].get('reviews'):
        stamp=(*stamp,reviews[-1]['digest'])
    report_downloads(p,report,stamp)


def report_downloads(p,report,stamp,*,archive=False,council=False):
    from deliver_ui import dashboard, _toolbar
    import deliver_document
    if council:
        from deliver_ui import exports_for_round
        import review_board
        return exports_for_round(p,review_board.current(p))
    if archive:
        return _toolbar(p,deliver_document.archive(report),slot='replay',stamp=stamp)
    current=current_or_retained_report(p)
    doc=deliver_document.analysis(p,report,current)
    joint=bool(current['run'].get('joint'))
    dashboard(p,doc,stamp=stamp,meeting=not joint and not current['retained'] and not bool(p.get('research_case')),
              slot='joint' if joint else 'report')


def _commit_scope(pid, token, scope):
    # Apply before Streamlit renders the next page, including the dispatch
    # checkpoint. A stale selection must never start another turn.
    p = st.session_state.workspace_projects.get(pid)
    if not p or (p.get('run') or {}).get('id', pid) != token:
        return
    if scope.get('requires_pair'):
        choice = tuple(st.session_state.get(k + token, '') for k in ('left_', 'right_'))
    else:
        choice = st.session_state.get('entity_' + token)
    if p.get('run'):
        confirm_research_entity(p, choice)
    else:
        try:
            p['draft_scope'] = choose(scope, choice)
            p['workspace_error'] = ''
        except ValueError as exc:
            p['workspace_error'] = str(exc)


def _scope_choice(p, study):
    """The same gate is mounted from the report and the discussion view."""
    run = p.get('run') or {}
    scope = study.get('scope', {})
    token = run.get('id', p['id'])
    st.subheader('确认研究范围')
    st.caption(scope.get('boundary') if pending(scope) else '同名对象可能对应不同报表，请选定一个研究对象。')
    if scope.get('requires_pair'):
        names = scope.get('subjects', [])
        left, right = st.columns(2)
        choice = (left.text_input('第一家企业', names[0] if names else '', max_chars=80, key='left_'+token),
                  right.text_input('第二家企业', max_chars=80, key='right_'+token))
        ready = all(x.strip() for x in choice)
    else:
        candidates = run.get('entity_choices') or [x['label'] for x in scope.get('options', [])]
        choice = st.selectbox('请选择研究对象', candidates, index=None, placeholder='选择本轮研究对象',
                              key='entity_' + token)
        ready = bool(choice)
    if run and not run['metrics'].get('model_calls'):
        st.caption('确认后会自动继续本轮研究。尚未调用模型。')
    st.button('确认研究对象', type='primary', disabled=not ready, key='choose_'+token,
              on_click=_commit_scope, args=(p['id'], token, scope))


def _study_panel(study, *, expanded=False):
    """A proposal is visible before a response and separate from any completed work."""
    scope, plan = study['scope'], study['brief']
    detail = [plan['focus'], '期间' + ('未指定' if plan['period'] == '未指定' else ' ' + plan['period'])]
    detail += [plan[k] for k in ('region', 'business', 'unit') if plan.get(k) and plan[k] not in scope['label']]
    parts = ['<div class="sl-brief"><div class="sl-brief-title">',
             f'<span>{LABELS[scope["kind"]]}</span><strong>{escape(scope["label"])}</strong>',
             '</div><div class="sl-brief-meta">' + escape('　·　'.join(detail)) + '</div>',
             '<p>' + escape(scope['boundary']) + '</p></div>']
    st.html(''.join(parts))
    # Reserve the position, but only mount trial inputs once follow-up actions
    # have settled. A new turn must never submit the old assumptions.
    methods = st.container() if study.get('advice') else None
    with st.expander(f"研究计划 · {len(plan['tasks'])} 项", expanded=expanded):
        st.caption('系统根据本轮问题整理的核对清单。所列资料有待查证，已取得的证据请查看研究结果。')
        items = []
        for n, task in enumerate(plan['tasks'], 1):
            rows = ''.join(f'<dt>{caption}</dt><dd>{escape(task[key])}</dd>'
                           for caption, key in [('所需资料', 'evidence'), ('方法与口径', 'method'), ('完成条件', 'done_when')])
            items.append(f'<li><span>{n:02d}</span><div><strong>{escape(task["title"])}</strong>'
                         f'<p>{escape(task["question"])}</p><dl>{rows}</dl></div></li>')
        st.html('<ol class="sl-tasks">' + ''.join(items) + '</ol>')
    return methods


def _source_gap_notice(run):
    """Explain a stopped lookup from this run alone, without checking or changing live quota."""
    joint = run.get('joint') or {}
    autonomous = joint.get('autonomous') == 1
    if (joint.get('route') != 'cloud' or run.get('status') != 'failed'
            or (run.get('stage') != '缺少证据'
                and not (autonomous and run.get('stage') == '未取得可核对原文'))):
        return ''
    records = ordered_calls(joint)
    calls = max(len(records), run.get('metrics', {}).get('model_calls', 0),
                (run.get('request_progress') or {}).get('model_calls', 0))
    if calls:
        usage, _, _ = _joint_usage(records)
        purpose = '用于检索和选读' if autonomous and joint.get('read_calls') else '生成检索词'
        if autonomous and any(c.get('phase') in ('分析', '讨论') for c in records):
            purpose = ''
        detail = (f'本轮已发出 {calls} 次模型请求{purpose}，已占用 1 次完整研究名额。'
                  f'{_cost_label(usage, calls)}。')
        retry = '再占用'
    elif run.get('async_request_outcome_unknown') or joint.get('search_log'):
        detail = '本轮请求与费用待核对，请先查看「研究记录与调用详情」。'
        retry = '占用'
    else:
        detail = '预检未调用模型，未产生模型费用，也未占用完整研究名额。'
        retry = '占用'
    why = {
        'scope': '未识别出可安全检索的公开主体，请用企业简称、证券代码或行业名称并注明年份。',
        'background': '只取得背景摘要，缺少可核对的原文。',
        'quota': '公开资料读取次数已达限制，稍后再试。',
        'period': '当前年度的完整年报还不在可查范围内，近期交易也可能需要单独的公告。',
        'unavailable': '部分公开来源暂时无法读取，不能据此判断企业没有披露。',
        'coverage': '在可读取的公开来源中，未找到与该对象及期间匹配的原文。',
    }.get(joint.get('source_probe_issue'), '')
    if lookup := joint.get('public_lookup'):
        why += f'预检记录 · {lookup}。'
    summary = ('可核对的相关报道不足两篇，暂时无法交叉核验。'
               if joint.get('source_probe_issue') == 'limited_articles' else '未取得可读的公开资料，')
    outcome = ('本轮已停止，未生成报告。可在「研究记录与调用详情」核对各席的检索和选读。'
               if autonomous else '本轮已停止，未进入分析、讨论和会签。')
    return (summary + outcome + why + detail
            + '\n\n请先核对研究对象和时间范围，或到「专家会议 → 上传与补充资料」选择并授权相关原文。上传材料可供分析，但不能代替独立核验的公开原文。'
            f'「重试研究」或「带上资料重新研究」一旦发出模型请求，将{retry} 1 次完整研究名额并按实际调用计费。')


def result_view(p):
    local = p['workspace_kind'] == 'local'
    run = p.get('run') or {}
    if p.get('submitted_question') and p['submitted_question'] != p['question']:
        st.text('本轮追问　' + p['submitted_question'])
    running=run.get('status') in ACTIVE
    if p.get('council') and not run.get('joint'):
        from council_ui import report_updates
        report_updates(p)
    methods = None
    study = run.get('study') if run else study_for(p, p['question'])
    waiting = run.get('status') == 'needs_clarification' or bool(not run and pending(study['scope']))
    if waiting:
        _scope_choice(p, study or {})
    elif study and 'brief' in study:
        methods = _study_panel(study, expanded=not study.get('advice') and (not run or running))
    source_gap = _source_gap_notice(run)
    if source_gap:
        st.warning(source_gap)
    selected=current_or_retained_report(p)
    if selected:
        shown=selected['run']
        display_project = p
        if shown is run and shown.get('joint'):
            from joint_publication import review_view
            shown = review_view(run)
            if shown is not run:
                display_project = dict(p, run=shown)
                st.caption('已按原始回执自动复核票型。原稿和回复未改动，计票差异见报告。')
        cited = [s for s in shown.get('sources', []) if s.get('official_excerpt')]
        if cited:
            st.caption(f'本轮提供了 {len(cited)} 份官方原文摘录，分析判断仍需复核。')
        elif shown.get('offline_inference'):
            st.caption('本机 AI 分析 · 本轮未联网检索，请复核关键事实与数值。' if local else
                       '本机 AI 研究建议 · 未联网检索，企业公告和行业数据仍待核实。')
        elif shown.get('public_free_qa'):
            st.caption('在线 AI 研究建议 · 本轮未取得可引用的官方原文，事实和数据仍待核实。')
        if shown.get('table_check'):
            st.text('程序核对 · ' + shown['table_check']['text'])
        if selected['retained']:
            st.info('以下保留此前成功报告，本次追问尚未生成新报告。')
            st.caption('此前研究问题：'+selected['question'])
        if shown.get('joint'):
            from joint_ui import delivery, status
            from joint_engine import signed
            if not delivery(shown):
                (st.success if signed(shown) else st.warning)(status(shown)+' · 详见「专家会议」中的逐席投票与引用。')
        elif shown.get('status') not in ('completed','complete'):
            st.warning('以下为有来源支持的部分结果，尚未完成全部研究；缺口已列在报告中。')
        if shown.get('data_stale'): st.warning('数据或经营假设已变化，下面的 AI 判断基于之前的数据；请继续追问以更新分析。')
        from audit_ui import show
        summary=st.container()
        if shown.get('panel'):
            from panel_ui import completed_panel
            if not completed_panel(shown):
                return
            from challenge_ui import review_section
            if not review_section(p,shown,readonly=selected['retained'] or running):
                return
        elif not shown.get('joint'):
            if brief := shown.get('verified_brief'):
                st.subheader('独立复算')
                st.text(brief['detail'])
                st.subheader('AI 核查建议')
            show(shown.get('evidence_audit', []), shown['id'], shown['report'])
        if shown.get('tool_exhibits'):
            st.caption('点击计算结果或字段，核对原值、出处与计算过程。')
            for exhibit in shown['tool_exhibits']:
                with st.expander(exhibit['label']):
                    for line in exhibit['text'].splitlines():
                        if line.startswith('https://'):
                            st.link_button('打开字段来源', line)
                        else:
                            st.text(line)
        if cited:
            from public_library_ui import original_card
            with st.expander('对照本轮原文与位置', expanded=True):
                for source in cited:
                    original_card(source)
        with summary:
            downloads(display_project)
    elif not run and not waiting:
        saved = bool(st.session_state.get('_library') and not st.session_state.get('_save_error'))
        if local:
            st.subheader(('已保存 ' if saved else '当前项目 · ') + str(len(p['materials'])) + ' 份资料')
            st.caption('可以在资料库核对文件，或使用下方数据工具进行测算。')
        else:
            st.subheader('问题已保存' if saved else '已创建临时项目')
            if not p.get('public_library', {}).get('items'):
                st.caption('可先在「资料库」检索年报或官方统计，再开始研究。')
    elif not source_gap and not running and run.get('status') not in ('needs_clarification', 'paused'):
        st.warning('本次研究尚未生成报告。资料与问题已保留。')
    if not running and run.get('error') and (run.get('joint') or {}).get('refresh'):
        st.warning(run['error'])
    if not selected and not waiting and not running and study:
        from audit_trail import for_project
        from audit_ui import show
        rows = (run.get('evidence_audit') or for_project(
            p, study, p.get('submitted_question') or p['question']))
        if rows:
            from deliver_document import evidence_sheet
            from deliver_ui import dashboard
            if not local and not run and len(rows) == 1 and not rows[0].get('growth'):
                from stat_search import postal_reference
                row = rows[0]
                ref = postal_reference(row['metric'], int(row['year'][:4]))
                if ref and row['url'].startswith('https://www.stats.gov.cn/'):
                    st.caption('本次采用国家统计局的披露精度。未读到行业公报的同比，可另行核对下列原文。')
                    st.link_button('另行核对国家邮政局年度公报', ref['url'])
            dashboard(p,evidence_sheet(p,rows),slot='proof')
            show(rows, p['id'])
        elif local and any(m.get('kind') in ('csv','xlsx') for m in p.get('materials', [])):
            st.caption('未识别出可定位的财务数字。请核对首张工作表的期间、指标列和预览是否完整。')
    if not local and not waiting and not running and study and p.get('public_library'):
        from public_library import matching_originals
        count = len(matching_originals(p, study, p.get('submitted_question') or p['question']))
        if count:
            st.caption(f'资料库中有 {count} 份原文与当前研究范围匹配。新问题会重新匹配。')
    if p.get('workspace_error') and not (run.get('status') == 'paused' and run.get('resume_policy')):
        st.error(p['workspace_error'])
    if run.get('async_request_outcome_unknown') and run.get('status') != 'paused':
        st.caption('上游请求可能仍在执行。迟到结果不会覆盖当前研究，也不会自动重试。')
    if run.get('error'):
        with st.expander('查看本次研究状态'):
            st.write(run['error'])
            if run.get('error_code'): st.caption('错误类型：'+run['error_code'])
            if run.get('error_http_status'): st.caption('服务响应状态：'+str(run['error_http_status']))
            request_id=(run.get('last_model_response') or {}).get('request_id')
            if request_id: st.caption('服务请求编号：'+request_id)
    if run.get('panel') and not running and run['status'] != 'completed':
        from panel_ui import progress_panel
        progress_panel(run)
    material_permission(p)
    if not waiting:
        _launch(p, running)
        if not running and run.get('status') != 'paused' and not p.get('research_case') and not run.get('joint'):
            from panel_ui import launch_panel
            launch_panel(p)
    if run:
        _followup(p, running)
    if local and not running:
        data_tools(p)
    if methods is not None:
        from method_ui import render
        with methods:
            render(p, study)


_ATTEMPT_LABELS = {
    'http_429': '上游限流（429）', 'http_502': '上游网关错误（502）',
    'http_503': '上游服务暂不可用（503）', 'http_504': '上游网关等待超时（504）',
    'site_worker_failed': '站内推理进程未完成',
    'site_unavailable': '站内短答暂时不可用', 'site_busy': '站内模型正忙',
    'free_models_unavailable': '外部免费模型暂不可用',
    'rate_limited': '限流', 'response': '已收到响应', 'success': '已收到响应',
    'model_unavailable': '模型不可用', 'upstream_unavailable': '服务暂不可用',
    'platform_rate_limited': '共享额度受限', 'free_quota_exhausted': '免费额度用尽',
    'timeout': '超时', 'network_error': '连接失败', 'authentication_failed': '服务认证失败',
    'request_deadline_exceeded': '等待超时，上游结果未知', 'background_timeout': '后台等待超时',
    'free_rate_limit': '今日额度或短时频率达到上限', 'free_request_limit': '本轮调用达到上限',
    'usage_cost_limit': '本轮或今日剩余预算不足', 'usage_unavailable': '暂时无法核对额度',
    'usage_invalid': '额度设置或调用记录无效', 'usage_cost_anomaly': '费用回执异常，已暂停调用',
    'usage_blocked': '费用异常，服务已暂停', 'free_cost_anomaly': '免费服务费用异常，已暂停调用',
    'showcase_cost_anomaly': '限时服务费用异常，已暂停调用', 'input_limit': '资料过长，请缩小范围',
    'local_busy': '本机正在处理其他研究', 'local_runtime_error': '本机推理未能完成',
    'table_check_failed': '解读未通过表格项目核对',
    'scope_check_failed': '回答含未获资料支持的表述，已拦截。请补充资料或收窄问题。',
    'service_changed': '研究服务已更改', 'service_unavailable': '研究服务暂不可用',
    'response_invalid': '未能核对模型响应', 'response_truncated': '模型输出被截断',
    'output_truncated': '模型输出被截断', 'action_invalid': '回答格式不符合要求',
    'case_citation_invalid': '回答未通过档案引用检查', 'empty_response': '模型未返回有效内容',
}


def _usd(value):
    # Keep sub-cent receipts legible without displaying floating-point noise.
    return format(Decimal(format(value, '.12g')), 'f') + ' 美元'


def _cost_label(metrics, calls):
    receipts = metrics.get('cost_reported_calls', metrics.get('cost_reported_responses', 0))
    if not calls:
        return '尚无模型请求'
    if not receipts:
        return '费用未知，未收到费用回执'
    total = _usd(metrics['actual_reported_usd'])
    if receipts < calls:
        return f'已知费用 {total}，另有 {calls - receipts} 次费用未知'
    return '模型费用 ' + total


def _joint_usage(records, *, autonomous=False):
    """Project per-call receipts without changing the study or its spending ledger."""
    from providers import diagnostic_id
    from reporting import public_text

    complete = incomplete = receipts = tokens = 0
    total = Decimal(0)
    seen, names, details = set(), [], []
    for i, row in enumerate(records, 1):
        code = row.get('code')
        ref = row.get('response_id_hash')
        duplicate = code == 'duplicate' or bool(ref and ref in seen)
        if ref:
            seen.add(ref)
        name = diagnostic_id(row.get('actual'))
        if name and name != 'openrouter/free' and name not in names:
            names.append(name)
        if duplicate:
            outcome = '回执重复，待核对'
        elif code in ('incomplete', 'response_truncated', 'output_truncated') or row.get('truncated') or (
                row.get('finish_reason') in ('length', 'max_tokens')):
            incomplete += 1
            outcome = '回复不完整'
            if row.get('finish_reason') in ('length', 'max_tokens'):
                outcome += '（达到输出长度上限）'
            elif row.get('finish_reason') == 'content_filter':
                outcome += '（服务商内容过滤）'
        elif code == 'response_invalid' and row.get('size_rejected'):
            incomplete += 1
            outcome = '回复超出站内接收容量，未截取使用'
        elif code == 'response_invalid' and row.get('format_error'):
            incomplete += 1
            outcome = '回复格式未通过核验'
        elif code == 'ok':
            complete += 1
            outcome = '完整回复'
        elif code == 'pending':
            outcome = '等待响应'
        else:
            outcome = _ATTEMPT_LABELS.get(code, '请求未完成')
        usage = row.get('usage') or {}
        amount = usage.get('cost')
        cost = Decimal(str(amount)) if type(amount) in (int, float) else None
        label = '费用未知'
        if not duplicate and cost is not None and cost.is_finite() and cost >= 0:
            total += cost
            receipts += 1
            label = _usd(cost.normalize())
        count = usage.get('total_tokens')
        if not duplicate and type(count) is int and count > 0:
            tokens += count
        phase = row.get('phase')
        phase = phase if phase in ('检索', '选读', '分析', '讨论', '补查选读', '再讨论', '主笔', '表决', '修订', '复审') else '模型请求'
        model = name or diagnostic_id(row.get('requested')) or '型号未确认'
        if phase == '检索':
            phase = '拟定检索词'
        if autonomous:
            phase = {'主笔': '报告主笔', '表决': '审议'}.get(phase, phase)
            if not name:
                model = '请求 ' + model + '，实际型号未确认'
            if seat := row.get('seat'):
                phase += ' · ' + public_text(seat)
            if not duplicate and type(count) is int and count > 0:
                label += f' · {count:,} tokens'
            if row.get("decision_invalid"):
                label += " · 决定未通过核验，观点单独核对"
            if row.get("context_excerpted"):
                label += " · 输入含意见节选，完整意见见逐席记录"
            maximum = row.get('max_tokens')
            output = usage.get('completion_tokens')
            if type(maximum) is int and maximum > 0:
                if not duplicate and type(output) is int and 0 < output <= maximum:
                    label += f" · 输出 {output}/{maximum} tokens"
                else:
                    label += f" · 输出上限 {maximum} tokens"
            if row.get('finish_reason') in ('stop', 'length', 'max_tokens', 'content_filter',
                                            'tool_calls', 'function_call', 'error', 'unknown'):
                label += ' · 结束原因 ' + row['finish_reason']
            if isinstance(ref, str) and re.fullmatch('[0-9a-f]{64}', ref):
                label += ' · 回执指纹 ' + ref[:12]
            visible = [sid for sid in row.get('available') or []
                       if isinstance(sid, str) and re.fullmatch(r'S[1-9]\d*', sid)]
            if visible:
                label += ' · 可见资料 ' + '、'.join(visible)
        details.append(f'{i}. {phase} · {model} · {outcome} · {label}')
    return dict(model_responses=complete, incomplete=incomplete, tokens=tokens,
                cost_reported_calls=receipts, actual_reported_usd=total.normalize()), names, details


def _origin_count(sources):
    rows = [s['url'] for s in sources if s.get('original_read') is True and s.get('url')
            and not s.get('joint_archive') and not s.get('joint_upload')]
    return len(set(rows)), len(rows)


def _held_manuscript(run):
    """Only expose the user's own public draft if the actual receipt matches."""
    from joint_engine import digest
    from reporting import redact
    joint = run.get('joint') or {}
    calls = joint.get('calls') or []
    if (run.get('status') != 'failed' or joint.get('private') or joint.get('route') != 'cloud'
            or joint.get('publication') or not calls or calls[-1].get('code') != 'ok'
            or not any(s.get('article_binding') for s in run.get('sources', []))):
        return None
    call = calls[-1]
    raw = ((joint.get('refresh') or {}).get('rejected_memo') if call.get('phase') == '修订'
           else joint.get('draft') if call.get('phase') == '主笔' else None)
    if raw and digest(raw) == call.get('response_hash'):
        return redact(raw), list(call.get('available') or [])


def model_usage(p):
    """Inspect one round at a time without changing the report or triggering a call."""
    from providers import diagnostic_id
    run = p['run']
    history = p.get('run_history', [])
    if history:
        current_round = len(history)
        number = st.selectbox('查看调用轮次', range(current_round, -1, -1),
                              format_func=lambda i: ('本轮 · ' if i == current_round else '') + f'第 {i+1} 轮',
                              key=f"usage_{p['id']}_{run.get('id', '')}")
        if number < len(history):
            run = history[number]
        st.text(str(run.get('question', ''))[:240])
    metrics = run.get('metrics', {})
    progress = run.get('request_progress') or {}
    calls = max(metrics.get('model_calls', 0), progress.get('model_calls', 0))
    names = [name for name in run.get('actual_models', []) if diagnostic_id(name) and name != 'openrouter/free']
    joint = run.get('joint')
    if joint:
        records = ordered_calls(joint)
        calls = max(calls, len(records))
        autonomous = joint.get('autonomous') == 1
        metrics, names, details = _joint_usage(records, autonomous=autonomous)
        reused = (joint.get('refresh') or {}).get('reused') or {}
        sources = (joint.get('sources') if autonomous else None) or run.get('sources', [])
        documents, passages = _origin_count([s for s in sources if s.get('id') not in reused])
        if reused:
            st.caption(f'沿用上版公开原文 {len(reused)} 段，本次补查新增 {documents} 份原文、{passages} 段摘录。'
                       '主笔修订与六席复审按实际模型调用计费。')
        else:
            st.caption(f'本轮读取公开原文 {documents} 份，保留 {passages} 段摘录。拟定检索词的回复单独计数。')
    if run.get('offline_inference'):
        st.caption('本机推理 · 使用已检索原文摘录' if any(s.get('official_excerpt') for s in run.get('sources', []))
                   else '本机推理 · 未联网检索')
    elif run.get('public_free_qa'):
        st.caption('在线 AI · 使用已检索的官方原文摘录' if any(s.get('official_excerpt') for s in run.get('sources', []))
                   else '在线 AI · 未提供官方原文，未调用通用搜索')
    from site_inference import MODEL as site_model
    if site_model in names:
        st.caption('站内开源模型 · 按程序核对结果解读。公开资料的引用编号由程序关联。')
    simulation = loop_usage(joint) if joint else ""
    st.caption(('离线模拟席位：' if simulation and not joint.get('loop_commercial') else '实际响应模型：')
               + ('、'.join(names) or ('型号未确认' if calls else '尚无模型响应')))
    limit = (run.get('resume_policy') or run.get('config') or {}).get('max_model_calls')
    if joint and autonomous:
        limit = min(limit, 31) if type(limit) is int else 31
    cap = f' · 本轮上限 {limit} 次' if limit is not None else ''
    if simulation:
        cap = ' · ' + simulation
    if joint:
        complete, partial = metrics['model_responses'], metrics['incomplete']
        request_line = (f"模型请求：{calls} 次{cap} · 完整回复 {complete} 次 · 回复不完整 {partial} 次"
                        f" · 未确认回复 {calls - complete - partial} 次")
        st.caption(request_line)
    else:
        st.caption(f"模型请求：{calls} 次{cap} · 已收到模型响应：{metrics.get('model_responses', 0)} 次")
    cost_line = ''
    if calls:
        tokens = metrics.get('tokens', 0)
        cost_line = _cost_label(metrics, calls) + (f' · 已报告 {tokens:,} tokens' if tokens else '')
        st.caption(cost_line)
    code = run.get('error_code')
    if code:
        status = run.get('error_http_status')
        st.caption('未完成原因：' + _ATTEMPT_LABELS.get(code, code) + (f' · HTTP {status}' if status else ''))
    if joint:
        if held := _held_manuscript(run):
            raw, ids = held
            st.caption('未送审的主笔稿，仅供核对，不能作为正式报告。主笔可见编号 ' + '、'.join(ids))
            st.text(raw)
        if autonomous:
            from joint_trace_ui import render
            render(run, records, details, request_line + '\n' + cost_line)
            st.text('\n'.join(details) or '尚无请求')
        else:
            for line in details:
                st.caption(line)
        return run
    if metrics.get('model_switches'):
        st.caption(f"自动切换模型：{metrics['model_switches']} 次 · 沿用当前问题、前文与证据")
    attempts = [item for event in run.get('routing_events', []) for item in event.get('attempts', [])]
    for i, attempt in enumerate(attempts, 1):
        requested = diagnostic_id(attempt.get('requested_model')) or '型号未确认'
        actual = diagnostic_id(attempt.get('actual_model'))
        outcome = _ATTEMPT_LABELS.get(attempt.get('outcome'), '请求未完成')
        line = f'{i}. 请求 {requested} · {outcome}'
        if attempt.get('http_status'):
            line += f" · HTTP {attempt['http_status']}"
        if actual and actual != 'openrouter/free' and actual != requested:
            line += f' · 响应 {actual}'
        if 'cost' in attempt:
            line += ' · ' + _usd(attempt['cost'])
        st.caption(line)
    if calls > len(attempts):
        states = {'started': '已发出，响应尚未确认', 'completed': '已返回响应', 'failed': '请求未完成'}
        events = [event for event in progress.get('events', []) if event.get('kind') == 'model']
        for event in events[-(calls - len(attempts)):]:
            st.caption((diagnostic_id(event.get('requested_model')) or '型号未确认') + ' · ' +
                       states.get(event.get('state'), '结果未知'))
    return run


def _activity(p):
    with st.expander('研究记录与调用详情'):
        run = model_usage(p)
        if run.get('joint'):
            from joint_publication import review_view
            run = review_view(run)
        if run.get('status') not in ('completed','complete') and run.get('gaps'):
            if run.get('joint', {}).get('publication', {}).get('web_report'):
                st.caption('首次运行的诊断记录。按原回复复核后的意见数见研究报告。')
            else:
                st.caption('未完成的原因（研究诊断，不是分析报告）：')
            for gap in run['gaps'][-8:]:
                st.caption(str(gap))
        if run is not p['run'] and run.get('study', {}).get('brief'):
            from research_brief import brief_text
            st.text(brief_text(run['study']))
        if run.get('plan'): st.json(run['plan'])
        if run.get('calculations'): st.json(run['calculations'])


def _permission_changed(pid, key):
    # Streamlit applies callbacks before the script, so a ready worker cannot
    # merge a response after the user has just withdrawn permission.
    if key not in st.session_state or pid not in st.session_state.get('workspace_projects', {}):
        return
    p = st.session_state.workspace_projects[pid]
    if st.session_state[key]:
        p['material_consent'] = True
    else:
        running = (p.get('run') or {}).get('status') in ACTIVE
        revoke_materials(p)
        if p.get('council'):
            from expert_meeting import source_change
            source_change(p)
        if running and st.session_state.get('_library'):
            st.session_state['_withdraw_job'] = pid
        elif running:
            TASKS.abandon(p, st.session_state.workspace_visitor)


def material_permission(p):
    """Tie an explicit grant to this upload or this particular archive version."""
    case = p.get('research_case')
    if case:
        if not (case.get('updated_by_user') or case.get('imported_unverified')):
            return
        key = 'case_consent_' + p['id'] + '_' + str(case['version'])
        label = '允许 AI 分析本版更新资料的必要内容'
    elif p['workspace_kind'] == 'local':
        key = 'authorize_' + p['id']
        label = '允许 AI 分析本次上传资料的必要内容'
    else:
        return
    st.session_state.setdefault(key, p.get('material_consent', False))
    st.checkbox(label, key=key, on_change=_permission_changed, args=(p['id'], key))
    if not case:
        st.caption('授权仅适用于本项目。开始分析或追问时才会发送必要的文字和统计结果，取消勾选可撤销授权。')


def _launch(p, running):
    from auto_service import inference_options
    run = p.get('run') or {}
    if run.get('status') == 'paused' and run.get('resume_policy'):
        return
    if running or run.get('status') in ('completed', 'complete', 'needs_clarification'):
        return
    local = p['workspace_kind'] == 'local'
    from joint_runtime import settings
    joint=not local and not p.get('research_case') and settings() and (run.get('joint') or not run)
    if run.get('joint') and run.get('status')=='partial':
        return
    if (run.get('joint') or {}).get('refresh'):
        if run['joint'].get('private'):
            st.caption('如需再次复审，请重新选择上版报告及本轮选段并授权。')
        else:
            st.caption('上版报告仍可在「专家会议」查看。可在下方重新提交同一范围的追问。')
        return
    if not joint and not inference_options('local' if local or p.get('research_case') else 'public')[0]:
        st.caption('AI 暂不可用。项目内计算、补充资料和现有报告仍可使用。')
        return
    if joint and run.get('status') == 'failed' and run.get('stage') == '主笔未返回可审议稿件':
        from joint_ballot_resume import prepare
        try:
            pending = prepare(p, st.session_state.get('_library'))
        except StoreError:
            pending = None
        if pending:
            st.info('已核对原有 19 条回执。含无效引文的整句已隔离，可沿用原稿中其余有依据的内容。'
                    '只提交剩余 6 席审议，费用计入原研究，不重新检索、不另占完整研究名额。')
            if st.button('继续六席审议', key='held_ballots_' + run['id'], type='primary'):
                p.update(pending)
                st.rerun()
            return
    label = '重试研究' if run or p.get('workspace_error') else ('开始分析' if local else '开始研究')
    if run.get('panel_requested'):
        label = '改用单模型研究'
    from joint_runtime import capacity_message, followup_capacity
    blocked = (followup_capacity() if run.get('full_followup') else capacity_message()) if joint else ''
    if blocked and not run.get('joint'):
        st.info(blocked)
    if st.button(label, key='retry_' + p['id'], type='primary', disabled=bool(blocked) or (local and not p['material_consent'])):
        if run.get('full_followup'):
            _stage_full_followup(p, run['question'])
            return
        start_research(p, p.get('submitted_question'), consent=p.get('material_consent', False))
        st.rerun()


def _stage_full_followup(p, question):
    from joint_followup import plan
    try:
        preview = plan(p, question)
    except ValueError as exc:
        st.warning(str(exc))
        return
    key = 'followup_preview_' + p['id']
    st.session_state[key] = (uuid4().hex, st.session_state.get('workspace_visitor'), preview)
    st.rerun()


def _confirm_followup(p, key, blocked):
    """A preview is session-only, never a persisted job or permission to retry."""
    from joint_followup import begin
    from joint_runtime import followup_capacity
    from joint_visitor_quota import _LIMIT
    from joint_search import LIMITS
    run = p['run']
    token, visitor, preview = st.session_state[key]
    if (preview['project'] != p['id'] or preview['run'] != run['id']
            or preview['seal'] != run['joint'].get('seal') or preview['data'] != p['data_version']
            or visitor != st.session_state.get('workspace_visitor')):
        st.session_state.pop(key, None)
        st.warning('研究状态已变更。上一次确认已取消，未发出请求。')
        return
    with st.container(border=True):
        st.write('**完整研究待确认** · ' + preview['reason'])
        st.text('研究对象　' + preview['target'])
        st.text(preview['question'])
        if preview['parent']:
            st.caption(f"第 {preview['version']} 版的公开摘要、意见和质疑仅供理解问题。本轮重新取证，不沿用旧票或附件。")
        else:
            st.caption('本轮单独研究，不引用上版内容、旧票或附件。')
        terms = (f"六席各自检索、选读和讨论，计划 31 次模型调用。首次发送占今日 {_LIMIT} 次完整研究中的 1 次。"
                 f"公开查阅与其他研究共用每日 {LIMITS['visitor_daily_limit']} 次额度。"
                 if preview['autonomous'] else '六席重新检索、分析和讨论。')
        st.caption(terms + f"单轮上限 {preview['calls']} 次模型调用、{preview['price']:.2f} 美元，按实际用量扣平台额度。")
        if st.button('确认开始完整研究', key='confirm_full_' + token, type='primary', disabled=bool(blocked)):
            st.session_state.pop(key, None)
            if notice := followup_capacity():
                st.warning('未发出请求。' + notice)
                return
            try:
                begin(p, preview)
            except ValueError as exc:
                st.warning(str(exc))
                return
            st.rerun()
        if st.button('取消本次研究', key='cancel_full_' + token):
            st.session_state.pop(key, None)
            st.rerun()


def _followup(p, running):
    if (p.get('run') or {}).get('status') == 'needs_clarification':
        return
    local = p['workspace_kind'] == 'local'
    j=(p.get('run') or {}).get('joint') or {}
    reuse=False
    from joint_runtime import capacity_message, followup_capacity
    cloud = not running and j.get('route') == 'cloud'
    blocked = followup_capacity() if cloud else ''
    from joint_refresh import followup_base, start as start_review
    from joint_followup import intent
    preview_key = 'followup_preview_' + p['id']
    if not cloud:
        st.session_state.pop(preview_key, None)
    base = followup_base(p) if cloud and j.get('auto_review') else None
    short_blocked = capacity_message(refresh=True) if base else ''
    if base and blocked and not short_blocked:
        st.info('目前仅可追问同一对象和期间。' + blocked)
    elif blocked:
        st.info(blocked)
    elif short_blocked:
        st.info('上版复审暂不可用。' + short_blocked)
    if j and not running:
        if j['private']:
            from joint_ui import _reuse_choice
            reuse = _reuse_choice(p)
        if base:
            st.caption(f'追问 {base["joint"]["target"]} 时，沿用第 {base["joint"]["version"]} 版的公开原文与讨论摘要，'
                       '补查后由主笔修订、六席重新复审，最多 7 次模型调用，按实际用量扣平台额度。'
                       '要求重新取证、独立研究或更换范围时，会先确认完整研究的费用和名额。')
        elif cloud and j.get('auto_review') and not reuse:
            st.caption('本轮没有可直接复审的公开底稿。发送后先确认完整研究的范围、费用和名额。')
        elif cloud:
            st.caption('本轮没有可直接复审的公开底稿。发送问题会发起完整研究，'
                       '首次调用占 1 次名额，按实际用量扣平台额度。')
        else:
            st.caption('追问将重新取证和会签。')
        st.caption('补充附件请在「专家会议 → 上传与补充资料」选择文件、勾选授权，并从那里提交。下方追问不会自动发送新附件。')
    linked=not j and any((p.get('council') or {}).get(k) for k in ('files','turns','rounds'))
    if st.session_state.pop('held_followup_'+p['id'],False):
        st.info('追问已保留，请在专家会议中查看。')
    if linked:
        from expert_meeting import MODES as reply_modes
        from council_ui import ask_or_hold,remaining_for_inline,hold_reason
        mode=st.radio('追问去向',reply_modes,horizontal=True,key='thread_mode_'+p['id'])
        remaining=remaining_for_inline()
        if not remaining:
            st.caption(hold_reason())
        if mode=='更新报告':
            st.caption('答复会加入待审稿。未重新通过会签前，正式版保持不变。')
    if preview_key in st.session_state:
        _confirm_followup(p, preview_key, blocked)
    question = st.chat_input('继续追问这个研究…', key='followup_' + p['id'],
                             disabled=running or (bool(short_blocked) if base else bool(blocked))
                             or (local and not p.get('material_consent')))
    if question:
        st.session_state.pop(preview_key, None)
        if base:
            if followup_base(p, question) is base:
                if start_review(p, base, question):
                    st.rerun()
                st.error(p['workspace_error'])
                return
        if cloud and j.get('auto_review') and (not reuse or intent(question)):
            if blocked:
                st.warning('这次追问需要完整研究，未发出请求。' + blocked)
                return
            _stage_full_followup(p, question)
            return
        if linked:
            try:
                sent=ask_or_hold(p,question,remaining,mode=mode)
                if not sent:
                    st.session_state['held_followup_'+p['id']]=True
                st.rerun()
            except ValueError as exc:
                st.warning(str(exc))
                return
        if start_research(p, question, consent=reuse if j else p.get('material_consent', False),reuse_private=reuse):
            st.rerun()
        st.error(p['workspace_error'])


def _materials(p):
    if p.get('research_case'):
        from case_ui import render_case_sources
        material_permission(p)
        render_case_sources(p['research_case'])
        return
    if p['workspace_kind'] == 'local':
        st.subheader('上传资料')
        material_permission(p)
        material_preview(p['materials'])
        return
    st.subheader('公开资料')
    from public_library_ui import render_lookup
    render_lookup(p, busy=(p.get('run') or {}).get('status') in ACTIVE)
    selected = current_or_retained_report(p)
    if selected and selected['retained']:
        st.caption('上次成功报告的来源')
        _source_list(selected['run'])
        if (p.get('run') or {}).get('sources'):
            with st.expander('本轮新增或复用的资料，尚未形成新报告'):
                _source_list(p['run'])
    elif any(not s.get('official_excerpt') for s in (p.get('run') or {}).get('sources', [])):
        st.subheader('研究中的其他来源')
        _source_list(dict(p['run'], sources=[s for s in p['run']['sources'] if not s.get('official_excerpt')]))


def _source_list(run):
    """Source IDs are scoped to a run. Do not mix in other entity histories."""
    from reporting import safe_url
    if not run.get('sources'):
        st.caption('还没有可查看的公开来源。取得的资料会按报告中的来源编号列在这里。')
    reused = ((run.get('joint') or {}).get('refresh') or {}).get('reused') or {}
    for source in run.get('sources', []):
        url = safe_url(source.get('url', ''))
        with st.container(border=True):
            st.text(' · '.join(str(v) for v in (source.get('id'), source.get('title') or url) if v))
            if source.get('id') in reused:
                st.caption('沿用上版原文，以下为原读取时间。')
            if excerpt:=source.get('snippet') or source.get('excerpt'):
                st.text(excerpt[:600])
            if source.get('published_at'):
                st.text('发布于 ' + str(source['published_at']))
            if source.get('retrieved_at'):
                st.text('读取于 ' + str(source['retrieved_at']))
            if url:
                st.link_button('查看原文', url)


def _save_note(pid):
    key = 'note_' + pid
    text = st.session_state[key].strip()
    if text:
        st.session_state.project_notes.setdefault(pid, []).append(text)
        st.session_state[key] = ''
        st.session_state.note_drafts.pop(pid, None)


def _remember_note(pid):
    if pid in st.session_state.get('workspace_projects', {}) and 'note_' + pid in st.session_state:
        st.session_state.note_drafts[pid] = st.session_state['note_' + pid]


def _discussion(p):
    if p['chat']:
        st.subheader('研究对话')
        if ((p.get('run') or {}).get('joint') or {}).get('publication', {}).get('web_report'):
            st.caption('聊天保留当时的研究状态，最新原文核对结果见研究报告。')
        for message in p['chat']:
            with st.chat_message(message['role']):
                if message['role'] == 'user':
                    st.text(message['content'])
                else:
                    if case := p.get('research_case'):
                        version = message.get('case_version')
                        if version == case['version']:
                            st.caption('基于档案版本 ' + str(version))
                        elif version is not None:
                            st.warning(f'这段解读对应旧版档案 V{version}，请按当前版本重新核对。')
                        else:
                            st.caption('历史解读未记录档案版本，请先核对。')
                    st.markdown(message['content'])
    elif not (p.get('council') or {}).get('turns'):
        st.caption('尚无 AI 对话。发起研究后的提问和回答会保留在这里。')
    pid = p['id']
    st.subheader('我的笔记')
    st.caption('保存的笔记跟随当前访客项目，不会发送给 AI，也不会写入报告。')
    for note in st.session_state.project_notes.get(pid, []):
        with st.container(border=True):
            st.text(note)
    key = 'note_' + pid
    st.session_state.setdefault(key, st.session_state.note_drafts.get(pid, ''))
    st.text_area('记录待核实的问题或自己的判断', key=key, height=100, max_chars=4000,
                 on_change=_remember_note, args=(pid,), placeholder='例如，核对年报中的合并范围是否发生变化。')
    st.button('保存笔记', key='save_note_' + pid, on_click=_save_note, args=(pid,))


def _project_status(p):
    run = p.get('run') or {}
    if run.get('status') in ACTIVE:
        return '研究中'
    if run.get('status') == 'paused':
        return '已暂停'
    if p.get('study_example'):
        from study_examples import EXAMPLES
        return EXAMPLES[p['study_example']['code']][0]+'案例'
    if p.get('research_case'):
        return '研究档案 · V' + str(p['research_case']['version'])
    if run.get('status') == 'needs_clarification':
        return '待确认主体'
    if run.get('joint') and run.get('report'):
        from joint_ui import delivery, status
        report = delivery(run)
        return report['status'] if report else status(run)
    if (p.get('council') or {}).get('rounds') or (p.get('council') or {}).get('analysis'):
        from review_board import verdict
        try:
            return verdict(p)
        except ValueError:
            return '待复核'
    if run.get('status') in ('completed', 'complete') and run.get('report'):
        return '待复核' if run.get('data_stale') else '报告已生成'
    if run.get('report_supported') and run.get('report'):
        return '阶段报告'
    return '待重试' if p.get('workspace_error') or run else '待研究'


def _project(p):
    pid = p['id']
    current = p.get('run') or {}
    if (current.get('joint') or {}).get('refresh') and current.get('status') == 'partial':
        from joint_publication import recount_refresh
        counted = recount_refresh(current)
        if counted and st.button('用原始回执复核分行票（不调用模型）', key='line_check_' + current['id']):
            p['run'] = counted
            checkpoint()
            st.rerun()
    st.html(f'<div class="sl-project"><div class="sl-meta"><span>项目编号 {pid}</span>'
            f'<span class="sl-state">{escape(_project_status(p))}</span></div>'
            f'<h1>{escape(p["question"])}</h1></div>')
    key = 'view_' + pid
    st.session_state.setdefault(key, st.session_state.project_views.get(pid, VIEWS[0]))
    with st.container(key='view_nav'):
        view = st.radio('研究视图', VIEWS, key=key, horizontal=True, width='stretch', label_visibility='collapsed')
        st.session_state.project_views[pid] = view
    # Just one fragment per run, independent of the visible view.
    render_running(p)
    if p.get('council') and not (p.get('run') or {}).get('joint'):
        from council_ui import service_queue
        service_queue(p)
    with st.container(key='project_body', border=True):
        case = p.get('research_case') or {}
        if case.get('updated_by_user') or case.get('imported_unverified'):
            st.warning('本版含用户提供的资料，尚未经独立来源核验。程序计算仅说明这些输入的结果。')
        if view == '专家会议' and (p.get('run') or {}).get('joint'):
            from joint_ui import meeting
            meeting(p)
        elif view == '专家会议':
            from council_ui import render
            render(p)
        elif p.get('study_example'):
            from example_ui import render
            render(p, view)
        elif view == '资料库':
            _materials(p)
            if not p.get('research_case') and (not p.get('run') or p.get('review_archive')):
                from challenge_ui import archive_section
                archive_section(p)
        else:
            if view == '讨论记录':
                _discussion(p)
            if p.get('research_case'):
                from case_ui import render_case
                methods = st.container() if view == '研究报告' else None
                render_case(p, discussion=view == '讨论记录')
                if methods is not None:
                    from method_ui import render
                    study = (p.get('run') or {}).get('study') or study_for(p, p['question'])
                    if study.get('advice'):
                        with methods:
                            render(p, study)
            elif view == '研究报告':
                result_view(p)
            elif p.get('run'):
                if p['run']['status'] == 'needs_clarification':
                    _scope_choice(p, p['run'].get('study', {}))
                if p.get('workspace_error'):
                    st.warning(p['workspace_error'])
                _followup(p, p['run']['status'] in ACTIVE)
    if not p.get('research_case') and p.get('run'):
        _activity(p)


@st.dialog('我的访客项目')
def _project_dialog(current):
    check_access()
    st.caption(deadline())
    st.caption('原标签页可直接刷新。在个人设备勾选「允许在此浏览器找回项目」后，可在首页恢复上次访问。')
    for item in reversed(list(st.session_state.workspace_projects.values())):
        pid = item['id']
        with st.container(border=True):
            st.caption(MODES[item['workspace_kind']] + '　·　' + pid + '　·　' + _project_status(item))
            st.text(item['question'][:100] + ('…' if len(item['question']) > 100 else ''))
            # Apply this navigation before mounting the module widget again.
            if st.button('当前项目' if item is current else '打开项目', key='history_' + pid,
                         disabled=item is current, width='stretch',
                         on_click=st.session_state.update, kwargs={'project_to_open': pid}):
                st.rerun()
    clear_controls()


def _topbar(p, kind, busy):
    with st.container(horizontal=True, vertical_alignment='center', key='topbar'):
        st.html('<div class="sl-brand"><span class="sl-mark" aria-hidden="true"><i></i><i></i><i></i></span>'
                'Strategy Lab <small title="3.0 · 20270101.53.1">3.0</small></div>')
        projects = st.session_state.workspace_projects
        if projects and st.button(f'本次项目 · {len(projects)}', key='project_browser',
                                  icon=':material/folder_open:', disabled=busy):
            _project_dialog(p)
        if p:
            st.button('开始新的研究', on_click=new_research, args=(kind,), icon=':material/add:', disabled=busy)


def _landing():
    st.html('<div class="sl-hero"><div class="sl-kicker">企业与行业研究</div>'
            '<h1>从一个问题，开始研究</h1>'
            '<p>从公开信息或手边的资料出发，分析战略、经营、财务与投资问题。</p>'
            '<div class="sl-waves" aria-hidden="true">' +
            ''.join(f'<i style="--n:{n}"></i>' for n in range(24)) + '</div></div>')


def render_workspace():
    prepare_session()
    init_workspace()
    kind = 'local' if st.session_state.workspace_mode == MODES['local'] else 'ai'
    p = current_project(kind)
    _prepare_background(p)
    # Persist explicit grants, withdrawals, newly opened projects and changes
    # from callbacks before any run can be dispatched.
    checkpoint()
    # This maintenance panel exists only while the owner explicitly enables
    # one-time initialization in server Secrets. It cannot enable billing.
    from showcase_service import get_showcase_setup_status, initialize_showcase_ledger
    from local_model import local_runtime
    setup = {'initialize_ledger': False} if local_runtime('local') else get_showcase_setup_status()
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
    busy = bool(p and (p.get('run') or {}).get('status') in ACTIVE)
    _topbar(p, kind, busy)
    visible_error = st.session_state.get('_save_error')
    visitor_bar()
    if not p:
        _landing()
    with st.container(key='module_nav' if p else 'composer', border=not p):
        st.radio('研究模块', list(MODES.values()), horizontal=True, key='workspace_mode',
                 label_visibility='collapsed', on_change=_switch_mode, disabled=busy)
        if not p:
            if kind == 'local':
                local_input()
            else:
                public_input()
            if st.session_state.workspace_input_error:
                st.error(st.session_state.workspace_input_error)
    if p:
        _project(p)
    elif kind == 'ai':
        from case_ui import home_entry
        from example_ui import home
        _download_review()
        home()
        home_entry()
    checkpoint()
    if not visible_error and st.session_state.get('_save_error'):
        st.warning(st.session_state['_save_error'])
    if st.session_state.workspace_projects:
        st.caption('请及时下载重要报告。使用共享电脑时，离开前请在「本次项目」中清除记录。')
