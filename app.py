from pathlib import Path
from io import BytesIO
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from analysis import analyze_financials, simulate

ROOT = Path(__file__).parent
SOURCE = 'https://www1.hkexnews.hk/listedco/listconews/sehk/2025/0424/2025042401119.pdf'
st.set_page_config(page_title='Strategy Lab · AI 战略经营分析', page_icon='◈', layout='wide')
st.markdown("""<style>
.block-container{max-width:1280px;padding-top:2.4rem}h1{font-size:34px!important;letter-spacing:-.8px}h2{font-size:25px!important}h3{font-size:20px!important} .hero{background:#172033;color:white;padding:38px 42px;border-radius:10px;margin-bottom:26px}.hero h1{color:white}.hero p{color:#cbd5e1}.eyebrow{color:#93b4ee;font-size:12px;letter-spacing:2px}[data-testid="stSidebar"]{background:#eef1f6;border-right:1px solid #dde3ec}[data-testid="stSidebar"] [role="radiogroup"] label{padding:8px 10px;border-radius:6px}[data-testid="stMetric"]{background:#fff;border:1px solid #e2e8f0;border-radius:8px;padding:18px}[data-testid="stExpander"]{background:#fff;border-radius:8px}div.stButton>button{border-radius:6px}footer{visibility:hidden}
</style>""",unsafe_allow_html=True)
from research import COMPANIES, render_connection, render_research
with st.sidebar:
    st.markdown('## ◈ Strategy Lab')
    st.caption('企业研究与经营决策')
    page=st.radio('工作台',['概览','公司研究','财务分析','情景模拟'],index=1,label_visibility='collapsed')
    st.divider()
    selected_company=st.selectbox('研究公司',list(COMPANIES)+['自定义公司'],key='selected_company')
    if selected_company=='自定义公司':
        company=st.text_input('公司全称',key='custom_company',max_chars=100).strip()
        identity=st.text_input('股票代码 / 国家 / 官网',key='custom_identity',max_chars=200).strip()
    else:
        company=selected_company
        identity=COMPANIES[company]
    st.caption(identity)
    st.divider()
    st.caption('研究报告与对话按公司分别保存于当前会话。')
st.caption(f'{page}  /  {company or "选择公司"}')
config=render_connection()
company_key=(company,identity)


def chart(fig):
    fig.update_layout(template='plotly_white', font=dict(family='Arial, sans-serif',color='#14263d'), colorway=['#315fba','#8194b4','#d89938'], margin=dict(l=15,r=15,t=35,b=15), paper_bgcolor='rgba(0,0,0,0)', legend_title_text='')
    st.plotly_chart(fig, use_container_width=True)

def pct(x):
    return '不适用' if pd.isna(x) else f'{x:.1%}'

if page == '公司研究':
    st.title('公司研究')
    st.write('从公开信息出发，梳理经营问题、比较战略选项，并持续追问。')
    render_research(company,identity,config)

elif page == '概览':
    st.markdown('<div class="hero"><div class="eyebrow">STRATEGY LAB</div><h1>连接信息与决策。</h1><p>围绕一家公司的业务、财务与经营假设，建立可以持续深入的研究。</p></div>',unsafe_allow_html=True)
    st.subheader('当前研究对象：'+(company or '待选择'))
    st.write('在侧栏选择或自定义公司。公司研究支持报告与连续对话；财务分析支持联网获取公开资料或上传数据；情景模拟将经营假设转化为利润变化。')
    reports=st.session_state.get('research_reports',{})
    for scope in ['公司研究','财务分析','情景模拟']:
        report=reports.get((company,identity,scope))
        with st.container(border=True):
            st.markdown('**'+scope+'**')
            st.caption('最近更新：'+report['time'] if report else '尚未生成研究')
            if report:
                st.write(report['content'][:220]+'…')

