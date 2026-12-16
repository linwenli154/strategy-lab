"""Opt-in, expiring paid showcase for ONE Streamlit instance.

No database is ever created by public readiness checks or requests. An explicit
maintenance action may initialize it while the service is disabled. SQLite
survives ordinary process restarts; loss, corruption and mismatched settings
stop requests. It is not a distributed ledger, a backup service, or protection
against restoring an entire previously valid database snapshot. Never copy this
ledger to another active instance. Exclude .strategy_runtime from releases.

All tests use synthetic responses. Configuration readiness is not live proof.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3
import time
import uuid

from providers import (ModelAdapter, ServiceError, TavilySearch, post_json,
                       safe_request, response_diagnostics,
                       research_response_format, report_response_format)
from research_tasks import remaining_request_seconds, publish_request_progress
from free_model_router import can_switch
from usage_ledger import UsageLedger

NAMESPACE = 'STRATEGY_SHOWCASE_AI'
ENDPOINT = 'https://openrouter.ai/api/v1/chat/completions'
KEY_URL = 'https://openrouter.ai/api/v1/key'
CATALOG_URL = 'https://openrouter.ai/api/v1/models?output_modalities=text&supported_parameters=response_format'
LEDGER_DIR = Path(__file__).resolve().parent / '.strategy_runtime' / 'showcase'
LATEST_EXPIRY = datetime(2026, 12, 12, 15, 59, 59, tzinfo=timezone.utc)
RESERVE_MICROS = 50_000
TOTAL_REQUESTS = 40
PER_RUN_REQUESTS = 12
RESERVE_USD = RESERVE_MICROS / 1_000_000
USAGE_SCOPE = 'showcase'
MAX_INPUT_BYTES = 60_000
MAX_TOKENS = 2000
MODELS = (
    ('openai/gpt-4.1-mini', 'openai', Decimal('0.40'), Decimal('1.60')),
    ('qwen/qwen3.5-flash-02-23', 'alibaba', Decimal('0.065'), Decimal('0.26')),
)


def _read_namespace(name):
    try:
        import streamlit as st
        return dict(st.secrets.get(name, {}))
    except Exception:
        return {}


def _secrets():
    return _read_namespace(NAMESPACE)


def _free_secrets():
    return _read_namespace('STRATEGY_FREE_AI')


def _error(code, message='限时研究服务暂不可用，已有资料保留，请联系管理员。'):
    return ServiceError(message, code=code)


def _clean_key(value):
    return value.strip() if isinstance(value, str) else ''


def _expiry(value):
    if not isinstance(value, str):
        raise _error('showcase_config_invalid')
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if parsed.tzinfo is None or parsed > LATEST_EXPIRY:
            raise ValueError()
        return parsed.astimezone(timezone.utc)
    except (ValueError, TypeError):
        raise _error('showcase_config_invalid') from None


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def _usage(*, create=False):
    # One calendar-day allowance across rotations, purposes and event IDs.
    # The dot in the filename cannot occur in a configured ledger_id.
    return UsageLedger(LEDGER_DIR / 'daily.usage.sqlite3',
                       clock=lambda: datetime.now(timezone.utc).timestamp(), create=create)


def _limits(values):
    # Optional settings can only tighten the fixed event and per-run ceilings.
    limits = dict(global_daily_limit=TOTAL_REQUESTS, visitor_daily_limit=20,
                  max_model_calls=PER_RUN_REQUESTS, max_search_calls=3,
                  daily_cost_usd=TOTAL_REQUESTS * RESERVE_MICROS / 1_000_000,
                  max_cost_usd=PER_RUN_REQUESTS * RESERVE_MICROS / 1_000_000)
    for key, ceiling in limits.items():
        value = values.get(key, ceiling)
        allowed = (int, float) if key.endswith('_usd') else (int,)
        if type(value) not in allowed or not 0 <= value <= ceiling:
            raise _error('showcase_config_invalid')
        limits[key] = value
    return limits


def _settings():
    values, free = _secrets(), _free_secrets()
    key = _clean_key(values.get('model_api_key'))
    if values.get('use_existing_model_key') is True:
        key = _clean_key(free.get('model_api_key'))
    search_key = _clean_key(free.get('search_api_key'))
    ledger_id = values.get('ledger_id')
    if not isinstance(ledger_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{8,80}', ledger_id):
        raise _error('showcase_config_invalid')
    expiry = _expiry(values.get('expires_at'))
    if any(values.get(k) is not True for k in (
            'owner_authorized', 'provider_limit_confirmed', 'single_instance_confirmed')) or not key:
        raise _error('showcase_not_authorized')
    binding = hashlib.sha256(_json({'ledger': ledger_id, 'key': key,
        'expiry': expiry.isoformat(), 'version': 1}).encode()).hexdigest()
    return {'values': values, 'key': key, 'search_key': search_key, 'limits': _limits(values),
            'search_ready': bool(search_key and free.get('search_no_overage_confirmed') is True),
            'expiry': expiry, 'ledger_id': ledger_id, 'binding': binding}


class ShowcaseLedger:
    """Signed append-only reservations, atomically committed before each send.

    Budget reservations never expire or refund. An interrupted active lease
    blocks future requests instead of guessing that an upstream call stopped.
    """
    def __init__(self, settings):
        self.ledger_id = settings['ledger_id']
        self.binding = settings['binding']
        self.path = LEDGER_DIR / (self.ledger_id + '.sqlite3')
        self.signing_key = hmac.new(settings['key'].encode(),
            ('StrategyLab/showcase/v1/' + self.binding).encode(), hashlib.sha256).digest()

    def _sign(self, value):
        return hmac.new(self.signing_key, _json(value).encode(), hashlib.sha256).hexdigest()

    def _connect(self):
        # mode=rw is essential: sqlite3.connect(path) would silently recreate it.
        if (self.path.is_symlink() or LEDGER_DIR.is_symlink() or LEDGER_DIR.parent.is_symlink()
                or not self.path.is_file()):
            raise _error('showcase_ledger_missing')
        try:
            db = sqlite3.connect(self.path.as_uri() + '?mode=rw', uri=True, timeout=1,
                                 isolation_level=None)
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA busy_timeout=1000')
            db.execute('PRAGMA synchronous=FULL')
            return db
        except sqlite3.Error:
            raise _error('showcase_ledger_invalid') from None

    def _read(self, db):
        rows = db.execute('SELECT * FROM state').fetchall()
        if len(rows) != 1:
            raise _error('showcase_ledger_invalid')
        state = dict(rows[0]); seal = state.pop('seal')
        if (state['id'] != 1 or state['ledger_id'] != self.ledger_id or state['binding'] != self.binding
                or not hmac.compare_digest(str(seal), self._sign(state))):
            raise _error('showcase_ledger_invalid')
        entries = [dict(r) for r in db.execute('SELECT * FROM reservations ORDER BY seq')]
        previous = self._sign({'genesis': self.binding})
        for index, row in enumerate(entries, 1):
            signature = row.pop('seal')
            if (row['seq'] != index or row['reserve'] != RESERVE_MICROS or row['previous'] != previous
                    or not hmac.compare_digest(str(signature), self._sign(row))):
                raise _error('showcase_ledger_invalid')
            previous = signature
        if (state['count'] != len(entries) or state['total'] != len(entries) * RESERVE_MICROS
                or state['count'] > TOTAL_REQUESTS or state['head'] != previous
                or state['blocked'] not in (0, 1)
                or (state['active'] and not any(r['token'] == state['active'] for r in entries))):
            raise _error('showcase_ledger_invalid')
        return state, entries

    def _write(self, db, state):
        db.execute('UPDATE state SET count=?,total=?,head=?,active=?,blocked=?,seal=? WHERE id=1',
            (state['count'], state['total'], state['head'], state['active'], state['blocked'], self._sign(state)))

    def snapshot(self):
        db = None
        try:
            db = self._connect()
            state, _ = self._read(db)
            return {'requests': state['count'], 'reserved_usd': state['total'] / 1_000_000,
                    'active': bool(state['active']), 'blocked': bool(state['blocked'])}
        except ServiceError:
            raise
        except (sqlite3.Error, KeyError, TypeError, ValueError):
            raise _error('showcase_ledger_invalid') from None
        finally:
            if db is not None: db.close()

    def reserve(self, visitor, run, model, *, usage=None, cfg=None):
        db = self._connect()
        try:
            db.execute('BEGIN IMMEDIATE')
            state, entries = self._read(db)
            if state['blocked']:
                raise _error('showcase_cost_anomaly')
            if state['active']:
                raise _error('showcase_busy', '已有研究请求正在处理或等待管理员核对，请稍后再试。')
            if state['count'] >= TOTAL_REQUESTS:
                raise _error('showcase_budget_exhausted', '本次展示额度已用完，已有报告仍可查看。')
            if sum(r['run'] == run for r in entries) >= PER_RUN_REQUESTS:
                raise _error('showcase_run_limit', '本次研究的模型请求已达到上限，已有报告保留。')
            # Hold the single-instance lock through both authorizations. A
            # daily rejection never consumes an event slot. If a crash occurs
            # between the commits, the daily reservation stays held.
            if usage is not None:
                ticket = usage.reserve(USAGE_SCOPE, visitor, run, 'model', cfg, reserved_usd=RESERVE_USD)
            token = uuid.uuid4().hex
            row = {'seq': state['count'] + 1, 'token': token, 'visitor': visitor, 'run': run,
                   'model': model, 'reserve': RESERVE_MICROS, 'previous': state['head']}
            seal = self._sign(row)
            db.execute('INSERT INTO reservations VALUES(?,?,?,?,?,?,?,?)', (*row.values(), seal))
            state.update(count=state['count'] + 1, total=state['total'] + RESERVE_MICROS,
                         head=seal, active=token)
            self._write(db, state); db.commit()
            return (token, ticket) if usage is not None else token
        except ServiceError:
            db.rollback(); raise
        except (sqlite3.Error, KeyError, TypeError, ValueError):
            db.rollback()
            raise _error('showcase_ledger_invalid') from None
        except Exception:
            db.rollback(); raise
        finally:
            db.close()

    def release(self, token, *, block=False):
        db = self._connect()
        try:
            db.execute('BEGIN IMMEDIATE')
            state, _ = self._read(db)
            if state['active'] != token:
                raise _error('showcase_ledger_invalid')
            state.update(active='', blocked=int(bool(block) or bool(state['blocked'])))
            self._write(db, state); db.commit()
        except ServiceError:
            db.rollback(); raise
        except (sqlite3.Error, KeyError, TypeError, ValueError):
            db.rollback()
            raise _error('showcase_ledger_invalid') from None
        finally:
            db.close()


def initialize_showcase_ledger():
    """Explicit maintenance action; never called from a normal runtime getter."""
    settings = _settings(); values = settings['values']
    if values.get('enabled') is not False or values.get('initialize_ledger') is not True:
        raise _error('showcase_initialization_denied')
    if datetime.now(timezone.utc) >= settings['expiry']:
        raise _error('showcase_expired')
    ledger = ShowcaseLedger(settings)
    if LEDGER_DIR.is_symlink() or LEDGER_DIR.parent.is_symlink():
        raise _error('showcase_ledger_invalid')
    try:
        LEDGER_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(ledger.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
    except FileExistsError:
        raise _error('showcase_ledger_exists', '预算账本已存在，不能重新初始化或恢复额度。') from None
    except OSError:
        raise _error('showcase_ledger_invalid') from None
    # On a creation failure leave the invalid file in place, never erase evidence
    # or silently retry with an empty budget.
    try:
        _usage(create=True)
        with sqlite3.connect(ledger.path) as db:
            db.execute('PRAGMA journal_mode=DELETE')
            db.execute('PRAGMA synchronous=FULL')
            db.execute('CREATE TABLE state(id INTEGER PRIMARY KEY, ledger_id TEXT, binding TEXT, count INTEGER, total INTEGER, head TEXT, active TEXT, blocked INTEGER, seal TEXT)')
            db.execute('CREATE TABLE reservations(seq INTEGER PRIMARY KEY, token TEXT UNIQUE, visitor TEXT, run TEXT, model TEXT, reserve INTEGER, previous TEXT, seal TEXT)')
            state = {'id': 1, 'ledger_id': ledger.ledger_id, 'binding': ledger.binding,
                     'count': 0, 'total': 0, 'head': ledger._sign({'genesis': ledger.binding}),
                     'active': '', 'blocked': 0}
            db.execute('INSERT INTO state VALUES(?,?,?,?,?,?,?,?,?)', (*state.values(), ledger._sign(state)))
        return {'initialized': True, 'requests': 0, 'reserved_usd': 0}
    except sqlite3.Error:
        raise _error('showcase_ledger_invalid') from None


def get_showcase_setup_status():
    values = _secrets()
    result = {'enabled': values.get('enabled') is True,
              'initialize_ledger': values.get('initialize_ledger') is True,
              'can_initialize': False, 'ledger_state': 'unconfigured'}
    try:
        settings = _settings(); ledger = ShowcaseLedger(settings)
        result['can_initialize'] = (values.get('enabled') is False
            and values.get('initialize_ledger') is True and not ledger.path.exists()
            and datetime.now(timezone.utc) < settings['expiry'])
        result['ledger_state'] = 'missing'
        if ledger.path.exists():
            snapshot = ledger.snapshot()
            result.update(ledger_state='blocked' if snapshot['blocked'] else 'ready', **snapshot)
        result['reason'] = '只适用于当前单实例；账本丢失会停用，不会自动恢复额度。'
    except ServiceError:
        result.update(ledger_state='invalid', reason='配置或预算账本尚未通过检查。')
    return result


@dataclass(repr=False)
class ShowcaseRuntime:
    available: bool
    reason: str
    config: dict
    _settings: dict = field(repr=False)

    def __repr__(self):
        return f'<ShowcaseService available={self.available}>'

    def __getstate__(self):
        raise TypeError('后台服务对象不能保存或导出。')


def get_showcase_runtime(purpose='public'):
    if purpose not in {'public', 'local'}:
        raise _error('purpose_invalid')
    config = {'purpose': purpose, 'provider': 'OpenRouter', 'model': MODELS[0][0], 'endpoint': ENDPOINT,
              'showcase': True, 'hosted': False, 'free_only': False, 'authorized': False,
              'online': False, 'search_authorized': False, 'verified': False, 'native_tools': False,
              'timeout': 50, 'max_tokens': MAX_TOKENS, 'max_input_bytes': MAX_INPUT_BYTES,
              'max_tools': 8, 'max_rounds': 1,
              'estimated_request_usd': RESERVE_USD, 'data_collection': 'deny', **_limits({}),
              'budget_scope': '当前单实例持久账本；不支持复制到多实例'}
    settings = {}
    try:
        settings = _settings(); values = settings['values']
        if values.get('enabled') is not True or values.get('initialize_ledger') is not False:
            raise _error('showcase_disabled', '限时研究服务尚未启用。')
        if datetime.now(timezone.utc) >= settings['expiry']:
            raise _error('showcase_expired', '本次限时展示已结束，已有报告仍可查看。')
        state = ShowcaseLedger(settings).snapshot()
        _usage()  # A missing daily journal must not silently restore quota.
        if state['blocked'] or state['requests'] >= TOTAL_REQUESTS:
            raise _error('showcase_budget_exhausted', '本次展示额度已暂停或用完，已有报告仍可查看。')
        if purpose == 'public' and not settings['search_ready']:
            raise _error('search_unavailable', '联网搜索尚未接通；本地资料分析不受影响。')
        config.update(settings['limits'], authorized=True, online=purpose == 'public', search_authorized=purpose == 'public',
                      expires_at=settings['expiry'].isoformat(), reserved_usd=state['reserved_usd'])
        return ShowcaseRuntime(True, '后台已配置限时研究，将在开始后进行真实调用。', config, settings)
    except ServiceError as error:
        return ShowcaseRuntime(False, str(error), config, settings)


def _current(runtime):
    current = get_showcase_runtime(runtime.config['purpose'])
    if not current.available or current._settings.get('binding') != runtime._settings.get('binding'):
        raise _error('showcase_service_changed', current.reason)
    for key in current._settings['limits']:
        current.config[key] = min(current.config[key], runtime.config[key])
    return current


def _remaining(deadline):
    seconds = min(deadline - time.monotonic(), remaining_request_seconds())
    if seconds <= .05:
        raise _error('routing_timeout', '本次等待时间已用尽，资料与问题已保留。')
    return seconds


def _get_json(url, timeout, key=''):
    headers = {'Authorization': 'Bearer ' + key} if key else {}
    body, _, final = safe_request(url, headers=headers, timeout=timeout, max_bytes=3_000_000)
    try:
        value = json.loads(body)
        if final != url or not isinstance(value, dict):
            raise ValueError()
        return value
    except (ValueError, TypeError, UnicodeDecodeError):
        raise _error('showcase_verification_failed') from None


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise _error('showcase_verification_failed')
    try:
        number = Decimal(str(value))
        if not number.is_finite() or number < 0:
            raise ValueError()
        return number
    except (InvalidOperation, ValueError):
        raise _error('showcase_verification_failed') from None


def _verify_key(settings, deadline):
    data = _get_json(KEY_URL, min(5, _remaining(deadline)), settings['key']).get('data')
    if not isinstance(data, dict):
        raise _error('showcase_key_unverified')
    limit, usage, remaining = (_number(data.get(k)) for k in ('limit', 'usage', 'limit_remaining'))
    platform_only = settings['values'].get('platform_only_billing_confirmed') is True
    included = data.get('include_byok_in_limit')
    if (not 0 < limit <= Decimal('1.8') or data.get('limit_reset') is not None
            or not isinstance(included, bool) or (not included and not platform_only) or usage > limit
            or remaining > limit - usage + Decimal('.000001') or remaining < Decimal('.05')):
        raise _error('showcase_key_limit', '服务额度已用完或后台费用限制未通过核验，未发送模型请求。')
    if platform_only:
        # This is an administrator's verified workspace prerequisite, not a
        # request-level BYOK switch. No BYOK credentials may be connected during
        # the event. Zero past spend alone cannot prove there is no dormant key.
        for field in ('byok_usage', 'byok_usage_daily', 'byok_usage_weekly', 'byok_usage_monthly'):
            try:
                if _number(data.get(field)) != 0:
                    raise ValueError()
            except (ServiceError, ValueError):
                raise _error('showcase_billing_unverified',
                    '后台计费来源未通过核验，未发送模型请求。') from None
    # Supplier key validity and this application's event deadline are separate.
    # Existing OpenRouter keys cannot change their expiration. A valid key may
    # outlive the event; _current() still enforces the immutable, ledger-bound
    # application deadline before every dispatch and fallback.
    if data.get('expires_at') is not None:
        value = data['expires_at']
        try:
            if not isinstance(value, str):
                raise ValueError()
            key_expiry = datetime.fromisoformat(value.replace('Z', '+00:00'))
            if key_expiry.tzinfo is None or key_expiry <= datetime.now(timezone.utc):
                raise ValueError()
        except (ValueError, TypeError):
            raise _error('showcase_key_unverified') from None
    return platform_only


def _platform_billing_confirmed(result):
    """Require explicit non-BYOK response evidence; never infer missing=false."""
    evidence = []
    for field in ('usage', 'openrouter_metadata'):
        metadata = result.get(field)
        if isinstance(metadata, dict) and 'is_byok' in metadata:
            evidence.append(metadata['is_byok'])
    return bool(evidence) and all(value is False for value in evidence)


def _models(deadline):
    progress = publish_request_progress('catalog', 'started')
    try:
        data = _get_json(CATALOG_URL, min(5, _remaining(deadline))).get('data')
        publish_request_progress('catalog', 'completed', token=progress)
    except Exception:
        publish_request_progress('catalog', 'failed', token=progress)
        raise
    if not isinstance(data, list):
        raise _error('showcase_catalog_invalid')
    found = []
    for selected in MODELS:
        model, _, prompt, completion = selected
        rows = [r for r in data if isinstance(r, dict) and r.get('id') == model]
        if len(rows) != 1:
            continue
        row = rows[0]; pricing = row.get('pricing'); parameters = row.get('supported_parameters', [])
        try:
            if (not isinstance(pricing, dict) or not isinstance(parameters, list)
                    or not {'max_tokens', 'response_format', 'structured_outputs'} <= set(parameters)
                    or _number(pricing.get('prompt')) * 1_000_000 > prompt
                    or _number(pricing.get('completion')) * 1_000_000 > completion
                    or int(row.get('context_length', 0)) < MAX_INPUT_BYTES + MAX_TOKENS + 1024):
                continue
            if any(_number(pricing[k]) != 0 for k in ('request',) if k in pricing):
                continue
        except (ServiceError, ValueError, TypeError):
            continue
        found.append(selected)
    if not found:
        raise _error('showcase_models_unavailable', '符合费用和报告格式要求的模型暂不可用。')
    return found


def _routing(attempts):
    return {'attempts': deepcopy(attempts), 'switches': max(0, len(attempts) - 1)}


def _with_routing(error, attempts):
    return ServiceError(str(error), code=error.code, http_status=error.http_status,
                        diagnostics={**error.diagnostics, 'routing': _routing(attempts)})


def _attempt_receipt(attempt, metadata):
    for key in ('actual_model', 'request_id'):
        if metadata.get(key):
            attempt[key] = metadata[key]
    cost = metadata.get('usage', {}).get('cost')
    if cost is not None:
        attempt['cost'] = cost


def make_showcase_services(runtime, visitor_id, request_id, purpose='public'):
    if not isinstance(runtime, ShowcaseRuntime) or purpose != runtime.config.get('purpose'):
        raise _error('purpose_invalid')
    if any(not isinstance(v, str) or not v.strip() or len(v) > 250 for v in (visitor_id, request_id)):
        raise _error('session_invalid')
    _current(runtime)
    visitor, run = [hashlib.sha256(v.encode()).hexdigest() for v in (visitor_id, request_id)]

    def model_transport(url, payload, key, timeout):
        attempts = []; deadline = time.monotonic() + min(50, float(timeout))
        try:
            current = _current(runtime); settings = current._settings
            if (url != ENDPOINT or not hmac.compare_digest(str(key), settings['key'])
                    or not isinstance(payload, dict) or payload.get('model') != MODELS[0][0]):
                raise _error('showcase_request_invalid')
            messages = payload.get('messages')
            if (not isinstance(messages, list) or not messages or any(not isinstance(m, dict)
                    or m.get('role') not in {'system', 'user', 'assistant'}
                    or not isinstance(m.get('content'), str) for m in messages)):
                raise _error('input_invalid')
            expected = research_response_format() if purpose == 'public' else report_response_format()
            if payload.get('response_format') != expected:
                raise _error('request_invalid')
            systems = [m['content'] for m in messages if m['role'] == 'system']
            messages = ([{'role': 'system', 'content': '\n\n'.join(systems)}] if systems else []) + [
                {'role': m['role'], 'content': m['content']} for m in messages if m['role'] != 'system']
            # Validate the complete original request before any metadata calls.
            if len(json.dumps(payload, ensure_ascii=False).encode()) > MAX_INPUT_BYTES:
                raise _error('input_limit', '本次资料超过展示输入上限，请缩小问题范围。')
            usage = _usage()
            usage.check(USAGE_SCOPE, visitor, run, 'model', current.config, reserved_usd=RESERVE_USD)
            candidates = _models(deadline)
            for index, (model, provider, prompt, completion) in enumerate(candidates):
                _remaining(deadline); current = _current(runtime); settings = current._settings
                usage.check(USAGE_SCOPE, visitor, run, 'model', current.config, reserved_usd=RESERVE_USD)
                platform_only = _verify_key(settings, deadline)
                sent = {'model': model, 'messages': messages, 'stream': False, 'max_tokens': MAX_TOKENS,
                        'response_format': expected, 'plugins': [],
                        'provider': {'order': [provider], 'only': [provider], 'allow_fallbacks': False,
                                     'require_parameters': True, 'data_collection': 'deny',
                                     'max_price': {'prompt': float(prompt), 'completion': float(completion),
                                                   'request': 0, 'image': 0}}}
                if model == 'qwen/qwen3.5-flash-02-23':
                    sent['reasoning'] = {'enabled': False, 'exclude': True}
                if len(json.dumps(sent, ensure_ascii=False).encode()) > MAX_INPUT_BYTES:
                    raise _error('input_limit')
                # The verification GET can span an operator shutdown, midnight
                # or a stricter quota. Re-read before reserving either ledger.
                current = _current(runtime)
                seconds = min(25, _remaining(deadline))
                ledger = ShowcaseLedger(settings)
                token, ticket = ledger.reserve(visitor, run, model, usage=usage, cfg=current.config)
                block, error_code, attempt, metadata = False, 'service_error', {}, {}
                try:
                    # Check cooperative cancellation again after the ledger lock.
                    # If cancelled now the conservative reservation is retained.
                    if datetime.now(timezone.utc) >= settings['expiry']:
                        raise _error('showcase_expired')
                    seconds = min(seconds, _remaining(deadline))
                    attempt.update(requested_model=model, outcome='response')
                    attempts.append(attempt)
                    progress = publish_request_progress('model', 'started', requested_model=model)
                    try:
                        result = post_json(ENDPOINT, sent, settings['key'], seconds)
                    except ServiceError as error:
                        error_code = attempt['outcome'] = error.code
                        if error.http_status is not None: attempt['http_status'] = error.http_status
                        metadata = response_diagnostics({
                            'model': error.diagnostics.get('actual_model'),
                            'id': error.diagnostics.get('request_id'),
                            'usage': error.diagnostics.get('usage'),
                        }, settings['key'])
                        _attempt_receipt(attempt, metadata)
                        publish_request_progress('model', 'failed', token=progress,
                            actual_model=metadata.get('actual_model'), http_status=error.http_status)
                        # Quota/auth/account limits never trigger a paid retry.
                        if can_switch(error) and index + 1 < len(candidates):
                            continue
                        raise
                    metadata = response_diagnostics(result, settings['key'])
                    publish_request_progress('model', 'completed', token=progress,
                                             actual_model=metadata.get('actual_model'))
                    _attempt_receipt(attempt, metadata)
                    if not isinstance(result, dict):
                        raise _error('response_invalid')
                    if platform_only and not _platform_billing_confirmed(result):
                        block = True
                        raise ServiceError('上游计费来源未通过核验，服务已暂停，已有报告保留。',
                            code='showcase_billing_unverified', diagnostics=metadata)
                    receipt = result.get('usage', {})
                    if isinstance(receipt, dict) and 'cost' in receipt:
                        block = 'cost' not in attempt or attempt['cost'] > RESERVE_USD
                    if block:
                        raise ServiceError('上游返回费用异常，服务已暂停，已有报告保留。',
                            code='showcase_cost_anomaly', diagnostics=metadata)
                    _remaining(deadline)
                    error_code = ''
                    return {**result, '_routing': _routing(attempts)}
                except ServiceError as error:
                    error_code = error.code
                    if attempt:
                        attempt['outcome'] = error_code
                    raise
                finally:
                    try:
                        usage.finish(ticket, actual_model=attempt.get('actual_model', ''),
                                     error_code=error_code, cost_usd=attempt.get('cost'))
                    except ServiceError as error:
                        # The signed lease is never refunded. Unreconciled
                        # billing also blocks any follow-up or paid fallback.
                        block = True
                        if error.code == 'usage_cost_anomaly':
                            attempt['outcome'] = 'showcase_cost_anomaly'
                            raise ServiceError('上游返回费用异常，服务已暂停，已有报告保留。',
                                code='showcase_cost_anomaly', diagnostics=metadata) from None
                        raise
                    finally:
                        ledger.release(token, block=block)
            raise _error('showcase_models_unavailable')
        except ServiceError as error:
            raise _with_routing(error, attempts) from None

    def search_transport(url, payload, key, timeout):
        # Lazy import prevents the auto_service -> showcase service integration
        # from creating an import cycle. Only its free-search abuse guard is used.
        from auto_service import _GUARD
        current = _current(runtime); settings = current._settings
        deadline = time.monotonic() + min(30, float(timeout))
        if (purpose != 'public' or not settings['search_ready']
                or url != 'https://api.tavily.com/search'
                or not hmac.compare_digest(str(key), settings['search_key'])):
            raise _error('search_unavailable')
        _remaining(deadline)
        safe = {'query': payload.get('query', ''), 'search_depth': 'basic', 'max_results': 5,
                'include_answer': False, 'include_raw_content': False, 'include_usage': True,
                'auto_parameters': False}
        cfg = {**current.config, 'global_minute_limit': 12, 'visitor_minute_limit': 12}
        usage = _usage()
        usage.check(USAGE_SCOPE, visitor, run, 'search', cfg)
        _GUARD.reserve(visitor, run, 'search', cfg)
        progress, ticket, error_code = None, None, 'service_error'
        try:
            ticket = usage.reserve(USAGE_SCOPE, visitor, run, 'search', cfg)
            progress = publish_request_progress('search', 'started')
            result = post_json(url, safe, settings['search_key'], _remaining(deadline))
            publish_request_progress('search', 'completed', token=progress)
            error_code = ''
            return result
        except Exception as error:
            if isinstance(error, ServiceError):
                error_code = error.code
            publish_request_progress('search', 'failed', token=progress)
            raise
        finally:
            _GUARD.release(visitor)
            if ticket is not None:
                # The search service reports credits, not a USD receipt.
                usage.finish(ticket, error_code=error_code)

    model = ModelAdapter('OpenRouter', MODELS[0][0], runtime._settings['key'], endpoint=ENDPOINT,
        native_tools=False, timeout=50, max_tokens=MAX_TOKENS, transport=model_transport,
        structured_research=purpose == 'public', structured_report=purpose == 'local')
    search = TavilySearch(runtime._settings['search_key'], transport=search_transport) if purpose == 'public' else None
    return model, search
