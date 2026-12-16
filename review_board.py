"""One fixed object for review, status, version history and every download format."""
from copy import deepcopy
import json

import meeting_files
import signoff
import store_analysis
from deliver_history import retained
from expert_meeting import desk, bound, busy, visible, head, log, family, reviewed_answer, can_reuse
from independent_panel import digest, verified_report
from method_advisor import guidance
from providers import now
from reporting import redact


def current(p):
    rows=desk(p)['rounds']
    valid=retained(p)
    if valid and rows[-1].get('round') is valid[0]:
        return valid[0]


def _source_notes(run):
    if run.get('panel'):
        seen={e['exhibits'][0] for e in run['panel']['events'][3:6]}
        return [f"{e['id']}　{e['title']}　{e['location']}\n{e['excerpt']}\n{e['url']}"
                for e in run['panel']['evidence'] if e['id'] in seen]
    return ['　'.join(str(s.get(k) or '') for k in ('title','location','excerpt','url'))
            for s in run.get('sources',[])[:6] if s.get('original_read') or s.get('official_excerpt')]


def _grid(chart):
    return '\n'.join([chart['title'],' / '.join(chart['columns']),
                       *[' / '.join(map(str,row)) for row in chart['rows']]])


def editor(p):
    """Recheck the amendment's grants even before the UI change callback has run."""
    c=desk(p)
    if c.get('edit_scope') and not visible(p,c['edit_scope']):
        return '', ['原修订涉及的授权已撤回，请重新核对后处理。']
    return c.get('amendment',''), c.get('objections',[])


def manuscript(p,roster=None):
    """Only text shown to all reviewers can be the signed body. No implicit excerpts."""
    c=desk(p)
    run=head(p)
    sheet=store_analysis.export(p)
    roster=roster or signoff.candidates()[:3]
    recipients=[m['model'] for m in roster]
    blockers=[]
    if busy(p):
        blockers.append('主研究进行中或待恢复，请在本轮结束后重新核稿。')
    if bound(p)['local'] and not p.get('material_consent'):
        blockers.append('本地原资料尚未授权。')
    if not visible(p,bound(p)):
        return None
    lines=['研究问题　'+redact(p['question'])]
    charts=[]
    sources=[]
    citations=[]
    if p.get('study_example'):
        from study_examples import report_for, markdown, fingerprint
        doc=report_for(p)
        lines.extend(['原始案例底稿 · 分析判断仅供审阅',markdown(doc)])
        citations.append(fingerprint(doc))
    if sheet:
        ids=sheet['file_ids']
        if not all(meeting_files.allows_summary(p,ids,m,'signoff') for m in recipients):
            blockers.append('请分别授权三位参审者使用相关文件的会签汇总。')
        text=store_analysis.brief(p)
        if '为防止反推' in text or '分组含单店' in text:
            blockers.append('当前分组可能识别单店，暂不提交模型。')
        else:
            charts=sheet['charts']
        lines+=['经营核算 · 依据追加材料更新，早期研究仅供历史对照',text]
        # File names, private row identifiers and the evidence locator are never sent.
        lines+=['计算依据　项目内用户提交的同期区域汇总'+('和按门店编号对账的两期明细' if len(ids)>1 else '')+
                '。按原值复算，未由外部机构核实。']
        citations.extend(digest(v) for v in sheet['evidence'])
        lines.extend(_grid(x) for x in charts)
    elif run:
        if run.get('data_stale') or run.get('status') not in ('complete','completed'):
            blockers.append('原研究已过期或尚未完整返回。')
        if run.get('panel') and not verified_report(run):
            raise ValueError('三模型记录核验失败，暂不能审阅。')
        if brief := run.get('verified_brief'):
            lines.extend(['本版原表复算', brief['summary'], brief['detail'], 'AI 核查建议', run['report']])
        else:
            lines.extend(['原研究判断',run['report']])
        sources=_source_notes(run)
        lines.extend(sources)
        if run.get('table_check'):
            lines.append(run['table_check']['text'])
        if run.get('reviews'):
            from challenge_review import valid_history
            if not valid_history(run):
                raise ValueError('交叉质询记录未通过核验。')
            latest={r['target']['sequence']:r for r in run['reviews']}
            for r in latest.values():
                lines+=['反例与复核　'+(r['target']['counterexample'] or '无明确反例'),
                        r['source']['excerpt'],r['basis']]
                if r['source']['status']!='matched':
                    blockers.append('第 '+str(r['target']['sequence'])+' 条依据待核对。')
        if not sources and not run.get('table_check'):
            lines.append('无独立核验的原文。本稿仅讨论研究方法及其局限。')
        if p['workspace_kind']=='local' and not run.get('offline_inference'):
            blockers.append('该报告原先未授权本机模型审阅。')
    elif not c['files'] and not p.get('study_example'):
        return None
    # Extra documents can be reviewed only if the three grants give identical excerpts.
    other=[f for f in c['files'] if f['id'] not in sheet.get('file_ids',[])]
    if other:
        view=dict(p,council=dict(c,files=other))
        notes=[meeting_files.excerpts(view,m,'signoff') for m in recipients]
        for item in other:
            single=dict(p,council=dict(c,files=[item]))
            if not all(meeting_files.excerpts(single,m,'signoff') for m in recipients):
                blockers.append('尚有补充资料未获全员同范围的会签授权。')
                break
        if notes and notes[0] and len(set(notes))==1 and not blockers:
            lines+=['补充材料 · 已授权摘录',notes[0]]
        elif not blockers:
            blockers.append('参审者可读取的资料范围不一致。')
    if not run and not sheet and not p.get('study_example'):
        blockers.append('请先形成研究结果或完成项目内核算。')
    for t in c['turns']:
        if t['mode']!='更新报告' or not visible(p,t['scope']) or t['state']=='已撤回':
            continue
        if t['state']!='已回复':
            blockers.append('更新报告的议题尚待处理。')
            continue
        if t.get('source_run','')!=run.get('id','') or t.get('analysis_digest','')!=sheet.get('digest',''):
            continue
        if not all(can_reuse(p,t,m) for m in recipients):
            blockers.append('追问结论仅限部分模型，不可自动转发。')
            continue
        if t['scope']['files']:
            notes=[meeting_files.excerpts(p,m,'signoff') for m in recipients]
            if not all(notes) or len(set(notes))!=1:
                blockers.append('该追问的依据尚未取得全员会签授权。')
                continue
        answer,checked=reviewed_answer(p,t)
        if checked:
            label='程序复算 · '+family(t['model'])+' 的原始数值判断未采纳　'
        else:
            label=family(t['model'])+' 的建议（需验证）　'
        lines.append('追加问题　'+t['question'])
        if t.get('advice'):
            lines.append(guidance(t['advice']))
        lines.append(label+answer)
    amendment,unresolved=editor(p)
    if amendment:
        lines+=['本次修订与保留意见',amendment]
    blockers.extend(unresolved)
    text=redact('\n\n'.join(lines)).strip()
    if len(text)>12000:
        blockers.append('正文超过本机审阅长度，请缩小范围。不会截断签发。')
    return dict(text=text,blockers=blockers,charts=charts,source_digests=citations,project=p['id'],
                source_version=c.get('source_version',0),edits=c.get('edits',0),
                original_run=run.get('id',''),original_digest=digest([run.get('report'),run.get('reviews')]),
                analysis_digest=sheet.get('digest',''),scope=bound(p),data_version=p['data_version'])


