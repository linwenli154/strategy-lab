"""Optional return on a personal browser, without URL or account credentials."""
from pathlib import Path

import streamlit as st


_return_control = st.components.v2.component(
    'strategy_guest_return',
    html="""
        <div class="visitor-return" hidden>
          <label hidden><input type="checkbox"> 允许在此浏览器找回项目</label>
          <button type="button" class="restore" hidden><span>恢复上次访问</span></button>
          <button type="button" class="forget" hidden><span>取消记住</span></button>
          <small role="status"></small>
        </div>
    """,
    css="""
        [hidden] {display:none!important}
        .visitor-return {display:flex; align-items:center; gap:6px 12px; flex-wrap:wrap;
             font:14px/1.5 -apple-system,BlinkMacSystemFont,sans-serif; color:#122b4b}
        label {display:flex; align-items:center; gap:6px; cursor:pointer}
        input {width:16px; height:16px; margin:0; accent-color:#205cd7}
        small {color:#526984; font-size:13px}
        button {font:inherit; border:1px solid #cfdaea; border-radius:9px; background:white;
                padding:7px 12px; cursor:pointer; color:#122b4b}
        button.restore {background:#205cd7; color:white; border-color:#205cd7}
        button:hover, button:focus-visible {border-color:#122b4b}
    """,
    js=(Path(__file__).parent / 'assets' / 'guest_return.js').read_text(encoding='utf-8'),
)


def render_return(library):
    if library is None:
        return
    # Keep the credential itself in the existing browser handshake. Nothing
    # about the remembered workspace is sent to the server until the user opens it.
    _return_control(key='guest_return', data={'expires': library.expires_at}, width='stretch')
