"""Evidence-first review. Never edit a sealed submission, a vote, or the user's source file."""
import json
import re
from copy import deepcopy
from datetime import datetime
from uuid import uuid4

from challenge_sources import validate_source
from independent_panel import digest, verified_report, verify
from official_transport import original_url
from providers import ServiceError, now
from reporting import redact

ARCHIVE = 'review_archive'
MAX_REVIEWS = 12


def allowed_link(link):
    if not isinstance(link, str):
        return False
    url, sep, fragment = link.partition('#')
    return original_url(url) and (not sep or bool(re.fullmatch(r'page=[1-9]\d{0,6}', fragment)))


def _unique(items):
    mapping = dict(items)
    if len(mapping) != len(items):
        raise ValueError
    return mapping


def _check_import(panel):
    # A checksum is not authentication. Reject extra fields and non-project hosts
    # even if a file's author recomputed all checksums. No URL is fetched here.
    if (set(panel) - {'methods'} != {'events','evidence','version','roster','run_id','question','initial_digest'}
            or not isinstance(panel['question'],str) or not panel['question'].strip()
            or not re.fullmatch('[a-f0-9]{12}',panel['run_id']) or not verify(panel, complete=True)):
        raise ValueError
    for row in panel['evidence']:
        if row['url'] and not allowed_link(row['url']):
            raise ValueError
    for e in panel['events']:
        if (set(e) != {'sequence','phase','requested','prompt_digest','seen','exhibits','previous',
                       'status','returned_at','actual_model','answer','finish_reason','revision',
                       'weight_sha256','usage','digest'}
                or datetime.fromisoformat(e['returned_at']).tzinfo is None
                or set(e['usage']) != {'prompt_tokens','completion_tokens','total_tokens','cost'}
                or type(e['usage']['total_tokens']) is not int or e['usage']['total_tokens'] > 20000):
            raise ValueError


def import_record(project, raw):
    """Attach an external record in the materials view, never as a new model response."""
    if project.get('run') or project.get('research_case') or project.get(ARCHIVE):
        raise ValueError('只能将历史记录载入尚未研究的独立项目。')
    try:
        if not isinstance(raw,bytes) or not 1 <= len(raw) <= 4_000_000:
            raise ValueError
        data = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=_unique)
        replay = 'reviews' in data
        if not replay and len(raw)>256_000:
            raise ValueError
        if replay and (not verify_bundle(data) or not _safe_replay(data)):
            raise ValueError
        panel=data['panel'] if replay else data
        _check_import(panel)
        if redact(str(data)) != str(data) or not _printable(data):
            raise ValueError
    except (ValueError,TypeError,AttributeError,KeyError,IndexError,OverflowError,RecursionError):
        raise ValueError('记录不完整或校验失败。请选择下载的三模型记录或质询核对文件。') from None
    if panel['question'] != project['question'].strip():
        raise ValueError('历史记录和项目问题不同。请用记录中的原问题创建项目。')
    local = project['workspace_kind']=='local'
    if any(e['source_id'][0] != ('L' if local else 'S') for e in panel['evidence']):
        raise ValueError('资料类型与项目不符。请核对公开研究或本地研究入口。')
    if local and not project.get('material_consent'):
        raise ValueError('请先授权核对原上传资料。')
    project[ARCHIVE] = dict(panel=panel, archived=True, imported_at=now(), replay=replay,
                            reviews=data['reviews'] if replay else [])


def _printable(data):
    if isinstance(data,dict):
        return all(_printable(v) for v in data.values())
    if isinstance(data,list):
        return all(_printable(v) for v in data)
    if isinstance(data,str):
        return not re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]',data)
    return True


def _safe_replay(data):
    models={m['model'] for m in data['panel']['roster']}
    for row in data['reviews']:
        for event in row['dialogue']:
            if (event['actual_model'] not in models|{''} or
                any(type(v) is not int or not 0<=v<=20000 for v in event['usage'].values())):
                return False
    return True


