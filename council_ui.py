"""One expert meeting inside each research project. No credential controls."""
from html import escape
import json

import streamlit as st
import expert_meeting as meeting
import method_advisor
import review_board as board
import signoff
import store_analysis
from independent_panel import digest
from local_model import panel_available, remaining_calls
from providers import ServiceError
from private_download import download_button
from reporting import redact
from visitor_session import check_access, checkpoint

SECTIONS=('发言与追问','补充资料','会签与版本','公开稿会审')
_OLD_HOLD = '问题已保留。次数恢复后请手动确认接续。'
_DRAFT_ACTION = '转到 AI 研究填写区'


def hold_reason():
    if not panel_available():
        return '此会议只支持本机模型，当前未启用。保留的问题不会自动发送，也不会占用云端研究名额。'
    return '当前无法使用本机调用。可以先保留问题，待本机服务可用后在专家会议确认发送。'


def _saved_note():
    return '问题已保留，未发送。' + hold_reason()


def _can_draft(p):
    """The public composer is separate. Never transfer files, local studies or invented inputs."""
    if (p.get('workspace_kind') != 'ai' or p.get('research_case') or p.get('run')
            or p.get('materials') or p.get('council',{}).get('files') or meeting.busy(p)
            or (p.get('study_example') or {}).get('code') not in ('dinggu','changhong','xiaomi')
            or panel_available()):
        return False
    from joint_runtime import settings
    return (settings() or {}).get('joint_route') == 'cloud'


def _has_draft():
    return bool(st.session_state.get('question_drafts',{}).get('ai','').strip()
                or st.session_state.get('ai_question','').strip())


def _open_draft(p, question):
    """Populate only an editable question. No implicit authorization or dispatch."""
    from study_examples import report_for
    from workspace_ui import current_project, new_research
    check_access()
    if current_project('ai') is not p or not _can_draft(p) or _has_draft():
        raise ValueError('项目状态或草稿已变更，请先核对当前项目。')
    if not question.strip():
        raise ValueError('请先填写要研究的问题。')
    subject=report_for(p)['subject']
    # Keep the public issuer's exchange abbreviation paired with its code.
    company={'广东顶固集创家居股份有限公司（300749）':'顶固集创（300749）',
             '四川长虹电器股份有限公司（600839）':'四川长虹（600839）'}.get(subject,subject)
    text=(company+'。' if company not in question and subject not in question else '') + question.strip()
    from joint_engine import validate_input
    validate_input(text, [])
    st.session_state.question_drafts['ai']=text
    st.session_state.setdefault('set_widgets',{})['ai_question']=text
    new_research('ai')
    st.rerun()


def _save():
    check_access()
    checkpoint()
    if st.session_state.get('_save_error'):
        raise ValueError('当前修改尚未保存，已停止后续请求。')


def _run(p):
    with st.spinner('正在核对授权、上轮结论和本次问题…'):
        return meeting.dispatch(p,st.session_state.workspace_visitor,save=_save,access=check_access)


def submit(p,q,**options):
    check_access()
    t=meeting.enqueue(p,q,**options)
    _save()
    if meeting.busy(p) or meeting.queue(p)[0] is not t:
        # Only the initiating live session can drain its explicit requests.
        st.session_state['queued_meeting_'+p['id']]=True
    else:
        _run(p)


def ask_or_hold(p,q,remaining,**options):
    """Apply the same explicit routing and quota rules to every meeting entry point."""
    if remaining and remaining>0:
        submit(p,q,**options)
        return True
    check_access()
    turn=meeting.enqueue(p,q,**options)
    turn.update(state='待确认',note=_saved_note())
    _save()
    return False


def service_queue(p):
    key='queued_meeting_'+p['id']
    if not st.session_state.get(key) or meeting.busy(p):
        return
    if not meeting.queue(p):
        st.session_state.pop(key,None)
        return
    st.session_state.pop(key,None)
    try:
        _run(p)
        if meeting.queue(p):
            st.session_state[key]=True
        st.rerun()
    except ValueError as exc:
        st.warning(str(exc))


