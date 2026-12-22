"""One owner's report surface. Render only validated, still-visible material."""

from html import escape as esc
from pathlib import Path
import re
import streamlit as st
import analyst_view
import deliver_document as document
import example_report as pages
from private_download import download_button
from study_examples import EXAMPLES, fingerprint
from visitor_session import check_access, checkpoint

STYLE = Path(__file__).parent / 'assets' / 'deliver.css'
TYPES = {
    'docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'pdf': 'application/pdf',
    'md': 'text/markdown',
    'html': 'text/html',
}


def _jump(pid, index):
    from council_ui import SECTIONS

    st.session_state['view_' + pid] = '专家会议'
    st.session_state['room_' + pid] = SECTIONS[index]


def _edition(p, doc):
    return analyst_view.attach(doc, p['id'], st.session_state.get('analyst_entries', {}))


def _toolbar(p, doc, *, slot, stamp=None):
    """Single cache entry per project. File bytes cannot outlive or cross a version on screen."""
    from deliver_formats import build

    token = fingerprint(doc)
    uid = slot + '_' + p['id'] + '_' + token[:16]
    filename = re.sub(r'[^\w.\-\u3400-\u9fff]+', '-', doc['title'])[:38] + '-' + doc['basis'][:10]
    if doc.get('author_note'):
        filename += '-' + doc['edition'][-8:]

    def file(label, fmt, data):
        download_button(label, data, filename + '.' + fmt, TYPES[fmt], key='dl_' + uid + fmt)

    st.html(f'<div class="dl-ed"><span>{esc(doc["status"])}</span><b>{esc(doc["edition"])}</b></div>')
    cached = p.get('workspace_export') or {}
    if cached.get('token') != token:
        cached = {}
    case = doc['code'] in EXAMPLES
    with st.container(horizontal=True, key='deliver_files_' + uid):
        make = st.button('生成 PDF / Word 下载', key='typeset_' + uid, icon=':material/description:')
        excel = st.button('生成 Excel', key='excel_' + uid, icon=':material/table_view:')
        file(
            '下载核对清单 MD' if slot == 'proof' else ('下载 Markdown' if case else '下载 Markdown 报告'),
            'md',
            build(doc, 'md'),
        )
        if case:
            file('下载图文报告', 'html', pages.html(doc))
    if make or excel:
        check_access()
        try:
            with st.spinner('正在核对本版数据并生成文件…'):
                if make:
                    addition = dict(pdf=build(doc, 'pdf'), docx=build(doc, 'docx'))
                else:
                    from deliver_workbook import build as workbook

                    addition = dict(xlsx=workbook(doc))
            check_access()
            cached = p['workspace_export'] = dict(
                cached, stamp=stamp or (slot, token), token=token, **addition
            )
        except Exception:
            st.error('文件未能生成。已保留本版正文，可先下载 Markdown。')
    if cached:
        with st.container(horizontal=True, key='deliver_ready_' + uid):
            for fmt, txt in (('pdf', 'PDF'), ('docx', 'Word'), ('xlsx', 'Excel')):
                if fmt in cached:
                    file('下载 ' + txt, fmt, cached[fmt])
        if 'xlsx' in cached and doc['code'] == 'capacity':
            st.caption('在 Excel 的「输入假设」修改数值。年折现率填 12 表示 12%，「研究结论」会随之重算。')


def exports_for_round(p, r, historical=False):
    doc = document.council(p, r, historical)
    _toolbar(p, doc, slot='prior' if historical else 'board')


