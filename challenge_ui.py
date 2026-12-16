"""One review attached to a chosen original statement. No work on rerun."""
from html import escape
import json

import streamlit as st

from challenge_claims import targets
from challenge_review import (ARCHIVE, MAX_REVIEWS, bundle, dialogue_state, discuss,
                              import_record, investigate, report_section, valid_history)
from local_model import panel_available
from private_download import download_button
from visitor_session import check_access, checkpoint

_STATES = {'matched':'原文已核对','missing':'材料不足','blocked':'未能核对','conflict':'数值待核实'}


def _label(t):
    tag = '互读' if t['phase']=='read' else '独立提交'
    flag = '可核对的疑点 · ' if t['disputed'] else ''
    return f"{flag}第 {t['sequence']} 条 · {t['family']} · {tag}"


def _evidence(t):
    cards=[('待核原话',t['text'])]
    if t['counterexample']:
        cards.append(('原始反例', t['counterexample']))
    html = ''.join(f'<div><strong>{name}</strong><p>{escape(body)}</p></div>' for name,body in cards)
    st.html("""<style>
.sl-check{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(290px,100%),1fr));gap:12px}
.sl-check div{border:1px solid #d5e0ed;background:#f7faff;border-radius:12px;padding:14px 17px}
.sl-check strong{font-size:14px;color:#2459aa}
.sl-check div+div{background:#f2faf8;border-color:#cfe9de}
.sl-check div+div strong{color:#106449}
.sl-check p{color:#142d4b;line-height:1.75;font-size:15px;overflow-wrap:anywhere;white-space:pre-wrap;margin:6px 0 0}
</style><div class="sl-check">"""+html+'</div>')
    if not t['disputed']:
        st.caption('未发现可定位的反例。可以复核依据，无需假定有人反对。')
    elif t['reason']:
        st.caption(t['reason'])


def _results(row,*,history=False):
    s,t=row['source'],row['target']
    if history:
        _evidence(t)
        st.text(t['question'])
    if t['focus']:
        st.text('追加问题　'+t['focus'])
    label=f"第 {row['number']} 次复核 · {_STATES[s['status']]} · {row['decision']}"
    if s['status']=='matched':
        st.success(label)
    else:
        st.warning(label)
    st.text(row['basis'])
    st.text(s['reason'])
    if s.get('title'):
        st.text('　'.join(v for v in (s['title'],s.get('published'),s.get('location')) if v))
    if s.get('computed'):
        st.caption('按补查原值复算　'+s['computed'])
    if s.get('url'):
        st.link_button('打开补查原文',s['url'])
    if s.get('excerpt'):
        st.text(s['excerpt'])
    st.caption(f"公开请求 {s['calls']} 次　·　{dialogue_state(row)}")
    if row.get('dialogue'):
        for event in row['dialogue']:
            label='提出质询' if event['phase']=='challenge' else '原作者回应'
            st.markdown(f"**{label} · {event['family']}**")
            if event['status']=='ok':
                st.text(event['answer'])
            elif event['status'] in ('not_a_question','off_topic','unresolved'):
                st.warning('这段回复未直接核对疑点，已停止后续调用。保留原始回执供复核。')
                st.text(event['answer'])
            else:
                st.warning('未取得可采用的回答，未继续调用。')
            st.caption('　'.join([event['actual_model'] or '无已确认型号',event['status'],
                                  str(event['usage'].get('total_tokens','未报告'))+' token']))
        st.caption('模型发言按原话记录。上面的处理理由来自对原始证据的核对，不代表会签。')


def _save():
    check_access()
    checkpoint()
    if st.session_state.get('_save_error'):
        raise ValueError('当前记录未保存，请先检查访客项目的保存状态。')


def _download(owner,key):
    with st.container(horizontal=True):
        download_button('下载质询记录', report_section(owner), '交叉质询与补查.txt',
                        'text/plain',key='review_text_'+key)
        download_button('下载核对文件',json.dumps(bundle(owner),ensure_ascii=False,indent=2),
                        '质询核对记录.json','application/json',key='review_json_'+key)
    st.caption('核对文件含原始问答、材料摘录、补查及调用回执。请妥善保管。')


