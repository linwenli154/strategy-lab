"""Resume one admitted public turn on the original server and disks only.

The background driver authenticates, locks and replaces the current job. Its
encrypted side record authenticates the *closed* step to the current key. It
contains neither a provider credential nor a redeemable hold. To resume, atomically
rotate the still-unused reservation in place. A second claimant, stale process
or old proof cannot spend it. Uncertain sends are never eligible.
"""
from collections import Counter
from decimal import Decimal
from hashlib import sha256
import hmac
import json
import re
import secrets
from time import time
from typing import NamedTuple

from cloud_transport import CloudError
from engine import prepare_run_config
from joint_engine import digest
import joint_provider as provider
import joint_runtime as runtime
from joint_search import LIMITS as SEARCH_LIMITS, SearchSession
import joint_visitor_quota as quota
from providers import ServiceError
from research_workspace import _resume_policy, service_binding
import service_usage
from usage_ledger import UsageLedger, _amount, _digest


_DOMAIN = b'StrategyLab/public-job/restart/v1\0'
_WINDOW = 900
_MAX_PROOF = 65536
_CLOSED = (KeyError, TypeError, ValueError, IndexError, AttributeError, ArithmeticError,
           OSError, RecursionError, CloudError, ServiceError)
_VERSIONS = dict(autonomous=1, seat_protocol=2, seat_evidence_version=1, seat_action_version=1,
                 seat_recovery_version=1, seat_output_version=1, seat_flow_version=1)


def _require(ok):
    if not ok:
        raise ValueError('unverified checkpoint')


def _policy(p, visitor, *, restoring):
    r = p['run']
    j = r['joint']
    route, config = runtime._resolve()
    _require(route == 'cloud' and type(config) is provider._Config and runtime._autonomous_service(config))
    # The server switch is part of the authority. A project cannot opt in,
    # and a turn admitted under one protocol cannot resume under the other.
    loop = config.evidence_loop
    versions = _VERSIONS
    if loop:
        versions = dict(versions, seat_loop_version=1, loop_commercial=1, loop_slots=12)
        if "seat_intent_version" in j:
            versions["seat_intent_version"] = 1
            if "seat_lookup_version" in j:
                versions["seat_lookup_version"] = 1
                if "seat_direct_version" in j:
                    versions["seat_direct_version"] = 1
            if "seat_issuer_version" in j:
                versions["seat_issuer_version"] = 1
        _require(type(j['loop_calls']) is list and len(j['loop_calls']) <= 12)
    else:
        _require(not any(k.startswith('loop_') for k in j))
    _require(p['workspace_kind'] == 'ai' and not p.get('study_example') and not p.get('research_case')
             and not p.get('materials') and not p.get('material_consent')
             and re.fullmatch('[a-f0-9]{32}', visitor) and re.fullmatch('[a-f0-9]{32}', r['job_generation'])
             and r['status'] == 'running' and r['step_open'] is False and not r.get('pending_action')
             and not any(r.get(k) for k in ('pending_model_request', 'background_dispatch_token',
                       'async_request_outcome_unknown', 'request_progress', 'data_stale', 'report'))
             and 'ballot_continuation' not in r and 'full_followup' not in r
             and r['input_version'] == p['data_version'] and j['preflight'] is True
             and not j['private'] and not j.get('parent')
             and all(type(j[k]) is int and j[k] == v for k, v in versions.items())
             and not any(k.startswith('seat_') and k.endswith('_version') and k not in versions for k in j)
             and j['opinion_protocol'] == j['publication_version'] == 1
             and type(r['metrics']['model_calls']) is int and 0 < r['metrics']['model_calls'] < (43 if loop else 31)
             and r['steps_saved'] > r['metrics']['model_calls']
             and 0 <= r['metrics']['tool_calls'] <= 18)
    cfg = runtime.settings()
    binding, limits = service_binding(cfg), prepare_run_config(cfg)
    limits['max_tools'] = 18
    if loop:
        limits['max_model_calls'] = 43
    candidate = dict(r, config=limits)
    _require(runtime._autonomous_study(candidate, config)
             and r['resume_policy'] == _resume_policy(cfg, limits))
    if restoring:
        _require(p.get('service_binding') is None and 'config' not in r)
    else:
        _require(p['service_binding'] == binding and r['config'] == limits)
    # Include generation, source/receipt text, stage, revision, budgets and
    # counters. Mutable UI fields and decrypted credentials are never copied.
    policy = [provider._limits(config), str(provider._Client._AUTONOMOUS_TURN_LIMIT),
              provider._REVIEW_INPUT, provider._LOOP_ORDER if loop else provider._AUTONOMOUS_ORDER,
              quota._LIMIT, SEARCH_LIMITS]
    if loop:
        policy.extend([provider._LOOP_INPUTS, str(provider.TOTAL)])
    stamp = digest([p['id'], p['question'], p['data_version'], candidate, binding, visitor, policy])
    return config, binding, limits, stamp


