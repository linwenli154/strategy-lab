"""Re-open the source for one sealed Day 09 exhibit without editing its project.

The public request starts at our own index using the existing project's
verified issuer or statistics topic. An imported receipt is never an address,
a search term, a consent grant or an authoritative copy of the disclosure.
"""
from __future__ import annotations

from datetime import datetime
import re

import public_library
from audit_trail import audit_rows, decimal_cell, freeze, public_rows
from independent_panel import verify
from official_transport import original_url, postal_article
from original_locator import postal_clause
from panel_evidence import catalog
from providers import now
from reporting import redact
from research_brief import pending
from stat_search import POSTAL_METRICS


def _snapshot(project, study, question, source=None):
    """Rebuild the menu and calculations from source cells, not model prose."""
    p = dict(project, public_library={'items': [source]} if source else {})
    run = dict(workspace_kind=p['workspace_kind'], question=question,
               study=study, offline_inference=True, sources=[])
    if source:
        public_library.attach_originals(p, run)
    freeze(p, run)
    return catalog(p, run), run.get('evidence_audit', [])


def _cells(line, unit):
    cells = {}
    for pair in line.removeprefix('原表数值　').split('、'):
        period, _, amount = pair.partition(' 期 ')
        if period in cells or not amount.endswith(' '+unit):
            raise ValueError('无法对照本期与上期原值。')
        cells[period] = amount.removesuffix(' '+unit)
    return cells


def _values(item):
    """Only parse exact cells rendered by the evidence menu, never quoted prose."""
    lines = item['excerpt'].splitlines()
    if len(lines) < 2 or not lines[1].startswith('原表数值　'):
        return None
    parts = item['label'].split(' · ')
    if len(parts) != 4:
        return None
    cells = _cells(lines[1],parts[3])
    if not all(re.fullmatch(r'[0-9]{4}',p) for p in cells):
        return None
    rates = re.fullmatch('原表 '+re.escape(parts[1])+r' 同比 (.+)%', lines[2]) if len(lines)>2 else None
    rate = decimal_cell(rates[1]) if rates else None
    return {period: decimal_cell(v) for period,v in cells.items()}, rate


_FIELDS = frozenset('status kind at calls exhibit_id title url location excerpt label same_document '
                    'growth computed published source_hash failures reason'.split())


def _official_location(record):
    """Only allow addresses and PDF page anchors the original reader can emit."""
    base, sep, fragment = record['url'].partition('#')
    if not original_url(base):
        return False
    if base.startswith('https://www.stats.gov.cn/'):
        return not sep
    if postal_article(base):
        return not sep and bool(re.fullmatch(r'网页 · (?:[^\n]{1,40} · )?提取文本第 [1-9]\d* 行', record['location']))
    match = re.fullmatch(r'page=([1-9][0-9]{0,6})', fragment)
    return bool(match and record['location'].split(' · ')[0] == f'第 {match[1]} 页')


def _figures(source):
    """Replay the printed values, rate and formula with the original audit engine."""
    lines = source['excerpt'].splitlines()
    local = source['kind']=='local'
    index = 2 if local else 1
    if postal_article(source['url']):
        keyword, year, metric = source['label'].split(' · ')
        if (POSTAL_METRICS.get(keyword) != metric or len(lines) != 2 or source['computed']
                or lines[0] != f'国家邮政局 · {year} 年原文摘录'):
            return False
        match = postal_clause(metric).fullmatch(lines[1])
        return bool(match and source['growth'] == ('-' if match[3] == '下降' else '') + match[4] + '%')
    if source['url'].startswith('https://www.stats.gov.cn/'):
        # A bulletin can print a rate without a comparable base. Re-run
        # the same exact keyword/sentence parser, never infer that base.
        keyword, year, *_ = source['label'].split(' · ')
        doc = dict(source,id='S1',keyword=keyword,year=year,publisher='国家统计局',
                   excerpt=source['excerpt'].partition('\n')[2])
        row = _corresponding_row(audit_rows(public_rows([doc])),source)
        return not source['computed'] and source['growth']==(row['growth'] if row else '')
    if len(lines)<=index or not lines[index].startswith('原表数值　'):
        return not source['computed'] and not source['growth']
    entity, metric, *scope, currency, unit = lines[0].split(' · ')
    cells = _cells(lines[index],unit)
    year = next(iter(cells))
    rest = lines[index+1:]
    rate = rest.pop(0).removeprefix(f'原表 {year} 同比 ') if rest and rest[0].startswith('原表 ') else ''
    if source['growth'] != rate:
        return False
    formula = rest[0] if rest and rest[0].startswith('程序复算') else ''
    # Historical local exhibits deliberately omit the current period's formula.
    if not formula and not rate and local:
        return not source['computed']
    raw = dict(entity=entity, metric=metric, scope=' · '.join(scope), values=cells,
               year=year, currency='未明示' if currency=='币种未明示' else currency,
               unit=unit, growth=rate, page=not local)
    row, = audit_rows([raw])
    if row['alert'] or row['result'] != source['computed']:
        return False
    if row['result']:
        expected = f"程序复算（{year} 对 {row['prior']}）　同比 " + row['formulas'][-1].splitlines()[-1]
        return formula == expected
    return True


