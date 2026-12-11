"""Official connection guides and conservative model presets.

Presets describe documented options, not verified account entitlements or a free grant.
No external request happens on import or while rendering the catalog.
"""
from copy import deepcopy

CATALOG_REVIEWED_ON = '2026-12-11'
PROVIDERS = {
    'OpenRouter': {
        'label': 'OpenRouter · 多模型选择',
        'scene': '在一个账户中比较多家模型；可用型号与额度取决于账户及路由。',
        'key_url': 'https://openrouter.ai/settings/keys',
        'docs_url': 'https://openrouter.ai/docs/quickstart',
        'quota_url': 'https://openrouter.ai/settings/credits',
        'model_list_url': 'https://openrouter.ai/api/v1/models/user',
        'steps': '登录 OpenRouter → 打开 Keys → Create Key → 复制新密钥，粘贴到本页上方的模型 API Key 输入框。可在控制台给密钥设置额度。',
        'fee': 'API 与各厂商聊天会员分别计费。免费路由有可用性和限流限制，联网搜索另计费；账户额度请在控制台查看。',
        'models': [dict(id='openrouter/free', name='免费模型自动路由', is_free=True, scene='低成本试用；具体模型随服务商可用性变化', native_tools=False, capability='未知，连接测试将验证结构化调度')],
    },
    'DeepSeek': {
        'label': 'DeepSeek · 中文分析',
        'scene': '中文企业研究、资料整理和计算结果解释。',
        'key_url': 'https://platform.deepseek.com/api_keys',
        'docs_url': 'https://api-docs.deepseek.com/',
        'quota_url': 'https://platform.deepseek.com/',
        'model_list_url': 'https://api.deepseek.com/models',
        'steps': '登录 DeepSeek 开放平台 → API keys → 创建密钥 → 复制新密钥，粘贴到本页上方的模型 API Key 输入框；确认 API 账户有可用额度。',
        'fee': 'API 账户与 DeepSeek 聊天产品分别结算。价格和余额以开放平台为准，不承诺免费额度。',
        'models': [dict(id='deepseek-flash', name='DeepSeek Flash', scene='常规研究与快速分析', native_tools=True, capability='官方工具接口；仍需当前账户实测'),
                   dict(id='deepseek-v4-pro', name='DeepSeek V4 Pro', scene='较复杂的研究问题；请核对账户费用', native_tools=True, capability='官方工具接口；仍需当前账户实测')],
    },
    '通义千问': {
        'label': '通义千问 · 阿里云百炼',
        'scene': '中文企业研究与资料整理；密钥、工作区和地域必须对应。',
        'key_url': 'https://bailian.console.aliyun.com/cn-beijing/model/settings/api-key',
        'docs_url': 'https://help.aliyun.com/zh/model-studio/regions/',
        'quota_url': 'https://help.aliyun.com/zh/model-studio/new-free-quota',
        'model_list_url': 'workspace',
        'steps': '登录阿里云百炼 → 选择与你账户一致的地域 → 创建 API Key → 同时复制弹窗中的 API Host 与密钥。新地址包含工作区，不能混用其他地域的密钥。',
        'fee': 'API 按账户规则计费；新客额度有地域、有效期和模型限制。请检查控制台，若提供“免费额度用完即停”，可开启以避免超额扣费。',
        'models': [dict(id='qwen3.7-plus', name='通义千问 Plus', scene='均衡的资料分析与研究', native_tools=True, capability='官方工具接口；账户权限仍需实测'),
                   dict(id='qwen3.8-flash', name='通义千问 Flash', scene='快速分析；费用以当前账户为准', native_tools=True, capability='官方工具接口；账户权限仍需实测')],
    },
    '豆包': {
        'label': '豆包 · 火山引擎方舟',
        'scene': '中文资料理解与企业研究，可选择模型或账户内的推理接入点。',
        'key_url': 'https://ark.volcengine.com/region:cn-beijing/apikey',
        'docs_url': 'https://docs.volcengine.com/docs/ark/chat-api?lang=zh',
        'quota_url': 'https://docs.volcengine.com/docs/ark/free-inference-quota?lang=zh',
        'model_list_url': 'https://ark.cn-beijing.volces.com/api/v3/models',
        'steps': '登录火山引擎方舟 → 开通模型服务 → API Key 管理中创建密钥 → 选择已开通模型。使用推理接入点时，在高级模型设置填写账户提供的 ep- 接入点。',
        'fee': 'API 单独计费，赠额依模型和账户而异；可在控制台查看或开启适用的“安心体验模式”，不要把聊天 App 免费权益当作 API 免费。',
        'models': [dict(id='doubao-seed-2-1-pro-260915', name='豆包 Seed 2.1 Pro', scene='复杂资料与研究；需先开通对应模型', native_tools=True, capability='官方工具接口；当前模型权限仍需实测')],
    },
    'Kimi': {
        'label': 'Kimi · Moonshot 开放平台',
        'scene': '长资料阅读与研究综合；当前模型使用思考模式，耗时与消耗可能较高。',
        'key_url': 'https://platform.kimi.com/console/api-keys',
        'docs_url': 'https://platform.kimi.com/docs/models',
        'quota_url': 'https://platform.kimi.com/console',
        'model_list_url': 'https://api.moonshot.cn/v1/models',
        'steps': '登录 Kimi / Moonshot 开放平台 → API Keys → 创建并复制密钥。确认 API 账户余额及对应模型权限；聊天会员权益不能替代 API 额度。',
        'fee': '按 API 用量计费，赠额与适用模型以账号为准。当前推荐模型的思考过程也可能消耗额度，测试并非免费承诺。',
        'models': [dict(id='kimi-k3.1-pro', name='Kimi K3.1 Pro', scene='长资料研究；思考模式可能增加耗时', native_tools=True, capability='官方工具接口；当前账户仍需实测')],
    },
    '兼容 API': {
        'label': '自定义兼容 API',
        'scene': '连接你已获授权的 Chat Completions 服务；需填写确切接口与模型。',
        'key_url': None, 'docs_url': None, 'quota_url': None, 'model_list_url': None,
        'steps': '在你选定服务商的官方控制台开通 API，并取得接口地址、模型名称和密钥。不要使用来历不明的转发服务。',
        'fee': '费用、权限与额度由你选择的服务商决定；本平台无法核实未知接口价格。',
        'models': [],
    },
}


