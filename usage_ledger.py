"""Single-host request quotas and cost receipts, committed before dispatch.

The scope is a fixed server-side service ID, independent of the model, credential,
request purpose and browser session. Only opaque digests and usage data persist.
"""
from contextlib import closing, contextmanager
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
import hashlib
import math
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import time

from providers import ServiceError


_KINDS = ('model', 'search', 'catalog')
_SCALE = 1_000_000
# Longer than the 15 minute resumable-client window. A crashed worker can
# lose its unused plan, never a ticket already committed before dispatch.
_HOLD_TTL = 1200
_SECRET = re.compile(r'(?i)sk-|sk_|tvly-|bearer|password|api[_-]?key|secret|access[_-]?token')
_UNAVAILABLE = '暂时无法核对调用额度，已停止后续请求。'


def _invalid():
    return ServiceError('调用额度或记录无效，未继续请求。', code='usage_invalid')


def _digest(field, value):
    if not isinstance(value, str) or not value.strip() or len(value) > 1024:
        raise _invalid()
    return hashlib.sha256(f'StrategyLab/usage/v1/{field}/{value}'.encode()).digest()


def _amount(value, *, limit=False):
    # Round spending up, limits down. Never compare floating-point dollars.
    if (type(value) not in (int, float) or not 0 <= value <= 1_000_000
            or not math.isfinite(value)):
        raise _invalid()
    raw = Decimal(str(value)) * _SCALE
    return int(raw.to_integral_value(rounding=ROUND_FLOOR if limit else ROUND_CEILING))


def _count(value):
    if type(value) is not int or not 0 <= value <= 1_000_000:
        raise _invalid()
    return value


def _tag(value, pattern, fallback=''):
    if isinstance(value, str) and re.fullmatch(pattern, value) and not _SECRET.search(value):
        return value
    return fallback


