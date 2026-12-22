"""One minimal, content-addressed projection for the dashboard and all deliverables."""

from copy import deepcopy
from decimal import Decimal, ROUND_HALF_UP
from audit_trail import decimal_cell, SCALES
import re
from reporting import public_text as redact, safe_url
from study_examples import fingerprint, label, report_for


def _public(value):
    """Keep analytical values typed. Never mutate the source draft or underlying evidence."""
    if isinstance(value, dict):
        return {k: _public(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(_public(v) for v in value)
    return redact(value) if isinstance(value, str) else value


def _seal(doc, identity, version=''):
    # Do not include an export timestamp. A view, a refresh and a download must agree.
    doc = _public(doc)
    doc['author_note'] = ''
    basis = fingerprint({'origin': identity, 'content': doc})
    doc.update(basis=basis, edition=(version + ' · ' if version else '') + basis[:10])
    return doc


def example(p):
    d = report_for(p)
    code = p['study_example']['code']
    base = fingerprint(d)
    d.update(
        code=code,
        status=label(d),
        boundary=(
            '五年期税前增量现金流。所有输入均为虚构假设，仅用于演示。'
            if code == 'capacity'
            else '按列示日期的公开资料整理。分析判断供复核，未执行实时研究或模型会签。'
        ),
    )
    if code == 'capacity':
        d['params'] = dict(p['study_example']['params'])
    return _seal(d, base, '案例 ' + base[:10])


def _source(s, n):
    return dict(
        id=redact(s.get('id') or f'S{n}'),
        title=redact(s.get('title') or '参考资料'),
        url=safe_url(s.get('url', '')),
        locator=redact(s.get('locator') or s.get('location') or s.get('page', '')),
        excerpt=redact(s.get('excerpt', '')),
    )


def _paragraph(title, text='', columns=(), rows=(), note=''):
    return dict(
        title=redact(title),
        body=redact(text),
        columns=list(map(redact, columns)),
        rows=[list(map(redact, r)) for r in rows],
        note=redact(note),
    )


def _grid_line(line):
    return [cell.strip().replace(r'\|', '|') for cell in re.split(r'(?<!\\)\|', line.strip()[1:-1])]


def _structured(title, text):
    """Render Markdown tables in recorded text without executing HTML or guessing numbers."""
    lines = text.splitlines()
    pos = 0
    start = 0
    while pos + 1 < len(lines):
        a, b = (l.strip() for l in lines[pos : pos + 2])
        if (
            a.startswith('|')
            and a.endswith('|')
            and b.startswith('|')
            and b.endswith('|')
            and len(_grid_line(a)) == len(_grid_line(b))
            and all(re.fullmatch(r':?-{3,}:?', v) for v in _grid_line(b))
        ):
            cols = _grid_line(a)
            end = pos + 2
            data = []
            while (
                end < len(lines) and lines[end].strip().startswith('|') and lines[end].strip().endswith('|')
            ):
                cells = _grid_line(lines[end])
                if len(cells) != len(cols):
                    break
                data.append(cells)
                end += 1
            if data:
                yield _paragraph(title, '\n'.join(lines[start:pos]).strip(), cols, data)
                title = ''
                start = pos = end
                continue
        pos += 1
    tail = '\n'.join(lines[start:]).strip()
    if tail or title:
        yield _paragraph(title, tail)


def _sections(report):
    result = []
    for part in report['sections']:
        if part.get('table'):
            grid = part['table']
            result.append(_paragraph(part['title'], part['text'], grid['headers'], grid['rows']))
        elif part.get('literal'):
            # Model working notes may contain tables. Keep the whole note
            # within its labelled appendix and the corresponding expander.
            result.append(_paragraph(part['title'], part['text']))
        else:
            result.extend(_structured(part['title'], part['text']))
    return result


def _base(report, status, boundary):
    return dict(
        code='generic',
        title=redact(report['title']),
        status=status,
        boundary=boundary,
        subject='',
        period='',
        question='',
        summary='',
        sections=_sections(report),
        kpis=[],
        checks=[],
        gaps=[],
        sources=[_source(s, n) for n, s in enumerate(report.get('sources', []), 1)],
    )


def _add_measures(doc, audit):
    # Reuse the exact rows frozen with the answer. Never supplement a retained answer
    # from the current upload or compare an aggregate with a company implicitly.
    fields = (
        'metric',
        'entity',
        'unit',
        'scope',
        'currency',
        'year',
        'prior',
        'values',
        'location',
        'result',
        'note',
        'blocked',
        'alert',
        'source_id',
        'formulas',
        'growth',
        'conflicts',
    )
    items = []
    for raw in audit:
        if not raw.get('year') or raw['year'] not in raw.get('values', {}):
            continue
        item = {k: deepcopy(raw[k]) for k in fields if k in raw}
        for k, v in item.items():
            if isinstance(v, str):
                item[k] = redact(v)
            elif isinstance(v, list):
                item[k] = [redact(x) for x in v]
            elif k == 'values':
                item[k] = {str(key): redact(value) for key, value in v.items()}
        if raw.get('roe') and raw.get('roe_inputs') and not raw.get('alert'):
            inputs = raw['roe_inputs']
            item['roe_equity'] = [redact(v) for v in inputs['equity']]
            item['roe_weighted'] = redact(raw['roe']['weighted'])
            item['roe_location'] = '、'.join(
                f"{e['label']}第 {e['page']} 页" for e in raw.get('balance_sources', []))
        items.append(item)
    doc['audit_rows'] = items
    usable = []
    for r in items:
        if r.get('alert') or r.get('blocked'):
            doc['gaps'].append(
                f"{r['metric']} · {r['year']}　" + ' '.join(r.get('conflicts', []) + [r.get('note', '')])
            )
            continue
        name = f"{r['metric']} · {r['year']} [{r.get('source_id','')}]"
        if r.get('formulas'):
            doc['checks'].append([name, '\n'.join(r['formulas']), r.get('result') or r['note']])
        usable.append(r)
    for r in usable[:3]:
        series, unit = _display_values(r)
        doc['kpis'].append(
            [
                r['metric'],
                series[r['year']] + ' ' + unit,
                r['year'] + ' · ' + r.get('entity', '') + ' · ' + r.get('source_id', ''),
            ]
        )
    for r in usable:
        if not r.get('result') or r.get('prior') not in r['values']:
            continue
        labels = sorted(y for y in r['values'] if y[4:] == r['year'][4:] and y <= r['year'])
        series, unit = _display_values(r)
        if all(abs(decimal_cell(series[y])) < Decimal('1e30') for y in labels):
            doc['chart'] = dict(
                title=f"{r['metric']}（{unit}）",
                source=r.get('location', '') + ' ' + r.get('source_id', ''),
                labels=labels,
                series={r['metric']: [series[y] for y in labels]},
            )
            break


def _display_values(row):
    # The source record, formula and spreadsheet stay in the original unit.
    values = {y: decimal_cell(v) for y, v in row['values'].items()}
    unit = row['unit']
    size = max(map(abs, values.values()))
    if unit in SCALES and 10000 <= size < Decimal('1e22') and unit not in ('亿元', '百万元'):
        total = size * SCALES[unit]
        target = '亿元' if total >= 100000000 else '万元'
        ratio = Decimal(SCALES[unit]) / SCALES[target]
        rounded = {
            y: format((v * ratio).quantize(Decimal('.01'), rounding=ROUND_HALF_UP), 'f')
            for y, v in values.items()
        }
        if all(not v or Decimal(rounded[y]) for y, v in values.items()):
            return rounded, target
    return {y: format(v, 'f') for y, v in values.items()}, unit


def analysis(p, report, selected):
    run = selected['run']
    delivery = report.get('metadata', {}) if run.get('joint') else {}
    status = (
        '上次成功报告'
        if selected['retained']
        else '阶段结果' if run.get('status') not in ('complete', 'completed') else '研究结果 · 未会签'
    )
    if delivery.get('delivery_label'):
        status = delivery['delivery_label']
    elif run.get('joint'):
        from joint_ui import status as joint_status
        status = ('此前版本 · ' if selected['retained'] else '') + joint_status(run)
    if run.get('data_stale'):
        status += ' · 依据待更新'
    notices = [
        s['text']
        for s in report['sections']
        if s['title'] in ('研究范围', '资料范围与生成方式', '报告完成情况', '报告说明')
    ]
    if p['workspace_kind'] == 'local':
        notices.append('依据本轮授权的本地资料，外部事实未经独立核验。')
    if delivery.get('delivery_label') and run['joint'].get('publication_version') == 1:
        notices.append('六席分别审议同一版正文。专业测算与工作底稿供核对，逐席意见详见审议记录。')
        review = run['joint'].get('review') or {}
        if review.get('local_recheck') == 1 and review.get('revised'):
            notices.append('本机复审沿用首稿资料，首稿与两轮表决均见审议记录。')
    elif delivery.get('delivery_label'):
        notices.append('核验范围以列出的原文和计算为限。整稿会签与分项结论分别记录。')
    doc = _base(report, status, ' '.join(notices) or '推断须结合列出的资料逐项核实。')
    study = run.get('study') or {}
    doc.update(
        subject=redact((study.get('scope') or {}).get('label') or run.get('company') or p.get('company', '')),
        period=redact((study.get('brief') or {}).get('period', '')),
        question=redact(selected['question']),
    )
    answer = redact(report.get('summary', '')).strip()
    if delivery.get('delivery_label'):
        # Use the voted subject and question, even if the workspace has since
        # navigated to a different selection or edited a follow-up.
        target = redact(run['joint'].get('target') or doc['subject'])
        period = doc['period'] if target.endswith(doc['period']) else ''
        doc.update(subject=target.removesuffix(period).strip(), period=period,
                   question=redact(run['question']))
        # A Markdown table can split one chapter into several layout blocks.
        # Save the boundary in rendered blocks so no dissent is hidden in the appendix.
        body = report['sections'][:delivery['delivery_count']]
        doc['delivery_count'] = len(_sections(dict(sections=body)))
        # Earlier saved views can have the summary in the opening chapter
        # without an explicit flag. Keep the chapter intact on re-export.
        in_body = delivery.get('summary_in_body') or (body and redact(body[0]['text']).strip() == answer)
        doc['summary'] = '' if in_body else answer
    else:
        doc['summary'] = answer[:240] + ('…（节选，详见研究结果）' if len(answer) > 240 else '')
    # The prior data tools are preserved in the appendix for a joint delivery.
    # Their standalone dashboard must not displace the verified report body.
    if not doc.get('delivery_count'):
        _add_measures(doc, run.get('evidence_audit', []))
    if not doc.get('delivery_count') and (brief := run.get('verified_brief')):
        by_ref = {r['source_id']: r for r in run['evidence_audit'] if r['metric'] == brief['metric']}
        focus = [by_ref[sid] for sid in brief['sources']]
        if brief['mode'] == 'roe':
            series = {'简化 ROE': [r['roe']['simple'] for r in focus],
                      '加权平均 ROE': [r['roe']['weighted'] for r in focus]}
        else:
            series = {brief['metric'] + '同比': [r['result'] for r in focus]}
        doc['kpis'] = [[r['entity'] + ' · ' + key, values[i], r['year'] + ' · ' + r['source_id']]
                       for i, r in enumerate(focus) for key, values in series.items()]
        doc['chart'] = dict(title=('净资产收益率' if brief['mode'] == 'roe' else brief['metric'] + '同比') + '（%）',
                            labels=[r['entity'] for r in focus], source='、'.join(brief['sources']),
                            series={k: [v.rstrip('%').replace(',', '') for v in vs] for k, vs in series.items()})
    return _seal(doc, [run.get('id'), selected['data_version']], '数据版 ' + str(selected['data_version']))


def archive(report):
    doc = _base(
        report, '历史复核记录', '原始记录由用户导入。会话与补查的时间范围见正文，不代表本次重新执行。'
    )
    return _seal(doc, 'review-archive')


def company(case):
    from company_case import build_report

    r = build_report(case)
    d = _base(r, '企业研究档案', r['sections'][0]['text'])
    d.update(subject=case['entity'], period='、'.join(case['periods']), summary=r['summary'])
    return _seal(d, r['metadata']['case_digest'], '档案 V' + str(case['version']))


def council(p, r, historical=False):
    import review_board
    from deliver_history import retained

    if r is not None and not any(old is r for old in retained(p)):
        raise ValueError('当前无法核对该稿件的访问授权或版本记录。')
    if historical and r is None:
        raise ValueError('请明确选择历史版本。')
    report = review_board.report(p, historical=r if historical else None)
    if not historical and r is not review_board.current(p):
        raise ValueError('当前稿件已变更，请刷新后重试。')
    d = _base(
        report, report['title'], '以本版留存的审议正文和投票进度为准。未纳入后续补充的材料、讨论或个人附注。'
    )
    d['subject'] = report['metadata']['byline']
    # Preserve the recorded table and only restore the structured chart for
    # the exact case digest included in that draft.
    draft = r['draft'] if historical else review_board.manuscript(p, (r or {}).get('roster'))
    if p.get('study_example'):
        from study_examples import markdown

        original = report_for(p)
        source_body = markdown(original).strip()
        head, match, tail = report['sections'][0]['text'].partition(source_body)
        if match and fingerprint(original) in draft.get('source_digests', []):
            # Do not parse a different or edited paragraph as the source report.
            # Only replace an exact, intact block of the locked text.
            d.update(
                chart=original.get('chart'),
                sources=original['sources'],
                checks=original['checks'],
                gaps=original['gaps'],
                kpis=original['kpis'],
                period=original['period'],
                summary=original['summary'],
                question=original['question'],
            )
            d['sections'] = [
                _paragraph(
                    '本版正文',
                    head.strip()
                    + '\n'
                    + original['title']
                    + ' · '
                    + original['subject']
                    + ' · 案例版本 '
                    + fingerprint(original)[:10],
                    note=label(original) + '。原始底稿未执行实时研究或模型会签。',
                )
            ]
            d['sections'].extend(original['sections'])
            if tail.strip():
                d['sections'].extend(_structured('补充内容与修订', tail.strip()))
            d['sections'].extend(_sections({'sections': report['sections'][1:]}))
    edition = report['metadata']['byline'].split('　')[-1]
    result = _seal(d, [p['id'], draft['data_version'], draft['source_digests']], edition)
    if r and r['draft'] == draft:
        # The body identifier is independent of historical presentation or later votes.
        result.update(edition=edition + ' · ' + r['digest'][:10], basis=r['digest'])
    return result


def evidence_sheet(p, rows):
    """Offer the same workbook and attribution even before the first inference."""
    from audit_trail import exhibit_text

    local = p['workspace_kind'] == 'local'
    origin = '本地资料' if local else '公开资料'
    doc = _base(
        dict(title=origin + '数字核对清单', sections=[]),
        '原始数据 · 程序复算',
        '仅核对已提供的原值，未生成模型结论。存在冲突或缺少基期的记录不作同比推断。',
    )
    doc['question'] = redact(p['question'])
    doc['subject'] = origin
    _add_measures(doc, rows)
    doc['sections'] = [
        _paragraph(
            '原始数据与范围',
            columns=['主体与指标', '原值、计算与资料位置'],
            rows=[[r['entity'] + ' · ' + r['metric'], exhibit_text(r)] for r in rows],
        )
    ]
    doc['summary'] = (
        f"共 {len(rows)} 条原始记录，{len(doc['checks'])} 条可列出计算过程。结论以资料范围及币种为限。"
    )
    seen = set()
    for r in rows:
        key = (r['source_id'], r['location'])
        if key not in seen:
            doc['sources'].append(
                _source(
                    dict(
                        id=r['source_id'],
                        title=r.get('title'),
                        url=r.get('url'),
                        location=r['location'],
                        excerpt=r.get('quote', ''),
                    ),
                    len(seen) + 1,
                )
            )
            seen.add(key)
    # For new, model-independent lookups, bind the headline to the same
    # originals as the downloadable sheet. Never recalculate past editions
    # against today's library.
    if not local and not p.get('run') and p.get('public_library'):
        from public_library import current_study, matching_originals
        from financial_checks import verified_brief
        question = p.get('submitted_question') or p['question']
        study = current_study(p)
        originals = [dict(s, original_read=True, official_excerpt=True)
                     for s in matching_originals(p, study, question)]
        brief = verified_brief(dict(question=question, study=study, sources=originals,
                                    evidence_audit=rows))
        if brief:
            doc['summary'] = brief['summary']
            doc['sections'].insert(0, _paragraph('独立复算', brief['detail']))
        elif len(rows) == 1 and not rows[0]['alert'] and not rows[0].get('code'):
            r = rows[0]
            if any(s['id'] == r['source_id'] and r['quote'] in s['excerpt'] for s in originals):
                doc['summary'] = f"{r['year']} 年 · {r['metric']}　{r['values'][r['year']]} {r['unit']}"
                if r.get('growth'):
                    doc['summary'] += '，公报同比 ' + r['growth']
                elif re.search('同比|增速|增长|下降', question):
                    doc['summary'] += '。本次只核实了当年总量，未取得同口径的同比数据'
                doc['summary'] += f"。[{r['source_id']}]"
    return _seal(doc, ['evidence', p['data_version']])