def _event(p,t,*,controls=True,remaining=None):
    label=t['kind']+' · '+t['mode']+' · '+t['state']
    with st.container(border=True):
        st.caption(label+('　优先' if t.get('priority') else ''))
        if not meeting.visible(p,t['scope']) or t['state']=='已撤回':
            st.caption('资料权限已变化，相关内容已限制访问。')
            return
        st.text(t['question'])
        advice=t.get('advice')
        if advice:
            first=method_advisor.CARDS[advice['methods'][0]]
            st.caption('建议方法　'+method_advisor.names(advice)+' · '+advice['profile']['label'])
            st.caption(first['why'])
        answer,checked=meeting.reviewed_answer(p,t)
        if checked:
            st.markdown('**程序复算 · 按相同的单店假设比较**')
            st.text(answer)
        if t['comparison']:
            with st.expander('同一份材料的情景测算 · 程序复算',expanded=not checked):
                st.text(t['comparison'])
        if t['answer']:
            if checked:
                with st.expander(meeting.family(t['model'])+' · 查看原始回答（仅供核对）'):
                    st.caption('模型的数值判断未经验证。报告和后续追问使用上面的程序复算结果。')
                    st.text(t['answer'])
            else:
                st.markdown('**'+meeting.family(t['model'])+' · 模型意见**')
                st.text(answer)
            st.caption('请对照数据与假设。会议发言不代表会签。')
        if t['note']:
            # Explain old unattempted holds accurately without rewriting their audit record.
            legacy=t['note']==_OLD_HOLD and t['state']=='待确认' and not t['attempts']
            st.warning(_saved_note() if legacy else t['note'])
        if t['attempts'] or t['evidence']:
            with st.expander('证据摘要与接续记录'):
                if t['evidence']:
                    st.text(t['evidence'])
                else:
                    st.caption('本轮仅使用当前问题与可用历史上下文，没有新增授权摘录。')
                for e in t['attempts']:
                    u=e.get('usage',{})
                    status={'answer_incomplete':'缺少具体步骤，未采纳','response_truncated':'回答被截断，未采纳',
                            'ok':'已收到答复'}.get(e['status'],e['status'])
                    st.text(f"{meeting.family(e['model'])} · {e['reason']} · {status}　{u.get('total_tokens','未报告')} token")
                    st.caption('输入指纹 '+e['prompt_digest'][:12]+' · '+e['at'])
        if t['mode']=='更新报告' and t['state']=='已回复':
            st.caption('进入主报告前仍需核对授权、依据和会签状态。可到「会签与版本」核对最新稿。')
            if controls and not t.get('comparison'):
                if meeting.heading_only(t,answer):
                    st.warning('这条回复只有标题，建议移出工作稿并重新提问。')
                if st.button('移出工作稿，仅保留讨论',key='detach_reply_'+t['id'],
                             help='保留原始回答和历史会签记录。修改当前工作稿，后续追问不再自动引用该答复。'):
                    meeting.keep_discussion(p,t)
                    _save()
                    st.rerun()
        if t['state']=='已回复' and (t['mode']=='另作专项' or t.get('special_copy')):
            data=meeting.special_markdown(p,t)
            download_button('下载专项讨论',data,'专项讨论-'+t['id'][:8]+'.md','text/markdown',key='special_'+t['id'])
        elif controls and t['state']=='已回复' and t['mode']=='仅讨论':
            if st.button('另存为专项',key='fork_turn_'+t['id']):
                meeting.separate(p,t)
                _save()
                st.rerun()
        if not controls:
            return
        if t['mode']=='更新报告' and t['state'] in meeting.RELEASABLE:
            if t['state']=='等待回执':
                st.caption('撤销合并会停止采纳迟到答复。已经发出的请求仍可能计入用量。')
            if st.button('撤销合并，保留为讨论',key='remove_merge_'+t['id']):
                meeting.keep_discussion(p,t)
                _save()
                st.rerun()
        if t['state']=='排队中':
            if st.button('优先处理这条',key='prior_'+t['id']):
                meeting.prioritize(p,t)
                _save()
                st.rerun()
        elif t['state'] in ('待恢复','等待回执','待确认','待授权') and len(t['attempts'])<meeting.MAX_ATTEMPTS:
            if not panel_available():
                if (t['state']=='待确认' and not t['attempts'] and not t['scope'].get('files')
                        and not t.get('illustrative_math') and _can_draft(p)):
                    if st.button(_DRAFT_ACTION,key='case_turn_'+t['id'],disabled=_has_draft()):
                        _open_draft(p,t['question'])
                return
            if st.button('确认接续此问题',key='resume_turn_'+t['id'],disabled=meeting.busy(p) or remaining==0):
                meeting.resume(p,t)
                meeting.prioritize(p,t)
                _save()
                _run(p)
                st.rerun()


