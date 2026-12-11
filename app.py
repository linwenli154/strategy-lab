"""Strategy Lab: two research journeys on the original deployment entry point."""
import streamlit as st
st.set_page_config(page_title='Strategy Lab',page_icon='◈',layout='wide',initial_sidebar_state='collapsed')
st.markdown('''<style>
.block-container{max-width:1120px;padding-top:3rem;padding-bottom:5rem}h1{font-size:2.2rem!important;letter-spacing:-.04em}h2{font-size:1.55rem!important}h3{font-size:1.15rem!important}[data-testid="stSidebar"]{background:#fff;border-right:1px solid #e2e8f0}div.stButton>button,div.stDownloadButton>button{border-radius:8px;min-height:44px}[data-testid="stMetric"]{border:1px solid #e2e8f0;border-radius:10px;padding:1rem}footer{display:none}@media(max-width:640px){.block-container{padding:3rem .8rem 4rem}h1{font-size:1.8rem!important}[data-testid="stHorizontalBlock"]{flex-wrap:wrap}[data-testid="stColumn"]{min-width:min(100%,260px)}iframe{max-width:100%}.st-key-scenario_layout>[data-testid="stVerticalBlock"]>[data-testid="stHorizontalBlock"]{flex-direction:column-reverse}}
</style>''',unsafe_allow_html=True)
from workspace_ui import render_workspace
render_workspace()
