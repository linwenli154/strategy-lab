"""One connection surface. Secrets live only in Streamlit session state."""
import streamlit as st

DEFAULT_CONFIG = dict(provider='OpenRouter', model='openrouter/free', endpoint='', online=False,
                      authorized=False, max_tools=16, max_rounds=3, timeout=40,
                      max_cost_usd=1.0, estimated_request_usd=0.05, native_tools=False)


def init_config():
    st.session_state.setdefault('connection', DEFAULT_CONFIG.copy())
    st.session_state.setdefault('credentials', {'model':'','search':''})
    st.session_state.setdefault('connection_tests', {})


def config():
    init_config()
    return st.session_state['connection']


def model_signature(c):
    return (c['provider'],c['model'],c.get('endpoint',''))


def close_dialog():
    st.session_state['active_dialog']=None


def connection_dialog():
    st.session_state['active_dialog']='connection'


@st.dialog('模型与连接', width='large', on_dismiss=close_dialog)
def render_connection_dialog():
    init_config()
    c=st.session_state['connection']; secrets=st.session_state['credentials']
    previous_signature=model_signature(c)
    st.caption('模型负责规划与分析；Tavily 独立负责检索。浏览器不需要直接访问模型接口。')
    provider=st.selectbox('AI 服务商',['OpenRouter','DeepSeek','兼容 API'],index=['OpenRouter','DeepSeek','兼容 API'].index(c['provider']),key='provider_editor')
    if provider != c['provider']:
        c['provider']=provider; secrets['model']=''; st.session_state.pop('model_secret_editor',None)
        c['model']={'OpenRouter':'openrouter/free','DeepSeek':'deepseek-flash','兼容 API':''}[provider]
        st.session_state['model_id_editor']=c['model']
    c['model']=st.text_input('模型 ID',value=c['model'],key='model_id_editor',help='填写服务商实际支持的型号。通过 OpenRouter 可接入 GPT、Gemini、Claude、通义千问等；可用性以连接测试为准。').strip()
    if provider=='兼容 API':
        c['endpoint']=st.text_input('兼容 API 地址',value=c.get('endpoint',''),placeholder='https://你的服务/v1/chat/completions').strip()
    if model_signature(c)!=previous_signature:
        c['authorized']=False
        st.session_state['model_authorized']=False
        for project in st.session_state.get('projects',{}).values():
            project['consent']=False
            st.session_state.pop('consent_'+project['id'],None)
    previous_key=secrets['model']
    secrets['model']=st.text_input('模型 API Key',value=secrets['model'],type='password',key='model_secret_editor').strip()
    if secrets['model']!=previous_key:
        st.session_state['connection_tests'].pop(model_signature(c),None)
    c['native_tools']=st.checkbox('此模型支持原生工具调用',value=c.get('native_tools',False),help='未勾选时使用经程序校验的结构化动作；模型无法按格式返回时降级为普通问答。')
    st.caption('免费模型通常也需要密钥。模型费用与搜索费用分别由对应服务商收取，应用不会自动改用其他付费模型。')
    c['authorized']=st.checkbox('允许将研究问题与公开证据发给所选模型，并承担本次调用费用',value=c.get('authorized',False),key='model_authorized')
    status=st.session_state['connection_tests'].get(model_signature(c),{}).get('status','未测试')
    st.write('连接状态：**'+status+'**')
    if st.button('测试模型连接',disabled=not (secrets['model'] and c['model'] and c['authorized'])):
        try:
            from providers import make_model
            model=make_model(c,secrets['model'])
            result=model.test_connection()
            st.session_state['connection_tests'][model_signature(c)]={'status':'已验证'}
            st.success('模型已返回响应；研究工具能力仍以实际运行结果为准。')
        except Exception as e:
            st.session_state['connection_tests'][model_signature(c)]={'status':'不可用'}
            st.error('连接测试失败，请核对密钥、模型 ID、地址与额度。')
    st.divider()
    secrets['search']=st.text_input('Tavily 搜索 API Key',value=secrets['search'],type='password',key='search_secret_editor').strip()
    c['online']=st.checkbox('允许本项目联网检索与读取公开原文',value=c.get('online',False))
    st.caption('关闭联网后仅复用会话内已有证据，明确展示其原访问日期；不会以模型记忆代替实时检索。')
    with st.expander('调用限制与费用预算'):
        c['max_tools']=st.number_input('最多工具调用次数',min_value=1,max_value=60,value=int(c['max_tools']))
        c['max_rounds']=st.number_input('最多补查轮数',min_value=0,max_value=8,value=int(c['max_rounds']))
        c['timeout']=st.number_input('单次请求超时（秒）',min_value=5,max_value=120,value=int(c['timeout']))
        c['max_cost_usd']=st.number_input('本次费用预算（美元）',min_value=0.0,max_value=100.0,value=float(c['max_cost_usd']),step=0.1)
        c['estimated_request_usd']=st.number_input('每次请求预留预算（美元）',min_value=0.001,max_value=10.0,value=float(c['estimated_request_usd']),step=0.01,format='%.3f')
        st.caption('应用按预留额控制请求次数；实际收费以服务商账单为准。未知价格无法保证硬性账单上限，可在服务商账户设置额度。')
    st.caption('密钥仅保留在当前会话。切换模型服务商会清除模型密钥；已核验证据与搜索授权保持不变。')
    a,b=st.columns(2)
    if a.button('清除密钥',use_container_width=True):
        secrets.update(model='',search='')
        st.session_state['connection_tests']={}
        for k in ['model_secret_editor','search_secret_editor']: st.session_state.pop(k,None)
        st.rerun()
    if b.button('完成设置',type='primary',use_container_width=True):
        close_dialog(); st.rerun()