class UsageLedger:
    """One durable reservation per physical attempt, including failures."""

    def __init__(self, path, clock=time.time, *, create=True):
        self.path = Path(path).absolute()
        self.clock = clock
        marker = self.path.with_name('.' + self.path.name + '.initialized')
        try:
            if not create:
                # Paid maintenance mode: neither an absent DB nor a missing
                # initialization marker may ever be inferred as a fresh budget.
                if not stat.S_ISREG(marker.lstat().st_mode):
                    raise _invalid()
                with self._connection() as db:
                    if db.execute('PRAGMA user_version').fetchone()[0] != 1:
                        raise _invalid()
                return
            self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            self._check_directory()
            if not marker.exists():
                flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
                try:
                    os.close(os.open(self.path, flags, 0o600))
                except FileExistsError:
                    pass
            with self._connection(write=True) as db:
                version = db.execute('PRAGMA user_version').fetchone()[0]
                if version == 0 and not marker.exists():
                    if db.execute('SELECT 1 FROM sqlite_master LIMIT 1').fetchone():
                        raise _invalid()
                    db.execute("""
                        CREATE TABLE usage (
                            ticket TEXT PRIMARY KEY NOT NULL,
                            scope BLOB NOT NULL, owner BLOB NOT NULL, research BLOB NOT NULL,
                            day INTEGER NOT NULL, kind TEXT NOT NULL,
                            reserved INTEGER NOT NULL CHECK (reserved >= 0),
                            charged INTEGER NOT NULL CHECK (charged >= 0),
                            receipt TEXT, actual_model TEXT NOT NULL DEFAULT '',
                            error_code TEXT NOT NULL DEFAULT '',
                            pending INTEGER NOT NULL DEFAULT 1 CHECK (pending IN (0,1)),
                            blocked INTEGER NOT NULL DEFAULT 0 CHECK (blocked IN (0,1))
                        )
                    """)
                    db.execute('CREATE INDEX daily_usage ON usage(scope, day, owner)')
                    db.execute('CREATE INDEX run_usage ON usage(scope, owner, research, kind)')
                    db.execute('CREATE INDEX usage_blocks ON usage(scope) WHERE blocked = 1')
                    db.execute('PRAGMA user_version = 1')
                elif version != 1:
                    raise _invalid()
            # Fail closed if only the database disappears between restarts.
            if not marker.exists():
                try:
                    os.close(os.open(marker, os.O_CREAT | os.O_WRONLY | os.O_EXCL | os.O_NOFOLLOW, 0o600))
                except FileExistsError:
                    pass
        except OSError:
            raise ServiceError(_UNAVAILABLE, code='usage_unavailable') from None

    def _check_directory(self):
        info = self.path.parent.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o022):
            raise _invalid()

    @contextmanager
    def _connection(self, write=False):
        try:
            self._check_directory()
            info = self.path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or info.st_uid != os.getuid() or info.st_mode & 0o077):
                raise _invalid()
            # No implicit recreation on a lost volume or invalid path.
            with closing(sqlite3.connect(self.path.as_uri() + '?mode=rw', uri=True,
                                         timeout=4, isolation_level=None)) as db:
                db.row_factory = sqlite3.Row
                db.execute('PRAGMA trusted_schema = OFF')
                db.execute('PRAGMA synchronous = FULL')
                db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
                yield db
                db.commit()
        except (sqlite3.Error, OSError):
            raise ServiceError(_UNAVAILABLE, code='usage_unavailable') from None

    def _day(self):
        # Beijing calendar day, regardless of the app server's local timezone.
        return int((self.clock() + 8 * 3600) // 86400)

    @staticmethod
    def _today(db, scope, owner, day):
        # A reconciled opening may carry an aggregate count. Keep that
        # separate from per-call receipts, including after a worker restart.
        return db.execute("""
            SELECT COALESCE(SUM(n),0) AS calls, COALESCE(SUM((owner=?)*n),0) AS visitor_calls,
                   COALESCE(SUM(charged), 0) AS charged,
                   EXISTS(SELECT 1 FROM usage WHERE scope=? AND blocked=1) AS blocked
              FROM (SELECT owner, charged, CASE
                  WHEN kind='opening' AND ticket LIKE 'opening:%'
                  THEN MAX(1, CAST(substr(ticket,9) AS INTEGER)) ELSE 1 END AS n
                  FROM usage WHERE scope=? AND day=?)
        """, (owner, scope, scope, day)).fetchone()

    def hold_model_turn(self, scope, visitor, run, cfg, *, calls, planned_usd):
        """Admit a whole model turn without creating any billable tickets."""
        if not _count(calls) or not _amount(planned_usd):
            raise _invalid()
        return self._reserve(scope, visitor, run, 'model', cfg, planned_usd,
                             write=True, plan=calls)

    def check_model_turn(self, scope, visitor, run, cfg, *, calls, planned_usd=None):
        """Read the local headroom before fetching provider quotes."""
        amount = 0.000001 if planned_usd is None else planned_usd
        if not _count(calls) or not _amount(amount):
            raise _invalid()
        self._reserve(scope, visitor, run, 'model', cfg, amount, write=False, plan=calls)

    def release_model_turn(self, hold):
        """Free only unused capacity. Settled and in-flight attempts survive."""
        if not isinstance(hold, str) or not re.fullmatch('[a-f0-9]{32}', hold):
            raise _invalid()
        with self._connection(write=True) as db:
            db.execute('DELETE FROM model_holds WHERE token=?', (hold,))

    @staticmethod
    def _holds(db, scope, now):
        # The optional table is created on the first successful admission,
        # so opening older paid ledgers and read-only checks need no migration.
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='model_holds'").fetchone():
            return []
        # The last ticket is already counted in usage. Deduct its provisional
        # charge here; settlement then restores the unspent estimate atomically.
        return db.execute("""
            SELECT h.*, MAX(0, h.planned-COALESCE(u.charged,0)) AS remainder,
                   u.pending AS pending
            FROM model_holds h LEFT JOIN usage u ON u.ticket=h.last_ticket
            WHERE h.scope=? AND h.expires>? AND h.calls>0
        """, (scope, now)).fetchall()

    def reserve(self, scope, visitor, run, kind, cfg, *, reserved_usd=0, hold=None):
        """Check all caps and commit one attempt before sending anything."""
        return self._reserve(scope, visitor, run, kind, cfg, reserved_usd, write=True, hold=hold)

    def check(self, scope, visitor, run, kind, cfg, *, reserved_usd=0):
        """Read-only preflight. Always reserve atomically before actual dispatch."""
        self._reserve(scope, visitor, run, kind, cfg, reserved_usd, write=False)

    def _reserve(self, scope, visitor, run, kind, cfg, reserved_usd, *, write, plan=None, hold=None):
        if kind not in _KINDS or not isinstance(cfg, dict):
            raise _invalid()
        scope, owner, run = _digest('scope', scope), _digest('owner', visitor), _digest('run', run)
        daily = _count(cfg.get('global_daily_limit'))
        personal = _count(cfg.get('visitor_daily_limit'))
        per_run = _count(cfg.get('max_' + kind + '_calls', 3 if kind == 'catalog' else None))
        amount = _amount(reserved_usd)
        budget = _amount(cfg.get('max_cost_usd', 0), limit=True)
        daily_budget = _amount(cfg.get('daily_cost_usd', 0), limit=True)
        with self._connection(write=write) as db:
            day = self._day()
            now = self.clock()
            today = self._today(db, scope, owner, day)
            if today['blocked']:
                raise ServiceError('费用回执异常，已暂停该服务。', code='usage_blocked')
            need = plan or 1
            if today['calls'] + need > daily or today['visitor_calls'] + need > personal:
                raise ServiceError('今日调用次数已达上限，请明天再试。', code='free_rate_limit')
            # A paused research job crossing midnight still has its original cap.
            calls, charged = db.execute("""
                SELECT COALESCE(SUM(kind=?), 0), COALESCE(SUM(charged), 0)
                  FROM usage WHERE scope=? AND owner=? AND research=?
            """, (kind, scope, owner, run)).fetchone()
            if calls + need > per_run:
                raise ServiceError('本次研究的调用次数已达上限。', code='free_request_limit')
            for used, cap in ((charged, budget), (today['charged'], daily_budget)):
                if used + amount > cap or (used and used == cap):
                    raise ServiceError('本次研究或今日剩余额度不足，未发送新请求。', code='usage_cost_limit')
            active = self._holds(db, scope, now)
            if hold is not None:
                own = next((h for h in active if h['token'] == hold), None)
                if (not own or kind != 'model' or own['owner'] != owner
                        or own['research'] != run or own['pending']):
                    raise ServiceError('本轮预留已失效，未继续请求。', code='turn_expired')
                active.remove(own)
            if active:
                # A plan crossing midnight still owns its unused capacity.
                # Run limits apply only to matching owner and research digests.
                personal_holds = [h for h in active if h['owner'] == owner]
                run_holds = [h for h in personal_holds if h['research'] == run]
                if (today['calls'] + need + sum(h['calls'] for h in active) > daily
                        or today['visitor_calls'] + need + sum(h['calls'] for h in personal_holds) > personal
                        or (kind == 'model' and calls + need + sum(h['calls'] for h in run_holds) > per_run)
                        or today['charged'] + amount + sum(h['remainder'] for h in active) > daily_budget
                        or charged + amount + sum(h['remainder'] for h in run_holds) > budget):
                    raise ServiceError('其他研究已预留本轮所需额度，请稍后再试。', code='turn_busy')
            if not write:
                return
            ticket = secrets.token_hex(16)
            if plan is not None:
                db.execute("""
                    CREATE TABLE IF NOT EXISTS model_holds (
                        token TEXT PRIMARY KEY NOT NULL, scope BLOB NOT NULL,
                        owner BLOB NOT NULL, research BLOB NOT NULL, expires REAL NOT NULL,
                        calls INTEGER NOT NULL CHECK(calls>=0),
                        planned INTEGER NOT NULL CHECK(planned>=0), last_ticket TEXT
                    )
                """)
                db.execute('DELETE FROM model_holds WHERE expires<=? OR calls=0', (now,))
                db.execute("""INSERT INTO model_holds(token,scope,owner,research,expires,calls,planned)
                              VALUES(?,?,?,?,?,?,?)""",
                           (ticket, scope, owner, run, now + _HOLD_TTL, plan, amount))
                return ticket
            if hold is not None:
                db.execute("""UPDATE model_holds SET calls=calls-1,planned=?,last_ticket=?,expires=?
                              WHERE token=?""", (own['remainder'], ticket, now + _HOLD_TTL, hold))
            db.execute("""
                INSERT INTO usage(ticket, scope, owner, research, day, kind, reserved, charged)
                VALUES(?,?,?,?,?,?,?,?)
            """, (ticket, scope, owner, run, day, kind, amount, amount))
        return ticket

    def finish(self, ticket, *, actual_model='', error_code='', cost_usd=None):
        """Never release a reservation without a valid explicit cost receipt."""
        if not isinstance(ticket, str) or not re.fullmatch('[a-f0-9]{32}', ticket):
            raise _invalid()
        model = _tag(actual_model, r'[A-Za-z0-9_./:@+-]{1,250}')
        code = _tag(error_code, r'[a-z][a-z0-9_]{0,62}', 'service_error') if error_code else ''
        amount = receipt = None
        invalid_cost = False
        if cost_usd is not None:
            try:
                amount = _amount(cost_usd)
                # Preserve the exact supplier receipt, including sub-micro amounts.
                receipt = str(cost_usd)
            except ServiceError:
                invalid_cost = True
        with self._connection(write=True) as db:
            row = db.execute('SELECT * FROM usage WHERE ticket=?', (ticket,)).fetchone()
            if not row:
                raise _invalid()
            anomaly = invalid_cost or (amount is not None and amount > row['reserved'])
            if anomaly:
                code = 'usage_cost_anomaly'
            if not row['pending']:
                if (row['actual_model'], row['error_code'], row['receipt']) != (model, code, receipt):
                    raise _invalid()
            else:
                db.execute("""
                    UPDATE usage SET pending=0, actual_model=?, error_code=?, receipt=?,
                                     charged=COALESCE(?, reserved), blocked=?
                    WHERE ticket=?
                """, (model, code, receipt, amount, int(anomaly), ticket))
        # The block must survive the exception and process restarts.
        if anomaly:
            raise ServiceError('费用回执异常，已停止后续调用。', code='usage_cost_anomaly')

    def summary(self, scope, visitor, run):
        """Server-only accounting. Never return another visitor's per-call details."""
        scope, owner, run = _digest('scope', scope), _digest('owner', visitor), _digest('run', run)
        with self._connection() as db:
            today = self._today(db, scope, owner, self._day())
            rows = db.execute("""
                SELECT kind, actual_model, error_code, receipt, reserved, charged, pending
                FROM usage WHERE scope=? AND owner=? AND research=? ORDER BY rowid
            """, (scope, owner, run)).fetchall()
        # A verified opening balance counts against the non-resetting cap.
        # It is not a request, a per-request receipt or a model response.
        opening = [r for r in rows if r['kind'] == 'opening']
        attempts = [r for r in rows if r['kind'] != 'opening']
        amounts = [Decimal(r['receipt']) for r in attempts if r['receipt'] is not None]
        return {
            **({'opening_billed_usd': float(Decimal(opening[0]['receipt'])),
                'opening_reserved_usd': opening[0]['charged'] / _SCALE} if opening else {}),
            **{kind + '_calls': sum(r['kind'] == kind for r in rows) for kind in _KINDS},
            'daily_calls': today['calls'], 'visitor_daily_calls': today['visitor_calls'],
            'reserved_usd': sum(r['reserved'] for r in rows) / _SCALE,
            'charged_usd': sum(r['charged'] for r in rows) / _SCALE,
            'actual_reported_usd': float(sum(amounts)) if amounts else None,
            'daily_charged_usd': today['charged'] / _SCALE,
            'pending_calls': sum(r['pending'] for r in rows),
            'unreported_calls': sum(not r['pending'] and r['receipt'] is None for r in rows),
            'blocked': bool(today['blocked']),
            'attempts': [dict(kind=r['kind'], actual_model=r['actual_model'],
                              error_code=r['error_code'], reserved_usd=r['reserved'] / _SCALE,
                              cost_usd=float(r['receipt']) if r['receipt'] is not None else None,
                              pending=bool(r['pending'])) for r in attempts],
        }
