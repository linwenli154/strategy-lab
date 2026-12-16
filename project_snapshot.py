"""Versioned JSON codec for one research project, before storage encryption.

Only the workspace owns the outer identity, permissions to read the snapshot,
and expiry. Never use the project ID itself as an access credential.
"""
from __future__ import annotations

import base64
from datetime import date, datetime
from decimal import Decimal
import json
import math
import re

import numpy as np
import pandas as pd

from reporting import redact, safe_url
from research_workspace import ACTIVE


MAX_PROJECT_BYTES = 32 * 1024 * 1024
_VERSION = 1
_TAG = '__sl_value__'
# Fields of new_project / new_workspace_project plus derived research results.
# Exports are regenerated. Model and connection configuration is resolved afresh.
_FIELDS = frozenset("""
    id mode company identity question created run financial scenario reports chat
    chats data_version stale consent upload draft status direction depth route
    hosted_consent workspace_kind materials material_consent workspace_error
    submitted_question last_successful_report run_history research_case
    draft_scope case_scenario_period case_percentage_points archive_view financial_inputs show_upload
    financial_gap active_tool public_library review_archive council study_example
""".split())
_DROP = frozenset("""
    key modelkey searchkey token cookie setcookie authorization headers
    config runconfig searchconfig modelconfig connection servicebinding binding
    consentbinding hostedconsentbinding redisresturl verificationrecord
    privatecontext endpoint backgrounddispatchtoken localcallpending publicqapending
    workspaceexport caseexport export
""".split())
_CREDENTIAL_SUFFIXES = (
    'apikey', 'secret', 'secrets', 'password', 'passwd', 'credential', 'credentials',
    'accesstoken', 'refreshtoken', 'authtoken', 'bearertoken', 'privatekey',
    'accesskey', 'sessionkey', 'secretkey', 'signingkey', 'apitoken', 'sessiontoken',
    'resttoken', 'secreteditor',
)
# Accept only fixed scalar encodings for financial columns.
_DTYPES = frozenset("""
    object string bool boolean int8 int16 int32 int64 uint8 uint16 uint32 uint64
    Int8 Int16 Int32 Int64 UInt8 UInt16 UInt32 UInt64 float16 float32 float64
    Float32 Float64 datetime64[ns]
""".split())


def _private(key):
    if not isinstance(key, str):
        return False
    label = re.sub(r'[\s_.-]', '', key).casefold()
    return label in _DROP or label.endswith(_CREDENTIAL_SUFFIXES)


def _tagged(kind, data):
    return {_TAG: kind, 'value': data}


def _encode(value):
    if isinstance(value, dict):
        items = []
        for k, v in value.items():
            if _private(k):
                continue
            if type(k) not in (str, int):
                raise ValueError
            if k in ('url', 'pdf_url') and isinstance(v, str) and '?' in v:
                v = safe_url(v)
            items.append((k, _encode(v)))
        # User dictionaries that resemble type tags stay ordinary dictionaries.
        # An integer key (e.g. the CSV sheet number) must not become a string.
        if _TAG in value or any(type(k) is int for k, _ in items):
            return _tagged('map', items)
        return dict(items)
    if isinstance(value, list):
        return [_encode(v) for v in value]
    if isinstance(value, tuple):
        return _tagged('tuple', [_encode(v) for v in value])
    if isinstance(value, pd.DataFrame):
        if not value.columns.is_unique or not all(isinstance(k, str) for k in value.columns):
            raise ValueError
        columns = []
        for name, series in value.items():
            dtype = str(series.dtype)
            if dtype not in _DTYPES:
                raise ValueError
            columns.append([name, dtype, _encode(series.tolist())])
        return _tagged('frame', [_encode(value.index.tolist()), _encode(value.index.name), columns])
    if isinstance(value, (bytes, bytearray)):
        return _tagged('bytes', base64.b64encode(value).decode('ascii'))
    if value is pd.NA:
        return _tagged('NA', None)
    if value is pd.NaT:
        return _tagged('NaT', None)
    if isinstance(value, pd.Timestamp):
        return _tagged('timestamp', value.isoformat())
    if isinstance(value, (date, datetime)):
        return _tagged('datetime' if isinstance(value, datetime) else 'date', value.isoformat())
    if isinstance(value, Decimal):
        return _tagged('decimal', str(value))
    if isinstance(value, (np.integer, np.floating, np.bool_)):
        if isinstance(value, np.floating) and value.dtype.itemsize > 8:
            raise ValueError  # An implicit cast to float64 would lose precision.
        return _encode(value.item())
    if isinstance(value, float) and not math.isfinite(value):
        return _tagged('float', str(value))
    if isinstance(value, str):
        return redact(value)
    if value is None or type(value) in (bool, int, float):
        return value
    raise ValueError


