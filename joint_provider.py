"""Opt-in, pinned six-model text transport for the live joint research pipeline.

Running this module as a script only quotes anonymous public model listings. It
never reads credentials or makes completions. Each enabled client represents
one new turn. Only the backend can select the provider, key or spending limit.
"""
from collections.abc import Mapping
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING
import hashlib
from itertools import count
import json
import re
import threading
from time import monotonic

import cloud_catalog as catalog
import cloud_transport as wire
import service_usage
import joint_public_budget
import joint_visitor_quota as visitor_quota
from cloud_budget import MAX_INPUT, MAX_OUTPUT, TOTAL, check_account, token_cost
from cloud_transport import CloudError
from providers import ServiceError
from reporting import redact
from usage_ledger import UsageLedger


_KEY_URL = 'https://openrouter.ai/api/v1/key'
_COUNTS = {row['family']: 5 if row['family'] == 'GPT' else 4 for row in catalog.ROSTER}
_REVIEW_COUNTS = {name: count + (2 if name == 'GPT' else 1) for name, count in _COUNTS.items()}
_AUTONOMOUS_PHASES = ('检索', '选读', '分析', '讨论', '主笔', '表决')
_AUTONOMOUS_ORDER = tuple((phase, family) for phase in _AUTONOMOUS_PHASES
                          for family in (('GPT',) if phase == '主笔' else _COUNTS))
_LOOP_PHASES = {'补查选读': '选读', '再讨论': '讨论'}
_LOOP_ORDER = (_AUTONOMOUS_ORDER[:24]
               + tuple((phase, family) for phase in _LOOP_PHASES for family in _COUNTS)
               + _AUTONOMOUS_ORDER[24:])
# Only the three directory/query requests have smaller envelopes in this
# opt-in protocol. Leave all evidence, writing and review stages at 20,000.
# The bound includes schema/template overhead and is also checked on receipt.
_LOOP_INPUTS = {'检索': 6144, '选读': 9216, '补查选读': 12288}
_AUTONOMOUS_OUTPUT = {'选读': 200, '分析': 480, '讨论': 480}
_SHORT_QUERY_SEATS = frozenset(('GPT', 'Claude', 'Gemini', 'DeepSeek'))
_FINISH_REASONS = ('stop', 'length', 'max_tokens', 'content_filter', 'tool_calls', 'function_call', 'error')
_INIT_LOCK = threading.Lock()
_MAX_BYTES = 17_000
_OVERHEAD = 1_000
_REVIEW_INPUT = 20_000
# Rounded input high water marks across the archived company and industry
# turns. Claude/Gemini tokenized the same Chinese materials more expansively.
# These are estimates of SETTLED requests; the next request always uses
# the full per-call input ceiling when computing admission headroom.
_PLAN_INPUTS = {
    '检索': (512, 512), '选读': (1536, 2048), '分析': (3072, 3840), '讨论': (3584, 4608),
    '主笔': (4352, 4352), '表决': (4096, 5120),
    '修订': (5120, 5120), '复审': (5120, 6400),
}
_RECENT_PLAN = None
_AUTH_LOCK = threading.Lock()
_AUTH_ORDER = count(1)
_AUTH_HINTS = {}  # process-only, keyed by the same digest as usage
_SENSITIVE = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]')


class _Config:
    """Do not put the backend config into a project, widget or serialized job."""
    __slots__ = ('_key', 'budget_usd', 'allow_public', 'auto_review', 'public_lifetime', 'evidence_loop')
    enabled = True

    def __init__(self, key, limit, public, *, auto_review=False, public_lifetime=False, evidence_loop=False):
        if type(auto_review) is not bool:
            raise ValueError('Invalid review setting')
        if type(evidence_loop) is not bool or (evidence_loop and (
                public_lifetime is not True or public is not True or not auto_review
                or limit != float(joint_public_budget.LIMIT))):
            raise ValueError('Invalid evidence loop setting')
        object.__setattr__(self, '_key', key)
        object.__setattr__(self, 'budget_usd', limit)
        object.__setattr__(self, 'allow_public', public)
        object.__setattr__(self, 'auto_review', auto_review)
        object.__setattr__(self, 'public_lifetime', public_lifetime)
        object.__setattr__(self, 'evidence_loop', evidence_loop)

    def __setattr__(self, name, value):
        raise AttributeError('Read-only server configuration')

    def __reduce_ex__(self, protocol):
        raise TypeError('Server configuration can only be used in memory')