def _files():
    root = service_usage.workspace_directory()
    files = []
    for file in ('joint-usage.sqlite3', 'visitor-starts.sqlite3', 'official-reads.sqlite3'):
        path = root / file
        for entry in (path, root / ('.' + file + '.initialized')):
            info = entry.lstat()
            files.append([info.st_dev, info.st_ino])
    return digest([str(root.absolute()), files])


def _guest(visitor, committed):
    with quota._transaction(read_only=True) as db:
        owner = quota._identity('guest', visitor)
        row = db.execute('''SELECT s.day, b.browser FROM visitor_starts s
            LEFT JOIN visitor_bindings b ON b.visitor=s.visitor
            WHERE s.token=? AND s.visitor=? AND s.expires IS NULL''', (committed, owner)).fetchone()
        # A valid turn may straddle Beijing midnight. The original committed
        # start must still exist, and cannot be moved to a different day.
        _require(row and row['day'] <= quota._day(quota.time()))
        return digest([row['day'], (row['browser'] or b'').hex(), owner.hex()])


def _search_meter(visitor):
    book = UsageLedger(service_usage._ledger_path('public-originals', 'search'), create=False)
    with book._connection() as db:
        count, unsettled = db.execute('''SELECT count(*), max(pending OR blocked)
            FROM usage WHERE scope=? AND owner=?''',
            (_digest('scope', 'public-originals'), _digest('owner', visitor))).fetchone()
        _require(not unsettled)
        return count


class _Receipts(NamedTuple):
    calls: list
    planned: int
    spent: int
    references: set
    phases: set
    remaining: dict
    sent: list
    order: list
    liability: Decimal


