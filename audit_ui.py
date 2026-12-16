"""One interactive evidence reader shared by public reports and private tables."""
from pathlib import Path
import re

import streamlit as st

from audit_trail import appendix
from audit_claims import resolve_figures

_ASSETS = Path(__file__).parent / 'assets'
_reader = st.components.v2.component(
    'strategy_audit', html='<section class="reader"></section>',
    js=(_ASSETS/'audit.js').read_text(encoding='utf-8'),
    css=(_ASSETS/'audit.css').read_text(encoding='utf-8'),
)


def linked_text(text, rows):
    # Keep code, complex tables, links and arbitrary Markdown native.
    if not text or re.search(r'(?m)^\s*[>|]|[<>`|]|\]\(|https?://', text):
        return []
    return resolve_figures(text, rows)[0]


def show(rows, key, report='', *, plain=False):
    display = st.text if plain else st.markdown
    if not rows:
        if report:
            display(report)
        return
    body, sep, sources = report.partition('### 原始来源')
    parts = linked_text(body, rows)
    # Keep native Markdown for documents with structure, and a readable
    # fallback for headless clients that do not execute web components.
    if report and (not parts or not st.context.headers):
        display(report)
    if not st.context.headers:
        st.text(appendix(rows))
        return
    if not report:
        st.caption('程序根据当前资料复算，尚未生成 AI 报告。')
    _reader(data={'rows': rows, 'parts': parts}, key='audit_' + key, width='stretch')
    if sep and parts:
        display(sep + sources)
    if not report:
        from private_download import download_button
        download_button('下载数字核对清单', appendix(rows), '数字核对清单.txt', 'text/plain',
                        key='figures_' + key)
