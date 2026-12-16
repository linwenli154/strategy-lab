"""Private, per-project material choices inside the expert meeting."""
import re
from io import BytesIO

import streamlit as st

import meeting_files as mf
from scripts.panel_mlx import identities
from visitor_session import check_access, deadline


def _safe_label(value):
    # Expander labels support Markdown images. Do not fetch a URL from a filename.
    return re.sub(r'([\\\[\]!`*<>])', r'\\\1', value)


def _scope(item):
    meta=item['summary']
    if 'rows' in meta:
        where='工作表「'+item['sheet']+'」' if item['sheet'] else 'CSV'
        result=f"{where} · {meta['rows']} 行 × {meta['columns']} 列 · {meta['missing_cells']} 个空值"
        if item['rows']:
            return result+' · 可按全表计算'
        return result+' · 暂不可用于计算'
    if 'pages' in meta:
        result=f"前 {meta['pages_read']} / {meta['pages']} 页"
    elif 'paragraphs_read' in meta:
        result=f"已读取 {meta['paragraphs_read']} 段"
    elif 'width' in meta:
        return f"图片 {meta['width']} × {meta['height']} · 无可用文字"
    else:
        result=f"原文 {meta['lines']} 行"
    return result+f" · {len(item['text'])} 字符"+(' · 已截断' if meta['truncated'] else '')


def _show_file(item):
    st.text(_scope(item))
    if item['sheet']:
        st.text('只读取所选工作表。文件内工作表（最多列出 30 张）　'+'、'.join(item['summary']['available_sheets']))
    if item['summary'].get('empty'):
        st.text('无文字的幻灯片　'+', '.join(map(str,item['summary']['empty'])))
    if item['sensitive']:
        st.text('可能敏感　'+'、'.join(item['sensitive']))
    st.caption('敏感内容仅作初筛。授权前请核对实际文字和数据。')
    for note in item['warnings']:
        if item['rows'] and ('预览' in note or '提取文字仅保留' in note):
            continue
        st.text(note)
    if item['rows']:
        st.caption('本项目预览前 10 行。授权指定内容可在下方选取需要的列和行。')
        st.dataframe([dict(zip(item['columns'],row)) for row in item['rows'][:10]],
                     width='stretch',hide_index=True)
    elif item['text']:
        st.code(item['text'],language=None,height=180)
    st.caption('文件指纹　'+item['fingerprint'][:16])


def _change(on_change,fn,*args,**kwargs):
    check_access()
    try:
        fn(*args,**kwargs)
        on_change()
    except ValueError as exc:
        st.error(str(exc))
        return
    st.rerun()


def _upload(p,on_change,files):
    key='meeting_upload_'+p['id']+'_'+mf._digest([f['id'] for f in files])[:12]
    raw=st.file_uploader('选择会议资料',type=list(mf.FORMATS),key=key,
                         help='单份最多 10 MB，最多追加 5 份。支持 CSV、Excel、PDF、Word、PPTX、TXT 和 Markdown。图片只检查尺寸。')
    sheet=None
    if raw and raw.name.lower().endswith('.xlsx'):
        from openpyxl import load_workbook
        try:
            if raw.size>mf.parser.MAX_BYTES:
                raise ValueError
            with mf.parser._archive(raw.getvalue()):
                pass
            wb=load_workbook(BytesIO(raw.getvalue()),read_only=True,data_only=True,keep_links=False)
            try:
                options=[s.title for s in wb.worksheets]
            finally:
                wb.close()
        except Exception:
            st.error('无法读取工作表目录。请检查文件格式、大小与加密状态。')
            return
        sheet=st.selectbox('本次读取的工作表',options,key=key+'_sheet')
    if st.button('加入本次研究',key=key+'_add',disabled=not raw):
        _change(on_change,mf.add,p,raw.getvalue(),raw.name,sheet)