def load_config():
    """Read on the app thread. No env, legacy configuration or borrowed keys."""
    try:
        import streamlit as st
        # Presence of the production section disables legacy credentials,
        # even when the new section is malformed or explicitly switched off.
        standalone = 'STRATEGY_LAB_PUBLIC' in st.secrets
        settings = st.secrets['STRATEGY_LAB_PUBLIC' if standalone else 'STRATEGY_JOINT_AI']
        if (not isinstance(settings, Mapping) or settings.get('enabled') is not True
                or settings.get('dedicated_key') is not True):
            return None
        # Rotate just the dedicated credential without replacing a shared
        # Secrets document. Never fall back to an older key on failure.
        active = settings.get("active", settings)
        if not isinstance(active, Mapping):
            return None
        key = active['api_key']
        limit = settings['budget_usd']
        public = settings.get('allow_public', False)
        public_lifetime = settings.get('public_lifetime', False)
        # Release 53: the dedicated lifetime service opts in by default.
        # An explicit False wins. Legacy, private and resettable services
        # cannot inherit the extended plan. Validate all limits below.
        evidence_loop = settings.get('evidence_loop', standalone)
        if evidence_loop and not standalone:
            return None
        if standalone and public_lifetime is not True:
            return None
        if type(public_lifetime) is not bool or settings.get('budget_reset','lifetime') != 'lifetime':
            return None
        if (type(public) is not bool or type(limit) not in (int, float)
                or not isinstance(key, str)
                or not re.fullmatch(r'sk-or-v1-[A-Za-z0-9_-]{32,192}', key)):
            return None
        if public_lifetime:
            if limit != float(joint_public_budget.LIMIT) or not public or settings.get('auto_review') is not True:
                return None
        elif not 0 < limit <= float(TOTAL):
            return None
        return _Config(key, limit, public, auto_review=settings.get('auto_review', False),
                       public_lifetime=public_lifetime, evidence_loop=evidence_loop)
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
    return row['family'] == 'GPT' and catalog.phase_output(row) > MAX_OUTPUT


_BALLOT_PHASES = ('任务：表决\n', '任务：复审\n')
_SEARCH_PHASES = ('任务：检索\n',)


def _extension(row, auto_review, *, autonomous=False):
    if auto_review:
        cap = catalog.phase_output(row)
        if cap > MAX_OUTPUT:
            if row['family'] == 'Gemini':
                # Exactly one initial autonomous ballot. No expansion of
                # short follow-ups or the older 32-dispatch review schedule.
                return (('任务：表决\n',), cap) if autonomous else ((), MAX_OUTPUT)
            phases = {'GPT': _AUTHOR_PHASES, 'Claude': _BALLOT_PHASES, 'Kimi': _SEARCH_PHASES}
            return phases[row['family']], cap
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


def _phase_output(row, phase, auto_review, autonomous, *, profile=None):
    if autonomous:
        phase = _LOOP_PHASES.get(phase, phase)
    if (autonomous and auto_review and profile in ('compact', 'balanced', 'long_discussion')
            and row['family'] in _SHORT_QUERY_SEATS):
        if phase == '检索':
            return 200
        if profile != 'compact' and phase in ('分析', '讨论'):
            if profile == 'long_discussion' and phase == '讨论' and row['family'] == 'Gemini':
                return catalog.phase_output(row)
            return MAX_OUTPUT
    if autonomous and phase in _AUTONOMOUS_OUTPUT:
        return _AUTONOMOUS_OUTPUT[phase]
    extended, extra = _extension(row, auto_review, autonomous=autonomous)
    return extra if f'任务：{phase}\n' in extended else MAX_OUTPUT


def _autonomous_reservation(rows, *, profile=None, evidence_loop=False):
    """Sum the input/output ceilings, rounding up for each possible dispatch."""
    seats = {row['family']: row for row in rows}
    micro = Decimal('0.000001')
    bounds = _LOOP_INPUTS if evidence_loop else {}
    order = _LOOP_ORDER if evidence_loop else _AUTONOMOUS_ORDER
    return sum(token_cost(seats[family], bounds.get(phase, _REVIEW_INPUT),
                          _phase_output(seats[family], phase, True, True, profile=profile))
               .quantize(micro, rounding=ROUND_CEILING) for phase, family in order)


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


def _observe_auth(scope, order, *, expires=None, denied=False):
    # A slower, older account read must not overwrite the newer result.
    with _AUTH_LOCK:
        last, known, _ = _AUTH_HINTS.get(scope, (0, None, 0))
        if order <= last:
            return
        if len(_AUTH_HINTS) >= 8 and scope not in _AUTH_HINTS:
            del _AUTH_HINTS[next(iter(_AUTH_HINTS))]
        _AUTH_HINTS[scope] = (order, known if denied else expires,
                              monotonic() + 60 if denied else 0)


def _account(config):
    scope = _scope(config)
    with _AUTH_LOCK:
        order = next(_AUTH_ORDER)
    try:
        response = _catalog_read(_KEY_URL, key=config._key)
    except CloudError as exc:
        if exc.code in ('http_401', 'key_invalid'):
            _observe_auth(scope, order, denied=True)
        raise
    if config.public_lifetime:
        status = joint_public_budget.check_account(response)
    else:
        status = check_account(response, required_usd='0.000001')
    if status['ok'] or status['status'] == 'expired':
        # check_account has already validated the timezone and format.
        stamp = response['data']['expires_at']
        _observe_auth(scope, order, expires=datetime.fromisoformat(stamp) if stamp else None)
    if not status['ok']:
        raise CloudError(status['status'])
    data = response['data']
    if Decimal(str(data['limit'])) != Decimal(str(config.budget_usd)):
        raise CloudError('key_limit')
    return data


