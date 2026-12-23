"""Interactive, project-isolated method review. Never dispatch a research job here."""

from hashlib import sha256
from html import escape

import streamlit as st

from investment_check import SCHEDULE_COLUMNS, SENSITIVITY_COLUMNS, analyze
from method_advisor import CARDS, describe, names
from private_download import download_button
from research_brief import followup_study


def _summary(advice, preview=False):
    first = CARDS[advice['methods'][0]]
    sector = advice['profile']
    chips = ''.join(f'<span>{escape(m["name"])}</span>' for m in sector['metrics'])
    change = ''
    if advice.get('changed'):
        prior = names({'methods': advice['prior']})
        change = f'<small>此前建议　{escape(prior)}</small>'
    title = '预览方法' if preview else '建议方法'
    st.html(
        f"""<section class="sl-method">
      <div class="sl-method-body"><div class="sl-method-head">{title} · 按问题匹配</div>
      <strong>{escape(names(advice))}</strong>{change}<p>{escape(first['why'])}</p></div>
      <div class="sl-method-sector"><div class="sl-method-head">{escape(sector['label'])} · 优先核对</div>
      <div class="sl-metrics">{chips}</div></div>
      <div class="sl-needs"><b>待核资料</b><div>{escape(first['needs'])}</div></div>
      </section>"""
    )
    if advice.get('company_needed'):
        st.caption('要判断企业自身的资源和行动方案，还需明确企业名称或业务单元。')


def _detail(advice):
    def item(index, title, lead, rows):
        detail = ''.join(f'<dt>{name}</dt><dd>{escape(value)}</dd>' for name, value in rows)
        return (
            f'<li><span>{index:02d}</span><div><strong>{escape(title)}</strong>'
            f'<p>{escape(lead)}</p><dl>{detail}</dl></div></li>'
        )

    parts = []
    for i, key in enumerate(advice['methods'], 1):
        card = CARDS[key]
        parts.append(
            item(
                i,
                card['name'],
                card['goal'],
                [
                    ('选用理由', card['why']),
                    ('怎样核对', card['check']),
                    ('待核资料', card['needs']),
                    ('判断边界', card['limit']),
                    ('资料不足时', card['fallback']),
                ],
            )
        )
    sector = advice['profile']
    parts.append(
        item(
            len(parts) + 1,
            sector['label'] + ' · 指标口径',
            sector['reason'],
            [(m['name'], m['check'] + '。所需资料包括' + m['needs'] + '。') for m in sector['metrics']],
        )
    )
    st.html('<ol class="sl-tasks sl-method-detail">' + ''.join(parts) + '</ol>')


def _table(title, columns, rows):
    st.markdown('**' + title + '**')
    st.table([dict(zip(columns, row)) for row in rows])
    alignment = ['---'] + ['---:'] * (len(columns) - 1)
    lines = ['| ' + ' | '.join(row) + ' |' for row in [columns, alignment, *rows]]
    return ['', '### ' + title, '', *lines]


def _valuation(result):
    unit = result['unit']
    cols = st.columns(4)
    cols[0].metric('净现值（' + unit + '）', result['npv'])
    label = '无解' if result['irr_status'] == 'absent' else '多次变号'
    cols[1].metric('内部收益率（IRR）', result['irr'] or label)
    cols[2].metric('静态回收期', result['payback'] or '期内未收回')
    cols[3].metric('折现回收期', result['discounted_payback'] or '期内未收回')
    st.write(result['summary'])
    st.caption(result['assumption'] + result['irr_detail'])
    appendix = [
        '## 项目投资试算 · 仅按输入假设计算', '', result['summary'], '',
        result['assumption'], '', result['irr_detail'], '', result['text'],
    ]
    rows = [[item['label'], item['npv'], item['delta']] for item in result['sensitivity']]
    appendix += _table(f'净现值敏感性（{unit}）', SENSITIVITY_COLUMNS, rows)
    st.caption(result['sensitivity_note'])
    appendix += ['', result['sensitivity_note']]
    appendix += _table(f'逐年折现现金流 DCF（{unit}）', SCHEDULE_COLUMNS, result['schedule'])
    st.caption(result['text'])
    return '\n\n' + '\n'.join(appendix)


def _send_scenario(project, key, cost, flows, years, rate, unit):
    """Opt in to one new meeting only. The standalone calculator has no send path."""
    from joint_decision import encode
    from joint_engine import validate_input
    from research_workspace import start_research

    try:
        excerpt = encode(cost, flows, years, rate, unit)
        validate_input('', [excerpt])
    except ValueError as error:
        st.warning(str(error))
        return
    run = project["run"]
    route = run["joint"]["route"]
    target = run["joint"]["target"]
    st.markdown('**把这组假设带入下一轮研究**')
    st.text("研究对象　" + target)
    st.code(excerpt, language=None)
    question = st.text_input(
        "希望下一轮重点核对什么？",
        "沿用上轮研究对象和期间。结合授权的项目试算，复核投资的现金流、销量与库存。给出财务和战略依据及停止条件。",
        max_chars=500, key=key + "question")
    recipient = "六个本机模型" if route == "local" else "六家外部云端模型"
    st.caption("仅提交上方试算输入和追问。研究会重新检索与表决，资料会保留在新版报告和项目历史中。请勿提交敏感信息。")
    stamp = sha256(repr((target, run["id"], route, excerpt, question)).encode()).hexdigest()
    grant = st.checkbox("允许" + recipient + "在下一轮使用本次假设", key=key + stamp)
    from joint_runtime import capacity_message
    blocked = capacity_message() if route == "cloud" else ""
    if blocked:
        st.info(blocked)
    if st.button("用这组假设重新研究", key=key + "submit", disabled=bool(blocked) or not grant or not question.strip()):
        if start_research(project, question, consent=True, joint_parts=(excerpt,)):
            st.rerun()
        st.error(project["workspace_error"])


