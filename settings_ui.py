"""Guided personal connections; only successful actual requests create verification records.

Keys and key fingerprints remain inside the current Streamlit session. Hosted credentials
must use the pure verification functions directly, never these personal session fields.
"""
from copy import deepcopy
from hashlib import sha256
from datetime import datetime, timezone
import streamlit as st
from provider_catalog import PROVIDERS, provider_info, recommended_models, model_metadata, fetch_models

DEFAULT_CONFIG = dict(provider='OpenRouter', model='openrouter/free', endpoint='', online=False,
                      authorized=False, max_tools=16, max_rounds=3, timeout=40,
                      max_cost_usd=1.0, estimated_request_usd=0.05, native_tools=False,
                      max_tokens=5000)


def init_config():
    st.session_state.setdefault('connection', DEFAULT_CONFIG.copy())
    for key, value in DEFAULT_CONFIG.items(): st.session_state['connection'].setdefault(key, value)
    st.session_state.setdefault('credentials', {'model':'', 'search':''})
    st.session_state.setdefault('connection_tests', {})
    st.session_state.setdefault('search_connection_tests', {})
    st.session_state.setdefault('source_connection_test', {})
    st.session_state.setdefault('available_models', {})


def config():
    init_config()
    return st.session_state['connection']


def model_signature(c):
    return (c['provider'], c['model'], c.get('endpoint',''))


def credential_fingerprint(key):
    return sha256(('strategy-lab-connection\0' + str(key)).encode()).hexdigest() if key else ''


def verification_signature(c, key):
    return (*model_signature(c), credential_fingerprint(key))


def model_list_signature(c, key):
    return (c['provider'], c.get('endpoint',''), credential_fingerprint(key))


def _time():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def safe_error(error, *secrets):
    from providers import ServiceError
    message = str(error) if isinstance(error, ServiceError) else '服务暂时不可用，请检查连接后再试；当前输入与已有成果保留。'
    for value in secrets:
        if value: message = message.replace(str(value), '[已隐藏]')
    return message[:500]


def verify_model_connection(c, key):
    """At most two small requests: response + harmless scheduling probe, no tool execution."""
    from providers import make_model, ServiceError
    tested = deepcopy(c)
    tested['max_tokens'] = 2048 if c.get('provider') == 'Kimi' else 128
    if c.get('provider') == 'Kimi': tested['reasoning_effort'] = 'low'
    result = dict(status='不可用', chat_ready=False, tools_ready=False, native_tools=False,
                  capability='未验证', reason='', time=_time(), usage={})
    try:
        model = make_model(tested, key)
        answer = model.chat([{'role':'user','content':'连接测试：仅回复 OK。'}])
        content = answer.get('content') if isinstance(answer, dict) else None
        if not isinstance(content, str) or not content.strip():
            raise ServiceError('模型响应为空，未通过连接测试。请核对模型可用性后重试。')
        result.update(status='仅问答可用', chat_ready=True, usage=answer.get('usage', {}))
    except Exception as error:
        result['reason'] = safe_error(error, key)
        return result
    probe = [{'type':'function','function':{'name':'connection_probe',
        'description':'Only confirm connection; never reads files, searches, or changes data.',
        'parameters':{'type':'object','properties':{'ok':{'type':'boolean'}},'required':['ok'],'additionalProperties':False}}}]
    try:
        action = model.decide([
            {'role':'system','content':'这是连接检查。只能提出 connection_probe，arguments 为 {"ok":true}。不要执行其他行为。若不能使用原生函数，请仅输出 {"action":"connection_probe","arguments":{"ok":true}}。'},
            {'role':'user','content':'请提出一次连接确认动作。'}], probe)
        if action.get('action') != 'connection_probe' or action.get('arguments') != {'ok': True}:
            raise ServiceError('模型能够回答，但未通过研究调度格式校验。请选择其他模型或重新测试。')
        native = action.get('tool_mode') == 'native'
        result.update(status='已验证', tools_ready=True, native_tools=native,
                      capability='原生工具调用已测试' if native else '结构化调度已测试',
                      reason='当前模型响应及安全调度探针已通过；未执行企业研究或外部搜索。',
                      actual_model=str(action.get('actual_model') or answer.get('actual_model') or '')[:200] or None,
                      requested_model=c.get('model',''))
    except Exception as error:
        result['reason'] = safe_error(error, key)
        result['capability'] = '调度未通过，暂仅普通问答'
    return result


