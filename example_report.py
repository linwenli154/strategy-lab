"""One escaped, script-free report layout for Streamlit and private HTML downloads."""

from html import escape as h
from pathlib import Path
import math
import re
from study_examples import source_url, fingerprint, label

STYLE = Path(__file__).parent / 'assets' / 'examples.css'


def _text(text, doc):
    refs = {s['id']: s for s in doc['sources']}

    def link(m):
        code = m[1]
        s = refs.get(code)
        if not s or doc.get('code') == 'generic':
            return m[0]
        return (
            f'<a class="ex-ref" href="{h(source_url(s["url"]))}" title="{h(s["locator"])}" '
            f'target="_blank" rel="noopener noreferrer">[{code}]</a>'
        )

    return re.sub(r'\[(S\d+)\]', link, h(str(text))).replace('\n', '<br>')


def _table(cols, rows, doc):
    if not cols:
        return ''
    header = ''.join(f'<th scope="col">{_text(t,doc)}</th>' for t in cols)
    cells = ''.join('<tr>' + ''.join(f'<td>{_text(val,doc)}</td>' for val in row) + '</tr>' for row in rows)
    return (
        f'<div class="ex-grid ex-n{len(cols)}" tabindex="0"><table><thead><tr>{header}</tr></thead>'
        f'<tbody>{cells}</tbody></table></div>'
    )


def assumptions(section, doc):
    return '<div class="ex">' + _table(section['columns'], section['rows'], doc) + '</div>'


def _chart(doc):
    chart = doc.get('chart')
    if not chart:
        return ''
    items = chart['series']
    labels = chart['labels']
    values = [float(v) for series in items.values() for v in series]
    if (
        not labels
        or not values
        or any(len(row) != len(labels) for row in items.values())
        or not all(map(math.isfinite, values))
    ):
        raise ValueError('图表数据不完整。')
    low, high = min(0, *values), max(0, *values)
    span = high - low or 1
    zero = 100 * -low / span
    keys = ''.join(f'<span><i class="ex-c{i}"></i>{h(s)}</span>' for i, s in enumerate(items))
    tracks = []
    for j, title in enumerate(labels):
        bars = []
        for i, series in enumerate(items.values()):
            v = float(series[j])
            start = zero + 100 * min(0, v) / span
            w = abs(v) * 100 / span
            title_attr = h(f'{list(items)[i]}　{series[j]}')
            bars.append(
                f'<div class="ex-bar" title="{title_attr}"><div class="ex-track">'
                f'<span style="left:{start:.5f}%;width:{w:.5f}%" class="ex-c{i}"></span>'
                f'<i style="left:{zero:.5f}%"></i></div><b>{v:,.2f}</b></div>'
            )
        tracks.append(f'<div class="ex-row"><span>{h(title)}</span><div>{"".join(bars)}</div></div>')
    return (
        '<figure class="ex-chart"><figcaption>'
        + _text(chart['title'], doc)
        + '</figcaption><div class="ex-keys">'
        + keys
        + '</div>'
        + ''.join(tracks)
        + '</figure>'
    )


def overview(doc):
    stats = ''.join(
        f'<div><span>{_text(name,doc)}</span><strong>{_text(value,doc)}</strong>'
        f'<small>{_text(note,doc)}</small></div>'
        for name, value, note in doc['kpis']
    )
    return (
        f'<div class="ex"><div class="ex-meta">{h(doc["subject"])}　/　{h(doc["period"])}</div>'
        f'<div class="ex-kpis">{stats}</div><p class="ex-lead">{_text(doc["summary"],doc)}</p>'
        f'{_chart(doc)}</div>'
    )


def chapters(doc):
    blocks = []
    for i, chapter in enumerate(doc['sections'], 1):
        block = (
            f'<section class="ex-part"><h3><span>{i:02}</span>{_text(chapter["title"],doc)}</h3>'
            f'<p>{_text(chapter["body"],doc)}</p>'
            f'{_table(chapter["columns"],chapter["rows"],doc)}'
            f'<p class="ex-note">{_text(chapter["note"],doc)}</p></section>'
        )
        blocks.append(block)
    if not doc['gaps']:
        return '<div class="ex">' + ''.join(blocks) + '</div>'
    gaps = ''.join('<li>' + _text(g, doc) + '</li>' for g in doc['gaps'])
    return (
        '<div class="ex">'
        + ''.join(blocks)
        + '<section class="ex-gaps"><h3>下一步要核对的资料</h3><ul>'
        + gaps
        + '</ul></section></div>'
    )


def checks(doc):
    return (
        '<div class="ex ex-checks">' + _table(['项目', '代入与公式', '结果'], doc['checks'], doc) + '</div>'
    )


def sources(doc):
    result = []
    for s in doc['sources']:
        url = h(source_url(s['url']))
        result.append(
            f'<div class="ex-source"><a href="{url}" rel="noopener noreferrer" target="_blank">'
            f'[{h(s["id"])}] {h(s["title"])} ↗</a><p>{h(s["locator"])}</p>'
            f'<small>{h(s["excerpt"])}</small></div>'
        )
    return '<div class="ex">' + ''.join(result) + '</div>'


def html(doc):
    title = h(doc['title'])
    edition = h(doc.get('edition') or fingerprint(doc)[:10])
    byline = (
        (
            '<section><h2>分析师个人观点</h2><p>'
            + h(doc['author_note']).replace('\n', '<br>')
            + '</p></section>'
        )
        if doc.get('author_note')
        else ''
    )
    evidence = '<h2>原始资料</h2>' + sources(doc) if doc['sources'] else ''
    note = '文中引用可点击查看公开原文。' if doc['sources'] else '全部参数为虚构假设，仅用于演示。'
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{title} · Strategy Lab</title>
<style>{STYLE.read_text(encoding="utf-8")}</style></head>
<body class="ex-file"><main><header><b>Strategy Lab</b><span>{label(doc)} · {edition}</span></header>
<h1>{title}</h1><p>{h(doc['question'])}</p>{overview(doc)}{chapters(doc)}{byline}
<h2>计算底稿</h2>{checks(doc)}{evidence}
<footer>案例分析供复核。未执行实时研究或模型会签。{note}</footer>
</main></body></html>"""
