"""Public original lookup in the existing materials view."""
from datetime import datetime
from html import escape
from zoneinfo import ZoneInfo

import streamlit as st

from private_download import download_button
from providers import ServiceError
from public_library import (citation, collect, collect_comparison, comparison_terms, current_study,
                            matching_originals, original_link, search_defaults)
from research_brief import pending


def _start_from_library(pid, panel=False):
    from research_workspace import start_research
    p = st.session_state.workspace_projects.get(pid)
    if p and not p.get('run') and p.get('workspace_kind') == 'ai' and not p.get('research_case'):
        start_research(p, panel=panel)
        st.session_state['view_' + pid] = '研究报告'


def _time(stamp):
    return datetime.fromisoformat(stamp).astimezone(ZoneInfo('Asia/Shanghai')).strftime('%Y-%m-%d %H:%M:%S')


def original_card(row, *, note=''):
    label = ('PDF ' if row.get('page') else '') + row['location']
    with st.container(border=True):
        st.html(f'<div class="sl-original"><span>{escape(row["id"])}</span>'
                f'<strong>{escape(row["title"])}</strong></div>')
        st.caption(f"{row['publisher']} · 发布于 {row['published_at']} · {label}")
        st.text(row['excerpt'])
        if row.get('numeric_rows'):
            st.caption(f"已定位 {len(row['numeric_rows'])} 项指标。可在「研究报告」点击数字核对。")
        with st.container(horizontal=True, vertical_alignment='center'):
            if url := original_link(row):
                st.link_button('打开原文' + (f" · 第 {row['page']} 页" if row.get('page') else ''), url)
            st.caption(note or '摘录来自原文，数字和口径仍需复核。')
        with st.expander('读取记录'):
            st.text(f"读取于 {_time(row['retrieved_at'])}（北京时间）\n{row['url']}\nSHA-256  {row['content_hash']}")
            if row.get('truncated'):
                st.caption('仅在已提取的文本中定位。建议打开原文复核完整上下文。')
            for other in row.get('other_hits', []):
                st.text(f"{other['location']}\n{other['excerpt']}")


def _events(history, has_items):
    if not history:
        return
    batch = history[0].get('batch')
    latest = [e for e in reversed(history[:2]) if e.get('batch') == batch] if batch else history[:1]
    for recent in latest:
        prefix = f"{recent['term']} · " if batch else ''
        if recent.get('error'):
            st.warning(prefix + recent['error'] + (' 此前已读的原文仍保留。' if has_items else ''))
        else:
            text = f"已定位 {recent['result']}。"
            if recent.get('table_fallback'):
                text = '全文表格无法定位，已改用同期官方摘要。' + text
            elif recent.get('failures'):
                text = '首选原文未能读取，已自动补查。' + text
            if recent.get('repeat'):
                text += ' 与已存原文相同，未重复计数。'
            st.success(prefix + text)
    with st.expander('检索记录与未读来源', expanded=any(e.get('error') for e in latest)):
        for event in history:
            status = event.get('error') or '已读取 ' + event['result']
            st.text(f"{_time(event['at'])} · {event['term']} · {event['year']} 年 · {event['calls']} 次请求 · {status}")
            for failure in event['failures']:
                st.text(f"未收录 · {failure['title']} · {failure['reason']}\n{failure['url']}")
        st.caption('保留最近 12 次检索记录。补查会重新查询官方目录，按顺序尝试最多 3 份原文。')


