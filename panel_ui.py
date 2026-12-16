"""Private, read-only view over the sealed research round."""
from html import escape
import json

import streamlit as st

from independent_panel import LABELS, reading_notes, verified_report
from local_model import panel_available
from private_download import download_button


def launch_panel(project):
    if not panel_available():
        return
    local = project['workspace_kind'] == 'local'
    if not local and not project.get('public_library', {}).get('items'):
        if not project.get('run'):
            st.caption('想比较三个模型的判断？先到资料库检索原文，再点「三模型独立研究」。')
        return
    completed = (project.get('run') or {}).get('status') == 'completed'
    if st.button('三模型独立研究', key='panel_' + project['id'],
                 disabled=local and not project.get('material_consent')):
        from research_workspace import start_research
        start_research(project, project.get('submitted_question'),
                       consent=project.get('material_consent', False), panel=True)
        st.rerun()
    lead = '用当前问题另开一轮。' if completed else ''
    st.caption(lead + '每个模型各选一条材料，独立作答后互读。共 9 次本机推理，不发送给外部模型。')


def progress_panel(run):
    events = run.get('panel', {}).get('events', [])
    counts = [sum(e['phase'] == k and e['status'] == 'ok' for e in events) for k in LABELS]
    st.progress(sum(counts)/9, text='　 · 　'.join(f'{name} {n}/3' for name,n in zip(LABELS.values(),counts)))
    if counts[1] < 3:
        st.caption('提交前，各模型看不到其他回答。收齐三份有效判断后才会互读。')
    if run['status'] not in ('running','completed') and events:
        with st.expander('查看各模型返回状态'):
            for e in events:
                state = '已返回' if e['status'] == 'ok' else '未通过 · ' + e['status']
                st.text(f"{e['sequence']}　{LABELS[e['phase']]}　{e['requested']}　{state}")


def completed_panel(run):
    panel = run['panel']
    if not verified_report(run):
        st.error('三模型记录核对失败，请重新研究。')
        return False
    events, roster = panel['events'], panel['roster']
    picks = [panel['evidence'][ord(e['answer'])-65] for e in events[:3]]
    sources = len({e['source_id'] for e in picks})
    st.subheader('三模型独立研究')
    st.caption(f'3 份独立判断 · 取自 {sources} 份资料 · 已互读，未会签')
    cards = []
    for i, spec in enumerate(roster):
        item = picks[i]
        total = sum(e['usage']['total_tokens'] for e in events[i::3])
        cards.append(f"<div><strong>{escape(spec['family'])}</strong>"
                     f"<span>{item['id']}　{escape(item['label'])}</span>"
                     f"<small>已读另外两份判断 · {total:,} token</small></div>")
    st.html("""<style>
.sl-panel-picks{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(204px,100%),1fr));gap:10px}
.sl-panel-picks div{display:flex;flex-direction:column;gap:7px;padding:14px 16px;
  color:#112b49;background:white;border:1px solid #d5e0ed;border-radius:13px;
  overflow-wrap:anywhere;line-height:1.55}
.sl-panel-picks strong{font-size:17px}
.sl-panel-picks span{font-size:14px;color:#2459aa}
.sl-panel-picks small{margin-top:auto;color:#536782;font-size:13px}
</style><div class="sl-panel-picks">""" + ''.join(cards) + '</div>')
    if len(panel['evidence']) == 1:
        st.caption('本轮只有一条符合条件的材料。三份判断依据同一条摘录。')
    elif sources == 1:
        st.caption(f"从 {len(panel['evidence'])} 条材料中分别取证。三者参考了同一份资料，仍只有一份来源支持。")
    from audit_ui import show
    show(run.get('evidence_audit', []), run['id'], run['report'], plain=True)
    with st.expander('查看互读意见原文 · 仅供复核'):
        st.text(reading_notes(panel))
    with st.expander('核对选材、原文与 9 次返回记录'):
        st.caption('每个模型先从同一目录选一条材料。互读时均收到另外两份原始回答，未见其他互读意见。')
        shown = set()
        for item in picks:
            if item['id'] not in shown:
                shown.add(item['id'])
                st.text(f"{item['id']} / {item['source_id']}　{item['title']}　{item['location']}")
                st.text(item['excerpt'])
        for i, spec in enumerate(roster):
            st.text(spec['model'] + '　' + spec['revision'][:10])
            for e in events[i::3]:
                u = e['usage']
                st.caption(f"{e['sequence']}　{LABELS[e['phase']]}成功　{e['returned_at']}　"
                           f"输入 {u['prompt_tokens']} / 输出 {u['completion_tokens']} token")
        st.caption('本机模型 API 费用 0 美元。核对文件含本轮问题、目录摘录、回答和记录指纹，请妥善保管。')
        download_button('下载三模型核对记录', json.dumps(panel, ensure_ascii=False, indent=2),
                        '三模型核对记录.json', 'application/json', key='panel_audit_' + run['id'])
    return True