def remaining_for_inline():
    if panel_available():
        try:
            return remaining_calls(st.session_state.workspace_visitor)
        except ServiceError:
            pass
    return 0


def _compose(p,c,remaining,*,inline=False):
    key='council_'+p['id']+'_'
    can_draft=_can_draft(p)
    if meeting.busy(p):
        st.info('研究未结束，发言会先入队。主任务继续执行，暂停期间不发起新调用。')
    if not panel_available():
        st.caption(hold_reason())
        if can_draft:
            st.info('如需六模型研究，可把公司名称和问题带到 AI 研究。核对并点击「开始研究」后才会向外部服务发送问题，占用研究名额。新报告单独保存，原案例不会更新。')
            if _has_draft():
                st.caption('AI 研究已有未提交的草稿。为避免覆盖，请先回到 AI 研究保存或清空草稿。')
    elif inline and not remaining:
        st.caption('暂时无法发起模型请求。可先保留问题，待次数可用后到专家会议确认发送。')
    suggested=''
    if p.get('study_example'):
        from study_examples import EXAMPLES, report_for, fingerprint
        doc=report_for(p)
        scope='随问题提供案例底稿摘录' if panel_available() else '案例底稿仅供查阅，不会带入云端研究'
        st.caption(f"{scope}　·　{doc['subject']}　·　{doc['period']}　·　{fingerprint(doc)[:10]}")
        if not c['turns']:
            suggested=EXAMPLES[p['study_example']['code']][3]
        if p['study_example']['code']=='capacity':
            st.caption('提交议题后本版输入将固定，以便重现结论。仍可另建方案继续试算。')
    with st.form(key+'compose'+str(len(c['turns']))):
        q=st.text_area('向专家提问',value=suggested,max_chars=1200,height=100,
                       placeholder='例如，如果先开两家呢？请结合现有数据比较投入与风险。')
        kind,model,mode,priority='追问','','仅讨论',False
        if not can_draft:
            a,b=st.columns(2)
            kind=a.selectbox('讨论方式',meeting.KINDS)
            models=['']+[x['model'] for x in signoff.candidates()]
            model=b.selectbox('优先回应',models,format_func=lambda x:meeting.family(x) if x else '自动选择')
            mode=st.radio('如何处理这次回答',meeting.MODES,horizontal=True)
            priority=st.checkbox('优先处理本条议题')
            st.caption('仅讨论保留原稿，另作专项可单独下载，更新报告会把答复合并到主报告待审稿。全员通过后才替换正式版。')
        if remaining:
            st.caption('按当前授权调用本机模型。遇到单个模型故障最多尝试 3 次。')
        label='提交议题' if meeting.busy(p) else '发送给专家'
        transfer=can_draft and st.form_submit_button(_DRAFT_ACTION,type='primary',disabled=_has_draft())
        sent=st.form_submit_button(label if remaining else '保留问题',type='secondary' if can_draft else 'primary')
    if transfer:
        _open_draft(p,q)
        return
    if sent:
        ask_or_hold(p,q,remaining,kind=kind,mode=mode,model=model,priority=priority)
        st.rerun()
    if inline:
        if c['turns'] and c['turns'][-1]['state']!='已回复' and meeting.visible(p,c['turns'][-1]['scope']):
            st.caption('最新议题　'+c['turns'][-1]['state']+'。可在「专家会议 → 发言与追问」查看和处理。')
        return
    queued=meeting.queue(p)
    if queued:
        st.caption('待处理顺序　'+' → '.join(t['question'][:14] for t in queued))
        if not meeting.busy(p) and st.button('处理下一条议题',key=key+'drain',disabled=remaining==0):
            _run(p)
            st.rerun()
    if c['turns']:
        st.subheader('会议记录')
        record={'question':p['question'],'turns':[],'events':c['log']}
        for t in c['turns']:
            if t['state']!='已撤回' and meeting.visible(p,t['scope']):
                answer,checked=meeting.reviewed_answer(p,t)
                record['turns'].append(dict(t,reviewed_answer=answer,used_calculation=checked))
        download_button('下载会议记录',json.dumps(record,ensure_ascii=False,indent=2),
                        '会议记录.json','application/json',key=key+'minutes')
        for turn in reversed(c['turns']):
            _event(p,turn,remaining=remaining)
    else:
        st.caption('仅讨论保留原报告，专项可单独下载。需要反例时可选择「反方论证」。')