def _annotate(p, doc):
    pid = p['id']
    ledger = st.session_state.setdefault('analyst_entries', {})
    basis = doc['basis']
    entries = ledger.get(pid, {})
    entry = entries.get(basis, {})
    key = 'opinion_' + pid + basis[:16] + entry.get('receipt', '')[:8]
    st.caption('只保存本人确认的内容。署名随本版报告下载，不会发给模型，也不会改动会签稿。切换前请先保存。')
    if entries and not entry:
        st.caption('其他版本的署名观点没有带入本版。')
    with st.form(key, enter_to_submit=False):
        values = {}
        values['name'] = st.text_input(
            '署名', value=entry.get('name', ''), max_chars=40, placeholder='姓名或笔名'
        )
        for field, label, placeholder in [
            ('judgment', '个人判断', '你认为最值得行动的发现是什么？依据在哪里？'),
            ('dissent', '异议与保留意见（选填）', '哪些解释存在不确定性？'),
            ('plan', '验证计划（选填）', '补哪份资料、核对什么指标、什么情况会改变判断？'),
        ]:
            values[field] = st.text_area(
                label,
                value=entry.get(field, ''),
                height=98,
                max_chars=analyst_view.FIELDS[field],
                placeholder=placeholder,
            )
        ok = st.checkbox('我确认以上内容由本人撰写，同意在本版报告中署名')
        sent = st.form_submit_button('确认署名并保存', type='primary')
    if sent:
        try:
            check_access()
            analyst_view.confirm(ledger, pid, basis, values, confirmed=ok)
            p.pop('workspace_export', None)
            checkpoint()
            st.rerun()
        except ValueError as exc:
            st.warning(str(exc))
    if entry:
        if st.button('移除本版署名与观点', key=key + '_remove'):
            check_access()
            analyst_view.withdraw(ledger, pid, basis)
            p.pop('workspace_export', None)
            checkpoint()
            st.rerun()


def _meeting(p):
    import expert_meeting
    import council_ui
    from deliver_history import retained, official

    c = expert_meeting.desk(p)
    with st.container(horizontal=True):
        from cloud_review import public_case
        actions = ['查看会议记录', '补充资料', '会签与版本']
        if public_case(p):
            actions.append('公开稿会审')
        for idx, name in enumerate(actions):
            st.button(name, key='inline_go_' + p['id'] + str(idx), on_click=_jump, args=(p['id'], idx))
    latest = next(
        (x for x in reversed(c['turns']) if x['state'] != '已撤回' and expert_meeting.visible(p, x['scope'])),
        None,
    )
    if latest and latest['state'] != '已回复':
        st.text('最近议题 · ' + latest['state'] + '　' + latest['question'])
    elif latest:
        text, checked = expert_meeting.reviewed_answer(p, latest)
        st.text(('程序复算' if checked else '专家意见 · 需复核') + '　' + text)
    if c['rounds']:
        approved = official(p)
        if approved:
            with st.expander(f"查看正式报告 · 第 {approved['version']} 版"):
                st.text(approved['draft']['text'])
                exports_for_round(p, approved, historical=True)
        elif retained(p):
            st.caption('已锁定的报告尚未全员通过。可在「会签与版本」比较差异。')
    try:
        council_ui._compose(p, c, council_ui.remaining_for_inline(), inline=True)
    except ValueError as exc:
        st.warning(str(exc))


def _check_data(doc):
    if doc['checks']:
        st.html(pages.checks(doc))
    elif doc.get('delivery_count'):
        rows = [s for s in doc['sections'][doc['delivery_count']:] if s['title'] in
                ('原文数字核对', '数字依据与复算', '独立复算', '工具计算与原始字段')]
        if rows:
            st.html(pages.chapters(dict(doc, sections=rows, gaps=[])))
        else:
            st.caption('分项结论的依据见研究报告中的资料编号。')
    elif not doc.get('audit_rows'):
        st.caption('本版无独立复算表。可对照正文及原始资料核实。')
    if doc['sources']:
        st.subheader('原始资料')
        for ref in doc['sources']:
            title = '[' + str(ref['id']) + '] ' + ref['title']
            if ref['url']:
                st.link_button(title, ref['url'])
            else:
                st.text(title)
            if ref['locator'] or ref['excerpt']:
                st.text('　'.join(filter(None, [str(ref['locator']), ref['excerpt']])))
    elif doc['code'] == 'capacity':
        st.caption('本项目为虚构测算，全部假设可在下表核对。')
        st.html(pages.assumptions(doc['sections'][-1], doc))
    elif doc.get('audit_rows'):
        st.caption('数据位置见本页数字依据中的原始资料。')


def _perspective(doc):
    if doc['code'] == 'capacity':
        return '情景对比', [doc['sections'][1]]
    return '行业对标', [s for s in doc['sections'] if s['title'].startswith(('行业参照', '行业对标'))]