def verify_search_connection(key, timeout=30):
    from providers import TavilySearch, ServiceError
    result = dict(status='不可用', reason='', time=_time(), results=[])
    try:
        response = TavilySearch(key, timeout=timeout).search('Streamlit official documentation', max_results=1)
        if not isinstance(response, dict) or not isinstance(response.get('results'), list) or not response['results']:
            raise ServiceError('搜索服务未返回有效结果，未通过连接测试。')
        result.update(status='已验证', reason='搜索接口已返回；摘要仅是线索，原文读取单独核验。',
            results=[{'url':row['url'], 'title':row.get('title','')} for row in response['results'][:1]])
    except Exception as error:
        result['reason'] = safe_error(error, key)
    return result


def verify_source_read(url, timeout=30):
    from evidence import SourceReader
    result = dict(status='不可用', time=_time(), reason='')
    try:
        source = SourceReader(timeout=timeout).read(url)
        result.update(status='已验证', url=source['url'], kind=source['kind'],
                      reason='已实际读取这份公开原文；不代表所有网站和财报均可读取。')
    except Exception as error:
        result['reason'] = safe_error(error)
    return result


def assess_connection(c, credentials, tests, search_tests):
    model_record = tests.get(verification_signature(c, credentials.get('model','')), {})
    search_record = search_tests.get(credential_fingerprint(credentials.get('search','')), {})
    model_ready = bool(credentials.get('model') and c.get('model') and c.get('authorized')
                       and model_record.get('status') == '已验证' and model_record.get('tools_ready'))
    chat_ready = bool(credentials.get('model') and c.get('authorized') and model_record.get('chat_ready'))
    search_ready = bool(credentials.get('search') and c.get('online') and search_record.get('status') == '已验证')
    model_status = model_record.get('status','未测试') if credentials.get('model') and c.get('model') else '未配置'
    search_status = ('关闭' if not c.get('online') else search_record.get('status','未测试')) if credentials.get('search') else '未连接'
    if model_ready and search_ready:
        status, reason = 'AI 已连接 · 联网搜索可用', '可以开始在线研究；每份原文仍须独立读取和核验。'
    elif model_ready:
        status, reason = 'AI 已连接 · 联网搜索' + search_status, '可分析已核验资料；如需最新公开信息，请连接并测试搜索。'
    elif chat_ready:
        status, reason = 'AI 可问答 · 研究调度未通过', '请选择支持研究调度的模型后重新测试；本地分析仍可使用。'
    else:
        status, reason = '仅本地分析可用 · 需要连接 AI', '免配置体验和本地计算可立即使用；连接并测试个人模型后开始在线研究。'
    return dict(model_ready=model_ready, chat_ready=chat_ready, search_ready=search_ready,
                status=status, reason=reason, model_status=model_status, search_status=search_status,
                capability=model_record.get('capability','未验证'))


def connection_readiness():
    init_config()
    return assess_connection(config(), st.session_state['credentials'], st.session_state['connection_tests'],
                             st.session_state['search_connection_tests'])


def close_dialog(): st.session_state['active_dialog'] = None


def connection_dialog(): st.session_state['active_dialog'] = 'connection'


def _revoke_model_authorization():
    config()['authorized'] = False
    st.session_state['model_authorized'] = False
    for project in st.session_state.get('projects', {}).values():
        project['consent'] = False
        project.pop('consent_binding', None)
        # A pinned assistant may already have rendered this widget. Its own
        # binding check resets it on the next parent render; deleting it here
        # leaves an orphaned widget and can break the next browser interaction.


def _model_authorization_changed():
    """Apply revocation before the parent page can schedule another request."""
    allowed = bool(st.session_state.get('model_authorized', False))
    if not allowed:
        _revoke_model_authorization()
    else:
        config()['authorized'] = True


def _search_authorization_changed():
    config()['online'] = bool(st.session_state.get('search_authorized', False))


def _search_key_changed():
    config()['online'] = False
    st.session_state['search_authorized'] = False
    st.session_state['source_connection_test'] = {}


def _clear_credentials():
    init_config()
    st.session_state['credentials'].update(model='', search='')
    config().update(authorized=False, online=False)
    st.session_state['connection_tests'] = {}
    st.session_state['search_connection_tests'] = {}
    st.session_state['source_connection_test'] = {}
    st.session_state['available_models'] = {}
    for key in ['model_secret_editor','search_secret_editor','model_authorized','search_authorized']:
        st.session_state.pop(key, None)
    _revoke_model_authorization()