def _downloads(p,r,draft,historical=False):
    from deliver_ui import exports_for_round
    if (historical and r is None) or (not historical and r is not board.current(p)):
        raise ValueError('当前审议稿已变化，请重新选择。')
    board.report(p,historical=r if historical else None)
    if r and r['draft']==draft:
        download_button('下载审议记录',json.dumps(r,ensure_ascii=False,indent=2),
                        '审议记录.json','application/json',key='vote_'+r['id'])
    st.caption('下载仅含本版正文、汇总表与审议进度。历史版本请在授权范围内保存。')
    exports_for_round(p,r,historical=historical)


def _votes(r,draft):
    passed=sum(v['decision']=='通过' for v in r['votes'])
    label=signoff.status(r,draft)
    st.markdown(f"**{label}　·　第 {r['version']} 版　·　{passed} / 3 通过**")
    st.caption('稿件与名单指纹 '+r['digest'][:16]+' · '+r['locked_at'])
    for member in r['roster']:
        v=next((x for x in reversed(r['votes']) if x['requested']==member['model']),None)
        if not v:
            st.text(member['family']+'　尚未审阅')
        else:
            st.text(f"{member['family']}　{v['decision']}　{v['reason']}")
    st.caption('每位模型独立选择审议选项。理由是该选项的说明，未通过时不签发。')
    if r['votes']:
        with st.expander('查看各席位用量与时间'):
            for v in r['votes']:
                st.text(f"{v['family']}　{v['status']}　{v['usage'].get('total_tokens','未报告')} token　{v['returned_at']}")
                if v['replay_reason']:
                    st.text(v['replay_reason'])


def _board(p,c,remaining):
    from deliver_history import render_history, retained
    if render_history(p):
        return
    r=board.current(p)
    draft=board.manuscript(p,(r or {}).get('roster'))
    key='sign_'+p['id']+'_'
    same=bool(draft and r and draft==r['draft'])
    old=[x for x in retained(p) if not same or x is not r]
    if not draft:
        st.info('请先形成研究结果或完成区域核算，再提交同一稿件给三位模型审阅。')
        return
    if not same:
        st.subheader('阶段报告 · 待锁定')
        if r:
            st.caption('依据、正文或权限已变化。上一版仅供回看，三位参审者须重新审阅。')
    else:
        _votes(r,draft)
    st.caption('参审名单　'+'　·　'.join(m['family'] for m in ((r or {}).get('roster') or signoff.candidates())))
    with st.expander('查看完整送审正文与数据',expanded=not same):
        st.text(draft['text'])
    for issue in draft['blockers']:
        st.warning(issue)
    with st.expander('修订正文或登记异议'):
        st.caption('仅填写允许当前三位本机模型查看的文字。仍有异议时不能锁稿。')
        previous,issues=board.editor(p)
        amend=st.text_area('修订说明和保留意见',value=previous,max_chars=1600,
                           key=key+'revision'+digest(draft['scope'])[:12])
        unresolved=st.text_input('未解决的异议（解决后清空）',value=' '.join(issues),max_chars=450,
                                 key=key+'objection'+digest(draft['scope'])[:12])
        if st.button('应用修订',key=key+'apply'):
            if (amend.strip(),unresolved.strip())!=(previous,' '.join(issues)):
                c['edits']=c.get('edits',0)+1
            c.update(edit_scope=meeting.bound(p),amendment=redact(amend.strip()),objections=[redact(unresolved.strip())] if unresolved.strip() else [])
            meeting.log(p,'更新审议稿及未决事项，重新核对稿件版本。')
            _save()
            st.rerun()
    disabled=meeting.busy(p) or not panel_available()
    if not same and not draft['blockers']:
        reason=st.text_input('本轮改版原因',max_chars=300,key=key+'reason'+digest(draft['scope'])[:12]) if old else ''
        if st.button('锁定本版与参审名单',type='primary',key=key+'freeze',disabled=meeting.busy(p)):
            board.freeze(p,reason=reason or ('依据或正文更新' if old else ''))
            _save()
            st.rerun()
    if same and signoff.retryable(r,draft):
        if st.button('确认恢复未完成席位',key=key+'continue',disabled=disabled or remaining==0):
            signoff.resume(r,draft,reason='用户核对后确认继续本版')
            _save()
            st.rerun()
    if same and r['votes'] and r['votes'][-1]['status'] in signoff._FAILURES:
        failed=r['votes'][-1]['requested']
        spares=[m for m in signoff.candidates() if m not in r['roster']]
        if spares:
            with st.expander('为故障席位重新选择参审者'):
                st.caption('更换后须按新名单核对资料授权，全部席位从头审阅。')
                alt=st.selectbox('替补参审者',spares,format_func=lambda m:m['family'])
                reason=st.text_input('更换原因',key=key+'replacement'+r['id'],max_chars=300)
                if st.button('重新锁定三人名单',disabled=disabled or not reason.strip()):
                    roster=[alt if m['model']==failed else m for m in r['roster']]
                    board.freeze(p,reason=reason,roster=roster)
                    _save()
                    st.rerun()
        else:
            st.caption('当前未接入其他独立参审者。原席位恢复后可按原稿继续。')
    if same and signoff.can_advance(r,draft):
        count=3-sum(v['status']=='ok' for v in r['votes'])
        st.caption(f'本次最多还需 {count} 次本机调用。不会切换至付费服务。')
        if remaining and remaining<count:
            st.caption('剩余次数不足以完成全部席位。已保留原稿和现有表决。')
        if st.button('发起全员会签' if not r['votes'] else '继续会签',type='primary',key=key+'vote',disabled=disabled or remaining<count):
            for _ in range(count):
                if not signoff.can_advance(r,draft):
                    break
                with st.spinner('正在审阅同一版稿件…'):
                    board.vote(p,st.session_state.workspace_visitor,save=_save,access=check_access)
            st.rerun()
    _downloads(p,r,draft)


