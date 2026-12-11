"""Evidence-backed company dossier inside the existing AI research journey."""
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
import csv
import io
import json

import streamlit as st

CASE_PATH=Path(__file__).parent/'data'/'changhong.json'
LABELS={'revenue':'营业收入','net_profit':'净利润（合并）','profit_before_tax':'利润总额',
        'total_profit':'利润总额','revenue_yoy':'营业收入同比','net_profit_yoy':'净利润同比',
        'operating_profit':'营业利润','parent_net_profit':'归属于母公司所有者的净利润',
        'operating_cash_flow':'经营活动现金流量净额','total_assets':'资产总额',
        'total_liabilities':'负债总额','cash':'货币资金','interest_bearing_debt':'有息负债',
        'revenue_growth':'营业收入同比','net_profit_growth':'净利润同比',
        'net_margin':'净利率','net_profit_margin':'净利率','cash_conversion':'经营现金流 / 净利润',
        'cash_profit_ratio':'经营现金流 / 净利润','debt_ratio':'资产负债率'}
LABELS.update({'asset_impairment_loss':'资产减值损失','attributable_net_profit':'归属于母公司所有者的净利润',
    'cash_and_bank':'货币资金','cash_and_cash_equivalents':'现金及现金等价物',
    'financing_cash_flow':'筹资活动现金流量净额','income_tax_expense':'所得税费用',
    'investing_cash_flow':'投资活动现金流量净额','long_term_borrowings':'长期借款',
    'other_income':'其他收益','rd_expense':'研发费用','restricted_cash':'受限货币资金',
    'revenue_cost':'营业成本','short_term_borrowings':'短期借款','total_equity':'所有者权益合计'})
for _segment,_label in {'air_conditioners_refrigerators':'空调冰箱','batteries':'电池',
    'connectors':'连接器','it_products':'IT 产品','special_business':'特种业务','televisions':'电视'}.items():
    for _suffix,_title in [('cost','成本'),('revenue','收入')]:
        LABELS['segment_'+_segment+'_'+_suffix]=_label+_title


def open_case(case):
    from research_workspace import new_workspace_project
    from workspace_ui import save_project
    p=new_workspace_project('ai',case.get('title','企业经营研究'))
    p.update(company=case['entity'],identity=case['scope'],research_case=deepcopy(case),
             material_consent=not(case.get('updated_by_user') or case.get('imported_unverified')))
    save_project(p)
    st.session_state.workspace_input_error=''
    st.rerun()


def home_entry():
    st.divider()
    st.subheader('从一份真实企业研究开始')
    st.write('四川长虹集团 · 三年经营数据、原始出处、可复算指标与研究更新。')
    st.caption('打开已归档的真实研究，不会自动发起模型请求。现场追问会另行调用 AI。')
    if st.button('打开四川长虹研究档案',use_container_width=True,disabled=not CASE_PATH.is_file()):
        from company_case import load_case
        try: open_case(load_case(CASE_PATH,trusted=True))
        except ValueError: st.error('研究档案未通过完整性检查，暂不能打开。')
    with st.expander('继续已保存的研究'):
        file=st.file_uploader('导入研究档案 JSON',type=['json'],key='case_import')
        if file:
            from company_case import load_case
            try:
                if file.size>2_000_000: raise ValueError('档案超过 2 MB，请使用精简版本。')
                case=load_case(file.getvalue())
                st.caption(case['entity']+' · 版本 '+str(case['version'])+' · '+str(len(case['facts']))+' 条事实记录')
                st.info('导入资料会标记为用户提供；文件中的核验声明不视为本网站已独立核验。')
                if st.button('打开导入档案'): open_case(case)
            except ValueError as exc: st.error(str(exc))


def _number(value):
    if value is None: return '缺失'
    try: return f'{Decimal(str(value)):,.2f}'
    except Exception: return '无效'


def _facts_table(case):
    return [{'记录':f['id'],'指标':LABELS.get(f['metric'],f['metric']),'年度':f['period'],
             '数值':_number(f.get('value')),'单位':f['unit'],'口径':f['scope'],
             '来源':f['source_id'],'页码':str(f['page']),
             '核验':'已核对原文摘录' if f.get('verification_status')=='source_excerpt_verified' else '用户提供 / 待核验'}
            for f in case['facts']]


