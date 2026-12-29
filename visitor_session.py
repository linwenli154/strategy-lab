"""Streamlit adapter for temporary research libraries, isolated by default."""
from datetime import datetime
from pathlib import Path
import secrets
import time
from zoneinfo import ZoneInfo

import streamlit as st

import tab_recovery

from project_library import GuestLibrary
from service_usage import workspace_directory
from visitor_store import ConflictError, StoreError, VisitorStore

_ROOT = Path(__file__).resolve().parent
LEGACY_DATABASE = _ROOT / '.strategy_runtime' / 'visitors.sqlite3'
DATABASE = workspace_directory() / 'visitors.sqlite3'
_bridge = st.components.v2.component(
    'strategy_visitor', js=tab_recovery.bridge((_ROOT / 'assets' / 'visitor.js').read_text(encoding='utf-8'))
)


def _open_visit(token, *, fresh, current_store=False):
    """A fresh credential never opens the old deployment's database.

    An existing credential stays in its original store, including all
    revision checks, revocations and the original expiry. Never copy rows.
    """
    library = GuestLibrary(VisitorStore(DATABASE), token)
    if fresh:
        return library, None
    restored = library.restore()
    if restored is None and not current_store and LEGACY_DATABASE.exists():
        library = GuestLibrary(VisitorStore(LEGACY_DATABASE), token)
        restored = library.restore()
    return library, restored


def _bind_quota(state, reply):
    from cloud_transport import CloudError
    from joint_visitor_quota import bind
    if not reply.get('browserQuota'):
        return
    try:
        bind(state.setdefault('workspace_visitor', secrets.token_hex(16)), reply['browserQuota'])
    except CloudError as exc:
        if exc.code != 'visitor_limit':
            state['_quota_unavailable'] = True


def _handshake():
    """Only ask for the credential while opening a new server session."""
    state = st.session_state
    seed = state.setdefault('_visitor_seed', secrets.token_hex(32))
    challenge = state.setdefault('_visitor_nonce', secrets.token_hex(16))
    from joint_provider import load_config
    public_plan = getattr(load_config(), 'public_lifetime', False)
    quota = state.setdefault('_quota_seed', secrets.token_hex(16)) if public_plan else ''
    result = _bridge(key='visitor_' + challenge,
                     data=dict(challenge=challenge, seed=seed, quotaSeed=quota, rotate=state.get('_rotate_guest', False),
                               revoke=state.get('_revoke_guest', '')),
                     on_reply_change=lambda: None)
    reply = result.reply
    if not isinstance(reply, dict) or reply.get('challenge') != challenge:
        st.caption('正在打开访客工作区…')
        if st.button('仅临时使用，不保存项目'):
            state['_guest_volatile'] = True
            st.rerun()
        st.stop()
    if reply.get('blocked'):
        state['_guest_volatile'] = True
        if public_plan:
            _bind_quota(state, reply)
        return
    try:
        token = reply.get('token')
        library, restored = _open_visit(token, fresh=token == seed,
                                        current_store=reply.get('currentStore') is True)
        if token != seed:
            config = load_config()
            archive = False
            if config is not None and config.allow_public and not state.get('_rotate_guest'):
                tab_recovery.offer(config, token, reply.get('usage'))
                if restored is None and library.store.path == DATABASE.absolute():
                    restored = tab_recovery.restore(config, library, reply.get('reports'))
                    archive = restored is not None
            if restored is None:
                # A spent credential is never allowed to start another library.
                _reset('上次访问没有可恢复的项目。已开始新的访客访问。')
            state.update(restored)
            state['_visitor_notice'] = f'已恢复 {len(restored["workspace_projects"])} 个项目。'
            if archive:
                state['_visitor_notice'] = '已找回本标签页已交付的研究报告。原上传文件和授权未恢复，未重新发起研究。'
        state['_library'] = library
        state.workspace_visitor = library.visitor
        if public_plan:
            _bind_quota(state, reply)
        for key in ('_visitor_seed', '_visitor_nonce', '_rotate_guest', '_revoke_guest', '_quota_seed'):
            state.pop(key, None)
    except (ValueError, StoreError):
        if token == seed:
            state['_guest_volatile'] = True
            state['_visitor_notice'] = '保存服务暂时不可用，本次仅临时使用。请在刷新或离开前下载报告。'
            return
        st.error('暂时无法读取访客记录。为保护已有项目，未写入任何更改。')
        if st.button('重新读取'):
            st.rerun()
        if st.button('仅临时使用，不保存项目'):
            state['_guest_volatile'] = True
            st.rerun()
        st.stop()