elif page == '财务分析':
    st.title('财务分析')
    mode=st.radio('数据来源',['联网公司财报','上传数据','虚构样例'],horizontal=True,key='financial_mode')
    if mode=='联网公司财报':
        st.caption('开启上方联网检索，获取当前公司的公开财报。未核实的数据不会自动进入计算。')
        report=render_research(company,identity,config,'财务分析')
        if report:
            from financial_import import review_financial_report
            review_financial_report(report, company_key)
        st.stop()
    st.write('上传当前公司的财务数据，或选择独立的虚构样例体验。所有金额须使用相同单位。')
    sample = (ROOT/'data/sample_financials.csv').read_bytes()
    a,b = st.columns(2)
    a.download_button('↓ 下载 CSV 样例', sample, 'sample_financials.csv','text/csv')
    b.download_button('↓ 下载 Excel 样例',(ROOT/'data/sample_financials.xlsx').read_bytes(),'sample_financials.xlsx')
    with st.expander('上传格式与数据处理说明'):
        st.write('必填列：期间、营业收入、营业成本、净利润。期间统一使用 YYYY 或 YYYY-MM，每个期间一行；数字不含货币符号。支持 .xlsx 和 UTF-8 / GB18030 CSV，最大 10 MB / 10,000 行。Excel 可选择工作表。')
        st.caption('上传数据会发送至运行此应用的服务器，在当前会话内处理；应用代码不将上传内容写入文件、不缓存或发送给 AI。请勿上传敏感信息。')
    upload = st.file_uploader('上传财务数据',type=['csv','xlsx'],key=f'upload_{company_key}') if mode=='上传数据' else None
    if mode=='上传数据' and upload is None:
        st.info('请上传 '+(company or '当前公司')+' 的财务文件。切换公司不会沿用其他公司的文件。')
        st.stop()
    try:
        if upload is None:
            raw = pd.read_csv(BytesIO(sample))
            st.caption('当前：虚构消费电子业务月度样例 · 金额单位：元 · 非上市公司真实数据')
        elif upload.name.lower().endswith('.xlsx'):
            book = pd.ExcelFile(BytesIO(upload.getvalue()))
            sheet = st.selectbox('工作表',book.sheet_names)
            raw = pd.read_excel(book,sheet_name=sheet,dtype={'期间':str})
        else:
            try:
                raw = pd.read_csv(BytesIO(upload.getvalue()),dtype={'期间':str})
            except UnicodeDecodeError:
                raw = pd.read_csv(BytesIO(upload.getvalue()),encoding='gb18030',dtype={'期间':str})
        df = analyze_financials(raw)
    except Exception as exc:
        st.error('无法分析文件：'+(str(exc) if isinstance(exc,ValueError) else '请检查文件格式、编码或工作表内容。'))
        st.stop()
    latest = df.iloc[-1]
    a,b,c,d = st.columns(4)
    a.metric('最新期间收入',f'{latest["营业收入"]:,.0f}')
    b.metric('较上一条记录增长',pct(latest['收入增长率']))
    c.metric('最新期间毛利率',pct(latest['毛利率']))
    d.metric('最新期间净利率',pct(latest['净利率']))
    st.caption(f'最新期间：{latest["期间"]}。增长率按排序后的相邻记录计算，缺期时不代表标准环比；年度记录为相邻年度比较。首期及零分母显示不适用。')
    a,b = st.columns(2)
    with a:
        chart(px.bar(df,x='期间',y=['营业收入','营业成本','净利润'],barmode='group',title='规模与利润 · 输入金额单位'))
    with b:
        fig = px.line(df,x='期间',y=['毛利率','净利率','收入增长率'],markers=True,title='盈利能力与增长趋势')
        fig.update_yaxes(tickformat='.0%')
        chart(fig)
    st.markdown('#### 自动分析摘要 · 规则模板')
    st.info(f'最近一期（{latest["期间"]}）收入 {latest["营业收入"]:,.0f}，较上一条记录增长 {pct(latest["收入增长率"])}；毛利率 {pct(latest["毛利率"])}，净利率 {pct(latest["净利率"])}。'+('本期净利润为负，建议拆分毛利和费用驱动因素。' if latest['净利润'] < 0 else '建议结合产品组合与费用结构核验利润变化原因。')+'以上为确定性指标描述，不推断因果。')
    with st.expander('查看计算结果与公式'):
        st.dataframe(df, use_container_width=True,hide_index=True)
        st.code('增长率 = 本期收入 / 上条记录收入 - 1\n毛利率 = (收入 - 营业成本) / 收入\n净利率 = 净利润 / 收入\n导出比率以小数表示，例如 0.32 = 32%。')
    st.download_button('↓ 导出分析结果',df.to_csv(index=False).encode('utf-8-sig'),'strategy_lab_analysis.csv','text/csv')

