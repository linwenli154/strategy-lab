"""Strategy Lab workspace for independent public research and local analysis."""
from pathlib import Path
import sys
from time import sleep

import streamlit as st
from streamlit import config as _streamlit_config

# Streamlit 1.51 can reference an expired browser-side ForwardMsg after
# multiple download reruns. Send the actual element for all permitted
# messages. This does not disable project persistence or alter upload limits.
_streamlit_config.set_option('global.minCachedMessageSize', 2**31)

st.set_page_config(page_title='Strategy Lab 3.0', page_icon='◈', layout='wide', initial_sidebar_state='collapsed')
st.html(Path(__file__).parent / 'assets' / 'workspace.css')


def _load_workspace():
    import auto_service

    # A hot update from the previous release can leave a worker holding its
    # pre-V3 service module. Refresh that dependency chain once, before binding
    # any UI functions. A genuinely incomplete install must never use the old
    # billing policy.
    if not hasattr(auto_service, 'site_chat'):
        import importlib
        importlib.invalidate_caches()
        for module_name in ('service_usage', 'auto_service', 'engine', 'public_library',
                            'research_workspace', 'project_snapshot', 'dispute_review',
                            'cloud_review_ui', 'workspace_ui'):
            module = sys.modules.get(module_name)
            if module is not None and Path(module.__file__).parent.resolve() == Path(__file__).parent.resolve():
                importlib.reload(module)

    auto_service.enable_public_free_v3()
    from workspace_ui import render_workspace
    return render_workspace


def _import_evicted(exc):
    """Only CPython losing a module during import, never an application KeyError."""
    tb = exc.__traceback__
    while tb.tb_next:
        tb = tb.tb_next
    frame = tb.tb_frame
    return (
        frame.f_code.co_name == '_load_unlocked'
        and frame.f_globals.get('__name__') in ('importlib._bootstrap', '_frozen_importlib')
        and exc.args == (getattr(frame.f_locals.get('spec'), 'name', None),)
    )


# A deployment can invalidate watched modules while an existing tab imports
# them. Retry imports only. Never replay rendering, callbacks or a paid turn.
for attempt in range(3):
    try:
        render_workspace = _load_workspace()
    except KeyError as exc:
        if not _import_evicted(exc):
            raise
        if attempt == 2:
            st.warning('网站正在更新。请稍后重新加载页面查看进度，无需再次提交问题。')
            st.button('重新加载页面')
            break
        sleep(0.15 * (attempt + 1))
    else:
        render_workspace()
        break
