"""Server-owned, zero-priced model routing. Never store Runtime in session state.

No env/visitor credential fallback. Local inference needs explicit server opt-in.
Availability is configuration readiness, not a successful live connection test.
"""
from __future__ import annotations

from collections import Counter, deque
from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import json
import threading
import time

from providers import (ModelAdapter, ServiceError, TavilySearch, post_json,
                       research_response_format, report_response_format, response_diagnostics)
from free_model_router import (FreeModelRouter, fetch_catalog, can_switch,
                               CATALOG_TIMEOUT, CATALOG_TTL, CALL_SECONDS, ATTEMPT_SECONDS)
from research_tasks import publish_request_progress
from service_usage import check_model_limit, metered_request

NAMESPACE = 'STRATEGY_FREE_AI'
ENDPOINT = 'https://openrouter.ai/api/v1/chat/completions'
MODEL = 'openrouter/free'
_PUBLIC_FREE_V3 = False


def enable_public_free_v3():
    """Process-wide choice for app.py and its workers. No browser override."""
    global _PUBLIC_FREE_V3
    _PUBLIC_FREE_V3 = True


def _secrets():
    try:
        import streamlit as st
        return dict(st.secrets.get(NAMESPACE, {}))
    except Exception:
        # Never echo configuration exceptions: they may contain secret values.
        return {}


def _key(value):
    return value.strip() if isinstance(value, str) else ''


def _limit(values, name, default, ceiling):
    try:
        value = values.get(name, default)
        if isinstance(value, bool):
            return default
        return max(1, min(int(value), ceiling))
    except (ValueError, TypeError, OverflowError):
        return default


def _cap(values, name, default, ceiling):
    """Zero closes a quota. Malformed admin settings never expand it."""
    value = values.get(name, default)
    if type(value) is not int or value < 0:
        return 0
    return min(value, ceiling)


@dataclass(repr=False)
class ServiceRuntime:
    enabled: bool
    available: bool
    reason: str
    config: dict
    _model_key: str = field(repr=False)
    _search_key: str = field(repr=False)
    _fingerprint: str = field(repr=False)

    def __repr__(self):
        return f'<FreeAIService available={self.available} purpose={self.config["purpose"]!r}>'

    def __getstate__(self):
        raise TypeError('后台服务对象不可持久化或导出；只保存 public_config。')


