"""Commit a physical request before dispatch. Store only sanitized receipts."""
from contextlib import contextmanager
from pathlib import Path

from providers import ServiceError
from usage_ledger import UsageLedger


DATABASE = Path(__file__).resolve().parent / '.strategy_runtime' / 'usage.sqlite3'


def check_model_limit(scope, visitor, run, config):
    """Skip even catalog I/O for a spent run. Reserve again at dispatch."""
    UsageLedger(DATABASE).check(scope, visitor, run, 'model', config)


@contextmanager
def metered_request(scope, visitor, run, kind, config):
    """Zero-price routes only. Do not equate missing receipts with zero cost."""
    ledger = UsageLedger(DATABASE)
    ticket = ledger.reserve(scope, visitor, run, kind, config)
    receipt = {}
    try:
        yield receipt
    except Exception as error:
        receipt['error_code'] = getattr(error, 'code', 'service_error')
        diagnostics = getattr(error, 'diagnostics', {})
        if kind == 'model' and isinstance(diagnostics, dict):
            receipt.setdefault('actual_model', diagnostics.get('actual_model'))
            receipt.setdefault('cost_usd', (diagnostics.get('usage') or {}).get('cost'))
        receipt.setdefault('diagnostics', diagnostics)
        raise
    finally:
        diagnostics = receipt.pop('diagnostics', None)
        try:
            ledger.finish(ticket, **receipt)
        except ServiceError as exc:
            if exc.code != 'usage_cost_anomaly':
                raise
            raise ServiceError('零费用服务返回异常费用，已停止后续请求。',
                               code='free_cost_anomaly',
                               diagnostics=diagnostics) from None