def _scope(config):
    base = 'joint-v1-' + hashlib.sha256(config._key.encode()).hexdigest()
    return base


def _limits(config):
    # Production uses the per-guest full-study gate and shared lifetime USD limit.
    requests = 1_000_000 if config.public_lifetime else 100
    return dict(global_daily_limit=requests, visitor_daily_limit=requests, max_model_calls=1_000_000,
                max_cost_usd=config.budget_usd, daily_cost_usd=config.budget_usd)


def _capacity_code(exc):
    return {'free_rate_limit': 'turn_daily_limit', 'usage_cost_limit': 'turn_budget',
            'turn_busy': 'turn_busy', 'turn_expired': 'turn_expired'}.get(exc.code, 'ledger_unavailable')


def availability(config, slots):
    """Local hint only. Do not create a ledger or contact a supplier on page view."""
    if type(config) is not _Config or not config.allow_public:
        return ''
    scope = _scope(config)
    with _AUTH_LOCK:
        _, expires, retry_at = _AUTH_HINTS.get(scope, (0, None, 0))
    if expires is not None and expires <= datetime.now(timezone.utc):
        return 'expired'
    if retry_at and monotonic() < retry_at:
        return 'key_invalid'
    path = service_usage.workspace_directory() / 'joint-usage.sqlite3'
    marker = path.with_name('.' + path.name + '.initialized')
    if not path.exists() and not marker.exists():
        return ''
    try:
        recent = _RECENT_PLAN
        planned = None
        if recent and recent[0] == scope and monotonic() < recent[1]:
            planned = recent[2].get(slots)
        book = UsageLedger(path, create=False)
        book.check_model_turn(scope, 'server', 'lifetime', _limits(config),
                              calls=slots, planned_usd=planned)
    except ServiceError as exc:
        return _capacity_code(exc)
    return ''


def _carry_verified_balance(config, account, path, scope):
    """Import only a settled, authenticated carry-forward on a clean new host."""
    import os
    import stat
    import joint_checkpoint
    from usage_ledger import _digest

    marker = path.with_name('.' + path.name + '.initialized')
    if (os.path.lexists(path) or os.path.lexists(marker)
            or type(config) is not _Config or not config.allow_public or not config.auto_review
            or not 0 < Decimal(str(config.budget_usd)) <= TOTAL):
        return
    if (not check_account({'data': account}, required_usd='0.000001')['ok']
            or Decimal(str(account['limit'])) != Decimal(str(config.budget_usd))
            or account['is_free_tier'] is not False
            or any(type(account.get(k)) not in (int, float) or account[k] != 0 for k in
                   ('byok_usage', 'byok_usage_daily', 'byok_usage_weekly', 'byok_usage_monthly'))
            or any(type(account.get(k)) not in (int, float) or not 0 <= account[k] <= account['usage'] + 1e-12
                   for k in ('usage_daily', 'usage_weekly', 'usage_monthly'))):
        return
    carry = joint_checkpoint.opening(config,account,scope)
    if not carry:
        return
    day, calls, amount = carry

    root = path.parent
    root.mkdir(mode=0o700, exist_ok=True)
    info = root.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077
            or any('joint' in entry.name.lower() for entry in root.iterdir())):
        raise CloudError('account_mismatch')
    if (json.dumps(_account(config), sort_keys=True) != json.dumps(account, sort_keys=True)
            or joint_checkpoint.opening(config, account, scope) != carry):
        raise CloudError('account_mismatch')
    # A failed or concurrent opening cannot acquire a second claim.
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW
    os.close(os.open(root / '.joint-opening.used', flags, 0o600))
    if os.path.lexists(marker):
        raise CloudError('account_mismatch')
    os.close(os.open(path, flags, 0o600))
    book = UsageLedger(path)
    with book._connection(write=True) as db:
        if db.execute('SELECT 1 FROM usage LIMIT 1').fetchone() or joint_checkpoint.opening(config, account, scope) != carry:
            raise CloudError('account_mismatch')
        # Carry the original Beijing day, total rounded spending and request
        # count. The aggregate is never represented as an additional generation.
        if not calls:
            day -= 1
        db.execute("""INSERT INTO usage(ticket, scope, owner, research, day, kind, reserved,
                      charged, receipt, pending) VALUES(?, ?, ?, ?, ?, 'opening', ?, ?, ?, 0)""",
                   (f'opening:{calls}', _digest('scope', scope), _digest('owner', 'server'),
                    _digest('run', 'lifetime'), day, amount, amount, str(account['usage'])))


