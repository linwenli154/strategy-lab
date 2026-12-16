"""Private meeting attachments. Parsing never grants a model permission.

Only bounded JSON is stored. The normal research worker never receives these
attachments. Recheck the grant and stamp before dispatch and before merging.
"""
from __future__ import annotations

import csv
from decimal import Decimal
from hashlib import sha256
from io import BytesIO, StringIO
import json
from pathlib import PurePosixPath
import re
import warnings as pywarnings
from uuid import uuid4
from xml.etree import ElementTree

import local_materials as parser
from reporting import redact
from scripts.panel_mlx import identities

FORMATS = ('csv', 'xlsx', 'docx', 'pdf', 'txt', 'md', 'pptx', 'png', 'jpg', 'jpeg')
PURPOSES = {'meeting': '会议讨论', 'signoff': '报告会签'}
MAX_PARSED = 2 * 1024 * 1024
MAX_SHARE = 1800
_IMAGES = {'png','jpg','jpeg'}
_PRIVATE = re.compile(
    r'姓名|客户|雇员|人员|员工|联系人|手机|电话|邮箱|地址|合同|编号|账号|卡号|身份证|工资|薪酬|'
    r'email|e-mail|phone|mobile|address|customer|salary|employee|passport|name|account|(?:^|_)id$', re.I)
_KEY = re.compile(r'密码|密钥|令牌|授权码|password|api[ _-]?key|secret|token|credential|authorization', re.I)
_CONTACT = re.compile(r'[^\s@]{1,64}@[^\s@]{1,255}\.[^\s@]{1,64}|(?<!\d)\d{11,19}[Xx]?(?!\d)')
# Do not transmit arbitrary header text in an aggregate.
_SUMMABLE = re.compile(r'(?:上年同期|去年同期|同期|本年|上期|本期|当期|上年|今年)?'
                       r'(?:销售额|销售收入|营业收入|收入|销售量|数量|销量|金额|成本|费用|净利润|利润|现金流|营收|'
                       r'amount|sales|revenue|cost|profit)(?:[（(](?:元|万元|亿元|件|单)[)）])?', re.I)
_TERMS = ('门店','销售','营业收入','现金流','利润','成本','供应链','投资','库存','竞争','市场','渠道','风险')


def _json(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',',':'), allow_nan=False)


def _digest(obj):
    return sha256(_json(obj).encode()).hexdigest()


def _clean(text):
    return redact(text).replace('\x00','')


def _entries(p):
    return p.get('council',{}).get('files',[])


def _parse_slides(data):
    """Use slide order in the presentation; no notes, images or external targets."""
    with parser._archive(data) as archive:
        main=ElementTree.fromstring(archive.read('ppt/presentation.xml'))
        links=ElementTree.fromstring(archive.read('ppt/_rels/presentation.xml.rels'))
        rels={r.get('Id'):r.get('Target','') for r in links
              if r.get('TargetMode','Internal')=='Internal' and r.get('Type','').endswith('/slide')}
        slides=main.findall('./{*}sldIdLst/{*}sldId')
        parts=[]
        empty=[]
        for i,slide in enumerate(slides[:50],1):
            ref=next((v for k,v in slide.attrib.items() if k.endswith('}id')),None)
            target=rels.get(ref,'').removeprefix('/ppt/')
            if not re.fullmatch(r'slides/slide[0-9]+\.xml',target):
                raise ValueError('幻灯片的引用缺失，请重新保存。')
            root=ElementTree.fromstring(archive.read('ppt/'+target))
            text='\n'.join(''.join(n.text or '' for n in row.findall('.//{*}t'))
                           for row in root.findall('.//{*}p')).strip()
            if not text:
                empty.append(i)
            parts.append(f'第 {i} 张\n'+text)
            if sum(map(len,parts)) >= parser.MAX_TEXT_CHARS:
                break
        if not parts or len(empty)==len(parts):
            raise ValueError('演示文稿没有可读文字，图片内容未识别。')
        text='\n\n'.join(parts)
        limited=len(text)>parser.MAX_TEXT_CHARS or len(parts)<len(slides)
        return (text[:parser.MAX_TEXT_CHARS],
                dict(pages=len(slides), pages_read=len(parts), empty=empty, truncated=limited),
                ['仅提取幻灯片文字。未读取图片、批注、讲者备注和外部资源。'])