def _downloads(case,p):
    from company_case import build_report,dump_case
    report=build_report(case)
    a,b=st.columns(2)
    a.download_button('下载研究报告',report['markdown'],'四川长虹研究报告.md','text/markdown',use_container_width=True)
    b.download_button('保存研究档案',dump_case(case),'四川长虹研究档案.json','application/json',use_container_width=True,
                      help='保存数据、来源与版本记录，下次可在首页重新导入。')
    if st.button('生成 PDF / Word 档案报告',use_container_width=True):
        from reporting import export_pdf,export_docx
        with st.spinner('正在生成报告…'):
            try:
                p['case_export']={'version':case['version'],'pdf':export_pdf(report),'docx':export_docx(report)}
            except Exception: st.error('报告排版未完成，可以先下载 Markdown 和研究档案。')
    cached=p.get('case_export',{})
    if cached.get('version')==case['version']:
        a,b=st.columns(2)
        a.download_button('下载档案 PDF',cached['pdf'],'四川长虹研究报告.pdf','application/pdf',use_container_width=True)
        b.download_button('下载档案 Word',cached['docx'],'四川长虹研究报告.docx',
                          'application/vnd.openxmlformats-officedocument.wordprocessingml.document',use_container_width=True)


def _evidence(case):
    sources={s['id']:s for s in case['sources']}
    st.dataframe(_facts_table(case),hide_index=True,use_container_width=True)
    choices={f['id']:f for f in case['facts']}
    selected=st.selectbox('核对一项数据',list(choices),format_func=lambda x:
        x+' · '+choices[x]['period']+'年 '+LABELS.get(choices[x]['metric'],choices[x]['metric']))
    f=choices[selected]; source=sources.get(f['source_id'])
    st.write('**'+LABELS.get(f['metric'],f['metric'])+'：'+_number(f.get('value'))+' '+f['unit']+'**')
    st.caption(f['entity']+' · '+f['scope']+' · '+f['period']+' · '+f['currency'])
    st.write('原文位置：'+(source['title'] if source else '未取得可核对来源')+'，'+str(f['page']))
    st.text(f['quote'])
    if source:
        st.link_button('打开这项数据的原始来源',source.get('pdf_url') or source['url'],use_container_width=True)
    else: st.info(f.get('missing_reason') or '这项资料缺失，不能视为已核实数据。')
    with st.expander('全部来源与核验范围'):
        for s in case['sources']:
            st.markdown('**['+s['id']+'] '+s['title']+'**')
            st.caption('发布日期：'+s.get('published_date','未记录')+' · 读取日期：'+s.get('read_date','未记录'))
            st.link_button('查看原文 · '+s['id'],s['url'])
        for gap in case.get('limits',[]): st.write('• '+gap)


def _calculations(case,p):
    from company_case import calculate_case,profit_uplift
    calculations=calculate_case(case)
    st.caption('以下数值由程序基于档案数据计算，AI 不负责算数。缺失或口径不一致时不计算。')
    st.dataframe([{'记录':c['id'],'指标':c.get('label',LABELS.get(c['metric'],c['metric'])),'年度':c['period'],
        '结果':_number(c.get('value'))+' '+c.get('unit',''),'状态':'可复算' if c['status']=='valid' else '缺少可比数据',
        '公式':c['formula'],'输入记录':'、'.join(c.get('input_ids',[])),
        '说明':c.get('reason','')} for c in calculations],hide_index=True,use_container_width=True)
    if calculations:
        chosen=st.selectbox('展开一项计算',list(range(len(calculations))),format_func=lambda i:
            calculations[i]['period']+'年 '+calculations[i].get('label',calculations[i]['metric']))
        c=calculations[chosen]; facts={f['id']:f for f in case['facts']}
        st.code(c['formula'],language=None)
        for fid in c.get('input_ids',[]):
            f=facts[fid]
            st.write('['+fid+'] '+f['period']+'年 '+LABELS.get(f['metric'],f['metric'])+' = '+_number(f['value'])+' '+f['unit'])
        st.write('计算结果：'+str(c['value'] if c['value'] is not None else '不适用')+' '+c.get('unit',''))
    st.subheader('如果净利率提高，能增加多少利润？')
    st.caption('收入不变、净利率变化的情景测算；不代表利润预测或已实现收益。')
    running=(p.get('run') or {}).get('status')=='running'
    period=st.selectbox('测算基期',case['periods'],index=len(case['periods'])-1,key='case_period_'+p['id'],disabled=running)
    points=st.number_input('净利率提高（百分点）',min_value=0.0,max_value=10.0,value=1.0,step=0.1,key='case_pp_'+p['id'],disabled=running)
    p['case_scenario_period']=period; p['case_percentage_points']=str(points)
    scenario=profit_uplift(case,period,str(points))
    if scenario.get('status')=='valid':
        st.metric('对应新增净利润',_number(scenario.get('value'))+' '+scenario.get('unit','元'))
        st.code(scenario['formula'],language=None)
        st.caption('输入记录：'+'、'.join(scenario.get('input_ids',[])))
        st.caption(str(scenario.get('assumption','收入保持不变，仅改变净利率假设。')))
    else: st.info(scenario.get('reason','缺少可比较收入，不能计算。'))


