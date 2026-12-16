"""Access-checked meeting editions. History is resolved again for every read."""
from difflib import SequenceMatcher
from html import escape

import expert_meeting as meeting
from independent_panel import digest
import signoff


def retained(p):
    """Newest first. Never recover a frozen document from an external object or stale UI value."""
    rows = meeting.desk(p)['rounds']
    if not rows:
        return []
    live = meeting.bound(p)
    available = []
    previous = ''
    # A withdrawal can erase a previously linked edition. Only its slot and hash survive.
    withdrawn = set()
    for version, item in enumerate(rows, 1):
        try:
            if 'round' not in item:
                withdrawn.add(item.get('withdrawn_digest'))
                continue
            r = item['round']
            if (not signoff.verify(r) or r['version'] != version or
                    r['draft']['project'] != p['id'] or item['scope'] != r['draft']['scope']):
                break
            # A new lock skips tombstones. An earlier lock can instead point to a
            # subsequently erased predecessor. Old tombstones held no digest.
            expected = previous or ('withdrawn' if version > 1 else '')
            if r['previous'] != expected and r['previous'] not in withdrawn and None not in withdrawn:
                break
            previous = digest(r)
            withdrawn.clear()
            if meeting._matches_scope(p, r['draft']['scope'], live):
                available.append(r)
        except (ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError):
            break
    return available[::-1]


def official(p):
    """A pending revision, missing vote or dissent never displaces a prior approved body."""
    return next((r for r in retained(p) if signoff.status(r, r['draft']) == '正式报告'), None)


def _label(r):
    if not r:
        return '当前工作稿'
    return f"第 {r['version']} 版 · {signoff.status(r, r['draft'])}"


def _comparison(old, new, draft):
    """Plain data for an authorized view or the offline inspection of existing exported records."""
    left = old['draft']
    before = [s for s in left['text'].splitlines() if s.strip()]
    after = [s for s in draft['text'].splitlines() if s.strip()]
    lines = []
    for op, i, j, m, n in SequenceMatcher(None, before, after).get_opcodes():
        if op != 'equal':
            lines.extend(('-', s) for s in before[i:j])
            lines.extend(('+', s) for s in after[m:n])
    changes = []
    for field, label in (
        ('data_version', '数据版本'), ('source_version', '资料或授权'), ('source_digests', '引用依据'),
        ('original_digest', '主研究结论或复核'), ('analysis_digest', '计算方案'),
        ('charts', '图表及数值'), ('blockers', '待处理事项'),
    ):
        if left.get(field) != draft.get(field):
            changes.append(label)
    if new and new['roster'] != old['roster']:
        changes.append('参审名单或顺序')
    return dict(left=_label(old), right=_label(new), changes=changes, lines=lines,
                added=sum(op == '+' for op, _ in lines), removed=sum(op == '-' for op, _ in lines),
                reason=(new or {}).get('reason', ''), blockers=list(draft['blockers']),
                base=digest(old), target=digest(new or draft))


def compare(p, old, new=None):
    """Compare two authorized locks or the live working copy against a prior lock."""
    import review_board as board
    valid = retained(p)
    if not any(r is old for r in valid) or (
            new is not None and (not any(r is new for r in valid) or new['version'] <= old['version'])):
        raise ValueError('请选择本项目中仍有权查看的两个版本，按先后顺序对照。')
    if new is not None:
        draft = new['draft']
    else:
        latest = board.current(p)
        draft = board.manuscript(p, (latest or {}).get('roster'))
        if not draft:
            raise ValueError('工作稿暂不可用，请核对资料权限。')
    return _comparison(old, new, draft)


def _show_diff(change):
    import streamlit as st
    st.markdown(f"**{change['left']} → {change['right']}**")
    st.caption(f"新增 {change['added']} 行　·　删去 {change['removed']} 行　·　改写按删去和新增各计一次")
    if change['reason']:
        st.text('改版原因　' + change['reason'])
    if change['changes']:
        st.text('其他变化　' + '、'.join(change['changes']))
    for blocker in change['blockers']:
        st.text('待处理　' + blocker)
    if not change['lines']:
        st.caption('正文及表格文字没有变化。每次改版均按该版参审记录独立判断。')
        return
    parts = []
    for op, line in change['lines']:
        tag, bg, fg = ('新增', '#e7f6f1', '#0b5347') if op == '+' else ('删去', '#fff0e8', '#842d13')
        parts.append(f'<div style="background:{bg};color:{fg};padding:8px 12px;border-radius:6px;'
                     f'margin:4px 0;overflow-wrap:anywhere;white-space:pre-wrap"><b>{tag}</b>　{escape(line)}</div>')
    st.html(''.join(parts))


def render_history(p):
    """Read, compare and retrieve historic editions. Return True when displaying a read-only lock."""
    import streamlit as st
    import review_board as board
    from council_ui import _votes, _downloads
    rows = retained(p)
    if len(rows) < len(meeting.desk(p)['rounds']):
        st.caption('仅列出仍有权限且记录完整的稿件。已撤回的版号不会复用。')
    if not rows:
        return False
    current = board.current(p)
    working = board.manuscript(p, (current or {}).get('roster'))
    locked = current if current and current['draft'] == working else None
    approved = official(p)
    if approved and approved is not locked:
        st.info(f"第 {approved['version']} 版仍为最近通过的正式报告。修订稿须全员重新通过才会替换它。")
    elif not approved:
        st.caption('尚无全员通过的正式报告。可回看已锁定的阶段稿。')
    old = [r for r in rows if r is not locked]
    if not old:
        return False
    keys = [r['id'] for r in rows]
    key = 'editions_' + p['id'] + '_' + digest([keys, bool(locked)])[:12]
    options = {'': '本次稿件 · ' + _label(locked)}
    options.update({r['id']: '历史稿件 · ' + _label(r) + ' · ' + r['digest'][:8] for r in old})
    pick = st.selectbox('查看稿件', list(options), key=key, format_func=options.get)
    saved = next((r for r in old if r['id'] == pick), None)
    if pick and not saved:
        raise ValueError('历史稿件已变更，请重新选择。')
    target = saved or locked
    if working or target:
        # Keep the comparison chronological even when the oldest item is selected.
        choices = [r for r in rows if r is not target]
        include_working = bool(saved and working and not locked)
        if choices or include_working:
            with st.expander('对比版本差异', expanded=False):
                labels = {r['id']: _label(r) + ' · ' + r['digest'][:8] for r in choices}
                if include_working:
                    labels[''] = _label(None)
                default = approved if approved in choices else next((r for r in choices
                    if not target or r['version'] < target['version']), None)
                first = default['id'] if default else ('' if include_working else choices[-1]['id'])
                other = st.selectbox('与哪一版比较', list(labels), format_func=labels.get,
                                     index=list(labels).index(first), key=key + '_' + pick)
                if other not in labels:
                    raise ValueError('可对照的稿件已变更，请重新选择。')
                a = next((r for r in choices if r['id'] == other), target)
                b = target if other else None
                if b and a['version'] > b['version']:
                    a, b = b, a
                _show_diff(compare(p, a, b))
    if not saved:
        return False
    st.info('只读历史版本。旧版表决不计入当前稿。')
    _votes(saved, saved['draft'])
    if saved.get('reason'):
        st.text('改版原因　' + saved['reason'])
    st.text(saved['draft']['text'])
    _downloads(p, saved, saved['draft'], True)
    return True
