"""Opt-in, pinned six-model text transport for the live joint research pipeline.

Running this module as a script only quotes anonymous public model listings. It
never reads credentials or makes completions. Each enabled client represents
one new turn. Only the backend can select the provider, key or spending limit.
"""
from collections.abc import Mapping
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING
import hashlib
import json
import re
import threading

import cloud_catalog as catalog
import cloud_transport as wire
import service_usage
from cloud_budget import MAX_COST, MAX_INPUT, MAX_OUTPUT, TOTAL, check_account, token_cost
from cloud_transport import CloudError
from providers import ServiceError
from reporting import redact
from usage_ledger import UsageLedger


_KEY_URL = 'https://openrouter.ai/api/v1/key'
_COUNTS = {row['family']: 5 if row['family'] == 'GPT' else 4 for row in catalog.ROSTER}
_REVIEW_COUNTS = {name: count + (2 if name == 'GPT' else 1) for name, count in _COUNTS.items()}
_INIT_LOCK = threading.Lock()
_MAX_BYTES = 17_000
_OVERHEAD = 1_000
_REVIEW_INPUT = 20_000
_SENSITIVE = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]')


class _Config:
    """Do not put the backend config into a project, widget or serialized job."""
    __slots__ = ('_key', 'budget_usd', 'allow_public', 'auto_review')
    enabled = True

    def __init__(self, key, limit, public, *, auto_review=False):
        if type(auto_review) is not bool:
            raise ValueError('Invalid review setting')
        object.__setattr__(self, '_key', key)
        object.__setattr__(self, 'budget_usd', limit)
        object.__setattr__(self, 'allow_public', public)
        object.__setattr__(self, 'auto_review', auto_review)

    def __setattr__(self, name, value):
        raise AttributeError('Read-only server configuration')

    def __reduce_ex__(self, protocol):
        raise TypeError('Server configuration can only be used in memory')


def load_config():
    """Read on the app thread. No env, legacy configuration or borrowed keys."""
    try:
        import streamlit as st
        settings = st.secrets['STRATEGY_JOINT_AI']
        if (not isinstance(settings, Mapping) or settings.get('enabled') is not True
                or settings.get('dedicated_key') is not True):
            return None
        key = settings['api_key']
        limit = settings['budget_usd']
        public = settings.get('allow_public', False)
        if (type(public) is not bool or type(limit) not in (int, float)
                or not 0 < limit <= float(TOTAL) or not isinstance(key, str)
                or not re.fullmatch(r'sk-or-v1-[A-Za-z0-9_-]{32,192}', key)):
            return None
        return _Config(key, limit, public, auto_review=settings.get('auto_review', False))
    except Exception:
        return None


def matches_model(family, actual_model):
    """Accept only this family's fixed requested ID or exact canonical revision."""
    return (type(family) is str and type(actual_model) is str
            and family in catalog._ROUTES and actual_model in catalog._ROUTES[family][:2])


def _routes_ok(rows):
    return (len(rows) == len(_COUNTS)
            and all(catalog.matches_route(row) and row.get('ok') is True for row in rows)
            and {row['family'] for row in rows} == set(_COUNTS))


_AUTHOR_PHASES = ('任务：主笔\n', '任务：修订\n')


def _extended(row):
    return (row['family'] == 'GPT' and type(row.get('author_max_tokens')) is int
            and row['author_max_tokens'] == catalog.AUTHOR_OUTPUT
            and token_cost(row, MAX_INPUT, catalog.AUTHOR_OUTPUT) <= MAX_COST)


_BALLOT_PHASES = ('任务：表决\n', '任务：复审\n')


def _extension(row, auto_review):
    if auto_review:
        if _extended(row):
            return _AUTHOR_PHASES, catalog.AUTHOR_OUTPUT
        if (row['family'] == 'Claude' and type(row.get('ballot_max_tokens')) is int
                and row['ballot_max_tokens'] == catalog.BALLOT_OUTPUT
                and token_cost(row, MAX_INPUT, catalog.BALLOT_OUTPUT) <= MAX_COST):
            return _BALLOT_PHASES, catalog.BALLOT_OUTPUT
    return (), MAX_OUTPUT


def _turn_cost(rows, prompt, output, auto_review, *, reserve=False):
    counts = _REVIEW_COUNTS if auto_review else _COUNTS
    total = Decimal(0)
    for row in rows:
        phases, extra_cap = _extension(row, auto_review)
        for n, cap in ((counts[row['family']] - len(phases), output), (len(phases), extra_cap)):
            if n:
                cost = token_cost(row, prompt, cap)
                if reserve:
                    cost = cost.quantize(Decimal('0.000001'), rounding=ROUND_CEILING)
                total += cost * n
    return total


