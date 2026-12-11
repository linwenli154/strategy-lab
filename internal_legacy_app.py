"""Strategy Lab 2.2 – original Streamlit deployment entry point."""
import streamlit as st
from state import PAGES
from settings_ui import init_config, connection_dialog, render_connection_dialog, close_dialog

st.set_page_config(page_title='Strategy Lab',page_icon='◈',layout='wide',initial_sidebar_state='collapsed')
st.markdown('''<style>
.block-container{max-width:1380px;padding-top:4.2rem;padding-bottom:3rem}h1{font-size:2.1rem!important;letter-spacing:-.04em}h2{font-size:1.5rem!important}h3{font-size:1.15rem!important}.hero{background:#0F172A;color:#fff;padding:1.7rem 2rem;border-radius:14px;margin:1rem 0}.hero h1{color:#fff;margin:0}.hero p{color:#cbd5e1;margin:.5rem 0}.eyebrow{font-size:.8rem;color:#64748b;letter-spacing:.08em}.subtle{color:#64748b;font-size:.9rem}[data-testid="stMetric"]{background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:1rem}[data-testid="stMetricValue"]{font-size:1.65rem}[data-testid="stSidebar"]{background:#fff;border-right:1px solid #e2e8f0}div.stButton>button{border-radius:8px;min-height:42px}div[data-testid="stVerticalBlockBorderWrapper"]>div{border-color:#e2e8f0}footer{display:none}@media(max-width:640px){.st-key-scenario_layout>[data-testid="stVerticalBlock"]>[data-testid="stHorizontalBlock"]{flex-direction:column-reverse}.block-container{padding:4rem .8rem 3rem}.hero{padding:1.2rem}h1{font-size:1.75rem!important}[data-testid="stHorizontalBlock"]{flex-wrap:wrap}[data-testid="stColumn"]{min-width:min(100%,260px)}[data-testid="stMetric"]{padding:.75rem}[data-testid="stMetricValue"]{font-size:1.5rem}iframe{max-width:100%} [data-testid="stRadio"] div[role="radiogroup"]{gap:.35rem} [data-testid="stRadio"] label{font-size:.875rem}}
</style>''',unsafe_allow_html=True)
init_config()
st.session_state.setdefault('projects',{})
st.session_state.setdefault('active_project',None)
st.session_state.setdefault('page','工作台')
if st.session_state.get('select_project'):
    st.session_state['project_selector']=st.session_state.pop('select_project')
if st.session_state.get('next_page'):
    st.session_state['page']=st.session_state.pop('next_page')
if st.session_state.get('set_widgets'):
    for key,value in st.session_state.pop('set_widgets').items(): st.session_state[key]=value

from ui import home, research_page, financial_page, scenario_page, report_page, assistant_panel, running_research, go
p=st.session_state['projects'].get(st.session_state['active_project'])
with st.sidebar:
    st.markdown('## ◈ Strategy Lab')
    st.caption('AI 辅助研究平台 · 2.2')
    st.button('返回工作台',on_click=go,args=('工作台',),use_container_width=True)
    if st.session_state['projects']:
        ids=list(st.session_state['projects'])
        labels={i:('体验 · ' if item['mode']=='demo' else '')+item['company']+' / '+item['question'][:14] for i,item in st.session_state['projects'].items()}
        if st.session_state.get('project_selector') not in ids:
            st.session_state['project_selector']=p['id'] if p else ids[0]
        selected=st.selectbox('当前研究项目',ids,index=None,format_func=lambda i:labels[i],key='project_selector')
        if p is None or selected!=p['id']:
            st.session_state['active_project']=selected; st.rerun()
    st.button('模型与连接',on_click=connection_dialog,use_container_width=True)
    st.caption('当前会话保存项目与密钥。刷新、断连或服务重启可能清空；重要成果请及时导出。')
    if p:
        with st.expander('当前项目管理'):
            if st.checkbox('确认重置当前项目',key='reset_'+p['id']):
                if st.button('重置项目',key='reset_button_'+p['id']):
                    from state import reset_project
                    old_id=p['id']; reset_project(p)
                    st.session_state['projects'].pop(old_id,None); st.session_state['projects'][p['id']]=p
                    st.session_state['active_project']=p['id']; st.session_state['select_project']=p['id']
                    st.session_state['next_page']='工作台'; st.rerun()

left,right=st.columns([5,1.3])
with left:
    st.markdown('**Strategy Lab**　<span class="subtle">AI 驱动的企业战略与经营决策</span>',unsafe_allow_html=True)
with right:
    if st.button('打开 AI 助手',use_container_width=True):
        st.session_state['active_dialog']='assistant'; st.session_state['assistant_pinned']=False
st.radio('模块导航',PAGES,horizontal=True,key='page',label_visibility='collapsed')
if p:
    st.caption(('预置案例 · 本地实时计算' if p['mode']=='demo' else '自主研究 · 实际调用单独记录')+'　｜　'+p['company']+'　｜　'+p['identity'])
    if p['mode']=='live' and p.get('stale'):
        st.warning('上游数据已变化：'+'；'.join(p['stale'])+'。本地报告已按最新参数重算，旧 AI 判断需更新研究。')
    running_research(p)

@st.dialog('研究助手',width='large',on_dismiss=close_dialog)
def assistant_dialog():
    if st.button('固定到右侧（适合电脑）'):
        st.session_state['assistant_pinned']=True; close_dialog(); st.rerun()
    assistant_panel(p)


def render_main():
    page=st.session_state['page']
    if page=='工作台': home(p)
    elif p is None:
        st.title(page); st.info('先在工作台创建企业研究，或一键载入快速体验。')
        st.button('进入工作台',on_click=go,args=('工作台',),type='primary')
    else:
        {'企业研究':research_page,'财务分析':financial_page,'战略推演':scenario_page,'决策报告':report_page}[page](p)
        a,b=st.columns(2); i=PAGES.index(page)
        a.button('返回'+PAGES[i-1],on_click=go,args=(PAGES[i-1],),key='prev',use_container_width=True)
        if i+1<len(PAGES): b.button('进入'+PAGES[i+1],on_click=go,args=(PAGES[i+1],),key='next',type='primary',use_container_width=True)

if st.session_state.get('assistant_pinned'):
    main_col,assistant_col=st.columns([2.4,1])
    with main_col: render_main()
    with assistant_col,st.container(border=True):
        if st.button('收起右侧助手'):
            st.session_state['assistant_pinned']=False; st.rerun()
        assistant_panel(p)
else:
    render_main()

if st.session_state.get('active_dialog')=='connection': render_connection_dialog()
elif st.session_state.get('active_dialog')=='assistant': assistant_dialog()
st.divider()
st.caption('公开事实有来源 · 程序测算有公式 · 用户假设有标记 · 快速体验无外部请求')