def _ledger(config, account):
    # Reuse the ledger's non-resetting per-run cap across *all* visitors and
    # turns. A ticket lacking a verified receipt retains the full reservation.
    scope = _scope(config)
    path = service_usage.workspace_directory() / 'joint-usage.sqlite3'
    with _INIT_LOCK:
        if config.public_lifetime:
            return joint_public_budget.ledger(path, scope, account), scope
        try:
            if account['usage'] > 0:
                _carry_verified_balance(config, account, path, scope)
            ledger = UsageLedger(path, create=account['usage'] == 0)
        except (OSError, ServiceError):
            raise CloudError('ledger_unavailable') from None
    previous = ledger.summary(scope, 'server', 'lifetime')
    if previous['blocked'] or previous['charged_usd'] < account['usage']:
        raise CloudError('account_mismatch')
    return ledger, scope


def _plan(rows, auto_review, refresh, *, autonomous=False, profile=None, evidence_loop=False):
    """Reserve peak simultaneous liability, not 32 simultaneous dispatches.

    The engine runs one call at a time. Include earlier expected receipts
    (with full output caps) plus the *entire* next per-call reservation.
    Unusually large prior bills still meet the hard checks on every send.
    """
    if ((refresh and not auto_review) or (autonomous and (refresh or not auto_review))
            or (evidence_loop and not autonomous)):
        raise CloudError('service_changed')
    if evidence_loop:
        # No historical distribution for the two new stages. Hold the entire
        # non-resetting turn allowance until unused slots are released. This
        # is not a promise that every possible high-cost response will fit.
        return len(_LOOP_ORDER), _Client._AUTONOMOUS_TURN_LIMIT
    seats = {r['family']: r for r in rows}
    phases = [] if refresh else ['检索', '分析', '讨论', '主笔', '表决']
    if autonomous:
        phases = _AUTONOMOUS_PHASES
    elif auto_review:
        phases.extend(['修订', '复审'])
    bound = _REVIEW_INPUT if auto_review else MAX_INPUT
    settled = peak = Decimal(0)
    count = 0
    micro = Decimal('0.000001')
    for phase in phases:
        for family in (('GPT',) if phase in ('主笔', '修订') else _COUNTS):
            row = seats[family]
            output = _phase_output(row, phase, auto_review, autonomous, profile=profile)
            inputs = _PLAN_INPUTS[phase][family in ('Claude', 'Gemini')]
            reserve = token_cost(row, bound, output).quantize(micro, rounding=ROUND_CEILING)
            peak = max(peak, settled + reserve)
            settled += token_cost(row, inputs, output).quantize(micro, rounding=ROUND_CEILING)
            count += 1
    return count, peak


def complex_question(run):
    """Use the existing brief and explicit analytical needs, never question length."""
    from joint_followup import _CONFLICT

    study = run.get('study') or {}
    scope = study.get('scope') or {}
    focus = (study.get('brief') or {}).get('focus', '')
    question = run.get('question', '')
    return bool(scope.get('kind') in ('comparison', 'benchmark')
                or len(scope.get('subjects') or ()) > 1
                or '与' in focus or '、' in focus
                or _CONFLICT.search(question)
                or re.search(r'对比|比较|对标|情景|敏感性|权衡|反事实', question))


def _output_plan(seats, old_peak, run):
    """Use a fresh, fully priced directory. Neither cost bound may increase."""
    rows = seats.values()
    loop = run.get('joint', {}).get('loop_commercial') == 1
    if all(r.get('max_cost_usd') == float(token_cost(r, MAX_INPUT, MAX_OUTPUT)) for r in rows):
        previous = _autonomous_reservation(rows, evidence_loop=loop)
        profiles = ('long_discussion', 'balanced') if complex_question(run) else ('compact',)
        for profile in profiles:
            if profile == 'long_discussion' and catalog.phase_output(seats['Gemini']) != 1024:
                continue
            _, peak = _plan(rows, True, False, autonomous=True, profile=profile, evidence_loop=loop)
            if peak <= old_peak and _autonomous_reservation(rows, profile=profile, evidence_loop=loop) <= previous:
                return profile, peak
    # The new receipt format is still useful when only the old limits qualify.
    return 'measured', old_peak


def _cache_plans(scope, rows, auto_review, *, evidence_loop=False):
    """Cache only an expiring local price hint. Never authorize with it."""
    global _RECENT_PLAN
    amounts = {}
    for refresh in ([False, True] if auto_review else [False]):
        count, peak = _plan(rows, auto_review, refresh)
        amounts[count] = float(peak)
    if auto_review:
        count, peak = _plan(rows, True, False, autonomous=True)
        amounts[count] = float(peak)
        if evidence_loop:
            count, peak = _plan(rows, True, False, autonomous=True, evidence_loop=True)
            amounts[count] = float(peak)
    _RECENT_PLAN = (scope, monotonic() + 300, amounts)


