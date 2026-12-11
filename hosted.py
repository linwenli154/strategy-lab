"""Opt-in server-owned research credentials and external atomic budget guards.

No credentials are stored in projects, browser widgets, logs or exported records.
Only STRATEGY_HOSTED_CONFIG / st.secrets['STRATEGY_HOSTED'] are inspected.
The Redis ledger, not Streamlit Session State, owns shared spending reservations.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_CEILING
import hashlib
import hmac
import json
import os
import re
import time
from typing import Mapping
from urllib.parse import urlsplit
from uuid import uuid4
from zoneinfo import ZoneInfo

from providers import ServiceError, ModelAdapter, TavilySearch, post_json, public_url, safe_request


class HostedUnavailable(ServiceError):
    pass


DEFAULTS = {
    'enabled': False, 'owner_authorized': False,
    'provider_hard_limit_confirmed': False, 'redis_noeviction_confirmed': False,
    'provider': 'DeepSeek', 'model': '', 'endpoint': '', 'region': '', 'native_tools': False,
    'model_api_key': '', 'search_api_key': '', 'redis_rest_url': '',
    'redis_rest_token': '', 'signing_key': '', 'verification_record': '',
    'namespace': 'strategy-lab-hosted', 'timeout': 40, 'max_tokens': 3000,
    'max_input_bytes': 128000, 'research_budget_usd': .50,
    'max_tools': 12, 'max_rounds': 2, 'max_model_calls': 16,
    'daily_request_limit': 100, 'monthly_request_limit': 1000,
    'daily_budget_usd': 2, 'monthly_budget_usd': 20,
    'model_reserve_usd': .10, 'search_reserve_usd': .02,
    'visitor_requests_per_minute': 10, 'visitor_requests_per_day': 40,
    'max_concurrent_requests': 2, 'lease_seconds': 180,
    'verification_valid_hours': 24,
}
SECRETS = {'model_api_key', 'search_api_key', 'redis_rest_token', 'signing_key'}
_TRUE_FIELDS = {'enabled', 'owner_authorized', 'provider_hard_limit_confirmed',
                'redis_noeviction_confirmed', 'native_tools'}
_INT_LIMITS = {
    'timeout': (5, 120), 'max_tokens': (64, 8000),
    'daily_request_limit': (1, 100000), 'monthly_request_limit': (1, 1000000),
    'visitor_requests_per_minute': (1, 1000), 'visitor_requests_per_day': (1, 100000),
    'max_concurrent_requests': (1, 100), 'lease_seconds': (60, 3600),
    'verification_valid_hours': (1, 168),
    'max_input_bytes': (1000, 500000), 'max_tools': (1, 60),
    'max_rounds': (0, 8), 'max_model_calls': (1, 64),
}


def _read_config():
    raw = os.environ.get('STRATEGY_HOSTED_CONFIG')
    if raw is not None:
        try:
            value = json.loads(raw)
        except (ValueError, TypeError):
            raise HostedUnavailable('托管配置格式无效，已停止公共调用。') from None
    else:
        try:
            import streamlit as st
            value = st.secrets['STRATEGY_HOSTED']
        except (KeyError, FileNotFoundError):
            value = {}
        except Exception:
            # Missing/invalid secrets must not expose another namespace or exception body.
            value = {}
    if not isinstance(value, Mapping):
        raise HostedUnavailable('托管配置必须是服务端配置表。')
    return {key: value[key] for key in DEFAULTS if key in value}


def _config(config=None):
    raw = _read_config() if config is None else config
    if not isinstance(raw, Mapping):
        raise HostedUnavailable('托管配置格式无效。')
    cfg = {**DEFAULTS, **{k: raw[k] for k in DEFAULTS if k in raw}}
    for k in _TRUE_FIELDS:
        if type(cfg[k]) is not bool:
            raise HostedUnavailable('托管开关必须使用 true 或 false。')
    for k, (low, high) in _INT_LIMITS.items():
        if isinstance(cfg[k], bool) or not isinstance(cfg[k], int) or not low <= cfg[k] <= high:
            raise HostedUnavailable('托管请求限制配置无效：'+k)
    for k in ('daily_budget_usd', 'monthly_budget_usd', 'model_reserve_usd', 'search_reserve_usd', 'research_budget_usd'):
        _micros(cfg[k])
    if cfg['lease_seconds'] < cfg['timeout'] + 30:
        raise HostedUnavailable('并发租约须至少比请求超时多30秒。')
    for k in ('provider','model','endpoint','region','model_api_key','search_api_key','redis_rest_url',
              'redis_rest_token','signing_key','verification_record','namespace'):
        if not isinstance(cfg[k], str):
            raise HostedUnavailable('托管文本配置类型无效。')
        cfg[k] = cfg[k].strip()
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,60}', cfg['namespace']):
        raise HostedUnavailable('托管预算命名空间无效。')
    return cfg


def _micros(value):
    try:
        amount = Decimal(str(value))
        if not amount.is_finite() or amount <= 0 or amount > 10000:
            raise ValueError()
        return int((amount * 1000000).to_integral_value(rounding=ROUND_CEILING))
    except (ValueError, InvalidOperation, TypeError):
        raise HostedUnavailable('托管费用预留和预算必须为正的有限美元金额。') from None


def _required(cfg, *, require_enabled=True):
    if require_enabled and not cfg['enabled']:
        raise HostedUnavailable('平台标准研究未开放，可使用快速体验或连接个人模型。')
    if not cfg['owner_authorized']:
        raise HostedUnavailable('维护者尚未授权托管凭据和预算，标准研究未开放。')
    if not cfg['provider_hard_limit_confirmed']:
        raise HostedUnavailable('尚未确认服务商硬额度限制，标准研究未开放。')
    if not cfg['redis_noeviction_confirmed']:
        raise HostedUnavailable('尚未确认外部预算库持久化且不会淘汰预算记录，标准研究未开放。')
    if not cfg['model'] or not cfg['model_api_key'] or not cfg['search_api_key']:
        raise HostedUnavailable('托管模型或联网服务尚未配置，标准研究未开放。')
    if not cfg['redis_rest_url'] or not cfg['redis_rest_token']:
        raise HostedUnavailable('可靠的全局预算服务尚未配置，标准研究未开放。')
    if len(cfg['signing_key']) < 32:
        raise HostedUnavailable('服务端验证签名密钥未配置，标准研究未开放。')
    parts = urlsplit(cfg['redis_rest_url'])
    public_url(cfg['redis_rest_url'], resolve=False)
    if parts.query or parts.fragment or parts.path not in ('', '/'):
        raise HostedUnavailable('预算服务必须使用无查询参数的 HTTPS REST 根地址。')


def _fingerprint(cfg):
    # Never publish this canonical form: it includes secret values before hashing.
    relevant = {k: v for k, v in cfg.items() if k not in {'enabled','verification_record','signing_key'}}
    return hashlib.sha256(json.dumps(relevant, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _sign_record(cfg, ledger, now=None):
    issued = int(time.time() if now is None else now)
    record = {'v': 1, 'fingerprint': _fingerprint(cfg), 'issued': issued,
              'expires': issued + cfg['verification_valid_hours'] * 3600,
              'ledger': ledger, 'checks': ['model_response','tool_action','search_response']}
    encoded = base64.urlsafe_b64encode(json.dumps(record, sort_keys=True, separators=(',', ':')).encode()).decode().rstrip('=')
    return encoded + '.' + hmac.new(cfg['signing_key'].encode(), encoded.encode(), hashlib.sha256).hexdigest()


def _verified_record(cfg, now=None):
    try:
        encoded, signature = cfg['verification_record'].split('.')
        expected = hmac.new(cfg['signing_key'].encode(), encoded.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            raise ValueError()
        record = json.loads(base64.urlsafe_b64decode(encoded + '=' * (-len(encoded) % 4)))
        clock = int(time.time() if now is None else now)
        if (record.get('v') != 1 or record.get('fingerprint') != _fingerprint(cfg)
                or not isinstance(record.get('ledger'), str) or len(record['ledger']) != 32
                or record.get('checks') != ['model_response','tool_action','search_response']
                or not record['issued'] <= clock < record['expires']
                or record['expires'] - record['issued'] > cfg['verification_valid_hours'] * 3600):
            raise ValueError()
        return record
    except Exception:
        raise HostedUnavailable('托管模型和搜索尚无有效实测记录，或配置已改变；需维护者重新验证。') from None


class RedisRest:
    def __init__(self, url, token, transport=None):
        self._url, self._token = url.rstrip('/'), token
        self._transport = transport or safe_request

    def __repr__(self):
        return '<RedisRest credentials=hidden>'

    def command(self, *args):
        try:
            body, _, _ = self._transport(self._url, data=json.dumps(list(args)).encode(),
                headers={'Authorization': 'Bearer '+self._token, 'Content-Type': 'application/json'},
                timeout=10, max_bytes=64000)
            result = json.loads(body)
            if not isinstance(result, dict) or 'error' in result or 'result' not in result:
                raise ValueError()
            return result['result']
        except Exception:
            raise HostedUnavailable('全局预算服务不可用，已停止托管请求；当前成果保留。') from None


# One EVAL performs conditional checks and all reservations. A REST pipeline is NOT atomic.
# All keys share a Redis hash tag; no credential, question, raw IP or uploaded data is stored.
RESERVE_LUA = r'''
local ledger = redis.call('GET', KEYS[7])
if ledger ~= ARGV[1] then return {0, 'ledger'} end
if redis.call('EXISTS', KEYS[6]) == 1 then return {0, 'duplicate'} end
local expected = {'hash','hash','zset','string','zset','string','string'}
for i=1,7 do
  local t = redis.call('TYPE', KEYS[i])['ok']
  if t ~= 'none' and t ~= expected[i] then return {0, 'backend'} end
end
local now = tonumber(redis.call('TIME')[1])
if now < tonumber(ARGV[2]) or now >= tonumber(ARGV[3]) then return {0, 'clock'} end
redis.call('ZREMRANGEBYSCORE', KEYS[3], '-inf', now-60)
redis.call('ZREMRANGEBYSCORE', KEYS[5], '-inf', now)
local day_n = tonumber(redis.call('HGET', KEYS[1], 'requests') or '0')
local month_n = tonumber(redis.call('HGET', KEYS[2], 'requests') or '0')
local day_c = tonumber(redis.call('HGET', KEYS[1], 'cost') or '0')
local month_c = tonumber(redis.call('HGET', KEYS[2], 'cost') or '0')
local visitor_n = tonumber(redis.call('GET', KEYS[4]) or '0')
local cost = tonumber(ARGV[8])
if not day_n or not month_n or not day_c or not month_c or not visitor_n then return {0,'backend'} end
if day_n+1 > tonumber(ARGV[4]) or month_n+1 > tonumber(ARGV[5]) then return {0,'requests'} end
if day_c+cost > tonumber(ARGV[6]) or month_c+cost > tonumber(ARGV[7]) then return {0,'cost'} end
if redis.call('ZCARD', KEYS[3]) >= tonumber(ARGV[9]) or visitor_n >= tonumber(ARGV[10]) then return {0,'visitor'} end
if redis.call('ZCARD', KEYS[5]) >= tonumber(ARGV[11]) then return {0,'concurrency'} end
redis.call('HINCRBY', KEYS[1], 'requests', 1)
redis.call('HINCRBY', KEYS[1], 'cost', cost)
redis.call('HINCRBY', KEYS[2], 'requests', 1)
redis.call('HINCRBY', KEYS[2], 'cost', cost)
redis.call('EXPIREAT', KEYS[1], tonumber(ARGV[3])+172800)
redis.call('EXPIREAT', KEYS[2], tonumber(ARGV[12])+2678400)
redis.call('INCR', KEYS[4])
redis.call('EXPIREAT', KEYS[4], tonumber(ARGV[3])+172800)
redis.call('ZADD', KEYS[3], now, ARGV[14])
redis.call('EXPIRE', KEYS[3], 120)
redis.call('ZADD', KEYS[5], now+tonumber(ARGV[13]), ARGV[14])
redis.call('EXPIRE', KEYS[5], tonumber(ARGV[13])+60)
redis.call('SET', KEYS[6], 'reserved', 'EX', 3024000)
return {1,'ok'}
'''

STATUS_LUA = r'''
if redis.call('GET', KEYS[3]) ~= ARGV[1] then return {0,'ledger'} end
local now = tonumber(redis.call('TIME')[1])
if now < tonumber(ARGV[2]) or now >= tonumber(ARGV[3]) then return {0,'clock'} end
local dn = tonumber(redis.call('HGET', KEYS[1], 'requests') or '0')
local mn = tonumber(redis.call('HGET', KEYS[2], 'requests') or '0')
local dc = tonumber(redis.call('HGET', KEYS[1], 'cost') or '0')
local mc = tonumber(redis.call('HGET', KEYS[2], 'cost') or '0')
if not dn or not mn or not dc or not mc or dn<0 or mn<0 or dc<0 or mc<0 then return {0,'backend'} end
local dr = math.max(0,tonumber(ARGV[4])-dn)
local mr = math.max(0,tonumber(ARGV[5])-mn)
local dcr = math.max(0,tonumber(ARGV[6])-dc)
local mcr = math.max(0,tonumber(ARGV[7])-mc)
local ok = 1
local reason = 'ok'
if dr<1 or mr<1 then ok=0 reason='requests'
elseif dcr<tonumber(ARGV[8]) or mcr<tonumber(ARGV[8]) then ok=0 reason='cost' end
return {ok,reason,dr,mr,dcr,mcr}
'''

_BUDGET_ERRORS = {
    'ledger': '全局预算记录未初始化或已丢失，已停止托管调用。',
    'duplicate': '这个请求已经受理；不会再次扣减或重复调用，请查看现有进度。',
    'requests': '平台今日或本月请求额度已用完，可使用快速体验或个人模型。',
    'cost': '平台今日或本月费用预留额度已用完，可使用快速体验或个人模型。',
    'visitor': '当前访问者请求过于频繁或今日额度已用完，请稍后再试。',
    'concurrency': '平台正在处理其他研究，请稍后继续。',
    'clock': '预算服务时钟窗口不一致，已停止请求，请稍后重试。',
    'backend': '全局预算记录异常，已停止托管调用。',
}


class GlobalBudget:
    def __init__(self, cfg, backend=None, ledger=''):
        self._cfg = cfg
        self.backend = backend or RedisRest(cfg['redis_rest_url'], cfg['redis_rest_token'])
        self.prefix = '{'+cfg['namespace']+'}:'
        self.ledger = ledger

    def initialize_for_owner(self):
        # Only the explicit owner validator may initialize; never reset existing counters.
        self.backend.command('SET', self.prefix+'ledger', uuid4().hex, 'NX')
        ledger = self.backend.command('GET', self.prefix+'ledger')
        if not isinstance(ledger, str) or not re.fullmatch('[a-f0-9]{32}', ledger):
            raise HostedUnavailable(_BUDGET_ERRORS['ledger'])
        self.ledger = ledger
        return ledger

    def health(self):
        if self.backend.command('GET', self.prefix+'ledger') != self.ledger:
            raise HostedUnavailable(_BUDGET_ERRORS['ledger'])

    def snapshot(self):
        """Advisory read-only snapshot; reserve() still enforces the atomic decision."""
        c = self._cfg
        day = datetime.now(ZoneInfo('Asia/Shanghai')).replace(hour=0, minute=0, second=0, microsecond=0)
        keys = [self.prefix+'day:'+day.strftime('%Y%m%d'), self.prefix+'month:'+day.strftime('%Y%m'), self.prefix+'ledger']
        args = [self.ledger, int(day.timestamp()), int((day+timedelta(days=1)).timestamp()),
                c['daily_request_limit'], c['monthly_request_limit'], _micros(c['daily_budget_usd']),
                _micros(c['monthly_budget_usd']), _micros(c['model_reserve_usd'])]
        try:
            result = self.backend.command('EVAL', STATUS_LUA, len(keys), *keys, *args)
            if not isinstance(result, list) or len(result) != 6:
                raise ValueError()
            return {'available': result[0] == 1, 'reason_code': result[1], 'timezone': 'Asia/Shanghai',
                    'remaining_requests_today': int(result[2]), 'remaining_requests_month': int(result[3]),
                    'remaining_reserved_usd_today': int(result[4])/1000000,
                    'remaining_reserved_usd_month': int(result[5])/1000000}
        except Exception:
            raise HostedUnavailable('全局预算状态不可读取，标准研究暂未开放。') from None

    def reserve(self, visitor_id, request_id, kind):
        if kind not in ('model', 'search') or not visitor_id or not request_id:
            raise HostedUnavailable('托管请求缺少稳定的访客或请求标识。')
        if not isinstance(visitor_id, str) or not isinstance(request_id, str) or max(len(visitor_id), len(request_id)) > 500:
            raise HostedUnavailable('托管请求标识无效。')
        # Keep visitor and request IDs private, stable across reruns and non-reversible in Redis.
        visitor = hmac.new(self._cfg['signing_key'].encode(), visitor_id.encode(), hashlib.sha256).hexdigest()
        request = hashlib.sha256((kind+':'+request_id).encode()).hexdigest()
        now = datetime.now(ZoneInfo('Asia/Shanghai'))
        day = now.replace(hour=0, minute=0, second=0, microsecond=0)
        month = day.replace(day=1)
        month_end = (month.replace(day=28)+timedelta(days=4)).replace(day=1)
        keys = [self.prefix+'day:'+day.strftime('%Y%m%d'), self.prefix+'month:'+month.strftime('%Y%m'),
                self.prefix+'rate:'+visitor, self.prefix+'visitor:'+day.strftime('%Y%m%d')+':'+visitor,
                self.prefix+'leases', self.prefix+'request:'+request, self.prefix+'ledger']
        c = self._cfg
        args = [self.ledger, int(day.timestamp()), int((day+timedelta(days=1)).timestamp()),
                c['daily_request_limit'], c['monthly_request_limit'], _micros(c['daily_budget_usd']),
                _micros(c['monthly_budget_usd']), _micros(c[kind+'_reserve_usd']),
                c['visitor_requests_per_minute'], c['visitor_requests_per_day'], c['max_concurrent_requests'],
                int(month_end.timestamp()), c['lease_seconds'], request]
        try:
            result = self.backend.command('EVAL', RESERVE_LUA, len(keys), *keys, *args)
            if not isinstance(result, list) or len(result) != 2 or result[0] != 1:
                code = result[1] if isinstance(result, list) and len(result) > 1 else 'backend'
                raise HostedUnavailable(_BUDGET_ERRORS.get(code, _BUDGET_ERRORS['backend']))
        except HostedUnavailable:
            raise
        except Exception:
            raise HostedUnavailable('全局预算服务不可用，未发起模型或搜索请求。') from None
        return request

    def release(self, lease):
        # Never refund reservations: a failed network call may already have incurred charges.
        try:
            self.backend.command('ZREM', self.prefix+'leases', lease)
        except Exception:
            # The lease expires independently; retaining it is conservative.
            pass


@dataclass(repr=False)
class HostedRuntime:
    _cfg: dict = field(repr=False)
    budget: GlobalBudget = field(repr=False)

    def __repr__(self):
        return '<HostedRuntime server_credentials=hidden>'

    @property
    def config(self):
        c = self._cfg
        return {'provider': c['provider'], 'model': c['model'], 'endpoint': c['endpoint'], 'region': c['region'],
                'native_tools': c['native_tools'], 'timeout': c['timeout'], 'max_tokens': c['max_tokens'],
                'online': True, 'authorized': True, 'search_authorized': True, 'hosted': True,
                'max_cost_usd': min(float(c['research_budget_usd']),float(c['daily_budget_usd']),float(c['monthly_budget_usd'])),
                'estimated_request_usd': max(float(c['model_reserve_usd']),float(c['search_reserve_usd'])),
                'max_tools': c['max_tools'], 'max_rounds': c['max_rounds'], 'max_model_calls': c['max_model_calls'],
                'max_input_bytes': c['max_input_bytes']}

    def transport(self, kind, visitor_id, request_id, downstream=None, expected_endpoint=None):
        target = downstream or post_json
        def guarded(url, payload, key, timeout):
            if url != expected_endpoint or not isinstance(payload, dict):
                raise HostedUnavailable('托管请求目标或格式与已验证配置不一致。')
            expected_key = self._cfg['model_api_key' if kind == 'model' else 'search_api_key']
            if not hmac.compare_digest(str(key), expected_key):
                raise HostedUnavailable('托管凭据与已验证服务不一致。')
            try:
                payload = json.loads(json.dumps(payload, ensure_ascii=False))
            except Exception:
                raise HostedUnavailable('托管请求内容格式无效。') from None
            if kind == 'model':
                if payload.get('model') != self._cfg['model']:
                    raise HostedUnavailable('托管请求模型与已验证配置不一致。')
                cap = self._cfg['max_tokens']
                payload['stream'] = False
                limits = [k for k in ('max_tokens','max_completion_tokens') if k in payload]
                if not limits:
                    payload['max_tokens'] = cap
                for k in limits:
                    if type(payload[k]) is not int or payload[k] < 1:
                        raise HostedUnavailable('托管模型输出上限无效。')
                    payload[k] = min(payload[k], cap)
                for k in ('thinking','reasoning'):
                    if isinstance(payload.get(k), dict):
                        for n in ('budget_tokens','max_tokens'):
                            if n in payload[k]:
                                if type(payload[k][n]) is not int or payload[k][n] < 1:
                                    raise HostedUnavailable('托管模型推理上限无效。')
                                payload[k][n] = min(payload[k][n], cap)
            else:
                # The hosted allowance is for basic search, not an implicit paid upgrade.
                payload['search_depth'] = 'basic'
                payload['include_answer'] = False
                payload['include_raw_content'] = False
                if type(payload.get('max_results', 5)) is not int:
                    raise HostedUnavailable('托管搜索返回数量无效。')
                payload['max_results'] = max(1,min(payload.get('max_results',5),8))
            if len(json.dumps(payload, ensure_ascii=False).encode()) > self._cfg['max_input_bytes']:
                raise HostedUnavailable('本次资料超过平台单次输入上限，请缩小问题或使用个人模型。')
            # One request ID permits one HTTP request, even on a reused adapter object.
            # An explicitly new action/probe must obtain its own stable request ID.
            lease = self.budget.reserve(visitor_id, request_id, kind)
            try:
                return target(url, payload, key, min(timeout, self._cfg['timeout']))
            finally:
                self.budget.release(lease)
        return guarded


def get_hosted_runtime(config=None, *, backend=None):
    """Return a fresh server-only runtime. Never put this object in session state."""
    cfg = _config(config)
    _required(cfg)
    record = _verified_record(cfg)
    budget = GlobalBudget(cfg, backend=backend, ledger=record['ledger'])
    budget.health()
    return HostedRuntime(cfg, budget)


def hosted_status(config=None, *, backend=None):
    """Only this sanitized result may be rendered in the browser."""
    try:
        runtime = get_hosted_runtime(config, backend=backend)
        c = runtime._cfg
        record = _verified_record(c)
        remaining = runtime.budget.snapshot()
        available = remaining['available']
        return {'available': available, 'status': '已连接' if available else '体验额度已用完',
                'reason': '平台模型与搜索已实测；每次请求受全局额度保护。' if available else _BUDGET_ERRORS.get(remaining['reason_code'], _BUDGET_ERRORS['backend']),
                'provider': c['provider'], 'model': c['model'], 'search_connected': True,
                'endpoint': runtime.config.get('endpoint',''), 'region': runtime.config.get('region',''),
                'verified_at': datetime.fromtimestamp(record['issued'],ZoneInfo('Asia/Shanghai')).isoformat(),
                'verification_expires_at': datetime.fromtimestamp(record['expires'],ZoneInfo('Asia/Shanghai')).isoformat(),
                'remaining': remaining,
                'limits': {k: c[k] for k in ('daily_request_limit','monthly_request_limit','daily_budget_usd',
                         'monthly_budget_usd','visitor_requests_per_minute','visitor_requests_per_day','max_tokens',
                         'max_input_bytes','research_budget_usd','max_tools','max_rounds','max_model_calls')}}
    except HostedUnavailable as exc:
        return {'available': False, 'status': '未开放', 'reason': str(exc), 'search_connected': False}
    except Exception:
        return {'available': False, 'status': '未开放', 'reason': '平台服务尚未就绪，当前可使用本地体验。', 'search_connected': False}


def guarded_model(runtime, visitor_id, request_id, *, transport=None):
    c = runtime._cfg
    model = ModelAdapter(c['provider'], c['model'], c['model_api_key'], endpoint=c['endpoint'],
        native_tools=c['native_tools'], timeout=c['timeout'], max_tokens=c['max_tokens'], region=c['region'])
    model.transport = runtime.transport('model', visitor_id, request_id, transport, model.endpoint)
    return model


def guarded_search(runtime, visitor_id, request_id, *, transport=None):
    c = runtime._cfg
    return TavilySearch(c['search_api_key'], timeout=c['timeout'],
        transport=runtime.transport('search', visitor_id, request_id, transport, 'https://api.tavily.com/search'))


def verify_hosted_services(config=None, *, authorize=False, backend=None, model_transport=None, search_transport=None):
    """Owner-only explicit paid probes. No automatic retries or enabled flag changes.

    Returns only a signed receipt. Config/credential/limit changes invalidate it.
    model_transport/search_transport injection is exclusively for offline tests.
    """
    if authorize is not True:
        raise HostedUnavailable('维护者须明确授权本次模型、工具能力与搜索测试费用。')
    cfg = _config(config)
    _required(cfg, require_enabled=False)
    budget = GlobalBudget(cfg, backend=backend)
    ledger = budget.initialize_for_owner()
    runtime = HostedRuntime(cfg, budget)
    nonce = 'owner-verification:'+uuid4().hex
    model = guarded_model(runtime, 'owner-verification', nonce+':connection', transport=model_transport)
    model.test_connection()
    tool = {'type':'function','function':{'name':'plan','description':'Confirm tool capability.',
            'parameters':{'type':'object','properties':{'ok':{'type':'boolean'}},'required':['ok'],'additionalProperties':False}}}
    model = guarded_model(runtime, 'owner-verification', nonce+':tools', transport=model_transport)
    response = model.decide([{'role':'user','content':'请调用 plan 工具，arguments 为 {"ok":true}。若没有工具接口，只返回 JSON：{"action":"plan","arguments":{"ok":true}}。'}], [tool])
    if response.get('action') != 'plan' or response.get('arguments', {}).get('ok') is not True:
        raise HostedUnavailable('托管模型未通过结构化动作测试，未签发验证记录。')
    search = guarded_search(runtime, 'owner-verification', nonce, transport=search_transport)
    result = search.search('Streamlit official documentation', max_results=1)
    if not isinstance(result.get('results'), list) or not result['results']:
        raise HostedUnavailable('搜索服务未返回可用公开来源，未签发验证记录。')
    return {'verification_record': _sign_record(cfg, ledger), 'status': '已验证',
            'checks': ['model_response','tool_action','search_response'],
            'note': '仅验证本次连接与动作格式，不代表真实企业研究端到端验收完成。'}


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description='Owner-only hosted connection validation; credentials remain server-side.')
    parser.add_argument('command', nargs='?', choices=['verify'])
    parser.add_argument('--verify', action='store_true')
    parser.add_argument('--authorize-paid-probes', '--authorize', dest='authorize_paid_probes', action='store_true')
    args = parser.parse_args(argv)
    if not args.verify and args.command != 'verify':
        parser.error('Use --verify for the explicit owner validation.')
    try:
        result = verify_hosted_services(authorize=args.authorize_paid_probes)
    except ServiceError as exc:
        parser.exit(1, str(exc)+'\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