def _calculator(key, *, opened, project=None):
    """Only explicit assumptions. No automatic extraction, sharing or persistence."""
    with st.expander('投资测算 · 净现值、内部收益率、回收期与敏感性', expanded=opened):
        if project is None:
            st.caption('以下假设只用于本页试算和下载。不会写入研究报告或发给模型。修改数字后按回车复算。')
        else:
            st.caption('试算只在本页进行。确认并点击重新研究后，才会把假设交给六席。')
        cols = st.columns(4)
        unit = cols[0].selectbox('金额单位', ['万元', '元', '亿元'], key=key + 'unit')
        cost = cols[1].text_input('期初投入', placeholder='正数', key=key + 'cost', max_chars=48)
        years = cols[2].text_input('项目期限（年）', placeholder='整数', key=key + 'years', max_chars=4)
        rate = cols[3].text_input('年折现率（%）', placeholder='8 表示 8%', key=key + 'rate', max_chars=48)
        flows = st.text_input(
            '各年末增量净现金流',
            placeholder='按年份用逗号分隔，支出填负数，金额不加千分位',
            key=key + 'flows',
            max_chars=3200,
        )
        try:
            result = analyze(cost, flows, years, rate, unit)
        except ValueError as exc:
            st.warning(str(exc))
            return '\n\n## 情景试算\n\n输入有误，本次未计算。'
        if result['status'] == 'complete':
            appendix = _valuation(result)
            download_button('下载投资试算', appendix.strip() + '\n', '项目投资试算.md', 'text/markdown',
                            key=key + 'valuation')
            if project is not None:
                _send_scenario(project, key, cost, flows, years, rate, unit)
            return appendix
        st.write(result['text'])
        columns = ['年序号', f'净现金流（{unit}）', f'折现值（{unit}）']
        appendix = ['## 情景试算 · 仅按输入假设计算', '', result['text']]
        if result['rows']:
            appendix += _table('已填现金流', columns, result['rows'])
        return '\n\n' + '\n'.join(appendix)


def _card(study, key, *, preview=False):
    advice = study['advice']
    _summary(advice, preview)
    appendix = (
        _calculator(key, opened=advice['methods'][0] == 'investment')
        if 'investment' in advice['methods']
        else ''
    )
    with st.expander('分析步骤与指标口径' if not preview else '预览步骤与指标口径'):
        st.caption('这些是建议核对的项目。已核验的事实及计算请以研究记录为准。')
        _detail(advice)
        label = '预览' if preview else '本轮'
        if st.button('整理' + label + '方法清单', key=key + 'make'):
            st.session_state[key + 'ready'] = True
        if st.session_state.get(key + 'ready'):
            heading = (
                f"# {label}方法清单\n\n研究范围　{study['scope']['label']}\n\n程序匹配，仅作核对计划。\n\n"
            )
            content = heading + describe(advice).replace('\n', '  \n') + appendix + '\n'
            download_button(
                '下载' + label + '方法清单', content, '分析方法.md', 'text/markdown', key=key + 'file'
            )


def render(project, study):
    run = project.get('run') or {}
    token = str((run.get('id'), run.get('question'), study['scope']['label'], study['advice']['methods']))
    prefix = 'methods_' + project['id'] + '_' + sha256(token.encode()).hexdigest()[:10] + '_'
    _card(study, prefix)
    with st.expander('换个问题看方法'):
        st.caption('沿用当前研究对象，也可以直接指定其他行业。只预览方法，不调用模型、不更改原研究。')
        with st.form(prefix + 'form'):
            question = st.text_input(
                '试问', placeholder='例如，企业自身优势能保持多久？', key=prefix + 'ask', max_chars=500
            )
            submit = st.form_submit_button('预览方法')
        memory = prefix + 'preview'
        if submit:
            st.session_state[memory] = question.strip()
        current = st.session_state.get(memory)
        if current == '':
            st.caption('请输入要比较的问题。')
        if current:
            proposal = followup_study(project, current, study)
            st.text('预览范围　' + proposal['scope']['label'] + '　·　' + current)
            if proposal.get('advice'):
                _card(proposal, prefix + sha256(current.encode()).hexdigest()[:12] + '_', preview=True)
            else:
                st.info('研究范围尚不明确。请写出企业全称、上市代码或要比较的两个对象。')