def _ensure(project, owner):
    if not isinstance(owner,dict):
        raise ValueError('没有可供质询的研究记录。')
    is_archive = project.get(ARCHIVE) is owner
    if (project.get('research_case') or (project.get('run') is not owner and not is_archive)
            or (is_archive and (not owner.get('archived') or project.get('run') or owner.get('replay')))
            or (not is_archive and (owner.get('status')!='completed' or not verified_report(owner)
                or owner.get('input_version')!=project.get('data_version',0)-1))
            or owner.get('data_stale') or not valid_history(owner)):
        raise ValueError('本轮材料或记录已变化，不能继续质询。请核对当前版本。')
    if project['workspace_kind']=='local' and project.get('material_consent') is not True:
        raise ValueError('授权已撤销。请先确认允许 AI 分析当前资料。')
    if owner['panel']['question'] != redact(project.get('submitted_question') or project['question']).strip():
        raise ValueError('当前问题已更改，未使用其他轮次的证据。')


def _target(panel, sequence, focus):
    from challenge_claims import targets
    if not isinstance(focus,str) or len(focus)>240 or type(sequence) is not int:
        raise ValueError('请检查选中原话与问题的长度。')
    focus = redact(' '.join(focus.split()))
    for t in targets(panel):
        if t['sequence']==sequence:
            return dict(t,focus=focus)
    raise ValueError('无法找到所选原话。')


def decision(target, source):
    """Scope a decision to an observable claim. A model's opinion cannot settle it."""
    status = source['status']
    if status in ('missing','blocked'):
        return '待补证', '尚未取得可与本条判断对照的原文。保留提交记录，暂不采纳或修订。'
    if status=='conflict':
        return '证据冲突', '补查资料与原依据存在差异。先核对版本、期间和口径，暂不替换原值。'
    if status!='matched':
        raise ValueError('无法核对补查状态。')
    if target['disputed'] and target.get('counterexample') and target.get('correction'):
        title = '修订互读表述' if target['phase']=='read' else '修订数字表述'
        return title, target['correction'] + ' 原话保留。本次只修订可对照的表述。'
    if target['phase']=='submit':
        return '保留原始依据', '补查与原始材料相符，未发现足以推翻该项依据的反例。关于原因和未来走势的判断仍需另证。'
    return '保留记录', '原始依据得到复核，未发现足以更正这条互读意见的直接证据。不能据此认定已达成共识。'


def _hash(row):
    return digest({k:v for k,v in row.items() if k!='digest'})


def valid_history(owner):
    """Verify all previous receipts before displaying, appending, or exporting."""
    try:
        panel = owner['panel']
        if not verify(panel,complete=True):
            return False
        rows = owner.get('reviews', [])
        if not isinstance(rows,list) or len(rows)>MAX_REVIEWS:
            return False
        prior = panel['events'][-1]['digest']
        for n,row in enumerate(rows,1):
            t,s = row['target'],row['source']
            if (set(row)-{'attempt_id'}!={'target','source','previous','number','digest','dialogue','checked_at','decision','basis'}
                    or not isinstance(row['dialogue'],list) or not datetime.fromisoformat(row['checked_at']).tzinfo
                    or row['previous']!=prior or row['number']!=n or _hash(row)!=row['digest']
                    or t!=_target(panel,t['sequence'],t['focus']) or not validate_source(panel,t,s)
                    or tuple(decision(t,s))!=(row['decision'],row['basis'])):
                return False
            if 'attempt_id' in row and not re.fullmatch('[a-f0-9]{32}',row['attempt_id']):
                return False
            if row.get('dialogue'):
                if row['dialogue'][0]['attempt_id']!=row.get('attempt_id'):
                    return False
                from challenge_dialogue import verify_attempt
                if not verify_attempt(panel,t,s,row['dialogue']):
                    return False
            prior=row['digest']
        return True
    except (TypeError,ValueError,KeyError,IndexError,AttributeError,RecursionError,StopIteration):
        return False


