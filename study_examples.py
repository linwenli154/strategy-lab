"""Reproducible, source-based practice cases. No AI run or historical receipts are created."""

import hashlib
import json
import re
from urllib.parse import urlsplit

from capacity_project import BASE, validate

# Discipline, subject, decision, follow-up prompt.
EXAMPLES = {
    'xiaomi': (
        '战略规划',
        '小米集团',
        '汽车与原有业务如何协同',
        '如果汽车销量增加，但售后成本也在上升，哪些证据会改变投入顺序？',
    ),
    'dinggu': (
        '经营分析',
        '顶固集创',
        '收入下降发生在哪一环',
        '先查经销商流失还是门店转化？哪些渠道数据能区分这两种解释？',
    ),
    'changhong': (
        '财务分析',
        '四川长虹 · 600839',
        '利润能否变成现金',
        '剔除应付项目变动后，经营现金流质量还成立吗？请区分合并净利润与归母净利润。',
    ),
    'capacity': (
        '投资分析',
        '制造业扩产 · 虚构',
        '什么条件下值得扩产',
        '达产利用率低于临界点时，应外协还是分期扩产？请列出需要补充的报价和订单。',
    ),
}


def report_for(p):
    item = p['study_example']
    code = item['code']
    if code == 'xiaomi':
        from xiaomi_strategy import build
    elif code == 'dinggu':
        from dinggu_operations import build
    elif code == 'changhong':
        from changhong_finance import build
    elif code == 'capacity':
        from capacity_project import build

        return build(validate(item['params']))
    else:
        raise ValueError('案例暂不可用。')
    doc = build()
    # Do not silently add sources to a previously retained meeting or signed report.
    if item.get('benchmark_version') == 1:
        from benchmark_reference import append_reference
        return append_reference(doc, code)
    return doc


def fingerprint(report):
    return hashlib.sha256(
        json.dumps(report, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
    ).hexdigest()


def new_example(code, params=None):
    from research_workspace import new_workspace_project

    if code not in EXAMPLES or (params is not None and code != 'capacity'):
        raise ValueError('请选择现有案例。')
    p = new_workspace_project('ai', EXAMPLES[code][2])
    item = p['study_example'] = {'code': code}
    if code in ('xiaomi', 'changhong'):
        item['benchmark_version'] = 1
    if code == 'capacity':
        item['params'] = validate(BASE if params is None else params)
    doc = report_for(p)
    p.update(
        company=doc['subject'],
        identity=doc['period'],
        question=doc['question'],
        submitted_question=doc['question'],
    )
    return p


def frozen(p):
    # A calculation already used by someone in a meeting must remain reproducible.
    c = p.get('council', {})
    return any(c.get(k) for k in ('turns', 'files', 'rounds', 'amendment', 'analysis'))


def update_capacity(p, params):
    if p.get('study_example', {}).get('code') != 'capacity' or frozen(p):
        raise ValueError('该项目不允许覆盖，请另建方案。')
    current = p['study_example']
    values = validate(params)
    if values != current['params']:
        current['params'] = values
        p['identity'] = report_for(p)['period']
        p['data_version'] += 1


def label(doc):
    return '公开资料案例 · 程序复算' if doc['sources'] else '虚构项目 · 假设测算'


def source_url(value):
    try:
        parts = urlsplit(value)
        if (
            parts.scheme == 'https'
            and parts.hostname
            and not parts.username
            and not re.search(r'[\s<>"()]', value)
        ):
            return value
    except (ValueError, TypeError):
        pass
    raise ValueError('资料链接格式异常。')


def _grid(columns, rows):
    if not columns:
        return ''

    def line(values):
        return '| ' + ' | '.join(str(v).replace('|', r'\|').replace('\n', ' ') for v in values) + ' |'

    return '\n'.join([line(columns), line(['---'] * len(columns)), *[line(row) for row in rows]])


def markdown(doc):
    parts = [
        '# ' + doc['title'],
        doc['subject'] + '　·　' + doc['period'],
        label(doc) + '。案例分析供复核，未执行实时研究或模型会签。',
        doc['question'],
        doc['summary'],
        _grid(['指标', '结果', '口径'], doc['kpis']),
    ]
    if doc.get('chart'):
        chart = doc['chart']
        parts += [
            '## ' + chart['title'],
            _grid(['项目', *chart['series']], zip(chart['labels'], *chart['series'].values())),
        ]
    for s in doc['sections']:
        parts.extend(['## ' + s['title'], s['body'], _grid(s['columns'], s['rows']), s['note']])
    parts.extend(
        [
            '## 计算底稿',
            _grid(['项目', '代入与公式', '结果'], doc['checks']),
            '## 下一步要核对的资料',
            '\n'.join('- ' + g for g in doc['gaps']),
        ]
    )
    if doc['sources']:
        parts.append('## 原始资料')
    for s in doc['sources']:
        parts.extend([f"[{s['id']}] [{s['title']}]({source_url(s['url'])})", s['locator'], s['excerpt']])
    parts.append('案例版本 ' + fingerprint(doc)[:10])
    return '\n\n'.join(x for x in parts if x) + '\n'


def meeting_brief(doc, question):
    """Use a bounded, labelled case excerpt, keeping the credentials-free meeting route."""
    intro = [label(doc) + ' · ' + doc['subject'] + ' · ' + doc['period'], doc['summary']]
    intro.extend('　'.join(row) for row in doc['kpis'])
    intro.extend('原文摘要 [' + s['id'] + '] ' + s['excerpt'] for s in doc['sources'])
    if not doc['sources']:
        intro.append('以下均为假设，禁止当作真实企业数据。')
        intro.extend('　'.join(row) for row in doc['checks'])
    intro.extend(['还需核实　' + '、'.join(doc['gaps'])])
    # Select whole rows on subject terms. Omitted material stays visible in the report.
    tokens = {question[i : i + 2] for i in range(len(question) - 1)}
    records = []
    for section in doc['sections']:
        records.extend([section['title'] + '　' + section['body'], section['note']])
        for row in section['rows']:
            records.append(
                section['title'] + '　' + '，'.join(c + ' ' + v for c, v in zip(section['columns'], row))
            )
    records.extend('　'.join(c) for c in doc['checks'])
    records.sort(key=lambda line: sum(t in line for t in tokens), reverse=True)
    for line in records:
        if line and line not in intro and sum(map(len, intro)) + len(line) < 2800:
            intro.append(line)
    return '\n'.join(intro)
