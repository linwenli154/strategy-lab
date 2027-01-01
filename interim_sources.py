"""Read dated corporate events in the full H1 filing, never as FY accounts."""
from datetime import date
import re
from unicodedata import normalize

from official_transport import original_url
from reporting import redact
from subject_scope import resolve_scope


_EVENT = re.compile(r'受让|参股|增持|收购|认购|股权投资|股权转让|增资扩股|投资设立|对外投资|财务性投资|'
                    r'成立|设立|签署|推出|开展|新设|投产|并购|布局|开拓|上线|扩建')
_DEAL = re.compile(r'受让|参股|增持|认购|股权投资|增资扩股|交易金额|累计持有|财务性投资|未.{0,10}委派董事')
_HEADING = re.compile(r'(.{2,12})（([0-9]{6})） (20[0-9]{2})年半年度报告(?:全文)?(?:\((?:更正后?|修订(?:版|稿|后)?|更新(?:版|后)?|补充后)\))?')


def _period(url, published, year):
    if not original_url(url):
        return False
    try:
        day = date.fromisoformat(published)
    except (TypeError, ValueError):
        return False
    return (day.year == year and day.month >= 7 and day <= date.today()
            and url.startswith(f'https://static.cninfo.com.cn/finalpage/{day.isoformat()}/'))


def passages(row, source, query, limit):
    from joint_search import _UNSAFE
    from evidence import JOINED_DECIMALS
    pages = source.get('pages') or []
    url, year, issuer, code = row['url'], row['year'], row['issuer'], row['code']
    if (not pages or pages[0]['page'] != 1 or row['summary'] or source.get('url') != url
            or source.get('kind') != 'PDF' or source.get('original_read') is not True
            or not _period(url, row['published_at'], year)):
        return []
    cover = re.sub(r'\s+', '', normalize('NFKC', pages[0]['text']))[:1200]
    front = re.sub(r'\s+', '', normalize('NFKC', ''.join(p['text'] for p in pages[:10])))[:24000]
    # Require both identifiers on the document itself, including abbreviated names.
    if (f'{year}年半年度报告' not in cover or '半年度报告摘要' in cover
            or not re.search(r'(?:证券|股票)简称:?' + re.escape(issuer) + r'(?:证券|股票)代码:?' + code + r'(?!\d)', front)):
        return []
    title = issuer + '（' + code + '） ' + row['title'].removeprefix(issuer + ' ')
    if not _HEADING.fullmatch(title):
        return []
    candidates = []
    focus = set(re.findall('风险|竞争|产品|业务|战略|渠道|客户|投资|回款|融资|研发|海外|收入',query))
    for page in pages:
        text = ' '.join(page['text'].split())
        if page['page'] < 4 or not _EVENT.search(text):
            continue
        # Rank bounded windows on the same page. Never splice values or statements together.
        best = None
        boundaries = [m.start() for m in re.finditer(r'[（(]\s*\d{1,2}\s*[）)]\s*关于',text)]
        for match in list(_EVENT.finditer(text))[:36]:
            pos = match.start()
            section = max((n for n in boundaries if n <= pos), default=0)
            end = next((n for n in boundaries if n > pos),len(text))
            begin = max(section, text.rfind('。',0,pos)+1, pos-86)
            snippet = text[begin:min(end,begin+510)].strip()
            stop = max(snippet.rfind('。'), snippet.rfind('；'))
            if stop < pos-begin+2:
                continue
            snippet = snippet[:stop+1]
            if (len(snippet)<40 or _UNSAFE.search(snippet) or JOINED_DECIMALS.search(snippet)
                    or re.search('电话|电子信箱|邮箱|手机号|身份证|联系方式',snippet) or redact(snippet)!=snippet):
                continue
            score = (len(set(_DEAL.findall(snippet))) * (4 if '投资' in query else 1)
                     + 3*sum(k in snippet for k in focus) + int('报告期内' in snippet))
            if not best or score > best[0]:
                best = score, snippet
        if best:
            candidates.append((best[0], dict(url=url,title=title,text=best[1],publisher='巨潮资讯网',
                location=f"半年报第 {page['page']} 页", kind='原文摘录', original_read=True,
                published_at=row['published_at'],content_hash=source['content_hash'], retrieved_at=source['retrieved_at'])))
    return [r for _,r in sorted(candidates,key=lambda v:-v[0])[:limit]]


def verified(source, target):
    """Called only for intact, hashed, uniquely numbered public originals."""
    from joint_search import _target
    if source.get('publisher')!='巨潮资讯网' or not re.fullmatch('半年报第 [1-9][0-9]{0,2} 页',source.get('location','')):
        return False
    match = _HEADING.fullmatch(source.get('title',''))
    scope = _target(target, '')
    if not (match and scope and not scope[2] and len(resolve_scope(target).get('subjects') or [])==1):
        return False
    name,code,year = match.groups()
    if 'issuer_identity' in source:
        from joint_seat_sources import verified as verified_excerpt
        if not verified_excerpt(source, target):
            return False
        name_ok = name == source['issuer_identity']['issuer']
    else:
        name_ok = not scope[0] or name == scope[0]
    return name_ok and (not scope[1] or code==scope[1]) and (
        scope[3]==int(year) and _period(source.get('url'),source.get('published_at'),int(year))
        and bool(_EVENT.search(source.get('excerpt',''))))
