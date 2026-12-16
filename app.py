"""Strategy Lab's two research entry points share a project workspace."""
from pathlib import Path

import streamlit as st

st.set_page_config(page_title='Strategy Lab', page_icon='◈', layout='wide', initial_sidebar_state='collapsed')
st.html(Path(__file__).parent / 'assets' / 'workspace.css')

from workspace_ui import render_workspace
render_workspace()