def _review_reservation(rows):
    """Quote the entire bounded review using the ledger's upward rounding."""
    return _turn_cost(rows, _REVIEW_INPUT, MAX_OUTPUT, True, reserve=True)


def estimate(input_tokens=_MAX_BYTES + _OVERHEAD, output_tokens=MAX_OUTPUT, *, auto_review=False):
    """One research turn, optionally including one revision and six fresh votes.

    This is a planning estimate. A separate server-side non-resetting provider
    limit and durable local reservations enforce the spending cap.
    """
    cap = _REVIEW_INPUT if auto_review else MAX_INPUT
    counts = _REVIEW_COUNTS if auto_review else _COUNTS
    if (type(auto_review) is not bool or type(input_tokens) is not int or not 0 < input_tokens <= cap
            or type(output_tokens) is not int or not 0 < output_tokens <= MAX_OUTPUT):
        raise ValueError('Invalid quote dimensions')
    rows = catalog.inspect_catalog(_catalog_read)
    amount = None
    if _routes_ok(rows):
        amount = _turn_cost(rows, input_tokens, output_tokens, auto_review)
    return dict(checked_at=datetime.now(timezone.utc).isoformat(), ok=amount is not None,
                calls=sum(counts.values()), input_tokens_per_call=input_tokens,
                auto_review=auto_review, max_input_tokens=cap,
                review_reservation_usd=(float(_review_reservation(rows))
                                        if auto_review and amount is not None else None),
                output_tokens_per_call=output_tokens, models=rows,
                estimated_usd=float(amount) if amount is not None else None)


def _read_metadata(read):
    """One more GET on transport failure only, within the existing worker deadline."""
    try:
        return read()
    except CloudError as exc:
        if exc.code not in ("network_error", "timeout") or wire._step_seconds() < 1:
            raise
    return read()


def _catalog_read(url, **kwargs):
    return _read_metadata(lambda: wire.fetch_json(url, **kwargs))


def _eligible(rows, key):
    return _read_metadata(lambda: wire.eligible_families(rows, key))


def _account(config):
    response = _catalog_read(_KEY_URL, key=config._key)
    status = check_account(response, required_usd='0.000001')
    if not status['ok']:
        raise CloudError(status['status'])
    data = response['data']
    if Decimal(str(data['limit'])) != Decimal(str(config.budget_usd)):
        raise CloudError('key_limit')
    return data


_RECONCILE_WINDOW = frozenset('20261223' + f'{m//60:02d}{m%60:02d}' for m in range(8*60+50,9*60+17))

def _open_20261223(config, account, path, scope):
    """One short reconciliation on the original instance's replacement only.
    Carry 89 attempts, reserving more than billed plus one full outstanding
    request. Never infer success or insert per-call results from an aggregate.
    """
    import os
    from pathlib import Path
    import stat
    from usage_ledger import _digest

    def today():
        return datetime.now(timezone.utc).strftime('%Y%m%d%H%M') in _RECONCILE_WINDOW

    marker = path.with_name('.' + path.name + '.initialized')
    if (not today() or Path(__file__).resolve() != Path('/mount/src/strategy-lab/joint_provider.py')
            or type(config) is not _Config or not config.allow_public or not config.auto_review
            or Decimal(str(config.budget_usd)) != TOTAL
            or os.path.lexists(path) or os.path.lexists(marker)):
        return
    if (not check_account({'data': account}, required_usd='0.000001')['ok']
            or Decimal(str(account['limit'])) != TOTAL or account['is_free_tier'] is not False):
        return
    prior = Decimal(str(account['usage']))
    if (not Decimal('0.14650') <= prior < Decimal('0.14750')
            or type(account.get('usage_daily')) not in (int,float)
            or not Decimal('0.03850') <= prior - Decimal(str(account['usage_daily'])) < Decimal('0.03900')
            or not Decimal('0.10860') <= Decimal(str(account['usage_daily'])) < Decimal('0.10870')
            or any(type(account.get(k)) not in (int, float) or account[k] != 0 for k in
                   ('byok_usage', 'byok_usage_daily', 'byok_usage_weekly', 'byok_usage_monthly'))
            or any(type(account.get(k)) not in (int, float) or account[k] != account['usage']
                   for k in ('usage_weekly', 'usage_monthly'))):
        return

    root = path.parent
    root.mkdir(mode=0o700, exist_ok=True)
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise CloudError('account_mismatch')
    # Visitor storage shares this directory, but any existing paid ledger,
    # journal, marker, or failed opening must block another opening.
    if any('joint' in entry.name.lower() for entry in root.iterdir()):
        raise CloudError('account_mismatch')
    if json.dumps(_account(config), sort_keys=True) != json.dumps(account, sort_keys=True) or not today():
        raise CloudError('account_mismatch')
    # O_EXCL also serializes independent workers. Never clear a failed claim.
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW
    os.close(os.open(root / '.joint-opening-20261223.used', flags, 0o600))
    if os.path.lexists(marker):
        raise CloudError('account_mismatch')
    os.close(os.open(path, flags, 0o600))
    book = UsageLedger(path)
    with book._connection(write=True) as db:
        if db.execute('SELECT 1 FROM usage LIMIT 1').fetchone() or not today():
            raise CloudError('account_mismatch')
        # A verified aggregate, never a model call or a new allowance.
        # Use the same calendar day as the ledger. Withhold the prior
        # reserve, 88 reported charges, rounding, and MAX_COST outstanding.
        day = book._day()
        db.execute("""INSERT INTO usage(ticket, scope, owner, research, day, kind, reserved,
                      charged, receipt, pending) VALUES(?, ?, ?, ?, ?, 'opening', 205000, 205000, ?, 0)""",
                   ('opening:89', _digest('scope', scope), _digest('owner', 'server'),
                    _digest('run', 'lifetime'), day, str(prior)))