def validate_source(panel, target, source):
    """Check a saved lookup against its exhibit. No file, network or model access.

    The caller verifies the sealed panel and claim. Without the original bytes,
    a receipt proves internal consistency, not authenticity of an uploaded file.
    """
    try:
        original = next(e for e in panel['evidence'] if e['id']==target['exhibit_id'])
        local = original['source_id'].startswith('L')
        status, calls = source['status'], source['calls']
        if (set(source)!=_FIELDS or any(not isinstance(source[k],str) for k in
                                       _FIELDS - {'calls','same_document','failures'})
                or source['exhibit_id']!=original['id'] or source['kind']!=('local' if local else 'public')
                or status not in ('matched','missing','conflict','blocked')
                or type(calls) is not int or not 0 <= calls <= public_library.LIMITS['max_search_calls']
                or type(source['same_document']) is not bool or not source['reason'].strip()
                or not datetime.fromisoformat(source['at']).tzinfo
                or not isinstance(source['failures'],list) or len(source['failures'])>calls
                or any(not isinstance(v,str) or not v for v in source['failures'])):
            return False
        if local and (calls or source['url'] or source['published']):
            return False
        if not source['title']:
            return (status in ('missing','blocked') and (not calls or status=='missing')
                    and not any(source[k] for k in ('url','location','excerpt','label','source_hash',
                                                    'published','computed','growth','same_document')))
        if (status=='blocked' or not source['location'] or not re.fullmatch('[a-f0-9]{64}',source['source_hash'])):
            return False
        if local:
            return (status=='matched' and source['same_document']
                    and all(source[k]==original[k] for k in ('title','label','excerpt','location'))
                    and _figures(source))
        if not calls or not _official_location(source) or not _official_location(original):
            return False
        old, fresh = (record['url'].partition('#')[0] for record in (original,source))
        if old==fresh and not source['same_document']:
            return False
        if old.startswith('https://static.cninfo.com.cn/'):
            issuer, year, *_ = original['label'].split(' · ')
            if (not fresh.startswith('https://static.cninfo.com.cn/finalpage/'+source['published']+'/')
                    or not source['title'].startswith(f'{issuer} {year}年')):
                return False
        elif postal_article(old):
            _, year, _ = original['label'].split(' · ')
            if (not postal_article(fresh) or original['title'] != source['title']
                    or source['title'] != f'{year}年邮政行业发展统计公报'
                    or datetime.strptime(source['published'], '%Y-%m-%d').year <= int(year)):
                return False
        elif not fresh.startswith('https://www.stats.gov.cn/'):
            return False
        if not source['excerpt']:
            return status=='missing' and not (source['label'] or source['growth'] or source['computed'])
        return (source['label']==original['label'] and len(source['excerpt'])<=380 and _figures(source)
                and _compare(original,source,None,{})['status']==status)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError, StopIteration):
        return False


def _numeric(row, out):
    if row:
        out.update(growth=row.get('growth', ''), computed=row.get('result', ''))


def _corresponding_row(rows,item):
    return next((r for r in rows if r['metric'] in item['label'].split(' · ')
                 and r['location']==item['location'].split(' · 口径依据')[0]), None)


