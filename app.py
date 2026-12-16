"""Strategy Lab's two research entry points share a project workspace."""
from pathlib import Path

import streamlit as st

st.set_page_config(page_title='Strategy Lab', page_icon='◈', layout='wide', initial_sidebar_state='collapsed')
st.html(Path(__file__).parent / 'assets' / 'workspace.css')

from auto_service import enable_public_free_v3
from workspace_ui import render_workspace

# Select the server profile before running the first visitor's project.
# The public entry point cannot dispatch to the old paid event service.
enable_public_free_v3()
render_workspace()
