"""Session-only workflow state, independent of temporary widget lifetimes."""
def remember_widget(st, key, initial):
    saved = st.session_state.setdefault('workflow_preferences', {})
    if key not in st.session_state:
        st.session_state[key] = saved.get(key, initial)
    def save():
        saved[key] = st.session_state[key]
    return {'key': key, 'on_change': save}


def navigate(st, page):
    st.session_state['workspace_page'] = page


def report_context(reports, company, identity, scope):
    parts = []
    for name in ['公司研究', '财务分析', '情景模拟']:
        report = reports.get((company, identity, name))
        if report:
            parts.append(f"{name}报告（{report.get('time','')}，{'联网' if report.get('online') else '非实时'}；可能未经核实）：\n{report['content'][:7000]}")
    return '\n\n'.join(parts)