def freeze(p,*,reason='',roster=None):
    c=desk(p)
    if len(c['rounds'])>=30:
        raise ValueError('会签已达 30 版，请先保存本项目报告。')
    old=current(p)
    chosen=roster or (old or {}).get('roster')
    draft=manuscript(p,chosen)
    if not draft or draft['blockers']:
        raise ValueError('尚无可锁定的正文，或仍有待处理事项。')
    prev=next((x.get('round') for x in reversed(c['rounds']) if x.get('round')),None)
    if prev is not None and not any(prev is item for item in retained(p)):
        raise ValueError('上一版记录或授权发生变化，请先核对。')
    # Revocation erases the contents of an edition, never its slot in the ledger.
    r=signoff.lock(draft,previous=prev,reason=redact(reason.strip()),roster=chosen,
                   version=len(c['rounds'])+1)
    c['rounds'].append(dict(scope=bound(p),round=r))
    log(p,'锁定稿件 '+r['digest'][:10]+'（第 '+str(r['version'])+' 版）')
    p.pop('workspace_export',None)
    return r


def vote(p,visitor,*,save=None,access=None):
    r=current(p)
    if not r:
        raise ValueError('请先锁定本轮稿件。')
    draft=manuscript(p,r['roster'])
    def guard():
        if access and access() is False:
            return False
        return (not busy(p) and current(p) is r and digest(manuscript(p,r['roster']))==digest(draft))
    return signoff.advance(r,draft,visitor,save=save,access=guard)


def verdict(p):
    r=current(p)
    if not r:
        return '阶段报告'
    return signoff.status(r,manuscript(p,r['roster']))


def report(p,*,historical=None):
    """An old signed text is never presented as the current edition."""
    if historical is not None:
        if not any(r is historical for r in retained(p)):
            raise ValueError('历史稿件的访问授权已撤回。')
        r=historical
        draft=r['draft']
    else:
        r=current(p)
        rows=desk(p)['rounds']
        if r is None and rows and rows[-1].get('round') is not None:
            raise ValueError('本版审议记录或资料授权未通过核验。')
        draft=manuscript(p,(r or {}).get('roster'))
    if not draft or r and not signoff.verify(r):
        raise ValueError('当前没有可导出的有效稿件。')
    same=bool(r and r['draft']==draft)
    label=signoff.status(r,draft) if same else '阶段报告'
    title=('历史版本 · ' if historical is not None else '')+label
    # The locked text contains plain grids so all three models see the values.
    # Export those same values once, as native tables in all three formats.
    body=draft['text']
    for chart in draft['charts']:
        body=body.replace('\n\n'+_grid(chart),'',1)
    sections=[dict(title='本版正文',text=body)]
    if same:
        sections.append(dict(title='参审记录',text=signoff.summary(r,draft)))
    else:
        sections.append(dict(title='审议进度',text='本版尚未完成会签。\n'+'\n'.join(draft['blockers'])))
    edition=('审议稿 V'+str(r['version'])) if same else '待锁定稿件'
    byline=f"项目 {p['id']}　{edition}"
    md=['# '+title,byline]+['## '+s['title']+'\n\n'+s['text'] for s in sections]
    for index,chart in enumerate(draft['charts']):
        sections.append(dict(title=chart['title'],text='',new_page=index==0 and len(draft['charts'])>2,
            table=dict(headers=chart['columns'],rows=chart['rows'])))
        md.append('## '+chart['title'])
        rows=[chart['columns'],['---']*len(chart['columns']),*chart['rows']]
        md.append('\n'.join('| '+' | '.join(str(v).replace('|',r'\|') for v in row)+' |' for row in rows))
    return dict(title=title,metadata=dict(project_id=p['id'],data_version=draft['data_version'],mode='review',
                                         byline=byline),sections=sections,markdown='\n\n'.join(md))
