"""OpenRouter cumulative spending checks for the long-lived public service only.

No network access or credentials here. The caller must obtain fresh
authenticated metadata before each dispatch. This budget never resets.
"""
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING
import os
from pathlib import Path

from cloud_budget import _number, _result
from cloud_transport import CloudError
from providers import ServiceError
from usage_ledger import UsageLedger, _digest

LIMIT = Decimal('3.92')
_EPS = Decimal('1e-12')
_MICRO = 1_000_000


def check_account(payload, *, required_usd='0.000001'):
    """Validate the dedicated key's lifetime limit, not the account's credit balance.

    https://openrouter.ai/docs/api_reference/limits
    Only all-time usage can reconcile a non-resetting key.
    """
    try:
        if type(required_usd) not in (str, Decimal, int, float):
            raise ValueError()
        required = Decimal(str(required_usd))
        if not required.is_finite() or not 0 < required <= LIMIT:
            raise ValueError()
    except (ValueError, ArithmeticError):
        return _result('invalid_budget', '本次预留金额无效。')
    try:
        data = payload['data']
        if data['limit_reset'] is not None or _number(data['limit']) != LIMIT:
            return _result('key_limit', '公开研究需使用累计限额 3.92 美元且不重置的专用密钥。')
        if data['expires_at'] is not None:
            expiry = datetime.fromisoformat(data['expires_at'])
            if expiry <= datetime.now(timezone.utc):
                return _result('expired', '专用密钥已过期。')
            return _result('key_limit', '请核对公开服务的长期授权。')
        if data['is_free_tier'] is not False or type(data['include_byok_in_limit']) is not bool:
            raise ValueError()
        if any(_number(data['byok_usage' + suffix]) for suffix in ('', '_daily', '_weekly', '_monthly')):
            return _result('byok_usage', '检测到外部计费，请核对专用服务授权。')
        total, day, week, month = (_number(data['usage' + suffix])
                                   for suffix in ('', '_daily', '_weekly', '_monthly'))
        left = _number(data['limit_remaining'])
        if day > min(week, month) + _EPS or max(week, month) > total + _EPS or left > LIMIT:
            raise ValueError()
        if left < required or total > LIMIT - required:
            return _result('insufficient', '剩余可用额度不足，未继续请求。')
        if abs(total + left - LIMIT) > _EPS:
            raise ValueError()
    except (KeyError, TypeError, ValueError, ArithmeticError):
        return _result('unverified', '长期授权或计费资料不完整，无法确认。')
    return _result('ok', '专用密钥的累计限额已核对。')


def _verify(account):
    check = check_account({'data': account})
    if not check['ok']:
        raise CloudError(check['status'])


def ledger(path, scope, account):
    """Open an intact ledger or seed a new volume from verified lifetime spend.

    An incomplete volume is unsafe. Never trust a visitor-provided checkpoint
    or a partial billing window as the cumulative opening balance.
    Call under the same server initialization lock as the existing ledger.
    """
    _verify(account)
    path = Path(path)
    marker = path.with_name('.' + path.name + '.initialized')
    try:
        fresh = not (os.path.lexists(path) or os.path.lexists(marker))
        book = UsageLedger(path, create=fresh)
    except (OSError, ServiceError):
        raise CloudError('ledger_unavailable') from None
    reconcile(book, scope, account)
    return book


def reconcile(book, scope, account):
    """Only raise the aggregate cost floor, never edit attempts or issue credit.

    Pending and unreported local requests keep their full reservations. Account
    reads can race other workers or lag settled costs, so compare and write in
    one transaction. A model receipt remains distinct from an opening balance.
    """
    _verify(account)
    observed = max(_number(account['usage']), LIMIT - _number(account['limit_remaining']))
    sid = _digest('scope', scope)
    ticket = 'public:' + sid.hex()
    try:
        with book._connection(write=True) as db:
            owner, run = _digest('owner', 'server'), _digest('run', 'lifetime')
            # A pending request could settle at zero after this transaction.
            # Never let it stand in for a confirmed provider cost. Most calls
            # only need this indexed aggregate, without loading old receipts.
            confirmed, invalid = db.execute("""
                SELECT COALESCE(SUM(CASE WHEN pending=0 AND receipt IS NOT NULL
                                         THEN charged ELSE 0 END), 0),
                       MAX(blocked OR owner<>? OR research<>?
                           OR (kind<>'model' AND (kind<>'opening' OR ticket<>?)))
                FROM usage WHERE scope=?
            """, (owner, run, ticket, sid)).fetchone()
            if invalid:
                raise CloudError('account_mismatch')
            if confirmed >= observed * _MICRO:
                return
            rows = db.execute("""
                SELECT receipt FROM usage WHERE scope=? AND kind='model'
                AND pending=0 AND receipt IS NOT NULL
            """, (sid,))
            settled = sum((Decimal(row['receipt']) for row in rows), Decimal(0))
            remainder = observed - settled
            amount = int((remainder * _MICRO).to_integral_value(rounding=ROUND_CEILING))
            # Exclude this aggregate from daily requests and individual receipts.
            db.execute("""
                INSERT INTO usage(ticket,scope,owner,research,day,kind,reserved,charged,receipt,pending)
                VALUES(?,?,?,?,-1,'opening',?,?,?,0)
                ON CONFLICT(ticket) DO UPDATE SET
                    charged=excluded.charged,reserved=excluded.reserved,receipt=excluded.receipt
                WHERE usage.kind='opening' AND usage.scope=excluded.scope AND usage.charged<excluded.charged
            """, (ticket, sid, owner, run, amount, amount, str(remainder)))
    except CloudError:
        raise
    except (OSError, ServiceError, ArithmeticError, ValueError):
        raise CloudError('ledger_unavailable') from None