def get_service_runtime(purpose='public'):
    if purpose not in {'public', 'local'}:
        raise ServiceError('研究类型无效。', code='purpose_invalid')
    # A deliberately offline server never consults a cloud account, even
    # when an operator also has an active paid profile in Streamlit Secrets.
    from local_model import local_runtime
    local = local_runtime(purpose)
    if local is not None:
        return local
    from showcase_service import get_showcase_setup_status, get_showcase_runtime
    profile = _PUBLIC_FREE_V3
    if not profile and get_showcase_setup_status()['enabled']:
        # Explicit owner opt-in only. A paused/broken paid setup fails closed;
        # never silently re-route around its budget or expiry.
        return get_showcase_runtime(purpose)
    values = _secrets()
    enabled = values.get('enabled') is True
    model_key = _key(values.get('model_api_key'))
    search_key = _key(values.get('search_api_key'))
    # This dedicated free path must not become a workaround for hosted.py's paid
    # durable budgets. Admin must enforce hard stop/no overage at search vendor.
    search_ready = bool(search_key and values.get('search_no_overage_confirmed') is True)
    public_policy = values.get('public_data_collection', 'deny')
    data_policy = 'allow' if purpose == 'public' and public_policy == 'allow' else 'deny'
    paused = _GUARD.is_blocked()
    ready = enabled and bool(model_key) and (purpose == 'local' or search_ready or profile) and not paused
    can_search = ready and purpose == 'public' and search_ready
    reason = ('AI 服务暂未开放，请稍后再试。' if not enabled else
              '后台 AI 服务尚未配置，请联系管理员。' if not model_key else
              '免费服务已暂停，等待管理员核查上游费用异常。' if paused else
              '可分析已查到的官方原文，未开启通用搜索。' if profile and purpose == 'public' and not search_ready else
              '实时联网检索尚未接通；目前可以使用本地数据分析。' if purpose == 'public' and not search_ready else
              '后台已配置，将在开始后实际请求免费模型；免费额度或服务繁忙时可能不可用。')
    config = {
        'purpose': purpose, 'provider': 'OpenRouter', 'model': MODEL, 'endpoint': ENDPOINT,
        'free_only': True, 'authorized': ready, 'online': can_search,
        'search_authorized': can_search, 'native_tools': False,
        'data_collection': data_policy, 'max_model_calls': _cap(values, 'max_model_calls', 12, 12), 'max_tools': 8,
        'max_rounds': 1, 'timeout': 60, 'max_tokens': 3000,
        'estimated_request_usd': 0, 'max_cost_usd': 0,
        'max_search_calls': _cap(values, 'max_search_calls', 3, 3), 'verified': False,
        'daily_cost_usd': 0, 'max_catalog_calls': 3,
        'global_daily_limit': _cap(values, 'global_daily_limit', 40, 1000),
        'visitor_daily_limit': _cap(values, 'visitor_daily_limit', 20, 100),
        'global_minute_limit': _cap(values, 'global_minute_limit', 12, 20),
        'visitor_minute_limit': _cap(values, 'visitor_minute_limit', 12, 20),
    }
    if profile:
        config['public_free_v3'] = True
    # Purpose-independent identity binds in-flight requests to the current admin
    # setup. Hash and raw keys remain backend-only and never enter status output.
    fingerprint = hashlib.sha256(json.dumps({
        'enabled': enabled, 'model_key': model_key, 'search_key': search_key,
        'search_ready': search_ready, 'public_policy': public_policy, 'profile_v3': profile,
    }, sort_keys=True).encode()).hexdigest()
    return ServiceRuntime(enabled, ready, reason, config, model_key, search_key, fingerprint)


def inference_options(purpose):
    """Read capabilities without dispatching a request or returning the credentials."""
    try:
        runtime = get_service_runtime(purpose)
        return (runtime.available and runtime.config.get('authorized') is not False,
                bool(runtime.config.get('local_inference')))
    except ServiceError:
        return False, False


def get_service_status(purpose='public'):
    runtime = get_service_runtime(purpose)
    if runtime.config.get('local_inference'):
        return {'enabled': True, 'available': runtime.available, 'reason': runtime.reason,
                'public_config': dict(runtime.config), 'actual_provider_scope': '本机推理，不联网',
                'verification': '实际响应见本轮研究记录', 'rate_limit_scope': '单机持久账本，北京时间每日重置'}
    if runtime.config.get('showcase'):
        return {'enabled': True, 'available': runtime.available, 'reason': runtime.reason,
                'public_config': dict(runtime.config),
                'actual_provider_scope': '限时研究服务；实际响应型号以调用记录为准',
                'verification': '配置状态不代表已通过真实调用',
                'rate_limit_scope': '当前单实例预算账本；缺失或校验失败时停用'}
    return {'enabled': runtime.enabled, 'available': runtime.available,
            'reason': runtime.reason, 'public_config': dict(runtime.config),
            'actual_provider_scope': 'OpenRouter 当前可用且符合零价与数据策略的免费模型；实际型号以响应为准',
            'verification': '尚未通过真实请求验证', 'rate_limit_scope': '单机持久账本，北京时间每日重置'}


