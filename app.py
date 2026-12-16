"""Strategy Lab's two research entry points share a project workspace."""
from pathlib import Path

import streamlit as st
from streamlit import config as _streamlit_config

# Streamlit 1.51 can reference an expired browser-side ForwardMsg after
# multiple download reruns. Send the actual element for all permitted
# messages. This does not disable project persistence or alter upload limits.
_streamlit_config.set_option('global.minCachedMessageSize', 2**31)

st.set_page_config(page_title='Strategy Lab', page_icon='◈', layout='wide', initial_sidebar_state='collapsed')
st.html(Path(__file__).parent / 'assets' / 'workspace.css')

import auto_service

# A hot update from the previous release can leave a worker holding its
# pre-V3 service module. Refresh that dependency chain once, before binding
# any UI functions. A genuinely incomplete install must never use the old
# billing policy.
if not hasattr(auto_service, 'site_chat'):
    import importlib
    import sys
    importlib.invalidate_caches()
    for module_name in ('service_usage', 'auto_service', 'engine', 'public_library',
                        'research_workspace', 'project_snapshot', 'dispute_review',
                        'cloud_review_ui', 'workspace_ui'):
        module = sys.modules.get(module_name)
        if module is not None and Path(module.__file__).parent.resolve() == Path(__file__).parent.resolve():
            importlib.reload(module)

auto_service.enable_public_free_v3()
from workspace_ui import render_workspace
render_workspace()