def _ledger(config, account):
    # Reuse the ledger's non-resetting per-run cap across *all* visitors and
    # turns. A ticket lacking a verified receipt retains the full reservation.
    scope = 'joint-v1-' + hashlib.sha256(config._key.encode()).hexdigest()
    path = service_usage.workspace_directory() / 'joint-usage.sqlite3'
    with _INIT_LOCK:
        if account['usage'] > 0:
            _open_20261223(config, account, path, scope)
        try:
            ledger = UsageLedger(path, create=account['usage'] == 0)
        except ServiceError:
            raise CloudError('ledger_unavailable') from None
    previous = ledger.summary(scope, 'server', 'lifetime')
    if previous['blocked'] or previous['charged_usd'] < account['usage']:
        raise CloudError('account_mismatch')
    return ledger, scope


def make_client(config, *, operator=False):
    """Independent server preflight. Only trusted operator code sets operator."""
    if (type(config) is not _Config or not config.enabled
            or (config.allow_public is not True and operator is not True)):
        raise CloudError('joint_disabled')
    try:
        rows = catalog.inspect_catalog(_catalog_read)
        wire._step_seconds()  # The catalog intentionally coalesces network errors.
        if not _routes_ok(rows):
            raise CloudError('catalog_unverified')
        if config.auto_review and _review_reservation(rows) > TOTAL:
            raise CloudError('joint_limit')
        ledger, scope = _ledger(config, _account(config))
        if _eligible(rows, config._key) != frozenset(_COUNTS):
            raise CloudError('model_access')
        return _Client(config, rows, ledger, scope)
    except CloudError:
        raise
    except Exception:
        raise CloudError('preflight_unavailable') from None


def _request(spec, messages, key, *, auto_review=False):
    if (type(messages) is not list or len(messages) != 2
            or any(type(m) is not dict or set(m) != {'role', 'content'}
                   or m['role'] != role or type(m['content']) is not str
                   or _SENSITIVE.search(m['content'])
                   for m, role in zip(messages, ('system', 'user')))):
        raise CloudError('input_invalid')
    messages = [m.copy() for m in messages]
    if sum(len(m['content'].encode()) for m in messages) > _MAX_BYTES:
        raise CloudError('input_invalid')
    payload = wire._text_payload(spec, messages, key)
    phases, cap = _extension(spec, auto_review)
    if messages[1]['content'].startswith(phases):
        payload['max_tokens'] = cap
    body = wire._encode(payload)
    estimate_tokens = min(MAX_INPUT, len(wire._encode(messages)) + _OVERHEAD)
    if auto_review and estimate_tokens > _REVIEW_INPUT:
        raise CloudError('input_invalid')
    reserve = token_cost(spec, estimate_tokens, payload['max_tokens'])
    return body, reserve