def review_section(p,owner,*,readonly=False):
    if not valid_history(owner):
        st.error('原始提交与质询记录不一致，已停止后续调用和导出。')
        return False
    panel=owner['panel']
    choices=targets(panel)
    if not choices:
        return True
    key=p['id']+'_'+panel['run_id']+('_archive' if owner.get('archived') else '')
    rows=owner.get('reviews',[])
    local=p['workspace_kind']=='local'
    readonly=readonly or bool(owner.get('data_stale'))
    if readonly and not rows:
        return True
    st.divider()
    st.subheader('交叉质询与补查')
    if not readonly:
        disputes=sum(t['disputed'] for t in choices)
        if disputes:
            st.caption(f'发现 {disputes} 条可对照原话的疑点。先对照反例，再补查资料，最后可请模型回应。')
        else:
            st.caption('暂未发现可证实的分歧。选择一条判断可复核其证据。')
        default = next((i for i,t in enumerate(choices) if rows and t['sequence']==rows[-1]['target']['sequence']),0)
        selection=st.selectbox('选择要核对的原话',choices,index=default,format_func=_label,key='claim_'+key)
        _evidence(selection)
        st.text('核对问题　'+selection['question'])
        previous = next((r['target']['focus'] for r in reversed(rows)
                         if r['target']['sequence']==selection['sequence']), '')
        focus=st.text_input('追加一个问题（可选）',value=previous,max_chars=240,key='focus_'+key+str(selection['sequence']),
                            placeholder='补充想请原作者解释的地方，仅用于本机质询')
        consent = not local or p.get('material_consent') is True
        full=len(rows)>=MAX_REVIEWS
        if not consent:
            st.caption('请在资料库确认允许 AI 分析当前资料。')
        if full:
            st.caption('已保存 12 条补查，建议下载记录后另开一轮。')
        lead='重查上传资料' if local else '补查公开原文'
        if st.button(lead,key='probe_'+key,type='primary',disabled=not consent or full):
            try:
                check_access()
                with st.spinner('正在定位对应指标、核对原值和口径…'):
                    investigate(p,owner,selection['sequence'],st.session_state.workspace_visitor,focus=focus)
                _save()
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))
        st.caption('只重读本项目已授权的资料，不联网。' if local else
                   '只向官方目录查询对应企业或统计条目，不发送研究问题、追加问题和聊天内容。')
    if rows:
        last=rows[-1]
        same=not readonly and last['target']['sequence']==selection['sequence']
        if same:
            _results(last)
            if (not last.get('attempt_id') and last['source']['status'] in ('matched','conflict')
                    and panel_available()):
                changed=' '.join(focus.split())!=last['target']['focus']
                if changed:
                    st.caption('追加问题已变动，请重新补查以绑定本次问题。')
                if st.button('发起双模型质询',key='ask_'+key+'_'+last['digest'][:12],
                             disabled=not consent or changed):
                    try:
                        with st.spinner('正在核对原话并等待原作者回应…'):
                            discuss(p,owner,st.session_state.workspace_visitor,last['digest'],save=_save,access=check_access)
                        _save()
                        st.rerun()
                    except ValueError as exc:
                        st.error(str(exc))
                st.caption('本机最多调用 2 次。先由另一款模型核对，再请原作者回应。')
        history=rows[:-1] if same else rows
        for row in reversed(history):
            t=row['target']
            label=f"第 {row['number']} 次复核 · 第 {t['sequence']} 条 · {t['family']} · {row['decision']}"
            with st.expander(label,expanded=readonly and row is last):
                _results(row,history=True)
        _download(owner,key)
    return True


def archive_section(project):
    """External receipts are kept outside the workspace's actual model history."""
    owner=project.get(ARCHIVE)
    if not owner and (not panel_available() or project.get('run')):
        return
    if not owner:
        with st.expander('复核已下载的三模型记录'):
            st.caption('请用相同的研究问题。载入三模型记录后可补查原文。载入已完成的质询核对文件，只读回看，不再检索或调用模型。')
            raw=st.file_uploader('三模型记录或质询核对文件（JSON）',type=['json'],key='archive_file_'+project['id'])
            if st.button('载入历史记录',disabled=not raw,key='load_review_'+project['id']):
                try:
                    import_record(project,raw.getvalue())
                    _save()
                    st.rerun()
                except ValueError as exc:
                    st.error(str(exc))
        return
    st.subheader('历史记录复核')
    if owner.get('replay'):
        st.caption('只读回看 · 所有回复与补查均来自导入文件。仅核对内部一致性，未认证来源。此次未联网或调用模型。')
    else:
        st.caption('已检查文件内部一致性，未认证文件来源。原来的 9 次调用来自历史记录，本次没有重新运行。')
    if review_section(project,owner,readonly=bool(project.get('run') or owner.get('replay'))) and owner.get('reviews'):
        from challenge_review import archive_report
        from workspace_ui import report_downloads
        stamp=('archive',owner['reviews'][-1]['digest'],project['data_version'])
        report_downloads(project,archive_report(project),stamp,archive=True)