def _local(project, study, panel, target, out):
    if project.get('material_consent') is not True:
        return dict(out, reason='未取得当前上传材料的分析授权。')
    if not project.get('materials'):
        return dict(out, status='missing', reason='请先在本地研究上传原始文件。')
    items, rows = _snapshot(project, study, panel['question'])
    # Require the entire frozen menu, since the panel may have discussed
    # other exhibits as well. This does not certify unexamined file bytes.
    if items != panel['evidence']:
        return dict(out, status='missing', reason='当前文件、位置或原值无法对应到原摘录，请核对文件和版本。')
    item = next(e for e in items if e['id']==target['id'])
    material = project['materials'][int(item['source_id'][1:])-1]
    row = next((r for r in rows if r['source_id']==item['source_id'] and r['location']==item['location']
                and r['year'] in item['label'].split(' · ')), None)
    _numeric(row, out)
    return dict(out, status='matched', same_document=True, source_hash=material.get('fingerprint',''),
                title=item['title'], location=item['location'], label=item['label'], excerpt=item['excerpt'],
                reason='重读当前授权文件，位置与摘录相符。' + ('已从两期原值复算。' if out['computed'] else '')
                       + '仍为同一份用户材料，未联网。')


def _anchor(project, panel, study, target):
    """Bind the query to a previously acquired source in this workspace."""
    run = project.get('run') or {}
    if run.get('id') == panel['run_id'] and run.get('sources'):
        rows = [r for r in run['sources'] if r.get('official_excerpt') and r.get('original_read')
                and r['id']==target['source_id']]
        project = dict(project, public_library={'items': rows})
    rows = public_library.matching_originals(project, study, panel['question'])
    old_url = target['url'].partition('#')[0]
    if not original_url(old_url):
        return None
    candidates = []
    for row in rows:
        issuer = row.get('issuer')
        term = issuer or row.get('keyword')
        if not (term and re.fullmatch('[a-f0-9]{64}',row.get('content_hash',''))
                and target['label'].startswith(f"{term} · {row['year']} · ")):
            continue
        if issuer:
            if (not re.fullmatch('[0-9]{6}',row.get('code',''))
                    or not old_url.startswith('https://static.cninfo.com.cn/')
                    or not target['title'].startswith(f"{issuer} {row['year']}年")):
                continue
            if _values(target) and not target['excerpt'].startswith(f"{issuer}（{row['code']}） · "):
                continue
        elif row['url'] != old_url or row.get('publisher') != ('国家邮政局' if postal_article(old_url) else '国家统计局'):
            continue
        if row['url'] == old_url:
            return row
        candidates.append(row)
    # The fresh project may have obtained the full filing for an earlier
    # summary, or vice versa. A different security can never act as its anchor.
    if candidates and len({r.get('code') for r in candidates}) == 1 and _values(target):
        return candidates[0]
    return None


def _compare(target, item, row, out):
    old, new = _values(target), _values(item)
    if old is None or new is None:
        if target['excerpt'] == item['excerpt']:
            return dict(out, status='matched', reason='重新定位到相同原句，只核对了摘录文字。')
        return dict(out, status='missing', reason='补查摘录有变化，无法仅凭相似文字判定矛盾。')
    # The issuer, code, year, exact metric and printed unit already agree.
    # An annual summary can omit the currency or omit the consolidation note.
    # Compare literal numbers only, never infer an omitted accounting basis.
    a, b = target['excerpt'].splitlines()[0], item['excerpt'].splitlines()[0]
    if a != b:
        lhs, rhs = a.split(' · '), b.split(' · ')
        scopes = {'年报主要会计数据（未明示合并）', '年报主要会计数据（本期及上期与合并报表一致）'}
        if (len(lhs)!=5 or len(rhs)!=5 or lhs[:2]!=rhs[:2] or lhs[4]!=rhs[4]
                or not {lhs[2],rhs[2]} <= scopes
                or not {lhs[3],rhs[3]} <= {'币种未明示','人民币'} or old!=new):
            return dict(out, status='missing', reason='前后资料的会计口径或币种未能对应，不据此判断冲突。')
        return dict(out, status='matched', reason='两份披露列出的数值相同。币种或合并范围的说明不完整，仅核对表内数字。')
    if old[0].keys() != new[0].keys() or (old[1] is None) != (new[1] is None):
        return dict(out, status='missing', reason='可用期间或同比列不齐，暂不能对照。')
    if old != new:
        if '未明示' in a:
            return dict(out, status='missing', reason='列示数值有变化，但存在未明示口径，请先核对披露范围。')
        changes = [year+' 年原值' for year, value in old[0].items() if value != new[0][year]]
        if old[1] != new[1]:
            changes.append('同比')
        return dict(out, status='conflict', reason='、'.join(changes)+'与原摘录不同，请检查更正及追溯调整。')
    return dict(out, status='matched', reason='已核对同一主体、期间、指标、单位及列示数值。'
                + ('已从补查原值复算。' if row and row.get('result') else ''))


