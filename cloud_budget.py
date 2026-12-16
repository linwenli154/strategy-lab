"""Fail-closed preflight for one operator-run, six-seat OpenRouter review."""

from datetime import datetime, timezone
from decimal import Decimal
import json


MAX_INPUT, MAX_OUTPUT, MAX_BYTES = 25_000, 512, 24_000
MAX_COST = Decimal('0.05')
TOTAL = MAX_COST * 6


def _number(value):
    # Provider fields must actually be JSON numbers. Reject bool, NaN and infinity.
    if type(value) not in (int, float) or not 0 <= value <= 10**18:
        raise ValueError()
    return Decimal(str(value))


def token_cost(spec, prompt, completion):
    """USD, with both prices quoted per million tokens."""
    return (_number(spec['input_price']) * prompt +
            _number(spec['output_price']) * completion) / 1_000_000


def check_price(spec, messages):
    """Reserve room for schema and template overhead beyond the UTF-8 input."""
    if not isinstance(spec, dict) or spec.get('ok') is not True:
        return False
    if not isinstance(messages, list) or not messages or any(
        not isinstance(m, dict) or set(m) != {'role', 'content'}
        or m['role'] not in ('system', 'user')
        or not isinstance(m['content'], str) or not m['content'].strip()
        for m in messages
    ):
        return False
    try:
        body = json.dumps(messages, ensure_ascii=False, separators=(',', ':')).encode()
        return (len(body) <= MAX_BYTES and token_cost(spec, MAX_INPUT, MAX_OUTPUT) <= MAX_COST
                and spec['input_price'] > 0 and spec['output_price'] > 0)
    except (ValueError, KeyError):
        return False


def _result(status, note):
    return dict(ok=status == 'ok', status=status, note=note)


def check_account(payload, *, required_usd='0.30'):
    """Key allowance is not the account balance or proof of model access."""
    try:
        if type(required_usd) not in (str, Decimal, int, float):
            raise ValueError()
        required = Decimal(str(required_usd))
        if not required.is_finite() or not 0 < required <= TOTAL:
            raise ValueError()
    except (ValueError, ArithmeticError):
        return _result('invalid_budget', '本次预留金额无效。')
    try:
        data = payload['data']
        limit, left, used = (_number(data[k]) for k in ('limit', 'limit_remaining', 'usage'))
        if not isinstance(data['include_byok_in_limit'], bool) or not isinstance(data['is_free_tier'], bool):
            raise ValueError()
        if data['limit_reset'] is not None or not 0 < limit <= TOTAL:
            return _result('key_limit', '需使用总限额不超过 0.30 美元、无周期重置的专用密钥。')
        if data['expires_at'] is not None:
            expiry = datetime.fromisoformat(data['expires_at'])
            if expiry.tzinfo is None:
                raise ValueError()
            if expiry <= datetime.now(timezone.utc):
                return _result('expired', '专用密钥已过期。')
        # A zero history cannot prove there is no dormant BYOK configuration.
        if _number(data['byok_usage']) or any(
            _number(data[k]) for k in ('byok_usage_daily', 'byok_usage_weekly', 'byok_usage_monthly')
            if k in data
        ):
            return _result('byok_usage', '发现外部计费记录，请使用独立的平台计费密钥。')
        if max(left, used) > limit or abs(left + used - limit) > Decimal('1e-12'):
            raise ValueError()
        if left < required or used > limit - required:
            return _result('insufficient', '密钥剩余额度不足，无法预留本次费用。')
    except (KeyError, TypeError, ValueError, OverflowError):
        return _result('unverified', '密钥限额或计费资料不完整，无法确认。')
    return _result('ok', '专用密钥限额核验通过，账户余额和模型权限仍需实测。')