def _loop_requested(run):
    """A saved marker alone never opts a server or a follow-up into a larger turn."""
    j = run['joint']
    if not any(key in j for key in ('seat_loop_version', 'loop_commercial', 'loop_slots', 'loop_calls')):
        return False
    from joint_reopen import _protocol
    versions = ('loop_commercial', 'autonomous', 'seat_flow_version', 'seat_output_version',
                'seat_action_version', 'seat_recovery_version', 'seat_evidence_version')
    if (not _protocol(j) or any(type(j.get(k)) is not int or j[k] != 1 for k in versions)
            or j['loop_slots'] != 12 or j.get('auto_review') is not True
            or j.get('private') or j.get('parent') or 'full_followup' in run or 'ballot_continuation' in run
            or any(s.get('joint_upload') for s in run.get('sources', ()))
            or type(run['config'].get('max_model_calls')) is not int
            or run['config']['max_model_calls'] != len(_LOOP_ORDER)
            or type(run['config'].get('max_tools')) is not int or run['config']['max_tools'] != 18
            or run['config'].get('max_cost_usd') != float(TOTAL)):
        raise CloudError('service_changed')
    return True


def sync_loop(client, run):
    """Prune optional steps only. A checkpoint cannot add or replay a paid slot."""
    if not isinstance(client, _Client):
        return
    with client._lock:
        client._loop_ready = False
        if client._loop and client._stopped:
            raise ServiceError('本轮已停止。请先核对已发请求和费用，未继续调用。', code='joint_usage')
        try:
            if _loop_requested(run) != client._loop:
                raise ValueError
            if not client._loop:
                return
            from joint_reopen import commercial_order
            order = commercial_order(run)
            j = run['joint']
            calls = j['calls']
            records = calls[:6] + j['read_calls'] + calls[6:18] + j['loop_calls'] + calls[18:]
            sent = [(c['phase'], c['seat']) for c in records]
            n = len(sent)
            remaining = order[n:]
            # Require the unchanged six-seat opening and final review. Within
            # the optional block only whole picks and the whole debate may go.
            debates = [item for item in order if item[0] == '再讨论']
            if (not client._hold or not client._config.evidence_loop or not client._autonomous
                    or n != len(client._sent_tickets) or n != run['metrics']['model_calls']
                    or n != len(client._responses) + len(client._prior_receipts)
                    or sent != client._loop_sent or sent != order[:n]
                    or order[:24] != list(_LOOP_ORDER[:24]) or order[-7:] != list(_LOOP_ORDER[-7:])
                    or len(debates) not in (0, 6)
                    or remaining != [slot for slot in client._order if slot in remaining]):
                raise ValueError
            client._order = remaining
            client._loop_ready = bool(remaining and (n < 24 or j['phase'] >= 4))
        except (ValueError, AttributeError, IndexError, KeyError, TypeError):
            raise ServiceError('补查复议顺序与已发回执不符，已停止后续请求。', code='service_changed') from None


def admit_turn(client, run, *, visitor=None):
    """A lease belongs to a live in-memory client only, never to an imported project."""
    if not isinstance(client, _Client):
        return
    with client._lock:
        j = run['joint']
        if client._hold or client._stopped or j.get('calls') or j.get('read_calls'):
            raise CloudError('service_changed')
        autonomous = j.get('autonomous') == 1
        if autonomous != client._autonomous:
            raise CloudError('service_changed')
        loop = _loop_requested(run)
        if loop and (not client._config.evidence_loop or not autonomous
                     or any(type(obj.get(key)) is not int or obj[key] != 0
                            for obj, key in ((j, 'phase'), (j, 'pos'), (run['metrics'], 'tool_calls'),
                                             (run['metrics'], 'model_calls')))
                     or any(j.get(key) != [] for key in ('calls', 'read_calls', 'loop_calls'))):
            raise CloudError('service_changed')
        count, planned = _plan(client._rows.values(), client._config.auto_review, 'refresh' in j,
                               autonomous=autonomous, evidence_loop=loop)
        profile = None
        if 'seat_flow_version' in j and (
            type(j['seat_flow_version']) is not int or j['seat_flow_version'] != 1
            or j.get('seat_output_version') != 1
        ):
            raise CloudError('service_changed')
        if 'seat_output_version' in j:
            if not autonomous or type(j['seat_output_version']) is not int or j['seat_output_version'] != 1:
                raise CloudError('service_changed')
            profile, planned = _output_plan(client._rows, planned, run)
        if run['config'].get('max_model_calls') != (32 if autonomous and not loop else count):
            raise CloudError('service_changed')
        if loop and _autonomous_reservation(client._rows.values(), profile=profile, evidence_loop=True) > TOTAL:
            raise CloudError('joint_limit')
        if autonomous and (j.get('private') or run['metrics']['model_calls'] != 0
                           or run['config']['max_cost_usd'] != float(TOTAL)
                           or run['config']['max_tools'] != 18):
            raise CloudError('service_changed')
        if client._config.public_lifetime:
            if not visitor:
                raise CloudError('visitor_limit')
            if 'refresh' not in run['joint']:
                client._visitor_hold = visitor_quota.reserve(visitor)
        try:
            client._hold = client._ledger.hold_model_turn(
                client._scope, 'server', 'lifetime', _limits(client._config),
                calls=count, planned_usd=float(planned))
            client._output_profile = profile
            client._loop = loop
            if loop:
                client._order = list(_LOOP_ORDER)
                client._remaining = {family: count + 3 for family, count in _COUNTS.items()}
        except ServiceError as exc:
            raise CloudError(_capacity_code(exc)) from None
        finally:
            if not client._hold:
                _release_visitor(client)