def _parse_image(data, kind):
    from PIL import Image
    with pywarnings.catch_warnings():
        pywarnings.simplefilter('error', Image.DecompressionBombWarning)
        with Image.open(BytesIO(data),formats=['JPEG','PNG']) as im:
            if im.format != ('PNG' if kind=='png' else 'JPEG'):
                raise ValueError
            width,height=im.size
            im.verify()
    return ('',dict(width=width,height=height,truncated=True),
            ['仅读取图片尺寸，未做文字识别，未保存图片。请把需要核对的数据转为表格或文本。'])


def _bounded_table(data, kind, meta):
    """Read beyond the text preview only after the bounded parser accepted the file."""
    width=meta['columns']
    columns=[_clean(c) for c in meta['column_names']]
    if (meta['row_limit_reached'] or meta.get('uncached_formulas') or not meta['rows']
            or len(set(columns))!=width):
        return None
    records, positions=[],[]
    # Refuse ambiguous column titles, unverified Excel errors and clipped data.
    def append(line,row):
        if len(row)>width or len(records)>=meta['rows']:
            raise ValueError
        fields=[_clean(parser._cell(v)) for v in row]+['']*(width-len(row))
        for i,column in enumerate(columns):
            if _KEY.search(column):
                fields[i]='[已移除]'
        records.append(fields)
        positions.append(line)
    if kind=='csv':
        text=parser._decode(data)[0]
        try:
            dialect=csv.Sniffer().sniff(text[:8192],delimiters=',;\t|')
        except csv.Error:
            dialect=csv.excel
        reader=csv.reader(StringIO(text),dialect,strict=True)
        header=next(reader,[])
        prev=reader.line_num
        for row in reader:
            pos,prev=prev+1,reader.line_num
            if any(parser._cell(v) for v in row):
                append(pos,row)
    else:
        from openpyxl import load_workbook
        wb=load_workbook(BytesIO(data),read_only=True,data_only=True,keep_links=False)
        try:
            ws=wb[meta['sheet']]
            limit=min(parser.MAX_ROWS,parser.MAX_CELLS//max(1,ws.max_column or (parser.MAX_COLUMNS+1)))
            block=ws.iter_rows(max_row=limit+1,max_col=width)
            header=[cell.value for cell in next(block,())]
            for line,cells in enumerate(block,2):
                if any(c.data_type=='e' for c in cells):
                    return None
                if any(c.value is not None for c in cells):
                    append(line,[c.value for c in cells])
        finally:
            wb.close()
    if [parser._cell(c) for c in header]!=columns or len(records)!=meta['rows']:
        return None
    return dict(columns=columns, rows=records, row_numbers=positions)


def _parse(data,name,sheet):
    if not isinstance(data,(bytes,bytearray)) or not 1<=len(data)<=parser.MAX_BYTES:
        raise ValueError('请上传非空且不超过 10 MB 的文件。')
    name=_clean(parser._name(name))
    kind=PurePosixPath(name).suffix[1:].lower()
    if kind not in FORMATS:
        raise ValueError('请上传支持的表格、文档或图片。')
    grid=None
    try:
        if kind=='pptx':
            text,meta,notes=_parse_slides(data)
        elif kind in _IMAGES:
            text,meta,notes=_parse_image(data,kind)
        else:
            doc=parser.parse_material(data,name,sheet)
            text,meta,notes=doc['text'],doc['summary'],doc['warnings']
            if kind in ('csv','xlsx'):
                grid=_bounded_table(data,kind,meta)
                if not grid:
                    notes.append('数据不完整、表头不唯一或有无法核对的单元格。该表不参与计算或模型分析，请清理后上传。')
                # No CSV preview with unfiltered data or arbitrary column-name keys.
                text=''
        if grid and len(_json(grid).encode())>MAX_PARSED:
            raise parser.MaterialError('解析后的表格超过 2 MiB，请按研究范围拆分文件。')
    except parser.MaterialError:
        raise
    except Exception:
        raise ValueError('无法完整读取资料，请检查格式、文档保护和表头。') from None
    summary={k:meta[k] for k in ('rows','columns','pages','pages_read','truncated','paragraphs_read',
                                 'lines','width','height','empty','formula_cells','uncached_formulas',
                                 'missing_cells','row_limit_reached') if k in meta}
    if 'available_sheets' in meta:
        summary['available_sheets']=[_clean(x) for x in meta['available_sheets']]
    text=_clean(text)
    columns=grid['columns'] if grid else []
    sensitive=[]
    for i,c in enumerate(columns):
        if _PRIVATE.search(c) or _KEY.search(c) or any(_CONTACT.search(row[i]) for row in grid['rows']):
            sensitive.append(c)
    if any(_KEY.search(c) for c in columns):
        notes.append('疑似密钥或凭据的整列内容已移除。')
    if text and (_PRIVATE.search(text) or _KEY.search(text) or _CONTACT.search(text)):
        sensitive.append('正文可能含个人信息、内部编号或凭据')
    return dict(name=name,kind=kind,sheet=_clean(meta.get('sheet','')),text=text,
                fingerprint=sha256(data).hexdigest(),summary=summary,
                warnings=[_clean(s) for s in notes],sensitive=sensitive,
                columns=columns,rows=grid['rows'] if grid else [],
                row_numbers=grid['row_numbers'] if grid else [])


def _seal(item):
    return _digest({k:v for k,v in item.items() if k not in ('seal','grant','revision')})


def _matches(p,item):
    return (item['project_id']==p['id'] and item['seal']==_seal(item))


def _get(p, file_id):
    values=[f for f in _entries(p) if f['id']==file_id]
    if len(values)!=1:
        raise ValueError('资料已删除或版本有变化，请重新选择。')
    return values[0]


def add(p,data,name,sheet=None):
    item=_parse(data,name,sheet)
    files=_entries(p)
    if len(files)>=parser.MAX_FILES:
        raise ValueError('每个项目最多追加 5 份会议资料。')
    if any((f['fingerprint'],f['sheet'])==(item['fingerprint'],item['sheet']) for f in files):
        raise ValueError('同一份资料已加入，无需重复上传。')
    item.update(id=uuid4().hex[:12],project_id=p['id'],revision=1,grant=None)
    item['seal']=_seal(item)
    p.setdefault('council',{}).setdefault('files',[]).append(item)
    return item


def tables(p):
    """Complete data rows for local computation only. Never pass this to a model."""
    return [dict(id=f['id'],name=f['name'],fingerprint=f['fingerprint'],sheet=f['sheet'],
                 columns=f['columns'][:],rows=[row[:] for row in f['rows']],row_numbers=f['row_numbers'][:])
            for f in _entries(p) if f['rows'] and _matches(p,f)]


def _summary(item):
    if item['rows']:
        rows=item['rows']
        result=[f'表格共 {len(rows)} 行。只统计至少三行的完整数值字段。']
        for i,c in enumerate(item['columns']):
            if len(rows)<3 or c in item['sensitive'] or not _SUMMABLE.fullmatch(c):
                continue
            values=[row[i] for row in rows]
            if all(re.fullmatch(r'[+-]?\d{1,15}(?:\.\d{1,8})?',v) for v in values):
                result.append(f'{c}合计 {sum(map(Decimal,values)):f}')
        if len(result)==1:
            result.append('没有符合脱敏汇总条件的数值列。')
        return '\n'.join(result)
    if item['text']:
        body=item['text']
        counts='、'.join(f'{term} {body.count(term)} 次' for term in _TERMS if term in body)
        return f'可读正文 {len(body)} 字符。仅统计常用经营词出现次数。'+(counts or '未找到相关词。')
    raise ValueError('没有可授权的可读内容。')


def preview(item,mode,*,columns=(),selection='',row_range=None):
    """The exact envelope that may appear in the model prompt. No filenames or IDs."""
    if mode=='summary':
        text='脱敏汇总\n'+_summary(item)
    elif mode=='selected' and item['rows']:
        if (not columns or not isinstance(columns,(tuple,list)) or len(set(columns))!=len(columns)
                or any(c not in item['columns'] or _KEY.search(c) for c in columns)):
            raise ValueError('请明确选择允许读取的字段。')
        if row_range is not None and (not isinstance(row_range,(list,tuple)) or len(row_range)!=2):
            raise ValueError('请选择需要授权的数据行。')
        start,end=row_range if row_range is not None else (1,len(item['rows']))
        if (type(start) is not int or type(end) is not int or not 1<=start<=end<=len(item['rows'])):
            raise ValueError('请核对所选数据行的起止位置。')
        cols=[item['columns'].index(c) for c in columns]
        rows=[[row[i] for i in cols] for row in item['rows'][start-1:end]]
        text='指定表格内容\n'+_json(dict(字段=list(columns),数据=rows))
    elif mode=='selected' and item['text']:
        if not isinstance(selection,str) or not selection.strip() or selection not in item['text']:
            raise ValueError('请从可读正文中原样选取一段文字。')
        if _KEY.search(selection):
            raise ValueError('选段可能含凭据，请改选不含密钥的文字。')
        text='指定原文\n'+selection
    else:
        raise ValueError('当前内容无法授权。')
    if len(text)>MAX_SHARE:
        raise ValueError(f'单份授权内容限 {MAX_SHARE} 字符，请缩小行列或选段。')
    return text


def _recipients():
    return {entry['model']:_digest([entry['revision'],entry['weight_sha256']]) for entry in identities()}


def _scope(value,allowed):
    if isinstance(value,str):
        value=[value]
    if not isinstance(value,(list,tuple,set)) or not value or any(not isinstance(v,str) or v not in allowed for v in value):
        raise ValueError('请勾选接收模型及用途。只支持已登记的本机模型。')
    return sorted(set(value))


def grant(p,file_id,mode,models,*,purpose='meeting',columns=(),selection='',row_range=None):
    item=_get(p,file_id)
    if not _matches(p,item):
        raise ValueError('资料内容已变更，请重新上传。')
    recipients=_recipients()
    choices=_scope(models,recipients)
    scope=_scope(purpose,PURPOSES)
    text=preview(item,mode,columns=columns,selection=selection,row_range=row_range)
    rev=item['revision']+1
    permit=dict(revision=rev,seal=item['seal'],fingerprint=item['fingerprint'],
                purpose=scope,models=choices,builds=[recipients[k] for k in choices],
                mode=mode,payload=text)
    item.update(revision=rev,grant=dict(permit,checksum=_digest(permit)))


def revoke(p,file_id):
    item=_get(p,file_id)
    item.update(revision=item['revision']+1,grant=None)


def remove(p,file_id):
    item=_get(p,file_id)
    p['council']['files'].remove(item)
    item.clear()


def _authorized(p,f,model,purpose):
    try:
        permit=f['grant']
        recipients=_recipients()
        return bool(permit and purpose in PURPOSES and purpose in permit['purpose']
                    and model in recipients and model in permit['models'] and _matches(p,f)
                    and permit['seal']==f['seal'] and permit['fingerprint']==f['fingerprint']
                    and permit['revision']==f['revision']
                    and permit['checksum']==_digest({k:v for k,v in permit.items() if k!='checksum'})
                    and permit['builds'][permit['models'].index(model)]==recipients[model])
    except (ValueError,TypeError,KeyError,IndexError,AttributeError):
        return False


def excerpts(p,model,purpose='meeting'):
    """Build fresh excerpts for one exact local build. Never use as a search query."""
    return '\n\n'.join(f['grant']['payload'] for f in _entries(p) if _authorized(p,f,model,purpose))


def allows_summary(p,file_ids,model,purpose='meeting'):
    """Never infer permission to send group metrics from selected-row access."""
    if not isinstance(file_ids,(tuple,list,set,frozenset)) or not file_ids:
        return False
    try:
        for fid in file_ids:
            f=_get(p,fid)
            if not _authorized(p,f,model,purpose) or f['grant']['mode']!='summary':
                return False
        return True
    except (ValueError,TypeError,KeyError,IndexError):
        return False


def stamp(p):
    return _digest([p['id'],_entries(p)])


def visible(p,saved_stamp):
    return saved_stamp==stamp(p)