def _updates(case,p):
    from company_case import import_facts_csv,preview_update,apply_update
    if (p.get('run') or {}).get('status')=='running':
        st.info('研究正在分析当前版本。请等待完成或先停止，再更新资料。'); return
    st.write('补充新年度或更正资料后，会生成新版本、重算指标，并将旧分析标为需要复核。')
    st.caption('这里导入的是你提供的更新资料，不会自动将其升级为已核验的官方数据。')
    fields=['id','metric','value','unit','currency','period','entity','scope','source_id','page','quote']
    stream=io.StringIO(); writer=csv.DictWriter(stream,fieldnames=fields,extrasaction='ignore'); writer.writeheader(); writer.writerows(case['facts'])
    st.download_button('下载当前数据与更新模板',stream.getvalue().encode('utf-8-sig'),'研究数据更新模板.csv','text/csv')
    uploaded=st.file_uploader('上传更新资料（CSV 或 JSON）',type=['csv','json'],key='case_update_'+p['id'])
    if uploaded:
        try:
            if uploaded.size>1_000_000: raise ValueError('更新资料超过 1 MB。')
            raw=uploaded.getvalue()
            update={'facts':import_facts_csv(raw)} if uploaded.name.lower().endswith('.csv') else json.loads(raw)
            changes=preview_update(case,update)
            st.caption('本次识别 '+str(len(changes))+' 处变化；先核对，再提交。')
            rows=[]
            for change in changes:
                before,after=change.get('before'),change.get('after')
                if isinstance(before,dict) or isinstance(after,dict):
                    before=before or {}; after=after or {}
                    for field,label in [('value','数值'),('unit','单位'),('currency','币种'),('metric','指标'),('entity','主体'),('period','年度'),('scope','口径'),('source_id','来源'),('page','页码'),('quote','原文摘录'),('text','判断')]:
                        if before.get(field)!=after.get(field):
                            rows.append({'记录':change['id'],'变更项':label,'更新前':str(before.get(field,'无')),'更新后':str(after.get(field,'无'))})
                else: rows.append({'记录':change['id'],'变更项':'范围或限制','更新前':str(before),'更新后':str(after)})
            if rows: st.dataframe(rows,hide_index=True,use_container_width=True)
            note=st.text_input('本次更新说明',key='case_note_'+p['id'],placeholder='例如：新增年度报告数据；更正报表口径')
            if st.button('确认更新并重新计算',disabled=not changes,key='case_apply_'+p['id']):
                p['research_case']=apply_update(case,update,note=note)
                p['material_consent']=False; p['data_version']+=1
                if p.get('run'): p['run']['data_stale']=True
                p.pop('case_export',None); p.pop('workspace_export',None)
                st.rerun()
        except (ValueError,TypeError,KeyError) as exc: st.error(str(exc))
    with st.expander('版本与变更记录'):
        st.write('当前版本：'+str(case['version']))
        for change in case.get('changes',[]):
            st.write('版本 '+str(change['version'])+' · '+change['timestamp']+' · '+(change['note'] or '资料更新'))
            st.caption('更新记录：'+'、'.join(item['id'] for item in change['items']))
        history=case.get('history',[])
        if history:
            version=st.selectbox('查看之前的版本',list(range(len(history))),format_func=lambda i:'版本 '+str(history[i].get('version',i+1)))
            st.caption('历史版本仅供对比，不会自动覆盖当前数据。')
            st.dataframe(_facts_table(history[version]),hide_index=True,use_container_width=True)