def _public(project, panel, study, target, out, visitor, transport):
    source = _anchor(project, panel, study, target)
    if not source:
        return dict(out, reason='请先在当前项目检索与回执主体、年份和证券代码相符的原文。')
    annual = bool(source.get('issuer'))
    # The focus is only used by the local locator. Clear "摘要" for an
    # original summary, request a summary first for a full filing.
    focus = panel['question'].replace('摘要','')
    if annual:
        if _values(target):
            focus = target['label'].split(' · ')[2]
        if '摘要' not in target['title']:
            focus += ' 摘要'
    probe = dict(workspace_kind='ai', question=focus, submitted_question=focus,
                 run={'study':study}, public_library={'items':[], 'history':[]})
    event = public_library.collect(probe, visitor=visitor, kind='reports' if annual else 'stats',
                                   term=source.get('issuer') or source['keyword'], year=source['year'],
                                   transport=transport, publisher=None if annual else source['publisher'])
    out.update(calls=event['calls'], failures=[f['reason'] for f in event['failures']])
    if not event.get('result'):
        return dict(out, status='missing', reason=event.get('error') or '没有找到可读的补查原文。')
    fresh = probe['public_library']['items'][0]
    if (fresh.get('year') != source['year'] or not original_url(fresh.get('url'))
            or any(fresh.get(k) != source.get(k) for k in ('issuer','code','keyword','publisher'))):
        return dict(out, status='missing', reason='补查文档与原对象、年份或发布者不符。')
    old_url = target['url'].partition('#')[0]
    same = fresh['url']==old_url or (source['url']==old_url and source['content_hash']==fresh['content_hash'])
    out.update(title=fresh['title'], published=fresh.get('published_at',''), source_hash=fresh['content_hash'],
               url=public_library.original_link(fresh), location=fresh['location'], same_document=same)
    records, rows = _snapshot(project, study, panel['question'], fresh)
    matching = [e for e in records if e['label']==target['label']]
    if len(matching) != 1:
        return dict(out, status='missing', reason='已读到原文，未找到唯一可对照的指标、单位或原句。')
    item = matching[0]
    row = _corresponding_row(rows,item)
    _numeric(row, out)
    out.update(url=item['url'], excerpt=item['excerpt'], location=item['location'], label=item['label'])
    result = _compare(target, item, row, out)
    result['reason'] += ('重读相同链接，内容版本有变化。' if fresh['url']==source['url']==old_url
                          and fresh['content_hash']!=source['content_hash'] else
                          '本次重读同一原文。' if same else
                          '同一发行人的同年披露，不能算作两份独立证明。' if annual else '请核对统计公报版本。')
    return result


def recheck(project, panel, exhibit_id, visitor, *, transport=None):
    """Perform one explicit lookup. Return only safe, bounded claim evidence."""
    local = project.get('workspace_kind') == 'local'
    out = dict(status='blocked', kind='local' if local else 'public', at=now(), calls=0,
               exhibit_id=exhibit_id, title='', url='', location='', excerpt='', label='',
               same_document=False, growth='', computed='', published='', source_hash='',
               failures=[], reason='问题、材料类型或回执无法与当前研究对应。')
    try:
        if (project.get('research_case') or project.get('workspace_kind') not in ('local','ai')
                or not verify(panel, complete=True)
                or redact(project.get('submitted_question') or project['question']).strip()!=panel['question']
                or any(e['source_id'].startswith('L') != local for e in panel['evidence'])):
            return out
        target = next((e for e in panel['evidence'] if e['id']==exhibit_id), None)
        study = public_library.current_study(project)
        if target is None or pending(study['scope']):
            return out
        if local:
            return _local(project, study, panel, target, out)
        return _public(project, panel, study, target, out, visitor, transport)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError, OSError):
        return dict(out, status='missing', reason='未能完成指定资料的核对，请检查授权、证据与检索条件。')