def _widget(key, value):
    if key not in st.session_state: st.session_state[key] = value


def render_connection_content():
    init_config()
    c = config(); secrets = st.session_state['credentials']
    old_signature = model_signature(c)
    st.caption('一次连接，后续研究复用。模型和搜索分别测试、分别授权；API 费用与聊天会员分开结算。')
    steps = st.tabs(['1 选择服务', '2 连接账号', '3 选择模型', '4 测试完成'])
    with steps[0]:
        _widget('provider_editor', c['provider'])
        provider = st.selectbox('AI 服务商', list(PROVIDERS), index=None,
            format_func=lambda value: PROVIDERS[value]['label'], key='provider_editor', on_change=_revoke_model_authorization) or c['provider']
        if provider != c['provider']:
            c['provider'] = provider; secrets['model'] = ''; c['endpoint'] = ''
            presets = recommended_models(provider)
            c['model'] = presets[0]['id'] if presets else ''
            for key in ['model_secret_editor','model_choice_editor','model_id_editor','endpoint_editor','qwen_api_host','qwen_region','qwen_address_mode']:
                st.session_state.pop(key, None)
            _revoke_model_authorization()
        info = provider_info(provider)
        st.write(info['scene']); st.caption(info['fee'])
        links = [(label, info[key]) for label, key in [('官方申请密钥','key_url'),('查看官方文档','docs_url'),('查看账户与额度','quota_url')] if info.get(key)]
        for label, url in links: st.link_button(label, url, use_container_width=True)
        st.info('试用额度可能有期限、地区和模型限制。剩余额度请在服务商控制台查看。')
    with steps[1]:
        st.write(info['steps'])
        if provider == '通义千问': _qwen_connection_fields(c)
        st.caption('只在当前网站填写密钥，不需要发到聊天窗口。密钥仅保留在当前会话。')
        old_key = secrets['model']
        _widget('model_secret_editor', old_key)
        secrets['model'] = st.text_input('模型 API Key', type='password', key='model_secret_editor', on_change=_revoke_model_authorization).strip()
        if secrets['model'] != old_key:
            _revoke_model_authorization()
        if st.button('清除密钥', on_click=_clear_credentials, use_container_width=True): st.rerun()
    with steps[2]:
        cached = st.session_state['available_models'].get(model_list_signature(c, secrets['model']), [])
        presets = cached or recommended_models(provider)
        if provider == 'OpenRouter' and cached:
            scope = st.selectbox('模型筛选', ['全部可见型号','有原生工具能力标注','输入输出标记为免费'], key='model_filter_editor')
            if scope == '有原生工具能力标注': presets = [m for m in presets if m.get('native_tools')]
            elif scope == '输入输出标记为免费': presets = [m for m in presets if m.get('is_free')]
            if not presets: st.info('当前列表没有符合筛选的型号；可以调整筛选或使用高级设置。')
        by_id = {m['id']: m for m in presets}
        options = list(by_id) + ['__custom__']
        if st.session_state.get('model_choice_editor') not in options:
            st.session_state['model_choice_editor'] = c['model'] if c['model'] in by_id else '__custom__'
        choice = st.selectbox('选择模型', options, index=None, key='model_choice_editor',
            format_func=lambda value: by_id[value]['name'] if value in by_id else '高级：填写模型或接入点', on_change=_revoke_model_authorization) or '__custom__'
        if choice != '__custom__':
            c['model'] = choice
            st.write(by_id[choice]['scene'])
            if by_id[choice].get('is_free'): st.caption('模型输入/输出标记为免费；仍有可用性、限流与搜索费用限制。')
            st.caption(by_id[choice].get('source','官方推荐预设；当前账户权限和效果尚需测试。'))
        if info.get('model_list_url') and (provider != '通义千问' or '.maas.aliyuncs.com/' in c.get('endpoint','')):
            st.caption('模型列表不代表你的账户已获调用权限；选择后仍需测试。')
            if st.button('刷新服务商模型列表', disabled=not secrets['model'], use_container_width=True):
                try:
                    models = fetch_models(provider, secrets['model'], endpoint=c.get('endpoint',''), timeout=c['timeout'])
                    st.session_state['available_models'][model_list_signature(c, secrets['model'])] = models
                    st.success(f'已获取 {len(models)} 个型号；请重新选择并测试。')
                    st.rerun()
                except Exception as error: st.error(safe_error(error, secrets['model']))
        with st.expander('高级：模型 ID 与自定义接口', expanded=choice == '__custom__'):
            if choice == '__custom__':
                _widget('model_id_editor', c['model'])
                c['model'] = st.text_input('模型 ID / 接入点', key='model_id_editor', on_change=_revoke_model_authorization).strip()
            else: st.code(c['model'], language=None)
            if provider == '兼容 API':
                _widget('endpoint_editor', c.get('endpoint',''))
                c['endpoint'] = st.text_input('Chat Completions 接口地址', key='endpoint_editor',
                    placeholder='https://你的服务/v1/chat/completions', on_change=_revoke_model_authorization).strip()
                st.caption('密钥只发送到你明确填写的 HTTPS 服务；本机、内网、元数据地址及不安全跳转均被拦截。')
        metadata = by_id.get(c['model']) or model_metadata(provider, c['model'])
        record = st.session_state['connection_tests'].get(verification_signature(c, secrets['model']), {})
        c['native_tools'] = bool(record.get('native_tools')) if record else bool(metadata.get('native_tools'))
        st.caption('研究调度：' + record.get('capability', metadata['capability']) + '。由系统识别，无需手动判断。')
    if model_signature(c) != old_signature: _revoke_model_authorization()
    with steps[3]:
        _widget('model_authorized', c.get('authorized',False))
        c['authorized'] = st.checkbox('允许将研究问题与公开证据发给所选模型，并承担本次调用费用', key='model_authorized', on_change=_model_authorization_changed)
        st.caption('连接测试最多发送 2 个小请求：文字响应与安全调度检查，可能消耗额度；不执行企业研究或联网搜索。')
        if provider == 'Kimi': st.caption('Kimi 使用低强度思考，每次测试输出上限 2048 tokens；思考也可能计费，不代表实际一定用满。')
        if st.button('测试模型连接', disabled=not (secrets['model'] and c['model'] and c['authorized'] and (provider not in ('通义千问','兼容 API') or c.get('endpoint'))), type='primary', use_container_width=True):
            result = verify_model_connection(c, secrets['model'])
            st.session_state['connection_tests'][verification_signature(c, secrets['model'])] = result
            c['native_tools'] = bool(result.get('native_tools'))
        record = st.session_state['connection_tests'].get(verification_signature(c, secrets['model']), {})
        st.write('模型连接：**'+record.get('status','未配置' if not secrets['model'] else '未测试')+'**')
        if record.get('reason'):
            (st.success if record['status']=='已验证' else st.warning)(record['reason'])
        if record.get('time'): st.caption('上次实际测试：' + record['time'])
        if record.get('tools_ready'): st.caption('实际响应模型：' + (record.get('actual_model') or '服务商未报告实际型号；不能用所选路由名称替代。'))
        st.caption('模型通过仅表示模型可用，不能代替搜索和原文读取验证。')
    _render_search(c, secrets)
    with st.expander('高级：调用限制与费用预算'):
        c['max_tools'] = st.number_input('最多工具调用次数', min_value=1, max_value=60, value=int(c['max_tools']))
        c['max_rounds'] = st.number_input('最多补查轮数', min_value=0, max_value=8, value=int(c['max_rounds']))
        c['timeout'] = st.number_input('单次请求超时（秒）', min_value=5, max_value=120, value=int(c['timeout']))
        c['max_cost_usd'] = st.number_input('本次费用预算（美元）', min_value=0.0, max_value=100.0, value=float(c['max_cost_usd']), step=0.1)
        c['estimated_request_usd'] = st.number_input('每次请求预留预算（美元）', min_value=0.001, max_value=10.0, value=float(c['estimated_request_usd']), step=0.01, format='%.3f')
        st.caption('按预留额控制请求次数；实际收费以服务商为准。未知价格无法保证账单硬上限，请在服务商账户设置额度。')
    ready = connection_readiness()
    st.info(ready['status'])
    if st.button('完成设置', type='primary', use_container_width=True): close_dialog(); st.rerun()