def _reset(message, *, revoke=''):
    state = st.session_state
    from research_tasks import TASKS
    library = state.get('_library')
    visitor = library.visitor if library else state.get('workspace_visitor')
    for p in state.get('workspace_projects', {}).values():
        run = p.get('run') or {}
        if run.get('status') == 'running':
            if run.get('job_generation') and library:
                from background_jobs import JOBS
                JOBS.detach(p, library)
            else:
                TASKS.abandon(p, visitor)
        elif run.get('status') == 'paused' and run.get('joint') and visitor and run.get('id'):
            # The worker keeps unused slots for a possible resume. This visit
            # has ended, so release only its lease, never its billed tickets.
            from joint_runtime import discard
            discard(run, visitor)
    state.clear()
    state['_rotate_guest'] = True
    state['_revoke_guest'] = revoke
    state['_visitor_notice'] = message
    st.rerun(scope='app')


def _block_stale():
    st.error('这份工作区已经更新。为保护新进度，旧页面已停止保存，请刷新页面。')
    st.stop()


def check_access():
    library = st.session_state.get('_library')
    if not library or not library.revision:
        return
    try:
        revision = library.store.revision(library.token)
        if revision is None or library.expires_at <= time.time():
            _reset('本次访客项目已过期或已清除。')
        if revision != library.revision:
            _block_stale()
    except StoreError:
        st.warning('暂时无法核对项目状态，请稍后刷新页面。')
        st.stop()


@st.fragment(run_every=15)
def _expiry_guard():
    # Also clear an open, idle tab after its visitor window has elapsed.
    check_access()


def prepare_session():
    state = st.session_state
    if not state.get('_library') and not state.get('_guest_volatile'):
        # Headless scripts without a browser have no recovery credential.
        if st.context.headers:
            _handshake()
            # Unmount the bridge before drawing the workspace. Its removal on a
            # later interaction would shift the positions of every other widget.
            st.rerun()
        else:
            state['_guest_volatile'] = True
    check_access()
    if state.pop('_forget_visit', False):
        try:
            if library := state.get('_library'):
                library.delete()
        except ConflictError:
            _block_stale()
        except StoreError:
            st.error('清除未成功，已有项目仍保留。请稍后再试。')
            st.stop()
        _reset('已清除本次访客的全部项目和授权。', revoke=library.token[-16:] if library else '')


def checkpoint():
    state = st.session_state
    library = state.get('_library')
    if library is None:
        return
    try:
        library.checkpoint(state)
        state.pop('_save_error', None)
    except ConflictError:
        _block_stale()
    except StoreError:
        state['_save_error'] = '保存服务暂时不可用，授权变更也可能未保存。请重试，刷新后请先核对授权。'
    except ValueError:
        state['_save_error'] = '本次内容未能保存，刷新会丢失未保存的更改。已保存项目的授权撤销仍然生效。'


def deadline():
    library = st.session_state.get('_library')
    if not library:
        return '临时访问 · 当前浏览器无法保存项目，刷新后会丢失。'
    if not library.expires_at:
        return '临时访客 · 首次建项后保存 24 小时。可在个人设备上开启关闭页面后找回。'
    stamp = datetime.fromtimestamp(library.expires_at, ZoneInfo('Asia/Shanghai'))
    return f'临时访客 · 保存至 {stamp:%Y-%m-%d %H:%M:%S}（北京时间）'


def visitor_bar():
    state = st.session_state
    library = state.get('_library')
    if library and library.revision:
        _expiry_guard()
    if state.get('_save_error'):
        st.warning(state['_save_error'])
        if st.button('重试保存'):
            st.rerun()
    if library:
        from joint_provider import load_config
        config = load_config()
        if config is not None and config.allow_public:
            _bridge(key='visitor_archive', data=tab_recovery.outgoing(config, library, state))
    with st.container(key='visitor_status', gap=None):
        st.caption(deadline())
        if message := state.pop('_visitor_notice', None):
            st.caption(message)
        from guest_return import render_return
        render_return(library)


def _confirm_clear():
    if st.session_state.get('forget_check') is True:
        st.session_state['_forget_visit'] = True


def clear_controls():
    st.divider()
    st.caption('使用共享电脑时，离开前请清除项目。此操作会一并移除问题、资料、对话、笔记和授权。')
    confirm = st.checkbox('我确认清除本次访问的全部项目', key='forget_check')
    if st.button('清除项目并结束访问', disabled=not confirm, key='forget_all',
                 on_click=_confirm_clear):
        st.rerun()
