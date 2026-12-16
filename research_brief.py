"""One scope and a proposed evidence plan per turn. No I/O or model calls."""
from copy import deepcopy
import re

from scope_plan import build_brief
from subject_scope import resolve_scope
from method_advisor import describe, guidance, recommend, refine_tasks


LABELS = {'group': '集团', 'listed': '上市公司', 'company': '企业', 'industry': '行业',
          'comparison': '企业对比', 'benchmark': '行业对标', 'materials': '上传资料', 'topic': '开放问题'}


def pending(scope):
    return bool(scope.get('options') or scope.get('requires_pair'))


def study_for(project, text, *, selected=None):
    """A draft is reproducible without starting AI or reading any uploaded file."""
    local = project['workspace_kind'] == 'local'
    old = project.get('run') or {}
    previous = old.get('study', {})
    prior = previous.get('scope')
    if not prior and old.get('company') not in (None, '', '主题研究', '待识别企业', '本地资料研究'):
        prior = company_scope(old['company'], confirmed=old.get('entity_confirmed', False))
    scope = selected or (not old and project.get('draft_scope')) or resolve_scope(
        text, prior, local=local, case=project.get('research_case'))
    if pending(scope):
        return {'scope': scope}
    same = prior and scope['kind'] == prior['kind'] and scope['subjects'] == prior['subjects']
    plan = build_brief(text, scope, local=local or bool(project.get('research_case')),
                       previous=previous.get('brief') if same else None)
    advice = recommend(text, scope, plan, previous.get('advice') if same else None)
    refine_tasks(plan, advice, local=local or bool(project.get('research_case')))
    return {'scope': scope, 'brief': plan, 'advice': advice}


def followup_study(p, text, previous=None):
    """Preview a new question from the last confirmed scope, without changing the project."""
    base = previous or (p.get('run') or {}).get('study') or study_for(p, p['question'])
    return study_for(dict(p, run={'study': base}), text)


def company_scope(name, *, confirmed):
    # Fallback for legacy projects and model-proposed choices outside the local vocabulary.
    return dict(kind='company', label=name, subjects=[name], options=[],
                origin='confirmed' if confirmed else 'inferred',
                boundary='按选定企业核对原文中的披露主体与报表范围。')


def choose(scope, choice):
    if scope.get('requires_pair') and isinstance(choice, tuple) and len(choice) == 2:
        from subject_scope import resolve_pair
        return resolve_pair(*choice)
    for candidate in scope.get('options', []):
        if candidate['label'] == choice:
            return deepcopy(candidate)
    raise ValueError('请选择当前研究提供的主体。')


def identity(scope):
    """Keep the legal name usable for exact fact checks. Never attach a subsidiary code to a group."""
    if scope['kind'] == 'listed':
        match = re.fullmatch(r'(.+)（(\d{6})）', scope['label'])
        if match:
            return match[1], '证券代码 ' + match[2] + ' · 上市公司合并'
    return scope['label'], scope['boundary']


def bind_study(project, run, study):
    """Keep a proposed plan distinct from tool tasks validated by engine.execute."""
    run['study'] = study
    scope = study['scope']
    if pending(scope):
        run.update(status='needs_clarification', stage='待确认研究对象',
                   entity_choices=[item['label'] for item in scope['options']])
        run.pop('local_call_pending', None)
        return
    if scope['kind'] in ('topic', 'materials') or project.get('research_case'):
        return
    run['company'], run['identity'] = project['company'], project['identity']
    run['entity_resolution'] = dict(company=run['company'], identity=run['identity'],
                                    explicit_in_question=scope['origin'] == 'explicit',
                                    method='用户确认' if run.get('entity_confirmed') else '按问题确定研究范围，待原文核验')


def scope_line(study):
    scope, brief = study['scope'], study['brief']
    return ' · '.join(x for x in (LABELS[scope['kind']], scope['label'], brief['focus'], brief['period'],
                                 brief.get('region'), brief.get('business'), brief.get('unit')) if x)


def brief_text(study, *, compact=False):
    """Plain data for model messages or the selected report. Never render this as trusted HTML."""
    scope, brief = study['scope'], study['brief']
    lines = [scope_line(study), scope['boundary']]
    if study.get('advice'):
        lines.append((guidance if compact else describe)(study['advice']))
    for i, t in enumerate(brief['tasks'], 1):
        lines.append(f"{i}. {t['title']}　{t['question']}")
        if not compact:
            lines.append(f"核对资料　{t['evidence']}\n分析方法　{t['method']}\n完成条件　{t['done_when']}")
    return '\n'.join(lines)