def _qwen_connection_fields(c):
    import urllib.parse
    regions = {'中国内地（北京）': ('cn-beijing', 'https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions'),
               '国际（新加坡）': ('ap-southeast-1', 'https://dashscope-intl.aliyuncs.com/compatible-mode/v1/chat/completions')}
    current_region = next((name for name, value in regions.items() if value[0] == c.get('region')), '中国内地（北京）')
    _widget('qwen_region', current_region)
    region = st.selectbox('百炼账户地域', list(regions), index=None, key='qwen_region', on_change=_revoke_model_authorization) or current_region
    c['region'] = regions[region][0]
    _widget('qwen_address_mode', '工作区 API Host（推荐）')
    mode = st.selectbox('百炼接入地址', ['工作区 API Host（推荐）','旧版兼容地址'], index=None, key='qwen_address_mode', on_change=_revoke_model_authorization)
    if mode == '旧版兼容地址':
        c['endpoint'] = regions[region][1]
        st.caption('旧地址仍兼容已有功能，新功能可能仅支持工作区地址；此模式使用官方模型预设，账户权限仍需测试。')
    else:
        _widget('qwen_api_host', '')
        api_host = st.text_input('粘贴百炼控制台提供的 API Host', key='qwen_api_host',
            placeholder='https://工作区.cn-beijing.maas.aliyuncs.com', on_change=_revoke_model_authorization).strip().rstrip('/')
        if api_host:
            path = urllib.parse.urlsplit(api_host).path
            c['endpoint'] = api_host + ('/compatible-mode/v1/chat/completions' if not path else '/chat/completions' if path.endswith('/compatible-mode/v1') else '')
        else: c['endpoint'] = ''
    st.caption('API Host 与密钥必须属于同一工作区和地域；从创建密钥弹窗直接复制，不要自行猜地址。')