def investigate(project,owner,sequence,visitor,*,focus='',transport=None):
    """Run only on an explicit click. The search never receives the follow-up text."""
    from challenge_sources import recheck
    _ensure(project,owner)
    rows=owner.setdefault('reviews',[])
    if len(rows)>=MAX_REVIEWS:
        raise ValueError('本轮已保存 12 条补查，建议下载记录后另开一轮。')
    panel=owner['panel']
    t=_target(panel, sequence, focus)
    previous=rows[-1]['digest'] if rows else panel['events'][-1]['digest']
    source=recheck(project,panel,t['exhibit_id'],visitor,transport=transport)
    if not validate_source(panel,t,source):
        raise ValueError('补查结果缺少对应的依据，未更新判断。')
    _ensure(project, owner)
    title,reason=decision(t,source)
    row=dict(number=len(rows)+1,previous=previous,target=t,source=source,
             decision=title,basis=reason,checked_at=now(),dialogue=[])
    row['digest']=_hash(row)
    rows.append(row)
    project.pop('workspace_export',None)
    return row


def discuss(project,owner,visitor,record_hash,*,save=None,access=None):
    """One explicit, bounded exchange per source check. A reload cannot resend it."""
    from challenge_dialogue import exchange, verify_attempt
    from local_model import panel_available
    _ensure(project,owner)
    if not panel_available():
        raise ValueError('当前未开启本机质询。已保留补查结果。')
    rows=owner.get('reviews',[])
    if not rows or rows[-1]['digest']!=record_hash or rows[-1].get('attempt_id'):
        raise ValueError('该补查已经发起过质询，或当前版本已变更。')
    row=rows[-1]
    if row['source']['status'] not in ('matched','conflict'):
        raise ValueError('没有可引用的补查结果，未调用模型。')
    def before_request():
        if access and access() is False:
            raise ValueError('项目权限已变化。')
        _ensure(project,owner)
        if rows[-1] is not row:
            raise ValueError('资料已变更。')
        if project['workspace_kind']=='local':
            from challenge_sources import recheck
            current=recheck(project,owner['panel'],row['target']['exhibit_id'],visitor)
            if (current['status']!='matched' or any(current[k]!=row['source'][k]
                    for k in ('source_hash','excerpt','location','label','title'))):
                raise ValueError('本地资料已变化，请先补查当前文件。')
    before_request()
    row['attempt_id']=uuid4().hex
    row['digest']=_hash(row)
    project.pop('workspace_export',None)
    if save:
        try:
            save()
        except ValueError:
            row.pop('attempt_id')
            row['digest']=record_hash
            raise
    try:
        events=exchange(owner['panel'],deepcopy(row['target']),deepcopy(row['source']),
                        visitor,row['attempt_id'],local=project['workspace_kind']=='local',before_request=before_request)
    except ServiceError:
        raise ValueError('本次质询未能取得有效记录。原始提交和补查结果已保留。') from None
    _ensure(project,owner)
    if (not events or rows[-1] is not row
            or not verify_attempt(owner['panel'],row['target'],row['source'],events)):
        raise ValueError('质询回执未通过核对。保留原文与补查结果，不自动重发。')
    row['dialogue']=events
    row['digest']=_hash(row)
    return row


def dialogue_state(row):
    events=row['dialogue']
    if not events:
        return '回执未确认，未自动重发' if row.get('attempt_id') else '尚未调用模型'
    from challenge_dialogue import relevance
    if any(e['status'] in ('not_a_question','off_topic','unresolved') or
           (e['status']=='ok' and relevance(e,row['target'])) for e in events):
        return '质询未完成，发言未充分回应原文'
    if len(events)==2 and all(e['status']=='ok' for e in events):
        return '双方均已返回'
    return '质询未完成'