def _focus(p, d):
    if d.get('chart'):
        st.html('<div class="ex">' + pages._chart(d) + '</div>')
    if d['code'] in EXAMPLES:
        chapters = d['sections']
        names = ['全部章节'] + [s['title'] for s in chapters]
        name = st.selectbox('查看专业板块', names, key='chapter_' + p['id'])
        selection = chapters if name == names[0] else [chapters[names.index(name) - 1]]
        st.html(pages.chapters(dict(d, sections=selection)))
    elif d.get('audit_rows'):
        st.caption('指标来自本版逐条复核的资料。存在冲突的数据保留在依据中，不纳入趋势图。')
    elif not d.get('chart'):
        st.caption('暂无可直接对比的同口径数值，研究内容见下方原文。')


def _original_url(source):
    try:
        return pages.source_url(source.get('url', ''))
    except ValueError:
        # Old snapshots can retain a citation even when the URL is unavailable.
        return ''


def _professional_view(section, sources):
    """Show the same sealed text and source IDs as the download, in smaller reading units."""
    by_id = {s['id']: s for s in sources}
    title = section['title']
    html = ['<section class="dl-analysis"><h3>' + esc(title) + '</h3>']
    for paragraph in section['body'].split('\n\n'):
        lines = paragraph.splitlines()
        if not lines:
            continue
        first, _, detail = lines[0].partition('　')
        if not detail or first.startswith('选用'):
            note = 'gap' if first == '待补资料' else 'intro'
            html.append(f'<p class="{note}">' + '<br>'.join(esc(x) for x in lines) + '</p>')
            continue
        links = []
        for sid in re.findall(r'\[(S[1-9]\d*)\]', first):
            source = by_id.get(sid, {})
            url = _original_url(source)
            if url:
                hint = esc(source.get('locator') or source.get('title', ''))
                links.append(f'<a title="{hint}" href="{esc(url)}" target="_blank" rel="noopener noreferrer">[{sid}]</a>')
            else:
                links.append(f'<span>[{sid}]</span>')
        label = re.sub(r'\[S[1-9]\d*\]', '', first).strip()
        html.append('<article><header><b>' + esc(label) + '</b>' + ''.join(links)
                    + '</header><p>' + esc(detail) + '</p>')
        if len(lines) > 1:
            more = '查看方法与适用条件' if '战略' in title else '查看计算依据与适用条件'
            html.append('<details><summary>' + more + '</summary><p>'
                        + '<br>'.join(esc(x) for x in lines[1:]) + '</p></details>')
        html.append('</article>')
    return ''.join(html) + '</section>'