def _ballot_receipts(run):
    """Reconcile all nineteen previous charges. Never create a replacement receipt."""
    calls, metrics = run['joint']['calls'], run['metrics']
    ids = set()
    charged = Decimal(0)
    tokens = reported = 0
    if len(calls) != 19 or metrics['model_calls'] != 19:
        raise CloudError('service_changed')
    for call in calls:
        rid = call['response_id_hash']
        usage = call['usage']
        cost = usage['cost']
        if (call['code'] != 'ok' or not re.fullmatch('[0-9a-f]{64}', rid) or rid in ids
                or type(cost) not in (int, float) or not 0 <= cost <= .30
                or type(usage['total_tokens']) is not int or usage['total_tokens'] <= 0):
            raise CloudError('service_changed')
        ids.add(rid)
        tokens += usage['total_tokens']
        reported = round(reported + cost, 10)
        charged += Decimal(str(cost)).quantize(Decimal('0.000001'), rounding=ROUND_CEILING)
    if (metrics['actual_reported_usd'] != reported or metrics['tokens'] != tokens
            or charged >= Decimal(str(run['config']['max_cost_usd']))):
        raise CloudError('service_changed')
    return charged, ids


def _admit_ballots(client, run):
    """Worker only, following a one-use server grant for an already counted start."""
    from joint_engine import _prompt, digest

    if not isinstance(client, _Client) or not client._config.public_lifetime:
        raise CloudError('service_changed')
    with client._lock:
        j = run['joint']
        if (client._hold or client._stopped or client._visitor_hold or not client._config.auto_review
                or not run.get('ballot_continuation') or not j.get('held_edition')
                or j['phase'] != 5 or j['pos'] != 0 or j['votes'] or 'review' in j or 'refresh' in j
                or run['config']['max_model_calls'] not in (25, 32)
                or run['config']['max_cost_usd'] != min(.30, client._config.budget_usd)
                or j['roster'] != [dict(name=f, model=m) for f, m in client.models.items()]):
            raise CloudError('service_changed')
        charged, ids = _ballot_receipts(run)
        planned = Decimal(0)
        ballots = []
        for idx, family in enumerate(client.models):
            messages, _ = _prompt(run, '表决', idx)
            text = messages[1]['content']
            if not text.startswith('任务：表决\n') or not j['draft'] or j['draft'] not in text:
                raise CloudError('service_changed')
            _, reserve = _request(client._rows[family], messages, client._config._key, auto_review=True)
            planned += reserve.quantize(Decimal('0.000001'), rounding=ROUND_CEILING)
            ballots.append((family, digest(messages)))
        if len(ballots) != 6 or charged + planned > Decimal(str(run['config']['max_cost_usd'])):
            raise CloudError('turn_budget')
        try:
            client._hold = client._ledger.hold_model_turn(
                client._scope, 'server', 'lifetime', _limits(client._config),
                calls=6, planned_usd=float(planned))
        except ServiceError as exc:
            raise CloudError(_capacity_code(exc)) from None
        client._ballots = ballots
        client._prior_receipts = ids
        client._remaining = dict.fromkeys(client.models, 1)


def _release_visitor(client):
    if client._visitor_hold:
        try:
            visitor_quota.release(client._visitor_hold)
            client._visitor_hold = None
        except CloudError:
            # A failed release keeps its reservation until expiration.
            pass


def release_turn(client):
    """Release unused capacity only. On storage failure expiration is the backstop."""
    if not isinstance(client, _Client):
        return
    with client._lock:
        _release_visitor(client)
        if client._hold:
            client._stopped = True
            try:
                client._ledger.release_model_turn(client._hold)
                client._hold = None
            except ServiceError:
                pass


def make_client(config, *, operator=False, autonomous=False):
    """Independent server preflight. Only trusted operator code sets operator."""
    if (type(config) is not _Config or not config.enabled
            or (autonomous and not (config.public_lifetime and config.allow_public and config.auto_review))
            or (config.allow_public is not True and operator is not True)):
        raise CloudError('joint_disabled')
    try:
        rows = catalog.inspect_catalog(_catalog_read)
        wire._step_seconds()  # The catalog intentionally coalesces network errors.
        if not _routes_ok(rows):
            raise CloudError('catalog_unverified')
        if config.auto_review and (_autonomous_reservation(rows) if autonomous else _review_reservation(rows)) > TOTAL:
            raise CloudError('joint_limit')
        account = _account(config)
        ledger, scope = _ledger(config, account)
        if _eligible(rows, config._key) != frozenset(_COUNTS):
            raise CloudError('model_access')
        _cache_plans(scope, rows, config.auto_review, evidence_loop=config.evidence_loop)
        return _Client(config, rows, ledger, scope, autonomous=autonomous)
    except CloudError:
        raise
    except Exception:
        raise CloudError('preflight_unavailable') from None