def summary(row):
    """Plain text shared by all three report formats. Unknown responses never become answers."""
    t,s=row['target'],row['source']
    lines=[f"第 {row['number']} 次复核 · {row['decision']}",
           f"第 {t['sequence']} 条 · {t['family']} · {t['exhibit_id']}　{t['text']}",
           '核对问题　'+t['question']]
    if t['focus']:
        lines.append('用户追加问题　'+t['focus'])
    lines.append('原始反例　'+t['counterexample'] if t['counterexample'] else '尚无可定位的反例，不推定存在分歧。')
    lines.extend(['核对理由　'+t['reason'], '处理理由　'+row['basis']])
    lines.append('模型质询　'+dialogue_state(row))
    for e in row['dialogue']:
        role='核查方' if e['phase']=='challenge' else '原作者'
        name=e['actual_model'] or '未确认响应型号'
        count=e['usage'].get('total_tokens')
        lines.append(f"{role} · {name}　{e['answer'] if e['status']=='ok' else '未采纳 · '+e['status']}")
        lines.append(f"用量　{count if count is not None else '未报告'} token　{e['returned_at']}")
    lines.append('补查　'+s['reason'])
    if s.get('title'):
        lines.append('　'.join(v for v in (s['title'],s.get('published'),s.get('location')) if v))
    if s.get('url'):
        lines.append(s['url'])
    if s.get('excerpt'):
        lines.append(s['excerpt'])
    lines.append(f"补查时间　{s['at']}　公开请求 {s['calls']} 次")
    return '\n'.join(lines)


def report_section(owner):
    if not valid_history(owner):
        raise ValueError('质询记录与原始提交不符。')
    return ('本轮按原文核对可验证的表述。保留所有原始提交，模型发言单独列出，未进行会签。\n\n'
            + '\n\n'.join(summary(row) for row in reversed(owner['reviews'])))


def bundle(owner):
    if not valid_history(owner) or not owner.get('reviews'):
        raise ValueError('暂无可核查的质询记录。')
    body=dict(version=1, archived=bool(owner.get('archived')), panel=owner['panel'], reviews=owner['reviews'])
    return dict(body, digest=digest(body))


def verify_bundle(data):
    try:
        _check_import(data['panel'])
        return (set(data)=={'version','digest','archived','reviews','panel'}
                and data['version']==1 and data['digest']==_hash(data)
                and isinstance(data['archived'],bool) and bool(data['reviews']) and valid_history(data))
    except (ValueError,TypeError,KeyError,AttributeError,RecursionError,OverflowError):
        return False


def archive_report(project):
    """Rebuild a clearly attributed offline dossier, never a successful live run."""
    from independent_panel import report, appendix, reading_notes
    owner=project[ARCHIVE]
    if not owner.get('archived') or not owner.get('reviews') or not valid_history(owner):
        raise ValueError('历史复核记录尚不完整。')
    panel=owner['panel']
    title='历史研究复核报告'
    note='首轮 9 条记录来自导入文件。仅核对记录内部一致性，未认证文件来源。'
    note+=('本次为只读回看，未再次检索或调用模型。' if owner.get('replay') else
           '本次补查与后续模型调用单列。')
    if project['workspace_kind']=='local':
        note+=' 上传材料仅按原值复核，未经外部核验。'
    sections=[dict(title='研究问题',text=panel['question']+'\n'+note),
              dict(title='交叉质询与补查',text=report_section(owner)),
              dict(title='原始独立回答',text=report(panel)),
              dict(title='附录 · 原始互读记录',text=reading_notes(panel)),
              dict(title='附录 · 取证与返回记录',text=appendix(panel))]
    markdown='# '+title+'\n\n'+'\n\n'.join('## '+s['title']+'\n\n'+s['text'] for s in sections)
    return dict(title=title,sections=sections,markdown=markdown,
                metadata=dict(project_id=project['id'],data_version=project['data_version'],
                              run_id=panel['run_id'],mode='archive'))
