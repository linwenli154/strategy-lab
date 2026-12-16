"""Send private exports to the current tab without a shared HTTP media URL."""
from contextlib import nullcontext
import json
from pathlib import Path

import streamlit as st


_button = st.components.v2.component(
    'strategy_private_download',
    html='<button type="button"><span></span></button>',
    css="""
        button { box-sizing:border-box; width:100%; min-height:43px; padding:7px 17px;
          border:1px solid #cfdaea; border-radius:10px; background:white; color:#122b4b;
          cursor:pointer; font:500 16px/1.5 -apple-system,BlinkMacSystemFont,sans-serif; }
        button:hover, button:focus-visible { color:#205cd7; border-color:#205cd7; }
    """,
    js=(Path(__file__).parent / 'assets' / 'private_download.js').read_text(encoding='utf-8'),
)


def download_button(label, data, file_name, mime, *, target=None, key=None,
                    width='content', help=None, public=False):
    # Keep public archives, the legacy shell and headless rendering native.
    if public or 'workspace_projects' not in st.session_state or not st.context.headers:
        return (target if target is not None else st).download_button(
            label, data, file_name, mime, key=key, width=width, help=help)
    # v2 accepts raw bytes at the top level. Prefix one line of JSON metadata
    # instead of base64-encoding each multi-megabyte chart or document.
    header = json.dumps([label, file_name, mime, help or '']).encode() + b'\n'
    payload = data.encode('utf-8') if isinstance(data, str) else bytes(data)
    with target if target is not None else nullcontext():
        _button(data=header + payload, key=key or 'private_' + file_name, width=width)