def _request(spec, messages, key, *, auto_review=False, autonomous=False, profile=None, evidence_loop=False):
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
    header, newline, _ = messages[1]['content'].partition('\n')
    phase = header[3:] if newline and header.startswith('任务：') else ''
    if phase in _LOOP_PHASES and not (autonomous and evidence_loop):
        raise CloudError('service_changed')
    if phase:
        payload['max_tokens'] = _phase_output(spec, phase, auto_review, autonomous, profile=profile)
    extra = 0
    if autonomous:
        from joint_actions52 import response_format
        fmt = response_format(messages[1]["content"])
        if phase in _LOOP_PHASES and not fmt:
            raise CloudError('input_invalid')
        if fmt:
            payload["response_format"] = fmt
            extra = len(wire._encode(fmt))
    body = wire._encode(payload)
    estimate_tokens = min(MAX_INPUT, len(wire._encode(messages)) + _OVERHEAD + extra)
    bound = _LOOP_INPUTS.get(phase, _REVIEW_INPUT) if evidence_loop else _REVIEW_INPUT
    if auto_review and estimate_tokens > bound:
        raise CloudError('input_limit' if evidence_loop else 'input_invalid')
    reserve = token_cost(spec, estimate_tokens, payload['max_tokens'])
    return body, reserve


