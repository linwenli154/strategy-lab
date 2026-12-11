"""Public catalog and process-local health for explicitly free JSON models.

No credentials, prompts, reports, or upstream error bodies are kept here. Model
capabilities are declarations, not live verification; the request still enforces
zero price, strict parameters and the application's data policy at the endpoint.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import json
import re
import threading
import time

from providers import ServiceError, safe_request

CATALOG_URL = 'https://openrouter.ai/api/v1/models?output_modalities=text&supported_parameters=response_format'
CATALOG_TIMEOUT = 5.0
CATALOG_TTL = 300.0
CATALOG_FAILURE_TTL = 30.0
MODEL_COOLDOWN = 60.0
MAX_ATTEMPTS = 5
CALL_SECONDS = 55.0
ATTEMPT_SECONDS = 18.0


class CatalogUnavailable(ValueError):
    """The public directory could not be verified; contains no upstream body."""


def fetch_catalog(timeout):
    """Fetch only the fixed public metadata endpoint, without an API key."""
    try:
        body, _, final_url = safe_request(CATALOG_URL, timeout=min(timeout, CATALOG_TIMEOUT),
                                         max_bytes=3_000_000)
    except ServiceError as error:
        if error.code in {'network_error', 'timeout', 'request_deadline_exceeded', 'upstream_unavailable', 'rate_limited',
                          'platform_rate_limited'}:
            raise CatalogUnavailable('Public catalog temporarily unavailable') from None
        raise ServiceError('无法核验免费模型目录，未发送模型请求。', code='catalog_invalid') from None
    if final_url != CATALOG_URL:
        raise ServiceError('免费模型目录来源发生变化，未发送模型请求。', code='catalog_invalid')
    try:
        data = json.loads(body)
        if not isinstance(data, dict) or not isinstance(data.get('data'), list):
            raise ValueError()
        return data
    except (ValueError, UnicodeDecodeError, TypeError):
        raise ServiceError('免费模型目录格式无效，未发送模型请求。', code='catalog_invalid') from None


def _zero(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return False
    text = str(value)
    if len(text) > 60:
        return False
    try:
        number = Decimal(text)
        return number.is_finite() and number == 0
    except (InvalidOperation, ValueError):
        return False


@dataclass(frozen=True)
class FreeModel:
    id: str
    context_length: int
    max_completion_tokens: int | None = None
    reasoning: bool = False
    structured_outputs: bool = False
    reasoning_policy: str = 'low'


def _reasoning_policy(row, parameters):
    info = row.get('reasoning')
    if 'reasoning' not in parameters:
        if isinstance(info, dict) and info.get('mandatory') is True:
            return None
        return 'omit'
    if not isinstance(info, dict):
        return 'low'  # Older catalogs do not declare mandatory reasoning.
    if info.get('mandatory') is False:
        return 'disabled'
    efforts = info.get('supported_efforts')
    if 'supported_efforts' in info and efforts is None:
        return 'minimal'  # Published null means all gateway effort values.
    if isinstance(efforts, list):
        if 'minimal' in efforts: return 'minimal'
        if 'low' in efforts: return 'low'
    if info.get('supports_max_tokens') is True:
        return 'budget'
    # Mandatory thinking with no published control exhausted the actual output
    # budget in live tests. It cannot be treated as a bounded interactive route.
    if info.get('mandatory') is True:
        return None
    return 'low'


def eligible_models(data):
    """Reject unknown prices or capabilities instead of guessing that free fits."""
    if not isinstance(data, dict) or not isinstance(data.get('data'), list):
        raise ServiceError('免费模型目录格式无效，未发送模型请求。', code='catalog_invalid')
    models, seen, duplicated = {}, set(), set()
    for row in data['data'][:5000]:
        if not isinstance(row, dict):
            continue
        name = row.get('id')
        if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.:+-]+:free', name):
            continue
        if name in seen:
            duplicated.add(name)
        seen.add(name)
        pricing = row.get('pricing')
        parameters = row.get('supported_parameters')
        architecture = row.get('architecture')
        inputs = architecture.get('input_modalities') if isinstance(architecture, dict) else None
        outputs = architecture.get('output_modalities') if isinstance(architecture, dict) else None
        endpoints = row.get('endpoints')
        if (not isinstance(pricing, dict) or not {'prompt', 'completion'} <= pricing.keys()
                or not all(_zero(price) for price in pricing.values())
                or not isinstance(parameters, list)
                or not {'response_format', 'max_tokens'} <= set(p for p in parameters if isinstance(p, str))
                or not isinstance(inputs, list) or 'text' not in inputs
                or not isinstance(outputs, list) or 'text' not in outputs
                or not isinstance(endpoints, list) or '/api/v1/chat/completions' not in endpoints):
            continue
        context = row.get('context_length')
        if type(context) is not int or not 1 <= context <= 100_000_000:
            continue
        top = row.get('top_provider')
        maximum = top.get('max_completion_tokens') if isinstance(top, dict) else None
        if maximum is not None and (type(maximum) is not int or maximum <= 0):
            continue
        policy = _reasoning_policy(row, parameters)
        if policy is None:
            continue
        models[name] = FreeModel(name, context, maximum, 'reasoning' in parameters,
                                 'structured_outputs' in parameters, policy)
    return tuple(model for name, model in models.items() if name not in duplicated)


class FreeModelRouter:
    """Short-lived catalog plus cooldown; never resets the request abuse guard."""

    def __init__(self, *, clock=time.monotonic):
        self.clock = clock
        self._lock = threading.Lock()
        self._models = None
        self._expires = 0.0
        self._refreshing = False
        self._cooldown = {}
        self._last_success = {}

    def candidates(self, loader, *, required_context, output_tokens):
        now = self.clock()
        with self._lock:
            refresh = now >= self._expires and not self._refreshing
            if refresh:
                self._refreshing = True
            elif now >= self._expires:
                # Another worker owns the bounded refresh. Do not reuse stale
                # pricing, bypass an unverified directory, or wait beyond this
                # call's own request deadline.
                raise ServiceError('免费模型目录正在更新，请稍后再试。', code='catalog_busy')
        if refresh:
            try:
                models = eligible_models(loader())
            except CatalogUnavailable:
                with self._lock:
                    self._models = None
                    self._expires = self.clock() + CATALOG_FAILURE_TTL
            else:
                with self._lock:
                    self._models = models
                    self._expires = self.clock() + CATALOG_TTL
            finally:
                with self._lock:
                    self._refreshing = False
        with self._lock:
            if self._models is None:
                return None  # Network/unverifiable directory: one free router call.
            now = self.clock()
            viable = [m for m in self._models if m.context_length >= required_context
                      and (m.max_completion_tokens is None or m.max_completion_tokens >= output_tokens)
                      and self._cooldown.get(m.id, 0) <= now]
            # Prefer a previously successful route, then declared context. No
            # invented quality ranking or hardcoded vendor/model preference.
            viable.sort(key=lambda m: (-self._last_success.get(m.id, -1), -m.context_length, m.id))
            return tuple(m.id for m in viable[:MAX_ATTEMPTS])

    def failed(self, name, *, seconds=MODEL_COOLDOWN):
        with self._lock:
            self._cooldown[name] = self.clock() + seconds
            self._last_success.pop(name, None)

    def supports_reasoning(self, name):
        with self._lock:
            for model in self._models or ():
                if model.id == name:
                    return model.reasoning
        return None

    def supports_structured_outputs(self, name):
        with self._lock:
            for model in self._models or ():
                if model.id == name:
                    return model.structured_outputs
        return None

    def reasoning_config(self, name):
        with self._lock:
            for model in self._models or ():
                if model.id != name: continue
                policy = model.reasoning_policy
                if policy == 'omit': return None
                if policy == 'disabled': return {'enabled': False, 'exclude': True}
                if policy == 'budget': return {'max_tokens': 256, 'exclude': True}
                return {'effort': policy, 'exclude': True}
        return {'effort': 'low', 'exclude': True}

    def succeeded(self, name):
        with self._lock:
            self._last_success[name] = self.clock()
            self._cooldown.pop(name, None)


def can_switch(error):
    """Account-level failures never become repeated model requests."""
    if error.code == 'rate_limited' and error.http_status in (None, 429):
        return error.diagnostics.get('limit_source') not in {
            'openrouter_free_tier_per_minute', 'openrouter_free_tier_per_day',
            'openrouter_free_tier_daily', 'openrouter_in_flight_budget',
            'openrouter_key_limit', 'openrouter_credits',
            'openrouter_account', 'account', 'account_quota'}
    return (error.code == 'request_deadline_exceeded'
            or (error.code == 'model_unavailable' and error.http_status == 404)
            or (error.code == 'upstream_unavailable' and error.http_status in (502, 503)))