class _Client:
    def __init__(self, config, rows, ledger, scope):
        self._config = config
        self._rows = {row['family']: row for row in rows}
        # The first seat also synthesizes the manuscript. Keep GPT in that role
        # even if a provider changes the order of its public directory.
        self.models = {family: self._rows[family]['model'] for family in _COUNTS}
        self._ledger = ledger
        self._scope = scope
        self._lock = threading.Lock()
        self._responses = set()
        self._dispatched_phases = set()
        self._remaining = (_REVIEW_COUNTS if config.auto_review else _COUNTS).copy()
        self._stopped = False

    def chat(self, family, messages, *, on_send=None):
        """Invoke on_send once at dispatch. Never retry or switch providers."""
        try:
            with self._lock:
                return self._chat(family, messages, on_send)
        except CloudError:
            raise
        except Exception:
            raise CloudError('joint_unavailable') from None

    def _chat(self, family, messages, on_send):
        from research_tasks import publish_request_progress
        if self._stopped or not self._remaining.get(family):
            raise CloudError('joint_limit')
        if on_send is not None and not callable(on_send):
            raise CloudError('input_invalid')
        spec = self._rows[family]
        key = self._config._key
        body, reserve = _request(spec, messages, key, auto_review=self._config.auto_review)
        payload = json.loads(body)
        cap = payload['max_tokens']
        header = payload['messages'][1]['content']
        ballot = self._config.auto_review and family == 'Claude' and header.startswith(_BALLOT_PHASES)
        phase = header.partition('\n')[0] if ballot or cap > MAX_OUTPUT else ''
        if phase in self._dispatched_phases:
            raise CloudError('joint_limit')
        wire._step_seconds()
        account = _account(self._config)
        wire._step_seconds()
        if Decimal(str(account['limit_remaining'])) < reserve:
            raise CloudError('insufficient')
        # UsageLedger rounds reservations up to whole microdollars. The
        # provider cap remains authoritative across servers and restarts.
        cfg = dict(global_daily_limit=100, visitor_daily_limit=100, max_model_calls=1_000_000,
                   max_cost_usd=self._config.budget_usd, daily_cost_usd=self._config.budget_usd)
        try:
            ticket = self._ledger.reserve(self._scope, 'server', 'lifetime', 'model', cfg,
                                          reserved_usd=float(reserve))
        except Exception:
            raise CloudError('joint_limit') from None
        sent = False
        progress = None
        settlement = dict(error_code='joint_unavailable')

        def dispatch():
            nonlocal sent, progress
            if sent:
                raise CloudError('duplicate')
            wire._step_seconds()
            if on_send is not None:
                try:
                    on_send()
                except ServiceError as exc:
                    allowed = ('joint_budget', 'research_cancelled', 'background_timeout')
                    raise CloudError(exc.code if exc.code in allowed else 'joint_unavailable') from None
            progress = publish_request_progress('model', 'started', requested_model=spec['model'])
            self._remaining[family] -= 1
            if phase:
                self._dispatched_phases.add(phase)
            sent = True

        def settle_receipt(response_id, receipt):
            if self._config.auto_review and receipt['usage']['prompt_tokens'] > _REVIEW_INPUT:
                raise CloudError('usage_invalid', **receipt)
            cost = receipt['usage']['cost']
            if Decimal(str(cost)) > reserve:
                raise CloudError('cost_exceeded', **receipt)
            if response_id in self._responses:
                raise CloudError('duplicate', **receipt)
            self._responses.add(response_id)
            settlement.update(actual_model=receipt['actual_model'], cost_usd=cost, error_code='')

        try:
            raw = wire._exchange('/api/v1/chat/completions', key, body, on_send=dispatch)
            if not sent:
                raise CloudError('dispatch_unconfirmed')
            try:
                content, receipt, provider, response_id = wire._verified_message(spec, key, raw, max_output=cap)
            except CloudError as exc:
                # Only the verifier can establish a billed but incomplete answer.
                # It checks usage, BYOK, route and ID before content completeness.
                # Unaccounted server tools remain outside this text-only budget.
                if exc.code == 'incomplete' and exc.usage:
                    tools = raw['usage'].get('server_tool_use_details')
                    if tools is None or (isinstance(tools, dict) and not any(tools.values())):
                        settle_receipt(raw['id'], dict(usage=exc.usage, actual_model=exc.actual_model))
                raise
            settle_receipt(response_id, receipt)
            if (not content.strip() or len(content) > 8192 or key in content
                    or _SENSITIVE.search(content) or redact(content) != content):
                raise CloudError('response_invalid', **receipt)
            return dict(content=content.strip(), provider=provider, response_id=response_id, **receipt)
        except CloudError as exc:
            settlement['error_code'] = exc.code
            if exc.code not in ('http_429', 'timeout', 'network_error', 'http_502', 'http_503', 'http_504',
                                'incomplete', 'response_invalid'):
                self._stopped = True
            raise
        except Exception:
            self._stopped = True
            raise CloudError('joint_unavailable') from None
        finally:
            # Pre-dispatch cancellation or connection failure cannot incur a
            # generation charge. After dispatch retain any uncertain reservation.
            if not sent:
                settlement['cost_usd'] = 0
            try:
                self._ledger.finish(ticket, **settlement)
            except Exception:
                self._stopped = True
                settlement['error_code'] = 'settlement_unavailable'
                raise CloudError('settlement_unavailable') from None
            finally:
                if sent:
                    event = 'failed' if settlement.get('error_code') else 'completed'
                    publish_request_progress('model', event, token=progress,
                                             actual_model=settlement.get('actual_model'))


if __name__ == '__main__':
    print(json.dumps(estimate(), ensure_ascii=False, indent=2))