else:
    st.caption('参数为用户假设，非公司实际经营数据')
    st.title('情景模拟')
    scenario_mode=st.radio('工作模式',['参数模拟','联网参数研究'],horizontal=True)
    if scenario_mode=='联网参数研究':
        st.caption('研究公开定价、销量与成本线索。AI 不会把缺失的单位成本编造成真实数值。')
        render_research(company,identity,config,'情景模拟')
        st.stop()
    st.caption('当前公司：'+(company or '待选择')+'。初始值为统一的虚构示例，请按所研究业务修改。')
    st.write('改变一个经营假设，即时看见利润变化。默认基准：售价 299 元，销量 10,000 件，单位成本 180 元，固定费用 60 万元。')
    left,right = st.columns([1,2])
    saved=st.session_state.setdefault('scenario_values',{}).get(company_key,(299,10000,180,600000))
    with left:
        price = st.slider('售价（元 / 件）',0,1000,saved[0],key=f'price_{company_key}')
        volume = st.slider('销量（件）',0,50000,saved[1],100,key=f'volume_{company_key}')
        cost = st.slider('单位变动成本（元 / 件）',0,1000,saved[2],key=f'cost_{company_key}')
        fixed = st.slider('固定费用（元）',0,3000000,saved[3],10000,key=f'fixed_{company_key}')
    st.session_state['scenario_values'][company_key]=(price,volume,cost,fixed)
    result = simulate(price,volume,cost,fixed)
    base = simulate(299,10000,180,600000)
    with right:
        a,b,c = st.columns(3)
        a.metric('经营利润',f'{result["profit"]:,.0f} 元',f'{result["profit"]-base["profit"]:+,.0f} 较基准')
        b.metric('经营利润率',pct(result['margin']))
        c.metric('盈亏平衡销量',f'{result["break_even"]:,} 件' if result['break_even'] is not None else '无法实现')
        fig = go.Figure(go.Waterfall(x=['营业收入','变动成本','固定费用','经营利润'],measure=['absolute','relative','relative','total'], y=[result['revenue'],-cost*volume,-fixed,0],increasing={'marker':{'color':'#315fba'}},decreasing={'marker':{'color':'#f59e0b'}},totals={'marker':{'color':'#14263d'}}))
        fig.update_layout(title='利润如何形成 · 元')
        chart(fig)
    if price <= cost:
        st.warning('单件贡献毛利不为正：增加销量无法覆盖正的固定费用。请先改善定价或单位成本。')
    else:
        target = (base['profit'] + fixed)/(price-cost)
        st.info(f'当前每件贡献毛利 {price-cost:,.0f} 元。维持基准经营利润 {base["profit"]:,.0f} 元，需要至少 {__import__("math").ceil(target):,} 件销量。')
    volumes = list(range(0,50001,1000))
    fig = px.line(x=volumes,y=[simulate(price,v,cost,fixed)['profit'] for v in volumes],labels={'x':'销量（件）','y':'经营利润（元）'},title='销量敏感性 · 其余参数保持当前值')
    fig.add_hline(y=0,line_dash='dot',line_color='#94a3b8')
    chart(fig)
    st.caption('模型：经营利润 =（售价 − 单位变动成本）× 销量 − 固定费用。假设成本线性、产销一致；未计入税、利息、产能限制、价格对需求的影响。这里的经营利润不等于财务模块中的净利润。')
st.divider()
st.caption('◈ STRATEGY LAB　/　公开信息有出处 · 示例假设有标记 · 计算结果可复核')
