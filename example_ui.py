"""Public practice cases inside the existing AI research workspace."""

import streamlit as st

import capacity_project as expansion
import example_report as pages
from study_examples import (
    EXAMPLES,
    fingerprint,
    frozen,
    label,
    new_example,
    report_for,
    update_capacity,
)


def _open(code, params=None):
    from workspace_ui import save_project

    save_project(new_example(code, params))
    st.session_state.workspace_input_error = ''


def home():
    st.html(pages.STYLE)
    st.subheader('研究案例')
    st.caption('前三份是按已有披露整理的案例，扩产项目使用虚构假设。打开和试算不调用 AI。要重新查证资料，请在上方输入问题并开始研究。')
    for col, (code, (field, subject, desc, _)) in zip(st.columns(4, gap='small'), EXAMPLES.items()):
        with col.container(border=True):
            st.html(
                f'<div class="ex-start"><b>{field}</b><strong>{subject}</strong><span>{desc}</span></div>'
            )
            st.button(
                '打开' + field[:2] + '案例',
                key='example_' + code,
                on_click=_open,
                args=(code,),
                icon=':material/arrow_forward:',
                width='stretch',
            )


def _preset(p, key, name):
    params = expansion.PRESETS[name]
    if frozen(p):
        return
    update_capacity(p, params)
    for k, v in params.items():
        st.session_state[key + k] = v


def _scenario(p):
    key = 'plant_' + p['id'] + '_'
    params = p['study_example']['params']
    if frozen(p):
        st.caption('本版已关联会议。继续测算可另存一份输入，原议题、资料和会签仍保留在本项目。')
        st.button('另建方案继续测算', key=key + 'copy', on_click=_open, args=('capacity', params.copy()))
        return
    st.caption('虚构项目 · 五年期税前现金流。选择预设会重置八项假设，直接修改单项按回车复算。')
    with st.container(horizontal=True):
        for name, pack in expansion.PRESETS.items():
            st.button(
                name + ' · ' + str(pack['util']) + '%', key=key + name, on_click=_preset, args=(p, key, name)
            )
    values = {}
    fields = list(expansion.FIELDS.items())

    def row(items):
        for col, (field, (caption, lo, hi, _, step)) in zip(st.columns(4), items):
            st.session_state.setdefault(key + field, params[field])
            values[field] = col.number_input(caption, min_value=lo, max_value=hi, step=step, key=key + field)

    row(fields[:4])
    with st.expander('设备投入、固定支出、营运资金与产能'):
        row(fields[4:])
    update_capacity(p, values)


def _jump(pid):
    from council_ui import SECTIONS

    st.session_state['view_' + pid] = '专家会议'
    st.session_state['room_' + pid] = SECTIONS[0]


def render(p, view):
    code = p['study_example']['code']
    st.html(pages.STYLE)
    if view == '研究报告' and code == 'capacity':
        _scenario(p)
    doc = report_for(p)
    token = fingerprint(doc)[:10]
    if view != '研究报告':
        st.caption(f'{label(doc)}　·　{token}　·　此页为案例底稿，未执行实时研究或模型会签。')
    if view == '资料库':
        if doc['sources']:
            st.subheader('公开披露与核对位置')
            st.html(pages.sources(doc))
        else:
            st.subheader('试算假设')
            st.html(pages.assumptions(doc['sections'][-1], doc))
        st.subheader('计算底稿')
        st.html(pages.checks(doc))
        st.caption('需要追加资料时，请到「专家会议」选择「补充资料」，按用途授权。')
        return
    if view == '讨论记录':
        from council_ui import _event
        from workspace_ui import _discussion

        for t in (p.get('council') or {}).get('turns', []):
            _event(p, t, controls=False)
        _discussion(p)
        return
    if p.get('council'):
        from council_ui import report_updates

        report_updates(p)
    from deliver_ui import dashboard
    from deliver_document import example

    dashboard(p, example(p))
    st.button(
        '打开案例会议',
        key='ask_' + p['id'],
        on_click=_jump,
        args=(p['id'],),
        help='可保留问题、上传补充材料或管理历史稿件。打开案例会议不会发起新的 AI 研究。',
    )
    from method_advisor import describe
    from research_brief import study_for

    plan = study_for(p, p['question'])
    if plan.get('advice'):
        with st.expander('本题适用的分析方法'):
            st.caption('依据问题匹配的方法建议。实际采用的口径请查看计算底稿。')
            st.text(describe(plan['advice']))