def provider_info(provider):
    return deepcopy(PROVIDERS.get(provider, PROVIDERS['兼容 API']))


def recommended_models(provider):
    return provider_info(provider)['models']


def model_metadata(provider, model):
    return next((m for m in recommended_models(provider) if m['id'] == model),
                dict(id=model, name=model or '待选择', scene='账户型号，调用权限需实测',
                     native_tools=False, capability='未知，使用结构化调度测试'))


def fetch_models(provider, key, *, endpoint="", timeout=20, transport=None):
    """Fetch only the selected official provider. Never infer an endpoint from a key."""
    import json
    import urllib.parse
    import re
    from providers import safe_request, ServiceError, public_url
    info = provider_info(provider)
    url = info.get('model_list_url')
    if provider == '通义千问':
        public_url(endpoint, resolve=False)
        parsed = urllib.parse.urlsplit(endpoint)
        if not re.fullmatch(r'[a-z0-9-]+\.[a-z0-9-]+\.maas\.aliyuncs\.com', parsed.hostname or ''):
            raise ServiceError('旧版兼容地址使用官方模型预设；自动列表需填写控制台提供的工作区 API Host。')
        url = urllib.parse.urlunsplit(('https', parsed.netloc, '/api/v1/models', '', ''))
    if not url:
        raise ServiceError('该服务暂不提供可安全自动获取的模型列表，请使用官方预设或高级设置。')
    if not key:
        raise ServiceError('请先连接所选服务的账号。')
    body, _, _ = (transport or safe_request)(url, headers={'Authorization': 'Bearer ' + key,
        'User-Agent': 'StrategyLab/2.2'}, timeout=timeout, max_bytes=4_000_000)
    try:
        payload = json.loads(body)
        rows = payload['output']['models'] if provider == '通义千问' else payload['data']
        if not isinstance(rows, list): raise ValueError()
        models = []
        for row in rows[:2000]:
            model_id = (row.get('model') if provider == '通义千问' else row.get('id')) if isinstance(row, dict) else None
            if not isinstance(model_id, str) or not model_id.strip() or len(model_id) > 200: continue
            item = model_metadata(provider, model_id)
            item['name'] = str(row.get('name') or item['name'])[:140]
            item['source'] = '服务商模型列表；当前账户调用权限仍需测试'
            pricing = row.get('pricing')
            if isinstance(pricing, dict) and 'prompt' in pricing and 'completion' in pricing:
                try:
                    item['is_free'] = float(pricing['prompt']) == 0 and float(pricing['completion']) == 0
                except (TypeError, ValueError): pass
            # Metadata is a capability hint, never a successful connection test.
            params = row.get('supported_parameters', [])
            ark_tools = ((row.get('features') or {}).get('tools') or {}) if isinstance(row.get('features'),dict) else {}
            native_hint = (isinstance(params, list) and 'tools' in params) or ark_tools.get('function_calling') is True
            capabilities = row.get('api_capabilities', [])
            native_hint = native_hint or (isinstance(capabilities,list) and any(x in capabilities for x in ('function_calling','tool_calls','tools')))
            if native_hint:
                item.update(native_tools=True, capability='服务商列表标注工具能力；仍需实测')
            models.append(item)
        if not models: raise ValueError()
        return models
    except (ValueError, KeyError, TypeError, UnicodeDecodeError):
        raise ServiceError('模型列表为空或格式不受支持；可继续选择官方预设。') from None