def render(p):
    import meeting_files_ui,store_analysis_ui
    c=meeting.desk(p)
    def files_changed():
        meeting.source_change(p)
        _save()
    def calculated():
        meeting.log(p,'根据已选材料更新计算与图表，保留无关任务。')
        p.pop('workspace_export',None)
        _save()
    status=board.verdict(p)
    st.html(f'<div class="sl-council"><strong>专家会议</strong><span>{len(c["turns"])} 条议题　·　'
            f'{len(c["files"])} 份补充资料　·　{escape(status)}</span></div>')
    key='room_'+p['id']
    from cloud_review import public_case
    sections=SECTIONS if public_case(p) else SECTIONS[:3]
    if st.session_state.setdefault(key,c.get('section',SECTIONS[0])) not in sections:
        st.session_state[key]=sections[0]
    sec=st.radio('会议操作',sections,key=key,horizontal=True,label_visibility='collapsed')
    c['section']=sec
    if sec==SECTIONS[3]:
        from cloud_review_ui import render as render_cloud
        render_cloud(p)
        return
    remaining=0
    if panel_available():
        try:
            remaining=remaining_calls(st.session_state.workspace_visitor)
            if remaining:
                st.caption(f'今日可用 {remaining} 次本机调用。补充资料和表格复算不消耗次数。')
            else:
                st.caption('今日模型次数已用完，北京时间零点恢复。仍可补资料、复算、下载或保留问题。')
        except ServiceError:
            st.caption('暂时无法核对剩余次数。请先保存问题和现有结果。')
    try:
        if sec==SECTIONS[0]:
            _compose(p,c,remaining)
        elif sec==SECTIONS[1]:
            meeting_files_ui.render(p,files_changed)
            store_analysis_ui.render(p,calculated)
        else:
            _board(p,c,remaining)
        if c['log']:
            with st.expander('会议变更记录'):
                for line in reversed(c['log']):
                    st.text(line['at']+'　'+line['text'])
    except ValueError as exc:
        st.warning(str(exc))


def report_updates(p):
    c=meeting.desk(p)
    data=store_analysis.export(p)
    if not (data or c['rounds'] or c['turns']):
        return
    st.subheader('专家会议 · '+board.verdict(p))
    if data:
        from store_analysis_ui import _results
        _results(store_analysis.current(p))
    visible=[t for t in c['turns'] if t['state']=='已回复' and meeting.visible(p,t['scope'])]
    if visible:
        with st.expander('最新会议答复',expanded=True):
            _event(p,visible[-1],controls=False)
    st.caption('完整审议稿与历史下载在「专家会议 → 会签与版本」。以下保留原始研究。')