class _Client:
    _AUTONOMOUS_TURN_LIMIT = Decimal('0.075')

    def __init__(self, config, rows, ledger, scope, *, autonomous=False):
        self._config = config
        self._rows = {row['family']: row for row in rows}
        # The first seat also synthesizes the manuscript. Keep GPT in that role
        # even if a provider changes the order of its public directory.
        self.models = {family: self._rows[family]['model'] for family in _COUNTS}
        self._ledger = ledger
        self._scope = scope
        self._hold = None
        self._visitor_hold = None
        # Server only. The digest cannot redeem a guest start. These are
        # historical usage tickets, never an unspent model reservation.
        self._committed_start = None
        self._sent_tickets = []
        self._lock = threading.Lock()
        self._responses = set()
        self._ballots = None
        self._prior_receipts = set()
        self._dispatched_phases = set()
        self._autonomous = autonomous
        self._loop = bool(autonomous and config.evidence_loop)
        self._loop_sent = []
        self._loop_ready = False
        self._output_profile = None
        # This live client owns one turn, including pauses. Never take a
        # remaining allowance from a project or a browser checkpoint.
        self._turn_liability = Decimal(0)
        self._order = list(_AUTONOMOUS_ORDER) if autonomous else None
        self._remaining = (_REVIEW_COUNTS if config.auto_review else _COUNTS).copy()
        if autonomous:
            self._remaining = {family: count+1 for family, count in _COUNTS.items()}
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
        from joint_engine import digest
        from research_tasks import publish_request_progress
        if self._config.public_lifetime:
            if not self._hold:
                raise CloudError('joint_disabled')
        if self._stopped or not self._remaining.get(family):
            raise CloudError('joint_limit')
        if self._loop and not self._loop_ready:
            raise CloudError('service_changed')
        if on_send is not None and not callable(on_send):
            raise CloudError('input_invalid')
        spec = self._rows[family]
        key = self._config._key
        body, reserve = _request(spec, messages, key, auto_review=self._config.auto_review,
                                 autonomous=self._autonomous, profile=self._output_profile, evidence_loop=self._loop)
        if self._ballots is not None:
            if not self._ballots or self._ballots[0] != (family, digest(messages)):
                raise CloudError('service_changed')
        payload = json.loads(body)
        cap = payload['max_tokens']
        header = payload['messages'][1]['content']
        if self._autonomous and (not self._order or self._order[0][1] != family
                                 or not header.startswith(f'任务：{self._order[0][0]}\n')):
            raise CloudError('service_changed')
        input_cap = _LOOP_INPUTS.get(self._order[0][0], _REVIEW_INPUT) if self._loop else _REVIEW_INPUT
        if self._autonomous:
            # Hold the full admitted input bound for this dispatch, even if
            # the shared ledger estimates a lower cost for this prompt.
            micro = Decimal('0.000001')
            exposure = token_cost(spec, input_cap, cap).quantize(micro, rounding=ROUND_CEILING)
            if self._turn_liability + exposure > self._AUTONOMOUS_TURN_LIMIT:
                raise CloudError('turn_budget')
        ballot = self._config.auto_review and family == 'Claude' and header.startswith(_BALLOT_PHASES)
        search = self._config.auto_review and family == 'Kimi' and header.startswith(_SEARCH_PHASES)
        phase = header.partition('\n')[0] if ballot or search or cap > MAX_OUTPUT else ''
        if (family, phase) in self._dispatched_phases:
            raise CloudError('joint_limit')
        wire._step_seconds()
        account = _account(self._config)
        if self._config.public_lifetime:
            joint_public_budget.reconcile(self._ledger, self._scope, account)
        wire._step_seconds()
        if Decimal(str(account['limit_remaining'])) < reserve:
            raise CloudError('insufficient')
        # UsageLedger rounds reservations up to whole microdollars. The
        # provider cap remains authoritative across servers and restarts.
        def reserve_request():
            try:
                return self._ledger.reserve(self._scope, 'server', 'lifetime', 'model',
                                            _limits(self._config), reserved_usd=float(reserve),
                                            hold=self._hold)
            except ServiceError as exc:
                raise CloudError(_capacity_code(exc) if self._hold else 'joint_limit') from None

        # A handshake may be retried without any billable request. For
        # admitted jobs convert one held slot into a ticket at the boundary
        # *after* connection and *before* transmitting a model request.
        ticket = None if self._hold else reserve_request()
        sent = False
        progress = None
        settlement = dict(error_code='joint_unavailable')

        def failure(code):
            error = CloudError(code)
            if sent and self._output_profile:
                error.max_tokens = cap
            return error

        def dispatch():
            nonlocal sent, progress, ticket
            if sent:
                raise CloudError('duplicate')
            wire._step_seconds()
            if ticket is None:
                ticket = reserve_request()
                wire._step_seconds()
            if on_send is not None:
                try:
                    on_send()
                except ServiceError as exc:
                    allowed = ('joint_budget', 'research_cancelled', 'background_timeout')
                    raise CloudError(exc.code if exc.code in allowed else 'joint_unavailable') from None
            if self._visitor_hold:
                visitor_quota.commit(self._visitor_hold)
                self._committed_start = visitor_quota._identity('hold', self._visitor_hold)
                self._visitor_hold = None
            if self._autonomous:
                self._sent_tickets.append(ticket)
            progress = publish_request_progress('model', 'started', requested_model=spec['model'])
            self._remaining[family] -= 1
            if self._autonomous:
                self._turn_liability += exposure
                slot = self._order.pop(0)
                if self._loop:
                    self._loop_sent.append(slot)
                    self._loop_ready = False
            if self._ballots is not None:
                self._ballots.pop(0)
            if phase:
                self._dispatched_phases.add((family, phase))
            sent = True

        def settle_receipt(response_id, receipt):
            if self._config.auto_review and receipt['usage']['prompt_tokens'] > input_cap:
                raise CloudError('usage_invalid', **receipt)
            cost = receipt['usage']['cost']
            if Decimal(str(cost)) > reserve:
                raise CloudError('cost_exceeded', **receipt)
            if response_id in self._responses or (self._prior_receipts and digest(response_id) in self._prior_receipts):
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
            if self._output_profile and len(content) > 8192:
                oversized = CloudError('response_invalid', **receipt)
                oversized.size_rejected = True
                raise oversized
            if (not content.strip() or len(content) > 8192 or key in content
                    or _SENSITIVE.search(content) or redact(content) != content):
                raise CloudError('response_invalid', **receipt)
            if self._output_profile:
                receipt.update(max_tokens=cap, finish_reason='stop', verified_receipt=True)
            return dict(content=content.strip(), provider=provider, response_id=response_id, **receipt)
        except CloudError as exc:
            if sent and self._output_profile:
                exc.max_tokens = cap
                # Raw transport exceptions can claim arbitrary usage. Only
                # settle_receipt has validated the route, cost and unique ID.
                if settlement.get('cost_usd') is not None:
                    from joint_engine import digest
                    reason = raw['choices'][0].get('finish_reason')
                    exc.finish_reason = reason if reason in _FINISH_REASONS else 'unknown'
                    exc.response_id_hash = digest(raw['id'])
                    exc.verified_receipt = True
            if self._loop and sent and settlement.get('cost_usd') is None:
                # Even a normally recoverable HTTP failure is an unknown
                # debit after dispatch. Keep the reservation and require
                # reconciliation before *any* subsequent model request.
                exc.verified_receipt = False
                self._stopped = True
            settlement['error_code'] = exc.code
            if exc.code not in ('http_429', 'timeout', 'network_error', 'http_502', 'http_503', 'http_504',
                                'incomplete', 'response_invalid'):
                self._stopped = True
            raise
        except Exception:
            self._stopped = True
            raise failure('joint_unavailable') from None
        finally:
            # Pre-dispatch cancellation or connection failure cannot incur a
            # generation charge. After dispatch retain any uncertain reservation.
            if not sent:
                settlement['cost_usd'] = 0
            try:
                if ticket is not None:
                    self._ledger.finish(ticket, **settlement)
                    # Only a settled, verifier-approved receipt releases the
                    # difference. Unknown outcomes retain their entire hold.
                    if self._autonomous and sent and settlement.get('cost_usd') is not None:
                        paid = Decimal(str(settlement['cost_usd'])).quantize(micro, rounding=ROUND_CEILING)
                        self._turn_liability -= exposure - paid
            except Exception:
                self._stopped = True
                settlement['error_code'] = 'settlement_unavailable'
                raise failure('settlement_unavailable') from None
            finally:
                if sent:
                    event = 'failed' if settlement.get('error_code') else 'completed'
                    publish_request_progress('model', event, token=progress,
                                             actual_model=settlement.get('actual_model'))


if __name__ == '__main__':
    print(json.dumps(estimate(), ensure_ascii=False, indent=2))
