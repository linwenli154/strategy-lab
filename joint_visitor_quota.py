"""Two cloud research starts per guest and Beijing day, independent of API keys.

Only full studies enter this gate. The caller redeems a hold exactly once at
the first outbound dispatch. Releasing a study cannot erase that dispatch.
"""
from contextlib import contextmanager
import os
import re
import secrets
import stat
from time import time

from cloud_transport import CloudError
from providers import ServiceError
import service_usage
from usage_ledger import UsageLedger, _digest, _HOLD_TTL


_LIMIT = 2


def _identity(kind, value):
    try:
        return _digest('public-study-' + kind, value)
    except (ServiceError, UnicodeError):
        raise CloudError('ledger_unavailable') from None


def _empty(path):
    try:
        info = path.parent.lstat()
    except FileNotFoundError:
        return True
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o022):
        raise CloudError('ledger_unavailable')
    marker = path.with_name('.' + path.name + '.initialized')
    return not (os.path.lexists(path) or os.path.lexists(marker))


@contextmanager
def _transaction(*, initialize=False, read_only=False):
    # Reuse the usage ledger's private file permissions, missing-file guard
    # and BEGIN IMMEDIATE locking, without recording fake model receipts.
    try:
        path = service_usage.workspace_directory() / 'visitor-starts.sqlite3'
        if read_only and _empty(path):
            yield None
            return
        book = UsageLedger(path, create=initialize)
        with book._connection(write=not read_only) as db:
            if initialize and db.execute('PRAGMA application_id').fetchone()[0] == 0:
                db.execute('''CREATE TABLE visitor_starts (
                    token BLOB PRIMARY KEY NOT NULL, visitor BLOB NOT NULL,
                    day INTEGER NOT NULL, expires REAL
                )''')
                db.execute('CREATE INDEX by_visitor ON visitor_starts(visitor)')
                db.execute('''CREATE TABLE visitor_bindings (
                    visitor BLOB PRIMARY KEY NOT NULL, browser BLOB NOT NULL
                )''')
                db.execute('CREATE INDEX by_browser ON visitor_bindings(browser)')
                # A lost table after initialization must not reset the quota.
                db.execute('PRAGMA application_id=0x534c5631')
            yield db
    except (ServiceError, OSError):
        raise CloudError('ledger_unavailable') from None


def _day(now):
    return int((now + 8 * 3600) // 86400)


def bind(visitor, browser_id):
    """Attach an anonymous browser quota to a workspace, without replacing it."""
    if not isinstance(browser_id, str) or not re.fullmatch('[0-9a-f]{32}', browser_id):
        raise CloudError('ledger_unavailable')
    owner = _identity('guest', visitor)
    browser = _identity('browser', browser_id)
    with _transaction(initialize=True) as db:
        row = db.execute('SELECT browser FROM visitor_bindings WHERE visitor=?', (owner,)).fetchone()
        if row is None:
            db.execute('INSERT INTO visitor_bindings(visitor,browser) VALUES(?,?)', (owner, browser))
        elif row[0] != browser:
            raise CloudError('visitor_limit')


def _space(db, owner, now, *, holds=True):
    # Include the workspace's own usage even when it predates its binding.
    # Live holds crossing midnight count against the dispatch day's capacity.
    used = db.execute('''
        SELECT COUNT(*) FROM visitor_starts
        WHERE (visitor=? OR visitor IN (
            SELECT visitor FROM visitor_bindings WHERE browser=(
                SELECT browser FROM visitor_bindings WHERE visitor=?
            )
        )) AND ((expires IS NULL AND day>=?) OR (? AND expires>?))
    ''', (owner, owner, _day(now), holds, now)).fetchone()[0]
    return used < _LIMIT


def available(visitor):
    """A read-only hint. Only reserve grants a slot."""
    owner = _identity('guest', visitor)
    with _transaction(read_only=True) as db:
        return db is None or _space(db, owner, time())


def reserve(visitor):
    owner = _identity('guest', visitor)
    token = secrets.token_hex(16)
    with _transaction(initialize=True) as db:
        now = time()
        db.execute('DELETE FROM visitor_starts WHERE expires<=? OR (expires IS NULL AND day<?)',
                   (now, _day(now)))
        if not _space(db, owner, now):
            raise CloudError('visitor_limit')
        db.execute('INSERT INTO visitor_starts(token,visitor,day,expires) VALUES(?,?,?,?)',
                   (_identity('hold', token), owner, _day(now), now + _HOLD_TTL))
    return token


def commit(token):
    """Do not dispatch if this raises. Replay and expired holds are rejected."""
    ticket = _identity('hold', token)
    with _transaction() as db:
        now = time()
        row = db.execute('SELECT visitor FROM visitor_starts WHERE token=? AND expires>?',
                         (ticket, now)).fetchone()
        # Multiple workspaces may have joined one browser after reservation.
        if row is None or not _space(db, row[0], now, holds=False):
            raise CloudError('visitor_limit')
        db.execute('UPDATE visitor_starts SET day=?, expires=NULL WHERE token=?',
                   (_day(now), ticket))


def release(token):
    """Idempotent cancellation of an unused slot."""
    with _transaction() as db:
        db.execute('DELETE FROM visitor_starts WHERE token=? AND expires IS NOT NULL',
                   (_identity('hold', token),))