def _receipts(r, client):
    """Rebuild dispatch order, receipt identities and rounded exposure independently."""
    j, metrics = r['joint'], r['metrics']
    loop = client._loop
    _require(loop is client._config.evidence_loop and loop is ('loop_commercial' in j))
    maximum = list(provider._LOOP_ORDER if loop else provider._AUTONOMOUS_ORDER)
    order = maximum
    if loop:
        from joint_reopen import commercial_order
        order = commercial_order(r)
        # Only the six optional selections and a whole further discussion
        # can be skipped. The retained seats must be in their original order.
        middle = order[24:-7]
        picks = [pair for pair in maximum[24:30] if pair in middle]
        _require(order[:24] == maximum[:24] and order[-7:] == maximum[-7:]
                 and middle in (picks, picks + maximum[30:36]))
    extra = j.get('loop_calls', [])
    calls = j['calls'][:6] + j['read_calls'] + j['calls'][6:18] + extra + j['calls'][18:]
    n = len(calls)
    _require(n == metrics['model_calls'] and n == len(client._sent_tickets) and n < len(order)
             and len(extra) == min(max(0, n-24), len(order)-31)
             and len(set(client._sent_tickets)) == n and len(j['read_calls']) == min(6, max(0, n-6))
             and j['roster'] == [dict(name=f, model=m) for f, m in client.models.items()])
    rows = client._rows
    _require(provider._routes_ok(list(rows.values())))
    count, peak = provider._plan(rows.values(), True, False, autonomous=True, evidence_loop=loop)
    profile, peak = provider._output_plan(rows, peak, r)
    _require(count == len(maximum) == (43 if loop else 31) and profile == client._output_profile)
    if loop:
        _require(provider._autonomous_reservation(rows.values(), profile=profile, evidence_loop=True)
                 <= provider.TOTAL)
    # A shorter route never creates a new reservation. Debit only actual
    # dispatches from the original per-seat allocation and ledger hold.
    remaining = dict(Counter(family for _, family in maximum))
    spent = tokens = reported = 0
    receipts, phases = set(), set()
    for call, (phase, family) in zip(calls, order):
        usage = call['usage']
        cost, total = usage['cost'], usage['total_tokens']
        cap = provider._phase_output(rows[family], phase, True, True, profile=profile)
        ref = call['response_id_hash']
        if loop:
            inputs, outputs = usage['prompt_tokens'], usage['completion_tokens']
            _require(type(inputs) is int and 0 < inputs <= provider._LOOP_INPUTS.get(phase, provider._REVIEW_INPUT)
                     and type(outputs) is int and 0 < outputs <= cap and total == inputs + outputs)
        _require((call['phase'], call['seat']) == (phase, family)
                 and call['requested'] == client.models[family] and provider.matches_model(family, call['actual'])
                 and not call.get('unconfirmed') and call['max_tokens'] == cap
                 and (call['code'] == 'ok' and call['finish_reason'] == 'stop'
                      or call['code'] in ('incomplete', 'response_invalid') and call.get('verified_receipt') is True)
                 and re.fullmatch('[a-f0-9]{64}', ref) and ref not in receipts
                 and type(total) is int and total > 0 and type(cost) in (float, int) and 0 <= cost <= .075)
        reported = round(reported + cost, 10)
        spent += _amount(cost)
        tokens += total
        remaining[family] -= 1
        receipts.add(ref)
        if (cap > provider.MAX_OUTPUT or (family, phase) in (('Claude', '表决'), ('Kimi', '检索'))):
            phases.add((family, '任务：' + phase))
    charged = Decimal(spent) / 1_000_000
    _require(tokens == metrics['tokens'] and reported == metrics['actual_reported_usd']
             and charged < client._AUTONOMOUS_TURN_LIMIT)
    return _Receipts(calls, _amount(float(peak)), spent, receipts, phases, remaining,
                     order[:n], order[n:], charged)


def _verify_ledger(db, client, records):
    scope = _digest('scope', client._scope)
    owner, run = _digest('owner', 'server'), _digest('run', 'lifetime')
    total, confirmed, blocked = db.execute('''SELECT count(*), sum(charged), max(blocked)
        FROM usage WHERE scope=? AND pending=0''', (scope,)).fetchone()
    _require(not blocked and confirmed < _amount(client._config.budget_usd, limit=True))
    bill = []
    previous = 0
    for ticket, call in zip(client._sent_tickets, records.calls):
        # The client dispatches serially. Other jobs may interleave inserts,
        # but two equal-price calls to one model cannot exchange tickets.
        row = db.execute('SELECT rowid, * FROM usage WHERE ticket=?', (ticket,)).fetchone()
        cost = call['usage']['cost']
        _require(row and row['rowid'] > previous and row['kind'] == 'model' and row['scope'] == scope
                 and row['owner'] == owner and row['research'] == run
                 and not row['pending'] and not row['blocked'] and row['actual_model'] == call['actual']
                 and (not row['error_code'] or row['error_code'] == call['code'])
                 and row['receipt'] == str(cost) and row['charged'] == _amount(cost) <= row['reserved'])
        previous = row['rowid']
        bill.append([ticket, row['day'], row['reserved'], row['charged'], row['error_code']])
    hold = db.execute('SELECT * FROM model_holds WHERE last_ticket=?', (client._sent_tickets[-1],)).fetchall()
    _require(len(hold) == 1)
    h = hold[0]
    _require(h['scope'] == scope and h['owner'] == owner and h['research'] == run
             and h['calls'] == sum(records.remaining.values()) and h['expires'] > client._ledger.clock()
             and records.planned > records.spent
             and h['planned'] == records.planned - records.spent + bill[-1][3])
    bound = [h['token'], h['calls'], h['planned'], h['expires'], bill]
    if client._loop:
        # A profile label alone does not bind its future per-phase ceilings.
        bound.append([provider._phase_output(client._rows[family], phase, True, True,
                                             profile=client._output_profile)
                      for phase, family in provider._LOOP_ORDER])
    return h['token'], digest(bound), (total, confirmed)