def offline_guide(study):
    """Send methods, not a series of factual questions a small model may try to guess."""
    lines = [scope_line(study), study['scope']['boundary'], '需要收集的资料及核对方法（尚未取证）']
    if study.get('advice'):
        lines.append(guidance(study['advice']))
    for task in study['brief']['tasks']:
        lines.append('· ' + task['evidence'] + '。' + task['method'] + '。')
    return '\n'.join(lines)


def unsupported_claim(run, answer):
    """Narrow offline consistency check. This does not verify general factual claims."""
    import unicodedata
    if run.get('verified_brief'):
        from financial_checks import interpretation_issue
        return interpretation_issue(run['verified_brief'], answer)
    scope = run['study']['scope']
    # Previous assistant outputs are not proof for a new figure.
    supplied = [m['content'] for m in run.get('conversation', []) if m.get('role') == 'user']
    supplied += [run['question'], scope_line(run['study'])]
    given = unicodedata.normalize('NFKC', '\n'.join(supplied))
    text = unicodedata.normalize('NFKC', answer)
    originals = {row['id']: row for row in run.get('sources', []) if row.get('official_excerpt')}
    if originals:
        from public_library import citation
        refs = set(re.findall(r'\[(S\d+)\]', text))
        if not refs or not refs.issubset(originals) or re.search(r'https?://', text):
            return '请只用给定的来源编号标注依据，如[S1]，不编写链接。'
        pages = {str(originals[k]['page']) for k in refs if originals[k].get('page')}
        from audit_trail import assistant_evidence
        evidence = [assistant_evidence(run.get('evidence_audit', []), k) for k in refs]
        pages.update(re.findall(r'PDF 第 (\d+) 页', '\n'.join(evidence)))
        if set(re.findall(r'(?:第\s*)?(\d+)\s*页', text)) - pages:
            return '页码只能使用对应来源的 PDF 文件页序，网页没有页码。'
        excerpts = unicodedata.normalize('NFKC', '\n'.join(citation(originals[k], link=False) for k in refs))
        number = r'(?<![\d.])(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?%?'
        def values(value):
            return {n.replace(',', '') for n in re.findall(number, re.sub(r'\[S\d+\]', '', value))}
        if values(text) - values(excerpts) - values('\n'.join(evidence)):
            return '只引用摘录中出现的数字和原单位，不换算或添加新数值。'
        for row in run.get('evidence_audit', []):
            if (row['source_id'] in refs and row['scope'].startswith('国家邮政局') and
                    row['metric'] in run['question'] and '同比' in run['question']):
                required = {row['values'][row['year']], row['growth'].lstrip('-')}
                if not required <= values(text) or row['unit'] not in text:
                    return '本题需要同时回答指标原值、单位及公报原句中的同比增速。'
        from audit_claims import resolve_figures
        _, issue = resolve_figures(answer, run.get('evidence_audit', []))
        if issue:
            return issue
        if re.search(r'已(?:通读|阅读全文|查阅全文|联网查证)', text):
            return '只看到了原文摘录，请勿声称通读了全文。'
        return ''
    # Check years, money, percentages and mainland tickers; do not treat list
    # numbers or a general description of an accounting method as financial data.
    tokens = r'(?<!\d)(?:(?:19|20)\d\d(?!\d)|\d{6}(?!\d)|\d[\d,]*(?:\.\d+)?\s*(?:%|(?:亿|万)?[美港欧]?元))'
    if any(v not in given for v in re.findall(tokens, text)):
        return '不要添加未经提供的年份、证券代码、金额或比率。'
    if re.search(r'现有材料支持|根据已提供的报表|本次(?:检索|查阅|搜索)发现|根据(?:联网|最新公告|公开资料显示)|基于公开信息|已(?:查阅|查证|核实)了', text):
        return '未做联网检索，请仅说明待核对的资料和验证方法。'
    if re.search(r'合并了|旗下(?:有|包括)|主要业务包括|主营业务(?:为|是)|已公布|尚未公布|均涉及', text):
        return '不能假定企业的业务、子公司名单或已披露情况。请改写成须核对的条件。'
    return ''