def _render_search(c, secrets):
    status_slot = st.empty()
    with st.expander('高级：联网搜索设置', expanded=False):
        st.write('Tavily 帮助寻找公开资料，和模型服务独立。搜索摘要只用于找线索，读取原文后才能核验。')
        st.link_button('申请搜索密钥（Tavily 官方）', 'https://app.tavily.com/', use_container_width=True)
        st.link_button('官方密钥与额度说明', 'https://help.tavily.com/articles/9170796666-how-can-i-create-an-api-key', use_container_width=True)
        st.caption('登录 Tavily 控制台 → 创建 API Key → 复制至下方。试用额度、到期日及超额计费请查看账户，不承诺永久免费。')
        previous_key = secrets['search']
        _widget('search_secret_editor', previous_key)
        secrets['search'] = st.text_input('Tavily 搜索 API Key', type='password', key='search_secret_editor', on_change=_search_key_changed).strip()
        if secrets['search'] != previous_key:
            c['online'] = False; st.session_state['search_authorized'] = False
            st.session_state['source_connection_test'] = {}
        _widget('search_authorized', c.get('online',False))
        c['online'] = st.checkbox('允许联网检索与读取公开原文，并承担搜索服务费用', key='search_authorized', on_change=_search_authorization_changed)
        st.caption('测试会发起 1 次公开资料搜索，可能消耗搜索额度；不调用模型。关闭后不会新增搜索或原文请求。')
        if st.button('测试搜索连接', disabled=not (secrets['search'] and c['online']), use_container_width=True):
            result = verify_search_connection(secrets['search'], c['timeout'])
            st.session_state['search_connection_tests'][credential_fingerprint(secrets['search'])] = result
            st.session_state['source_connection_test'] = {}
        record = st.session_state['search_connection_tests'].get(credential_fingerprint(secrets['search']), {})
        st.write('搜索接口：**'+record.get('status','未配置' if not secrets['search'] else '未测试')+'**')
        if record.get('reason'): (st.success if record['status']=='已验证' else st.warning)(record['reason'])
        rows = record.get('results', [])
        if st.button('测试搜索结果原文读取', disabled=not (c['online'] and rows), use_container_width=True):
            st.session_state['source_connection_test'] = verify_source_read(rows[0]['url'], c['timeout'])
        read = st.session_state['source_connection_test']
        st.caption('原文读取：' + read.get('status','未测试'))
        if read.get('reason'): (st.success if read['status']=='已验证' else st.warning)(read['reason'])
        if read.get('time'): st.caption('上次原文测试：' + read['time'])
    status_slot.write('联网搜索：**' + connection_readiness()['search_status'] + '**')


@st.dialog('模型与连接', width='large', on_dismiss=close_dialog)
def render_connection_dialog():
    render_connection_content()