class _RateGuard:
    """Thread-safe abuse limits, not a durable or multi-instance billing ledger."""
    def __init__(self):
        self.lock = threading.Lock()
        self.day = None
        self.daily = Counter()
        self.requests = Counter()
        self.minute = deque()
        self.active = set()
        self.blocked = False

    def reserve(self, visitor, request, kind, cfg):
        timestamp = time.time()
        day = int((timestamp + 8 * 3600) // 86400)
        with self.lock:
            if self.blocked:
                raise ServiceError('免费服务已暂停，等待管理员核查上游费用异常。', code='free_cost_anomaly')
            if self.day != day:
                self.day = day
                self.daily.clear()
                self.requests.clear()
            while self.minute and self.minute[0][0] <= timestamp - 60:
                self.minute.popleft()
            global_min = len(self.minute)
            visitor_min = sum(v == visitor for _, v in self.minute)
            if (self.daily['all'] >= cfg['global_daily_limit'] or
                self.daily[visitor] >= cfg['visitor_daily_limit'] or
                global_min >= cfg['global_minute_limit'] or
                visitor_min >= cfg['visitor_minute_limit']):
                raise ServiceError('当前免费服务请求额度已用尽或请求过快，请稍后再试。', code='free_rate_limit')
            ceiling = {'model': cfg['max_model_calls'], 'search': cfg['max_search_calls'],
                       'catalog': 3}[kind]
            token = (visitor, request, kind)
            if self.requests[token] >= ceiling:
                raise ServiceError('本次研究的免费调用次数已用尽，请查看已有结果。', code='free_request_limit')
            # At most one outbound request per visitor and two globally.
            if visitor in self.active or len(self.active) >= 2:
                raise ServiceError('当前研究正在处理，请等待完成后再继续。', code='free_busy')
            self.active.add(visitor)
            self.daily['all'] += 1
            self.daily[visitor] += 1
            self.requests[token] += 1
            self.minute.append((timestamp, visitor))

    def release(self, visitor):
        with self.lock:
            self.active.discard(visitor)

    def circuit_break(self):
        with self.lock:
            self.blocked = True

    def is_blocked(self):
        with self.lock:
            return self.blocked


_GUARD = _RateGuard()
_MODEL_ROUTER = FreeModelRouter()


def _remaining(deadline):
    # Import lazily to keep task workers independent of model configuration.
    from research_tasks import remaining_request_seconds
    seconds = min(deadline - time.monotonic(), remaining_request_seconds())
    if seconds <= 0.05:
        raise ServiceError('本次模型等待时间已用尽，资料与问题已保留。', code='routing_timeout')
    return seconds


def _routing(attempts):
    return {'attempts': deepcopy(attempts),
            'switches': sum(a['requested_model'] != b['requested_model']
                            for a, b in zip(attempts, attempts[1:]))}


def _routing_error(error, attempts):
    diagnostics = dict(error.diagnostics)
    diagnostics['routing'] = _routing(attempts)
    return ServiceError(str(error), code=error.code, http_status=error.http_status,
                        diagnostics=diagnostics)


def _identifier(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 250:
        raise ServiceError('研究会话已失效，请重新进入。', code='session_invalid')
    return hashlib.sha256(value.encode()).hexdigest()


def _current(runtime):
    if _GUARD.is_blocked():
        raise ServiceError('免费服务已暂停，等待管理员核查上游费用异常。', code='free_cost_anomaly')
    current = get_service_runtime(runtime.config['purpose'])
    if not isinstance(current, ServiceRuntime) or not current.available or current._fingerprint != runtime._fingerprint:
        raise ServiceError('后台服务设置已更新或暂停，请重新开始。', code='service_changed')
    return current


def make_research_services(runtime, visitor_id, request_id, purpose='public'):
    from showcase_service import ShowcaseRuntime, make_showcase_services
    from local_model import LocalRuntime, LocalModel
    if isinstance(runtime, LocalRuntime):
        return LocalModel(runtime, _identifier(visitor_id), _identifier(request_id), purpose), None
    if isinstance(runtime, ShowcaseRuntime):
        return make_showcase_services(runtime, visitor_id, request_id, purpose)
    if not isinstance(runtime, ServiceRuntime) or purpose != runtime.config.get('purpose'):
        raise ServiceError('后台研究服务类型不匹配。', code='purpose_invalid')
    if not runtime.available:
        raise ServiceError(runtime.reason, code='service_unavailable')
    visitor, request = _identifier(visitor_id), _identifier(request_id)
    _current(runtime)

    def _model_transport(url, payload, key, timeout):
        deadline = time.monotonic() + min(float(timeout), CALL_SECONDS)
        _remaining(deadline)
        current = _current(runtime)
        cfg = current.config
        if url != ENDPOINT or key != current._model_key or payload.get('model') != MODEL:
            raise ServiceError('免费模型路由配置无效，未发送请求。', code='free_route_invalid')
        # Allowlist reconstruction removes alternate models, presets, transforms,
        # server plugins/web tools and any caller-supplied paid routing preference.
        messages = payload.get('messages')
        if not isinstance(messages, list) or not messages or len(json.dumps(messages, ensure_ascii=False)) > 100_000:
            raise ServiceError('研究内容为空或过长，请缩小问题范围。', code='input_limit')
        if any(not isinstance(m, dict) or not isinstance(m.get('content'), str)
               or m.get('role') not in {'system', 'user', 'assistant'} for m in messages):
            raise ServiceError('免费分析仅接受文本摘要。', code='input_invalid')
        # Some compatible models accept one initial system turn. These are all
        # server-authored instructions; user/material messages keep their roles.
        systems = [m['content'] for m in messages if m['role'] == 'system']
        if len(systems) > 1:
            messages = [{'role': 'system', 'content': '\n\n'.join(systems)}] + [
                m for m in messages if m['role'] != 'system']
        safe = {'model': MODEL, 'messages': [dict(role=m.get('role', 'user'), content=m['content']) for m in messages],
                'stream': False, 'max_tokens': min(_limit(payload, 'max_tokens', 3000, 3000), cfg['max_tokens']),
                # Dynamic free routes can include mandatory-reasoning models.
                # Request low effort instead of disabling it; exclude only
                # prevents returning reasoning, it does not lower token use.
                'reasoning': {'effort': 'low', 'exclude': True},
                'provider': {'allow_fallbacks': False, 'require_parameters': True,
                             'data_collection': cfg['data_collection'],
                             'max_price': {'prompt': 0, 'completion': 0, 'request': 0, 'image': 0}},
                'plugins': []}
        if payload.get('response_format') is not None:
            expected_format = research_response_format() if purpose == 'public' else report_response_format()
            if payload['response_format'] != expected_format:
                raise ServiceError('研究输出结构无效，未发送请求。', code='request_invalid')
            # Reconstruct the fixed strict contract, never relay arbitrary schemas.
            safe['response_format'] = expected_format
        def catalog_loader():
            _current(runtime)
            _remaining(deadline)
            _GUARD.reserve(visitor, request, 'catalog', cfg)
            progress = None
            try:
                seconds = min(CATALOG_TIMEOUT, _remaining(deadline))
                with metered_request('free', visitor, request, 'catalog', cfg):
                    progress = publish_request_progress('catalog', 'started')
                    result = fetch_catalog(seconds)
                publish_request_progress('catalog', 'completed', token=progress)
                return result
            except Exception:
                publish_request_progress('catalog', 'failed', token=progress)
                raise
            finally:
                _GUARD.release(visitor)

        # A byte-count upper bound is conservative for text tokenization. A
        # declared smaller context must never be treated as suitable by guess.
        required_context = len(json.dumps(safe['messages'], ensure_ascii=False).encode()) + safe['max_tokens'] + 1024
        check_model_limit('free', visitor, request, cfg)
        candidates = _MODEL_ROUTER.candidates(catalog_loader,
            required_context=required_context, output_tokens=safe['max_tokens'])
        if candidates == ():
            raise ServiceError('当前符合免费、资料长度和报告格式要求的模型暂不可用，请稍后再试。',
                               code='free_models_unavailable')
        # Only an unavailable catalog may degrade to the existing free route.
        # A valid catalog with no eligible model never bypasses its exclusions.
        candidates = candidates if candidates is not None else (MODEL,)
        attempts = []
        for selected in candidates:
            try:
                current = _current(runtime)
                cfg = current.config
                _remaining(deadline)
                _GUARD.reserve(visitor, request, 'model', cfg)
                try:
                    # A slow model cannot consume the whole logical-call budget.
                    # The transport closes its local connection on this deadline;
                    # an already accepted upstream generation may still continue.
                    seconds = min(ATTEMPT_SECONDS, cfg['timeout'], _remaining(deadline))
                    sent = deepcopy(safe)
                    sent['model'] = selected
                    if (sent.get('response_format') is not None
                            and _MODEL_ROUTER.supports_structured_outputs(selected) is False):
                        # The adapter's fixed envelope prompt and exact local
                        # validation are unchanged. Only the server chooses JSON
                        # mode when this verified free candidate lacks schemas;
                        # caller-supplied formats still fail validation above.
                        sent['response_format'] = {'type': 'json_object'}
                    reasoning = _MODEL_ROUTER.reasoning_config(selected)
                    if reasoning is None:
                        sent.pop('reasoning', None)
                    else:
                        sent['reasoning'] = reasoning
                    attempt = {'requested_model': selected, 'outcome': 'response'}
                    # Append only after the actual dispatch boundary, never for
                    # catalog calls, guard rejections, or cancelled backups.
                    progress = None
                    try:
                        with metered_request('free', visitor, request, 'model', cfg) as receipt:
                            seconds = min(seconds, _remaining(deadline))
                            attempts.append(attempt)
                            progress = publish_request_progress('model', 'started', requested_model=selected)
                            result = post_json(ENDPOINT, sent, current._model_key, seconds)
                            metadata = response_diagnostics(result, current._model_key)
                            usage = result.get('usage') if isinstance(result, dict) else None
                            receipt.update(diagnostics=metadata, actual_model=metadata.get('actual_model'),
                                           cost_usd=usage.get('cost') if isinstance(usage, dict) else None)
                            if not isinstance(result, dict):
                                raise ServiceError('服务未返回有效响应，请稍后再试。', code='response_invalid')
                    except ServiceError as error:
                        if error.code == 'free_cost_anomaly':
                            _GUARD.circuit_break()
                        attempt['outcome'] = error.code
                        if error.http_status is not None:
                            attempt['http_status'] = error.http_status
                        for field in ('actual_model', 'request_id'):
                            if error.diagnostics.get(field):
                                attempt[field] = error.diagnostics[field]
                        if 'cost' in error.diagnostics.get('usage', {}):
                            attempt['cost'] = error.diagnostics['usage']['cost']
                        publish_request_progress('model', 'failed', token=progress,
                            actual_model=error.diagnostics.get('actual_model'), http_status=error.http_status)
                        raise
                    publish_request_progress('model', 'completed', token=progress,
                                             actual_model=metadata.get('actual_model'))
                    for field in ('actual_model', 'request_id'):
                        if metadata.get(field):
                            attempt[field] = metadata[field]
                    if 'cost' in metadata.get('usage', {}):
                        attempt['cost'] = metadata['usage']['cost']
                    result = dict(result)
                    # Discard any upstream/caller routing claim; only our own
                    # transport is authoritative about physical HTTP attempts.
                    result['_routing'] = _routing(attempts)
                    try:
                        _remaining(deadline)
                    except ServiceError as error:
                        raise ServiceError(str(error), code=error.code,
                            diagnostics=response_diagnostics(result, current._model_key)) from None
                    choices = result.get('choices')
                    if (isinstance(choices, list) and choices and isinstance(choices[0], dict)
                            and choices[0].get('finish_reason') == 'stop'):
                        _MODEL_ROUTER.succeeded(selected)
                    return result
                finally:
                    _GUARD.release(visitor)
            except ServiceError as error:
                if can_switch(error) and selected != MODEL:
                    if error.code == 'model_unavailable':
                        _MODEL_ROUTER.failed(selected, seconds=CATALOG_TTL)
                    else:
                        _MODEL_ROUTER.failed(selected)
                    if selected != candidates[-1]:
                        # The next iteration rechecks cancellation, elapsed
                        # time, current Secrets and the unchanged abuse guard.
                        continue
                raise _routing_error(error, attempts) from None

    def model_transport(url, payload, key, timeout):
        try:
            return _model_transport(url, payload, key, timeout)
        except ServiceError as error:
            if 'routing' in error.diagnostics:
                raise
            raise _routing_error(error, []) from None

    def search_transport(url, payload, key, timeout):
        deadline = time.monotonic() + min(float(timeout), 30)
        _remaining(deadline)
        current = _current(runtime)
        if (purpose != 'public' or not current.config['search_authorized'] or
            url != 'https://api.tavily.com/search' or key != current._search_key):
            raise ServiceError('实时联网检索尚未授权或未接通。', code='search_unavailable')
        safe = {'query': payload.get('query', ''), 'search_depth': 'basic',
                'max_results': min(_limit(payload, 'max_results', 5, 5), 5),
                'include_answer': False, 'include_raw_content': False, 'include_usage': True,
                'auto_parameters': False}
        _GUARD.reserve(visitor, request, 'search', current.config)
        progress = None
        try:
            seconds = _remaining(deadline)
            with metered_request('free', visitor, request, 'search', current.config):
                seconds = min(seconds, _remaining(deadline))
                progress = publish_request_progress('search', 'started')
                result = post_json(url, safe, current._search_key, seconds)
            publish_request_progress('search', 'completed', token=progress)
            return result
        except Exception:
            publish_request_progress('search', 'failed', token=progress)
            raise
        finally:
            _GUARD.release(visitor)

    cfg = runtime.config
    model = ModelAdapter('OpenRouter', MODEL, runtime._model_key, endpoint=ENDPOINT,
                         native_tools=False, timeout=cfg['timeout'], max_tokens=cfg['max_tokens'],
                         transport=model_transport, structured_research=purpose == 'public',
                         structured_report=purpose == 'local')
    search = TavilySearch(runtime._search_key, transport=search_transport) if cfg['search_authorized'] else None
    return model, search


def site_chat(runtime, visitor_id, request_id, purpose, task, retry=False):
    """Use the same revocable, zero-cost limits as the cloud free model route."""
    import site_inference as site
    if not isinstance(runtime, ServiceRuntime) or purpose not in ('local', 'public'):
        raise ServiceError('站内服务未启用。', code='service_unavailable')
    current = _current(runtime)
    cfg = current.config
    if (cfg['purpose'] != purpose or not cfg.get('public_free_v3') or not cfg.get('free_only')
            or not cfg.get('authorized') or cfg.get('max_cost_usd') != 0):
        raise ServiceError('研究授权已更改。', code='service_changed')
    visitor, request = _identifier(visitor_id), _identifier(request_id)
    deadline = time.monotonic() + min(cfg['timeout'], 40)
    attempts = []
    progress = None
    _GUARD.reserve(visitor, request, 'model', cfg)
    try:
        try:
            _remaining(deadline)
            with metered_request('free', visitor, request, 'model', cfg) as receipt:
                seconds = _remaining(deadline)
                progress = publish_request_progress('model', 'started', requested_model=site.MODEL)
                attempt = dict(requested_model=site.MODEL, outcome='response', cost=0)
                attempts.append(attempt)
                receipt.update(cost_usd=0)
                result = site.infer(task, retry, seconds)
                receipt.update(actual_model=site.MODEL)
                attempt.update(actual_model=site.MODEL)
                result.update(routing=_routing(attempts))
                _remaining(deadline)
                _current(runtime)
            publish_request_progress('model', 'completed', token=progress, actual_model=site.MODEL)
            return result
        except ServiceError as error:
            if attempts:
                attempts[-1]['outcome'] = error.code
                publish_request_progress('model', 'failed', token=progress)
            raise _routing_error(error, attempts) from None
    finally:
        _GUARD.release(visitor)