def _search_limits(session):
    """No URLs, original bytes or executable objects travel as trusted inputs."""
    from joint_seat_sources import finance, media
    # Recreate only restrictions. The normal restored-read path revalidates
    # selected links against a newly metered public directory.
    errors = []
    for (source, args), count in getattr(session, '_seat_index_errors', {}).items():
        _require(source in (finance._index, media._index))
        errors.append([source is finance._index, args, count])
    return dict(denied=sorted(getattr(session, '_seat_denials', ())),
                routes=dict(getattr(session, '_seat_routes', {})),
                filings=dict(session._filing_checks),
                hosts=sorted(getattr(session, '_seat_article_denials', ())),
                blocked=sorted(session._blocked_addresses), ceiling=getattr(session, 'public_ceiling', False),
                errors=errors, empty={k: sorted(v) for k, v in getattr(session, '_seat_empty_directions', {}).items()})


def _searcher(visitor, limits):
    from joint_seat_sources import finance, media
    session = SearchSession(visitor)
    session.enable_public_search()
    session._seat_indexes, session._seat_choices, session._seat_originals = {}, {}, {}
    session._seat_restored = True
    session._seat_denials = set(limits['denied'])
    session._seat_routes = dict(limits.get('routes', {}))
    filings = limits.get('filings', {})
    _require(type(filings) is dict and len(filings) <= 32 and all(
        type(d) is str and re.fullmatch('[0-9a-f]{64}', d)
        for pair in filings.items() for d in pair))
    session._filing_checks = dict(filings)
    session._seat_article_denials = set(limits['hosts'])
    session._blocked_addresses = set(limits['blocked'])
    session.public_ceiling = limits['ceiling']
    session._seat_empty_directions = {k: set(v) for k, v in limits['empty'].items()}
    session._seat_index_errors = {(finance._index if is_finance else media._index, tuple(args)): count
                                  for is_finance, args, count in limits['errors']}
    return session


def _tag(config, raw):
    return hmac.digest(config._key.encode(), _DOMAIN + raw, 'sha256')


def capture(p, visitor):
    try:
        config, _, _, stamp = _policy(p, visitor, restoring=False)
        r = p['run']
        with runtime._LOCK:
            at, epoch, (client, search), pin = runtime._LIVE[visitor, r['id'], 'cloud']
        age = runtime.monotonic() - at
        closed = time() - age
        _require(0 <= age < _WINDOW and runtime._checkpoint(p) == pin
                 and epoch == sha256(config._key.encode()).digest()
                 and type(client) in (provider._Client, _ResumedClient)
                 and client._restart_generation == r['job_generation']
                 and client._scope == provider._scope(config) and client._autonomous
                 and not client._stopped and not client._visitor_hold and client._committed_start
                 and client._hold and not client._ballots and search._visitor == visitor and search._public_search
                 and not search._lock.locked() and not search._failures and not search._later_read)
        _require(client._lock.acquire(blocking=False))
        try:
            records = _receipts(r, client)
            _require(records.references == client._prior_receipts | {digest(raw) for raw in client._responses}
                     and records.phases == client._dispatched_phases and records.remaining == client._remaining
                     and (not client._loop or records.sent == client._loop_sent)
                     and records.order == client._order and records.liability == client._turn_liability)
            _require(client._ledger.path == (service_usage.workspace_directory() / 'joint-usage.sqlite3').absolute())
            with client._ledger._connection() as db:
                token, mark, floor = _verify_ledger(db, client, records)
                _require(token == client._hold)
            info = dict(stamp=stamp, files=_files(), closed=closed, mark=mark, floor=floor,
                        start=client._committed_start.hex(), owner=_guest(visitor, client._committed_start),
                        rows=list(client._rows.values()), profile=client._output_profile,
                        tickets=client._sent_tickets, search=_search_limits(search), reads=_search_meter(visitor))
            raw = json.dumps(info, separators=(',', ':'), allow_nan=False).encode()
            _require(len(raw) + 32 <= _MAX_PROOF)
            return _tag(config, raw) + raw
        finally:
            client._lock.release()
    except _CLOSED:
        return None


