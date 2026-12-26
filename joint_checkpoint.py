"""Restore an idle, reconciled single-host ledger on a replacement volume.

The tab is an untrusted courier. No bearer credential or individual receipt
leaves the server. A capsule describes spent capacity, never a grant to run.
A new paid dispatch still requires the usual provider + SQLite reservations.
"""
from base64 import urlsafe_b64encode, b64decode
from decimal import Decimal
import hmac
import json
import os
import re
import threading
import time

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from usage_ledger import UsageLedger, _digest, _amount

_LABEL = b'StrategyLab/receipt-checkpoint/v1'
_LOCK = threading.Lock()
_OFFERS = {}
_LIFETIME = 86400


def _cipher(config, token):
    if (not isinstance(token, str) or not re.fullmatch('[0-9a-f]{64}', token)
            or not config.allow_public or not config.auto_review):
        raise ValueError
    return AESGCM(hmac.digest(config._key.encode(), _LABEL + bytes.fromhex(token), 'sha256'))


def _amounts(book, scope):
    sid = _digest('scope', scope)
    with book._connection() as db:
        rows = db.execute('SELECT kind,charged,receipt,blocked,pending FROM usage WHERE scope=?', (sid,)).fetchall()
        day = book._day()
        calls = book._today(db, sid, _digest('owner','server'), day)['calls']
        if not rows or book._holds(db, sid, book.clock()):
            return
        if any(r['blocked'] or r['pending'] or r['receipt'] is None or r['kind'] not in ('model','opening')
               or (r['kind']=='model' and Decimal(r['receipt']) <= 0) for r in rows):
            return
        billed = sum(Decimal(r['receipt']) for r in rows)
        if not billed.is_finite() or billed <= 0:
            return
        return (int(book.clock()), day, calls, sum(r['charged'] for r in rows), str(billed))


def capture(config, token):
    """No network I/O and no ledger creation on a page view."""
    from joint_provider import _scope, service_usage
    try:
        path = service_usage.workspace_directory() / 'joint-usage.sqlite3'
        if not path.exists():
            return ''
        cipher = _cipher(config, token)
        info = _amounts(UsageLedger(path, create=False), _scope(config))
        if not info:
            return ''
        nonce = os.urandom(12)
        message = json.dumps([*info, _amount(config.budget_usd, limit=True)]).encode()
        return urlsafe_b64encode(nonce+cipher.encrypt(nonce, message, _LABEL)).decode()
    except Exception:
        return ''


def _usable(config, info, now):
    stamp, day, calls, charged, billed, ceiling = info
    return (all(type(x) is int for x in (stamp, day, calls, charged, ceiling))
            and 0 <= now-stamp < _LIFETIME and day == (stamp+28800)//86400
            and 0 <= calls <= 100 and 0 < Decimal(billed)*1000000 <= charged <= ceiling
            and ceiling == _amount(config.budget_usd, limit=True))


def offer(config, token, text):
    """Cache authenticated candidates only. Do not open a DB or start a job."""
    from joint_provider import _scope
    try:
        if type(text) is not str or not 50 <= len(text) <= 512:
            return False
        raw = b64decode(text, altchars=b'-_', validate=True)
        payload = _cipher(config,token).decrypt(raw[:12],raw[12:],_LABEL)
        info = tuple(json.loads(payload))
        if not _usable(config,info,int(time.time())):
            return False
        scope = _scope(config)
        with _LOCK:
            # A replay from another tab cannot replace a more recent balance.
            prior = _OFFERS.get(scope)
            if prior and (prior[3], prior[0]) > (info[3], info[0]):
                return False
            _OFFERS[scope] = info
        return True
    except Exception:
        return False


def opening(config, account, scope):
    """Reconcile against fresh trusted metadata before creating a new ledger."""
    with _LOCK:
        info = _OFFERS.get(scope)
    if not info or not _usable(config,info,int(time.time())):
        return None
    _,day,calls,charged,billed,_ = info
    # Do not release reservations when the provider has advanced or is lagging.
    # The only tolerated discrepancy is numerical noise in the JSON total.
    if (abs(Decimal(billed)-Decimal(str(account['usage']))) > Decimal('1e-12')
            or _amount(account['usage']) > charged):
        return None
    return day, calls, charged