def render_lookup(project, busy=False):
    pid = project['id']
    run = project.get('run') or {}
    study = current_study(project)
    library = project.get('public_library') or dict(items=[], history=[])
    if pending(study['scope']) or run.get('status') == 'needs_clarification':
        st.info('请先在「研究报告」确认研究对象，再检索公开原文。')
        return
    if busy:
        st.caption('当前研究进行中。结束或暂停后可补查原文。')
    else:
        kind, term, year = search_defaults(project)
        if library['history'] and library['history'][0].get('turn') == run.get('id', ''):
            last = library['history'][0]
            kind, term, year = last['kind'], last['term'], last['year']
        token = pid + run.get('id', '')
        selected = st.radio('原文类型', ['上市公司年报', '官方统计公报'], horizontal=True,
                            index=int(kind == 'stats'), key='source_kind_' + token, label_visibility='collapsed')
        reports = selected == '上市公司年报'
        pair = comparison_terms(project) if reports else ()
        choice = 'reports' if reports else 'stats'
        key = token + choice
        with st.form('lookup_' + key, border=False):
            a, b = st.columns([3, 2])
            query = a.text_input('证券简称或六位代码' if reports else '统计关键词',
                                 value=term if kind == choice else '', max_chars=12 if reports else 28,
                                 placeholder='例如，美的集团或 000333' if reports else '例如，新能源汽车',
                                 key='term_' + key)
            max_year = datetime.now(ZoneInfo('Asia/Shanghai')).year - int(reports)
            period = b.number_input('报告年度' if reports else '统计年度', min_value=1990, max_value=max_year,
                                    value=min(max_year, max(1990, year)), step=1, key='period_' + key)
            st.caption('用证券简称、代码和披露时间范围向巨潮资讯检索。全文不可读或无法定位指标表时，尝试查找官方摘要。'
                       if reports else '按关键词查统计年报和近期发布，快递指标优先查国家邮政局年度公报。关键词只在本机匹配。')
            retry = (library['history'] and library['history'][0].get('error')
                     and kind == choice and library['history'][0].get('turn') == run.get('id', ''))
            if pair:
                st.caption('检索两家年报将按所选年度分别查询 ' + ' 和 '.join(pair) + '，不使用单独检索框。')
            with st.container(horizontal=True):
                submit = st.form_submit_button('补查原文' if retry else '检索公开原文',
                                               type='secondary' if pair else 'primary')
                both = pair and st.form_submit_button('检索两家年报', type='primary')
        if submit or both:
            try:
                with st.spinner('正在查找、打开并定位官方原文…'):
                    if both:
                        collect_comparison(project, st.session_state.workspace_visitor, period)
                    else:
                        collect(project, st.session_state.workspace_visitor, choice, query, period)
                from visitor_session import checkpoint
                checkpoint()
                st.rerun()
            except ServiceError as exc:
                st.warning(str(exc))
    _events(library['history'], bool(library['items']))
    if not library['items']:
        st.caption('读到正文后才收录。检索不会调用 AI，也不会发送你的研究问题、讨论或上传资料。')
        return
    current = matching_originals(project, study, project.get('submitted_question') or project['question'])
    if (study['scope']['kind'] == 'comparison'
            and len({r.get('code') for r in current if r.get('issuer')}) < 2):
        st.warning('尚未取得两家企业在当前范围内的年报，暂不能根据单方资料排名。')
    blocked = ''
    if current and not run and not project.get('study_example'):
        from joint_runtime import capacity_message
        blocked = capacity_message()
        if blocked:
            st.info('已读取的原文可以查看和下载。' + blocked)
    with st.container(horizontal=True, vertical_alignment='center'):
        st.markdown(f"**已读取 {len(library['items'])} 份原文**")
        if current and not run:
            from auto_service import inference_options
            if inference_options('public')[0]:
                st.button('用原文开始研究', key='use_originals_' + pid, type='primary',
                          on_click=_start_from_library, args=(pid,), disabled=bool(blocked))
            else:
                st.caption('AI 暂不可用。回到「研究报告」可查看已定位的数字和计算依据。')
            from local_model import panel_available
            if panel_available():
                st.button('三模型独立研究', key='panel_originals_' + pid,
                          on_click=_start_from_library, args=(pid, True),
                          help='本机三款模型分别选取一条原文，提交判断后互读，共 9 次推理。')
        lines = [('历史版本 · ' if r.get('superseded') else '') + citation(r) for r in library['items']]
        download_button('下载原文清单', '\n\n'.join(lines), '原文清单.txt', 'text/plain', key='refs_' + pid)
    st.caption('开始研究或追问时，系统会选取范围匹配的原文摘录。补查不会改写已有报告。')
    for row in library['items']:
        if row.get('superseded'):
            note = '历史版本，已由新原文替代。'
        elif not any(r['id'] == row['id'] for r in current):
            note = '保留备查，未选入当前研究范围。'
        else:
            note = '与当前范围匹配 · 仅供核对摘录'
        original_card(row, note=note)