def render_case(p):
    from company_case import build_report
    from research_workspace import start_research
    from workspace_ui import render_running,downloads
    case=p['research_case']; report=build_report(case)
    st.subheader(case['title'])
    st.caption(case['entity']+' · '+case['scope']+' · '+ ' / '.join(case['periods'])+' · 档案版本 '+str(case['version']))
    st.info('这是基于真实公开资料整理的研究档案，打开不会发起实时模型调用。数据与计算可直接核对；下方追问会单独调用 AI。')
    if case.get('updated_by_user') or case.get('imported_unverified'):
        st.warning('本版含用户提供的资料，尚未经独立来源核验。程序计算仅说明这些输入的结果。')
    view=st.radio('研究档案视图',['结论与报告','数据与出处','计算与情景','更新与版本'],horizontal=True,key='case_view_'+p['id'])
    if view=='结论与报告':
        from company_case import calculate_case
        records={f['id']:f for f in case['facts']}
        records.update({c['id']:c for c in calculate_case(case)})
        for index,finding in enumerate(case.get('findings',[]),1):
            stale='【待复核】' if finding.get('stale') else ''
            kind={'fact':'事实','inference':'分析判断','gap':'证据缺口'}.get(finding['kind'],finding['kind'])
            st.markdown('**'+stale+kind+'** · '+finding['text'])
            if finding.get('refs'):
                with st.expander('查看第 '+str(index)+' 项的依据'):
                    for ref in finding['refs']:
                        row=records.get(ref,{})
                        label=row.get('label',LABELS.get(row.get('metric',''),row.get('metric','')))
                        st.write(row.get('period','')+'年 '+label+'：'+_number(row.get('value'))+' '+row.get('unit',''))
                        st.caption(ref+(' · '+str(row['page']) if row.get('page') else ''))
                    st.caption('在「数据与出处」查看原始摘录和链接，在「计算与情景」核对公式与输入。')
        with st.expander('完整档案报告'): st.markdown(report['markdown'])
        _downloads(case,p)
    elif view=='数据与出处': _evidence(case)
    elif view=='计算与情景': _calculations(case,p)
    else: _updates(case,p)
    st.divider(); st.subheader('围绕这份研究继续追问')
    st.caption('AI 会接收当前版本的资料、程序计算及本次对话，不会重新执行整套研究。本次不主动联网获取新公告。')
    if case.get('updated_by_user') or case.get('imported_unverified'):
        previous=p.get('material_consent',False)
        p['material_consent']=st.checkbox('允许 AI 分析本版更新资料的必要内容',value=previous,key='case_consent_'+p['id']+'_'+str(case['version']))
        if previous and not p['material_consent'] and (p.get('run') or {}).get('status')=='running':
            from research_workspace import stop_research
            from research_tasks import TASKS
            stop_research(p); TASKS.abandon(p,st.session_state.workspace_visitor)
    render_running(p)
    run=p.get('run') or {}; running=run.get('status')=='running'
    if run.get('report'):
        st.markdown('**AI 解读 · 基于档案版本 '+str(run.get('case_version','未知'))+'**')
        if run.get('data_stale'): st.warning('资料已经更新，这段解读对应旧版；请重新追问以分析当前数据。')
        st.markdown(run['report']); downloads(p)
    if run.get('error'): st.warning('本次 AI 解读未完成。研究档案和已完成的计算仍可使用。')
    if p.get('workspace_error'): st.warning(p['workspace_error'])
    if run:
        with st.expander('本次 AI 调用记录'):
            st.caption('实际响应模型：'+('、'.join(run.get('actual_models',[])) or '尚无模型回答'))
            st.caption('请求：'+str(run.get('metrics',{}).get('model_calls',0))+' 次 · 状态：'+run.get('status','未知'))
            for event in run.get('routing_events',[])[-12:]:
                for attempt in event.get('attempts',[]):
                    result={'rate_limited':'限流','response':'已响应','model_unavailable':'不可用',
                            'upstream_unavailable':'服务暂不可用','timeout':'超时',
                            'network_error':'连接失败'}.get(attempt.get('outcome'),'请求未完成')
                    st.caption(str(attempt.get('requested_model',''))+' · '+result)
            if run.get('error_code'): st.caption('未完成原因：'+run['error_code'])
            if run.get('case_citation_check',{}).get('valid'):
                st.caption('回答引用已做存在性检查，AI 的分析判断不因此自动成为已核实事实。')
            else: st.caption('尚无通过档案引用检查的本次回答。')
    question=st.chat_input('追问：哪些问题最值得管理层优先处理？',key='case_chat_'+p['id'],disabled=running)
    if question:
        if start_research(p,question,consent=p.get('material_consent',False)): st.rerun()
        st.error(p['workspace_error'])
    if len(p.get('chat',[]))>2:
        with st.expander('此前的追问与回答'):
            for m in p['chat']:
                with st.chat_message(m['role']): st.markdown(m['content'])