class _ResumedClient(provider._Client):
    """The first new model step rechecks the authenticated routes inside its worker."""
    _verified_routes = False

    def _chat(self, family, messages, on_send):
        if not self._verified_routes:
            rows = provider.catalog.inspect_catalog(provider._catalog_read)
            if (not provider._routes_ok(rows) or {r['family']: r for r in rows} != self._rows
                    or provider._eligible(rows, self._config._key) != frozenset(self.models)):
                raise CloudError('service_changed')
            self._verified_routes = True
        # Still performs the existing per-request live balance, lifetime ledger,
        # consent, per-turn exposure, remaining-order and dispatch checks.
        return super()._chat(family, messages, on_send)


def restore(p, visitor, proof):
    try:
        _require(type(proof) is bytes and 32 < len(proof) <= _MAX_PROOF)
        config, binding, limits, stamp = _policy(p, visitor, restoring=True)
        _require(hmac.compare_digest(proof[:32], _tag(config, proof[32:])))
        info = json.loads(proof[32:])
        _require(info['stamp'] == stamp and 0 <= time() - info['closed'] < _WINDOW and info['files'] == _files())
        start = bytes.fromhex(info['start'])
        _require(info['owner'] == _guest(visitor, start))
        root = service_usage.workspace_directory()
        _require(_search_meter(visitor) >= info['reads'])
        ledger = UsageLedger(root / 'joint-usage.sqlite3', create=False)
        client = _ResumedClient(config, info['rows'], ledger, provider._scope(config), autonomous=True)
        client._sent_tickets = info['tickets']
        client._committed_start = start
        client._output_profile = info['profile']
        client._restart_generation = p['run']['job_generation']
        records = _receipts(p['run'], client)
        client._prior_receipts = records.references
        client._dispatched_phases = records.phases
        client._remaining = records.remaining
        client._order = records.order
        if client._loop:
            client._loop_sent = records.sent
        client._turn_liability = records.liability
        search = _searcher(visitor, info['search'])
        key = visitor, p['run']['id'], 'cloud'
        pin = runtime._checkpoint(p)
        epoch = sha256(config._key.encode()).digest()
        with runtime._LOCK:
            _require(len(runtime._LIVE) < 32 and not any(k[0] == visitor or k[1] == key[1] for k in runtime._LIVE))
            with ledger._connection(write=True) as db:
                token, mark, floor = _verify_ledger(db, client, records)
                _require(info['mark'] == mark and all(a >= b for a, b in zip(floor, info['floor'])))
                # Keep expiry, original call count and planned cost. No fresh
                # admission, guest start, rebate or duplicate authority.
                client._hold = secrets.token_hex(16)
                _require(db.execute('UPDATE model_holds SET token=? WHERE token=?',
                                    (client._hold, token)).rowcount == 1)
            p['service_binding'] = binding
            p['run']['config'] = limits
            runtime._LIVE[key] = (runtime.monotonic() - (time() - info['closed']), epoch, (client, search), pin)
        return True
    except _CLOSED:
        return False