def dashboard(p, doc, *, stamp=None, meeting=True, slot='report'):
    st.html(pages.STYLE)
    st.html(STYLE)
    d = _edition(p, doc)
    code = d['code']
    body_count = d.get('delivery_count')
    if body_count:
        st.subheader(d['title'])
    _toolbar(p, d, slot=slot, stamp=stamp)
    if (p.get('council') or {}).get('rounds') and meeting:
        from deliver_history import official

        approved = official(p)
        if approved:
            st.info(f"第 {approved['version']} 版仍为正式报告，当前分析单独保留。")
        if st.button('查看会签与版本差异', key='ledger_' + p['id'], on_click=_jump, args=(p['id'], 2)):
            return
    st.caption(d['boundary'])
    if d['kpis'] or d['summary']:
        st.html(pages.overview(dict(d, chart=None)))
    if d.get('author_note'):
        note = esc(d['author_note']).replace('\n', '<br>')
        st.html('<aside class="dl-note"><strong>分析师个人观点</strong><div>' + note + '</div></aside>')
    if body_count:
        compare, rows = '审议记录', d['sections'][body_count:]
        options = ['研究报告', compare, '计算与出处']
    else:
        compare, rows = _perspective(d)
        options = ['分析概览', compare, '计算与出处']
    panels = []
    if slot == 'joint':
        from joint_professional import panel_titles

        panels = [s for s in d['sections'] if s['title'] in panel_titles()]
        if panels:
            # Never hide the main voted manuscript or the calculations in the
            # downloadable copy. This selector is just a reading shortcut.
            if not body_count:
                compare, rows = '研究记录', [s for s in d['sections'] if s not in panels]
                options = ['专业分析', compare, '计算与出处']
            else:
                options.insert(1, '专业分析')
    if slot == 'report' or meeting:
        options.append('专家追问')
    options.append('个人观点')
    with st.container(key='deliver_nav_' + slot + '_' + p['id']):
        view = st.radio(
            '报告内容',
            options,
            horizontal=True,
            key='section_' + slot + p['id'],
            label_visibility='collapsed',
            width='stretch',
        )
    if view == '专业分析':
        from joint_decision import DECISION, INVESTMENT, active
        # Older sector reports may not contain comparable company financials.
        choices = [s['title'] for s in panels]
        lead = next((i for i, s in enumerate(panels) if re.search(r'\[S[1-9]\d*\]', s['body'])), 0)
        if DECISION in choices:
            lead = choices.index(DECISION)
        selected = st.selectbox('选择分析板块', choices, index=lead,
                                key='professional_' + slot + '_' + p['id'])
        parts = [s for s in panels if s['title'] == selected]
        for section in parts:
            st.html(_professional_view(section, d['sources']))
        ids = set(re.findall(r'\[(S[1-9]\d*)\]', ' '.join(s['body'] for s in parts)))
        if ids:
            with st.expander('核对本板块引用的资料'):
                for source in d['sources']:
                    if source['id'] in ids:
                        st.text('[' + source['id'] + '] ' + source['title'] + '　' + source.get('locator', ''))
                        st.text(source.get('excerpt', ''))
                        if url := _original_url(source):
                            st.link_button('查看原文 · ' + source['id'], url)
        current = p.get('run') or {}
        if (active(current) and current.get('status') in ('partial', 'completed')
                and not current.get('data_stale') and (not stamp or stamp[0] == current.get('id'))):
            if selected==DECISION:
                st.caption('要更换投资假设，请在上方选择「投资分析与敏感性」。')
            if selected==INVESTMENT:
                from method_ui import _calculator
                _calculator('decision_' + current['id'] + '_', opened=True, project=p)
    elif view == '研究报告':
        st.html(pages.chapters(dict(d, sections=d['sections'][:body_count], gaps=[])))
    elif body_count and view == compare:
        from joint_ui import WORKPAPER
        audit = [s for s in rows if s['title'] != WORKPAPER]
        st.html(pages.chapters(dict(d, sections=audit, gaps=[])))
        for section in rows:
            if section['title'] == WORKPAPER:
                with st.expander(WORKPAPER):
                    st.text(section['body'])
    elif view == '分析概览':
        _focus(p, d)
    elif view == compare:
        if panels:
            st.html(pages.chapters(dict(d, sections=rows, gaps=[])))
            return
        if rows:
            st.html(
                pages.assumptions(rows[0], d)
                if not rows[0]['body']
                else pages.chapters(dict(d, sections=rows, gaps=[]))
            )
            if code == 'capacity':
                st.caption('情景固定其他参数，逐一改变利用率。可在上方修改年折现率或其他假设。')
        else:
            st.caption(
                '先核对主体、期间、币种和业务范围。口径不同时请勿直接相减。'
                if d.get('audit_rows')
                else '本版没有单独列出可比行业序列。请先补充相同期间和口径的资料。'
            )
            if d.get('audit_rows'):
                fields = ['主体', '指标', '范围', '期间', '原值', '币种与单位']
                values = [
                    [
                        r['entity'],
                        r['metric'],
                        r['scope'],
                        r['year'],
                        r['values'][r['year']],
                        r['currency'] + ' · ' + r['unit'],
                    ]
                    for r in d['audit_rows']
                ]
                st.html('<div class="ex">' + pages._table(fields, values, d) + '</div>')
        if rows and d['sources']:
            for ref in d['sources']:
                if any('[' + ref['id'] + ']' in str(s) for s in rows) and ref['url']:
                    st.link_button('[' + ref['id'] + '] ' + ref['title'], ref['url'])
    elif view == '计算与出处':
        _check_data(d)
    elif view == '专家追问':
        if meeting:
            _meeting(p)
        else:
            st.caption('本页保留原报告。请在项目的「专家会议」核对最新资料范围后再发起追问。')
    else:
        _annotate(p, d)
