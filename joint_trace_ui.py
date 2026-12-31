"""Read-only, per-round view of the autonomous seats. No search or model calls."""
import re

from reporting import public_text, safe_url


def ordered_calls(j):
    """Keep the signed 25 positions intact. Project selection receipts in execution order."""
    base = j.get('calls') or []
    if j.get('autonomous') != 1:
        return base
    return [*base[:6], *(j.get('read_calls') or []), *base[6:]]


def _text(value):
    if not isinstance(value, str):
        return ''
    return ' '.join(public_text(value).split())


def _ids(values):
    return list(dict.fromkeys(x for x in values or [] if isinstance(x, str) and re.fullmatch(r'S[1-9]\d*', x)))


def _reference(row):
    return ' · '.join(filter(None, (_text(row.get('title')), _text(row.get('publisher')),
                                   _text(row.get('published') or row.get('published_at')),
                                   _text(row.get('location')), _text(safe_url(row.get('url'))))))


def _lookup(trace, prefix, sources):
    def get(field):
        return trace.get(prefix + field)

    query, rule = _text(get('query')), _text(get('rule'))
    leads, read = get('leads') or [], _ids(get('read'))
    error = _text(get('error'))
    if prefix and not (query or leads or read or rule or error):
        return []
    if prefix and prefix + "plan" in trace and not get("plan") and not get("selected") and not error:
        return ["未触发新查询或补读"]
    title = {'': '初次检索', 'retry_': '选读补查', 'more_': '分析补查', 'challenge_': '讨论补查',
             'late_': '质询后新查', 'recover_': '本席在选读时重新拟定检索式'}[prefix]
    lines = [' · '.join(filter(None, (title, query or '未记录检索词', rule)))]
    if prefix == 'late_':
        lines.append("本席指定条件选读 · 新标题唯一包含「" + _text(get("title")) + "」")
    if prefix == 'recover_' and get('title'):
        lines.append("本席指定条件选读 · 仅当唯一标题包含「" + _text(get("title")) + "」时读取")
    if terms := get("terms"):
        lines.append("用于筛选的主题词　" + "、".join(map(_text, terms)))
    if prefix and prefix+"plan" in trace:
        lines.append("补读取得原文" if read else "已选择，未取得原文" if get("selected") else "仅查到候选，未补读" if leads else "未获候选")
    for event in [*(get("index_events") or []), *(get("read_events") or [])]:
        lines.append("  " + _text(event))
    selected = {n for n in get('selected') or [] if type(n) is int}
    for index, row in enumerate(leads, 1):
        state = ('条件选读' if prefix in ('late_', 'recover_') else '选读') if index in selected else '候选'
        lines.append(f'  {index}　{state}　' + (_reference(row) or '条目暂缺'))
    if not leads:
        lines.append('  暂无候选条目')
    if not prefix and 'recover_read' in trace:
        lines.append("首轮未取得可用检索式，原请求未重发。")
        return lines + _lookup(trace, 'recover_', sources)
    if not prefix and (reply := _text(trace.get('selector'))):
        lines.append('选读回复　' + reply)
    if error:
        lines.append('查阅结果　' + error)
    if not prefix and 'retry_read' in trace:
        # The seat's final read stores the retry IDs as well. Do not label
        # these excerpts as coming from the rejected first list.
        return lines + _lookup(trace, 'retry_', sources)
    if not read and not error:
        lines.append('尚无读取记录')
    for sid in read:
        row = sources.get(sid, {})
        if (row.get('original_read') is True and not row.get('joint_upload') and not row.get('joint_archive')
                and safe_url(row.get('url'))):
            lines.append(f'读取原文 [{sid}]　' + _reference(row))
            if excerpt := _text(row.get('excerpt')):
                lines.append('  ' + excerpt)
        else:
            lines.append(f'[{sid}] 未找到可展示的公开原文')
    return lines


def seat_records(run):
    """Expose only explicit, displayable actions. A candidate is not evidence."""
    j = run['joint']
    rows = j.get('sources') or run.get('sources') or []
    sources = {row.get('id'): row for row in rows}
    traces = {row['seat']: row for row in j.get('seat_traces') or [] if row and row.get('seat')}
    seats = dict.fromkeys([*(s.get('name') for s in j.get('roster') or []), *traces])
    result = {}
    for name in seats:
        if not name:
            continue
        trace = traces.get(name, {})
        lines = _lookup(trace, '', sources)
        for prefix, label, field, title in (('', '分析决定', 'opinion', '独立观点'),
                                            ('challenge_', '讨论决定', 'challenge', '交叉讨论')):
            if prefix and trace.get("responds_to"):
                lines.append("回应对象　" + _text(trace["responds_to"]))
            if statement := _text(trace.get(field)):
                lines.append('\n' + title + '　' + statement)
            elif field in trace:
                lines.append('\n' + title + '　暂无可引用的意见')
            if refs := _ids(trace.get(prefix + 'cited')):
                lines.append(('讨论引用　' if prefix else '观点引用　') + '、'.join(refs))
            blocked = trace.get(prefix + 'blocked')
            if type(blocked) is int and blocked > 0:
                lines.append(f'已隔离 {blocked} 句未通过引用或内容核对的文字。')
            decision = _text(trace.get(prefix + 'decision'))
            gap = _text(trace.get(prefix + 'gap'))
            if note := _text(trace.get(prefix + "diagnostic")):
                lines.append("分项核验　" + note)
            if decision or gap:
                lines.append(label + '　' + ' · '.join(filter(None, (decision, gap))))
            lines.extend(_lookup(trace, prefix or 'more_', sources))
            if prefix and trace.get("late_plan"):
                lines.extend(_lookup(trace, "late_", sources))
        result[name] = '\n'.join(lines)
    return result


_NOTE = '候选条目仅供筛选。选读表示计划查阅，带编号的原文摘录才是实际读取记录。各席观点供核对，最终结论请查看研究报告。'


def render(run, records, details, summary):
    import streamlit as st
    from private_download import download_button

    seats = seat_records(run)
    key = str(run.get('id') or 'current')
    st.markdown('**六席自主研究记录**')
    st.caption(_NOTE)
    sections = ['Strategy Lab · 自主研究记录', _text(run.get('question')), _NOTE, summary]
    sections.extend(f'【{_text(name)}】\n{text}' for name, text in seats.items())
    sections.append('【按请求顺序排列的模型回执】\n' + '\n'.join(details))
    download_button('下载本轮研究记录', '\n\n'.join(sections), 'Strategy-Lab-研究记录.txt',
                    'text/plain;charset=utf-8', key='trace_file_' + key)
    if seats:
        name = st.selectbox('按席位查看', list(seats), format_func=_text, key='trace_seat_' + key)
        st.text(seats[name])
        lines = [label for row, label in zip(records, details) if row.get('seat') == name]
        st.text('该席模型回执\n' + ('\n'.join(lines) or '尚无回执'))
    st.markdown('**全部模型请求与费用**')