def _share(p,item,on_change):
    key=f"scope_{p['id']}_{item['id']}_{item['revision']}_"
    roster={r['model']:r['family'] for r in identities()}
    saved=item['grant']
    if saved:
        recipients='、'.join(roster.get(name,'已不可用的旧模型') for name in saved['models'])
        purposes='、'.join(mf.PURPOSES[k] for k in saved['purpose'])
        st.text(f"已授权　{recipients}　·　{purposes}")
        st.code(saved['payload'],language=None)
        st.caption('撤销会停止后续模型读取，并限制受影响的记录。仍可在项目内计算。')
        if st.button('撤销该文件授权',key=key+'revoke'):
            _change(on_change,mf.revoke,p,item['id'])
        if not st.checkbox('重新选择授权范围',key=key+'edit'):
            return
        st.caption('确认后将替换该文件的全部旧授权。')
    else:
        st.caption('当前仅在项目内处理。模型不能使用这份资料。')
    mode=st.radio('允许使用的内容',['仅项目内计算','脱敏汇总','指定内容'],
                  key=key+'mode',horizontal=True)
    if mode=='仅项目内计算':
        if saved:
            st.caption('上方授权仍有效。选择「撤销该文件授权」可恢复为仅项目内计算。')
        return
    selected=dict(mode='summary' if mode=='脱敏汇总' else 'selected')
    if mode=='脱敏汇总':
        st.caption('包含经你选择应用的区域汇总、同店变化与投资情景测算，不含门店编号或逐行内容。'
                   '文档只提供可读字数和常见经营词频。小样本仍有被推断的风险。')
    elif item['rows']:
        selected['columns']=st.multiselect('授权字段',[s for s in item['columns'] if not mf._KEY.search(s)],
                                           key=key+'columns')
        count=len(item['rows'])
        if count>1:
            selected['row_range']=st.slider('数据行序号（不含表头，从 1 开始）',1,count,(1,min(count,10)),
                                            key=key+'range')
    else:
        selected['selection']=st.text_area('粘贴上方可读正文中的指定原句',max_chars=1500,key=key+'text')
    try:
        payload=mf.preview(item,**selected)
    except ValueError as exc:
        st.caption(str(exc))
        return
    st.caption('允许模型读取的文件摘录')
    st.code(payload,language=None)
    all_models=st.checkbox('选择全部三款本机模型',key=key+'every')
    if all_models:
        models=list(roster)
        st.text('接收模型　'+'、'.join(roster.values()))
    else:
        models=st.multiselect('接收模型',list(roster),format_func=roster.get,key=key+'who')
    purposes=[k for k,label in mf.PURPOSES.items() if st.checkbox(label,key=key+k)]
    st.caption('确认只保存授权，不发起请求。仅适用于所选模型的当前版本及所选用途。新增模型须另行授权。')
    if st.button('确认授权',key=key+'grant',disabled=not models or not purposes):
        _change(on_change,mf.grant,p,item['id'],models=models,purpose=purposes,**selected)


def render(p,on_change):
    """Call on_change after each explicit edit, never on tab changes or rerun."""
    st.subheader('补充会议资料')
    st.caption('文件在应用服务器解析，提取内容随访客项目保存。默认只供本项目计算，不发给模型或搜索服务。'
               '本版只能授权本机模型。'+deadline())
    files=mf._entries(p)
    if len(files)<mf.parser.MAX_FILES:
        _upload(p,on_change,files)
    else:
        st.caption('已追加 5 份资料。可先删除不需要的文件。')
    for item in reversed(files):
        permit=item['grant']
        scope=('脱敏汇总' if permit['mode']=='summary' else '指定内容') if permit else '仅项目内计算'
        label=' · '.join(v for v in (item['name'],item['sheet'],scope) if v)
        with st.expander(_safe_label(label)):
            _show_file(item)
            if item['rows'] or item['text']:
                _share(p,item,on_change)
            st.divider()
            st.caption('删除会清除本项目里的这份资料及其授权。依赖该文件的历史版本会受到限制，已下载的文件无法收回。')
            key='drop_'+p['id']+'_'+item['id']
            if st.checkbox('我确认删除这份会议资料',key=key):
                if st.button('删除该资料',key=key+'_button'):
                    _change(on_change,mf.remove,p,item['id'])
