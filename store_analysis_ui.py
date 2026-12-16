"""User-selected offline store analysis inside the current meeting."""
from pathlib import Path
import pandas as pd
import streamlit as st

import meeting_files
from private_download import download_button
from visitor_session import check_access
from store_analysis import (REGION, HYPOTHESES, LABELS, current, history,
                            followup, update)

_DATA = Path(__file__).parent / 'data'


def _samples(key):
    st.caption('样表均为虚构案例。先上传区域汇总表并计算，再补门店明细。自有资料请保留表头，将「数据性质」改为「用户数据」，删除或替换示例假设。')
    with st.container(horizontal=True):
        for name,label in [('region','区域汇总表'),('stores','门店明细表')]:
            path=_DATA / f'fictional_{name}.csv'
            if path.is_file():
                download_button('下载虚构'+label, b'\xef\xbb\xbf'+path.read_bytes(),path.name,
                                'text/csv',key=key+name,public=True)
    st.caption('汇总表每次限一个区域和一组同期。明细按门店编号一店一行，营业状态填「连续营业」「本期前关闭」或「本期新开」。')


def _apply(action,on_change):
    check_access()
    try:
        changed=action()
        if changed:
            on_change()
    except ValueError as exc:
        st.error(str(exc))
        return
    if changed:
        st.rerun()
    else:
        st.caption('数据和假设未变化，沿用当前版本。')


def _results(row):
    nodes=row['nodes']
    region=nodes['region']
    totals, scope=region['totals'],region['scope']
    unit=scope['unit']
    reused=[LABELS[k] for k in nodes if LABELS[k] not in row['changed']]
    if scope['fictional']:
        st.info('虚构案例 · 仅供演示。销售数据与情景假设均来自示例或你的修改。')
    st.text(f"第 {row['version']} 版　{scope['region']}　{scope['start']} 至 {scope['end']} · 人民币{unit}")
    st.caption('本版更新　'+'、'.join(row['changed'])+('　｜　沿用　'+'、'.join(reused) if reused else ''))
    cols=st.columns(3)
    for col,name,k in zip(cols,['上年同期','本期','同比'],['old','new','rate']):
        col.metric(name,totals[k],border=True)
    st.text(nodes['stores']['text'])
    if nodes['stores']['groups']:
        chart=nodes['stores']['charts'][0]
        names=['%s · %s 家'%(g['status'],g['count']) for g in nodes['stores']['groups']]
    else:
        chart=region['charts'][0]
        names=[r[0] for r in chart['rows']]
    st.caption(chart['title'])
    data=pd.DataFrame(chart['rows'],columns=chart['columns'])
    data[chart['columns'][0]]=names
    measures=chart['columns'][1:3]
    chart_data=data[measures].astype(float)
    chart_data.index=names
    st.bar_chart(chart_data,horizontal=True,stack=False,height=210,
                 color=['#3365bd','#13866a'][:len(measures)])
    if nodes['stores']['groups']:
        st.dataframe(data,hide_index=True,width='stretch')
    if 'expansion' in nodes:
        trial=nodes['expansion']
        st.markdown('**扩店情景**')
        st.text(trial['text'])
        for chart in trial['charts']:
            st.caption(chart['title'])
            st.dataframe(pd.DataFrame(chart['rows'],columns=chart['columns']),hide_index=True,width='stretch')


def _investment(p,row,key,on_change):
    if not row:
        return
    unit=row['nodes']['region']['scope']['unit']
    st.caption(f'情景假设与历史销售分开核算。金额单位为{unit}，现金流按每家每月计。按相同单店假设比较先试 2 家和一次开 10 家。')
    if 'expansion' not in row['nodes']:
        if st.button('按汇总表假设比较扩店方案',key=key+'trial'):
            _apply(lambda:followup(p,'如果先开两家呢？'),on_change)
    if st.checkbox('自行调整单店假设',key=key+'adjust'):
        values=(row.get('inputs') or {}).get('values',{})
        with st.form(key+'invest'+str(row['version'])):
            vals={}
            cols=st.columns(2)
            flows=st.columns(3)
            for i,(name,label) in enumerate(HYPOTHESES.items()):
                col=cols[i] if i<2 else flows[i-2]
                vals[name]=col.text_input(label[2:]+('（个月）' if name=='months' else f'（{unit}）'),
                                          value=values.get(name,''),max_chars=24)
            if st.form_submit_button('更新扩店测算'):
                _apply(lambda:followup(p,'如果先开两家呢？',assumptions=vals),on_change)


def render(p,on_change):
    """Render a scoped computation. No parsing, lookup, or model dispatch on rerun."""
    key='store_'+p['id']+'_'
    files=meeting_files.tables(p)
    summaries=[f for f in files if '门店编号' not in f['columns'] and set(REGION)<=set(f['columns'])]
    details=[f for f in files if '门店编号' in f['columns']]
    row=current(p)
    past=history(p)
    with st.expander('门店拆分与扩店测算',expanded=bool(summaries or past)):
        _samples(key)
        st.caption('仅在应用内计算，不调用模型。更改所用资料或测算假设后需重新会签。')
        if summaries:
            options={f['id']:f['name']+(f" · {f['sheet']}" if f['sheet'] else '')+f" · {f['fingerprint'][:6]}" for f in files}
            prior=row['file_ids'] if row else []
            sums=[f['id'] for f in summaries]
            lines=[None]+[f['id'] for f in details]
            file_key=key+'_'.join(options)
            summary_id=st.selectbox('区域汇总表',sums,format_func=options.get,
                                    index=sums.index(prior[0]) if prior and prior[0] in sums else 0,
                                    key=file_key+'sum')
            detail_id=st.selectbox('门店明细表',lines,format_func=lambda i:options.get(i,'暂不拆分'),
                                   index=lines.index(prior[1]) if len(prior)>1 and prior[1] in lines else len(lines)-1,
                                   key=file_key+'detail')
            if st.button('核对门店明细' if detail_id else '更新区域分析',key=key+'apply'):
                _apply(lambda:update(p,summary_id,detail_id),on_change)
            if row and prior!=[x for x in (summary_id,detail_id) if x]:
                st.info('已更改选择。点击上方按钮核对，当前结果仍使用之前的表格。')
        elif files:
            st.caption('未识别区域汇总表，请核对样表列名、单位和期间。')
        if not past:
            return
        if not row:
            st.warning('当前版本所用资料已变化，旧版仅供回看。请重新核对。')
        view=st.selectbox('查看分析版本',list(reversed(past)),format_func=lambda r:
                          f"第 {r['version']} 版 · "+('当前' if r==row else '历史'),
                          key=key+'version'+str(past[-1]['version']))
        _results(view)
        if st.checkbox('核对各组的行号与计算依据',key=key+'trace'):
            st.text(view['nodes']['region']['text'])
            st.caption('同比 =（本期销售额 − 上年同期销售额）÷ 上年同期销售额 × 100%。基数为零时不计算。')
            for node in view['nodes'].values():
                for label in node['evidence']:
                    st.text(label)
        if row and view==row:
            _investment(p, row, key, on_change)