def _pairs(items):
    result = {}
    for pair in items:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ValueError
        k, v = pair
        if type(k) not in (str, int) or k in result or _private(k):
            raise ValueError
        result[k] = v
    return result


def _decode(value):
    """JSON object_pairs_hook. Children have already been decoded."""
    obj = _pairs(value)
    if _TAG not in obj:
        return obj
    if set(obj) != {_TAG, 'value'}:
        raise ValueError
    tag, arg = obj[_TAG], obj['value']
    if tag == 'map' and isinstance(arg, list):
        return _pairs(arg)
    if tag == 'tuple' and isinstance(arg, list):
        return tuple(arg)
    if tag == 'bytes' and isinstance(arg, str):
        return base64.b64decode(arg, validate=True)
    if tag == 'frame' and isinstance(arg, list):
        index, name, columns = arg
        if not isinstance(index, list) or not isinstance(columns, list):
            raise ValueError
        data = {}
        for label, dtype, values in columns:
            if (not isinstance(label, str) or label in data or dtype not in _DTYPES
                    or not isinstance(values, list) or len(values) != len(index)):
                raise ValueError
            data[label] = pd.Series(values, dtype=dtype)
        return pd.DataFrame(data).set_axis(pd.Index(index, name=name), axis=0)
    if tag == 'NA' and arg is None:
        return pd.NA
    if tag == 'NaT' and arg is None:
        return pd.NaT
    if tag == 'float' and arg in ('nan', 'inf', '-inf'):
        return float(arg)
    if isinstance(arg, str):
        if tag == 'decimal':
            return Decimal(arg)
        if tag == 'timestamp':
            return pd.Timestamp(arg)
        if tag == 'date':
            return date.fromisoformat(arg)
        if tag == 'datetime':
            return datetime.fromisoformat(arg)
    raise ValueError


def _validate(p):
    if (not isinstance(p, dict) or p.get('workspace_kind') not in ('ai', 'local')
            or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', p.get('id', ''))
            or not isinstance(p.get('question'), str)
            or not isinstance(p.get('material_consent'), bool)
            or not isinstance(p.get('materials'), list) or not isinstance(p.get('chat'), list)
            or (p.get('run') is not None and (not isinstance(p['run'], dict)
                                               or not isinstance(p['run'].get('status'), str)))):
        raise ValueError


def dump_project(p: dict) -> bytes:
    """Encode application data only. Errors never echo user content."""
    try:
        _validate(p)
        payload = _encode({k: v for k, v in p.items() if k in _FIELDS})
        raw = json.dumps({'version': _VERSION, 'project': payload}, ensure_ascii=False,
                         allow_nan=False, separators=(',', ':')).encode('utf-8')
    except (ValueError, TypeError, RecursionError, OverflowError):
        raise ValueError('项目含有无法保存的数据。') from None
    if len(raw) > MAX_PROJECT_BYTES:
        raise ValueError('单个项目超过保存上限，请减少资料。')
    return raw


def _reject_constant(_):
    raise ValueError


def load_project(blob: bytes) -> dict:
    """Restore a checkpoint without resuming any old provider requests."""
    try:
        if not isinstance(blob, bytes) or len(blob) > MAX_PROJECT_BYTES:
            raise ValueError
        root = json.loads(blob.decode('utf-8'), object_pairs_hook=_decode, parse_constant=_reject_constant)
        if not isinstance(root, dict) or type(root.get('version')) is not int or root['version'] != _VERSION:
            raise ValueError
        p = root['project']
        _validate(p)
        if not p.keys() <= _FIELDS:
            raise ValueError
    except (ValueError, TypeError, KeyError, IndexError, RecursionError, ArithmeticError):
        raise ValueError('项目记录损坏或版本不受支持。') from None

    p['service_binding'] = None
    run = p.get('run') or {}
    # A registered job is reconciled with its separate encrypted step record
    # before the UI can act on it. Reading either record never submits work.
    managed = re.fullmatch(r'[0-9a-f]{32}', str(run.get('job_generation', '')))
    # A local scope choice precedes the first job. Restoring it as a paused
    # worker would let 'continue' bypass the unanswered question.
    choosing = (run.get('status') == 'needs_clarification' and run.get('study') and
                'brief' not in run['study'] and run.get('resume_policy'))
    if not managed and not choosing and (run.get('status') in ACTIVE or run.get('status') == 'needs_clarification'):
        run.update(status='paused', busy=False, pending_action=None, stage='已暂停')
        p['workspace_error'] = '已恢复研究进度。上次任务已暂停，未自动重发请求。请核对资料后手动重试。'
    return p
