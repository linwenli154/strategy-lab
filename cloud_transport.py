"""Single-attempt OpenRouter transport for the six independent cloud votes.

The caller approves the manuscript, checks the account and reserves budget.
No discovery, automatic recovery, key lookup or provider changes occur here.
"""
from decimal import Decimal
import http.client
import json
import math
import re
import ssl

from cloud_budget import MAX_COST, MAX_INPUT, MAX_OUTPUT, check_price, token_cost
from cloud_catalog import AUTHOR_OUTPUT, BALLOT_OUTPUT, SEARCH_OUTPUT, matches_route
from official_transport import _OfficialDeadline
from providers import ServiceError, _DeadlineHTTPSConnection, _read_bounded, diagnostic_id
from reporting import redact


_HOST = 'openrouter.ai'
_BASE = 'https://' + _HOST + '/api/v1'
_SEGMENT = r'[a-z0-9][a-z0-9.-]{0,110}'
_MODEL = _SEGMENT + '/' + _SEGMENT
_KEY_FIELDS = {'limit', 'limit_remaining', 'limit_reset', 'include_byok_in_limit',
               'is_free_tier', 'usage', 'usage_daily', 'usage_weekly', 'usage_monthly',
               'byok_usage', 'byok_usage_daily',
               'byok_usage_weekly', 'byok_usage_monthly', 'expires_at'}


class CloudError(ValueError):
    """Only local error codes, sanitized identifiers and numeric usage escape."""

    def __init__(self, code, *, usage=None, actual_model=''):
        super().__init__(code)
        self.code = code
        self.usage = usage
        self.actual_model = actual_model


def _unique_pairs(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError()
    return obj


def _object(raw):
    try:
        obj = json.loads(raw, object_pairs_hook=_unique_pairs)
        if isinstance(obj, dict):
            return obj
    except (ValueError, RecursionError):
        pass
    raise CloudError('response_invalid')


def _number(value):
    return type(value) in (float, int) and 0 <= value <= 10**18 and math.isfinite(value)


def _receipt(result, key):
    model = diagnostic_id(result.get('model'), key) or ''
    usage = result.get('usage')
    fields = ('prompt_tokens', 'completion_tokens', 'total_tokens')
    if (not isinstance(usage, dict) or not _number(usage.get('cost'))
            or any(type(usage.get(k)) is not int or not _number(usage[k]) for k in fields)):
        return dict(actual_model=model, usage=None)
    return dict(actual_model=model, usage={k: usage[k] for k in (*fields, 'cost')})


def _check_key(key):
    if not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,256}', key):
        raise CloudError('key_invalid')


def _step_seconds():
    """Share a worker deadline across catalog GETs, account checks and generation."""
    from research_tasks import remaining_request_seconds
    try:
        seconds = remaining_request_seconds()
    except ServiceError as exc:
        code = 'research_cancelled' if exc.code == 'research_cancelled' else 'background_timeout'
        raise CloudError(code) from None
    # Leave a small margin for receipt accounting before the worker is retired.
    if seconds <= 0.1:
        raise CloudError('background_timeout')
    return seconds - 0.1


def _exchange(path, key, body=None, *, on_send=None):
    """Connect only to the fixed TLS host. No cookies, proxy or redirect handlers."""
    headers = {'Accept': 'application/json', 'Accept-Encoding': 'identity',
               'User-Agent': 'StrategyLab/3.0 cloud review'}
    if key:
        headers['Authorization'] = 'Bearer ' + key
    if body is not None:
        headers['Content-Type'] = 'application/json'
        headers['X-OpenRouter-Metadata'] = 'enabled'
    # The two uncompressed model lists can each exceed a megabyte.
    # Give those metadata reads time on slower links, but respect the
    # caller's deadline and never change the budget for a model dispatch.
    catalog_list = body is None and path in ("/api/v1/models", "/api/v1/models/user")
    seconds = 60 if catalog_list else (45 if body is not None else 12)
    budget = _OfficialDeadline(min(seconds, _step_seconds()))
    conn = None
    try:
        conn = _DeadlineHTTPSConnection(_HOST, budget=budget, context=ssl.create_default_context())
        # DNS and the TLS handshake can outlive a pause or a task deadline.
        # No HTTP headers or model input have crossed the connection yet.
        conn.connect()
        _step_seconds()
        budget.remaining()
        if on_send is not None:
            on_send()
        conn.request('POST' if body is not None else 'GET', path, body=body, headers=headers)
        with conn.getresponse() as response:
            status = response.status
            if 300 <= status < 400:
                raise CloudError('redirect_blocked')
            limit = 8_000_000 if not key or path == '/api/v1/models/user' else 128_000
            if response.length is not None and response.length > limit:
                raise CloudError('response_invalid')
            data = _read_bounded(response, budget, limit)
            if response.length not in (0, None):
                raise CloudError('response_invalid')
            if status != 200:
                try:
                    receipt = _receipt(_object(data), key) if body is not None else {}
                except CloudError:
                    receipt = {}
                raise CloudError(f'http_{status}', **receipt)
            return _object(data)
    except CloudError:
        raise
    except (OSError, ValueError, http.client.HTTPException) as exc:
        timed_out = (budget.expired.is_set() or isinstance(exc, TimeoutError)
                     or isinstance(exc, ServiceError) and exc.code == 'request_deadline_exceeded')
        raise CloudError('timeout' if timed_out else 'network_error') from None
    finally:
        if conn:
            conn.close()
        budget.close()


def fetch_json(url, *, key=''):
    """GET the public catalog without credentials, or just this key's limits."""
    if url == _BASE + '/key':
        _check_key(key)
        data = _exchange('/api/v1/key', key).get('data')
        if not isinstance(data, dict):
            raise CloudError('response_invalid')
        limits = {k: v for k, v in data.items() if k in _KEY_FIELDS}
        if any(isinstance(v, (dict, list)) or isinstance(v, str) and (key in v or redact(v) != v)
               for v in limits.values()):
            raise CloudError('response_invalid')
        return {'data': limits}
    if (key != '' or not isinstance(url, str)
            or not re.fullmatch(re.escape(_BASE) + r'/models(?:/' + _MODEL + r'/endpoints)?', url)):
        raise CloudError('url_invalid')
    return _exchange(url[len('https://' + _HOST):], '')


def eligible_families(rows, key):
    """Authenticated list can contain private presets. Return fixed family names only."""
    _check_key(key)
    models = _exchange('/api/v1/models/user', key).get('data')
    if not isinstance(models, list):
        raise CloudError('response_invalid')
    allowed = set()
    for spec in rows:
        if not matches_route(spec):
            raise CloudError('spec_invalid')
        matches = [m for m in models if isinstance(m, dict) and m.get('id') == spec['model']]
        if len(matches) == 1 and matches[0].get('canonical_slug') == spec['canonical_slug']:
            allowed.add(spec['family'])
    return frozenset(allowed)


def _encode(obj):
    try:
        return json.dumps(obj, ensure_ascii=False, separators=(',', ':')).encode()
    except (TypeError, ValueError):
        raise CloudError('input_invalid') from None


def _text_payload(spec, messages, key):
    """Common request for a pinned text-only route. Caller chooses the output schema."""
    _check_key(key)
    if not matches_route(spec):
        raise CloudError('spec_invalid')
    if (not check_price(spec, messages)
            or any(redact(m['content']) != m['content'] or key in m['content'] for m in messages)):
        raise CloudError('input_invalid')
    name = spec['provider']
    payload = {
        'model': spec['model'], 'messages': messages, 'max_tokens': MAX_OUTPUT,
        'stream': False, 'plugins': [],
        'provider': {'order': [name], 'only': [name], 'allow_fallbacks': False,
                     'require_parameters': True, 'data_collection': 'deny',
                     'max_price': {'prompt': str(spec['input_price']), 'completion': str(spec['output_price']),
                                   'request': '0'}},
    }
    if spec['family'] != 'GPT':
        # The catalog checks this capability on each of the other five routes.
        payload['reasoning'] = {'enabled': False}
    return payload


def _payload(spec, messages, key):
    payload = _text_payload(spec, messages, key)
    schema = {'type': 'object', 'additionalProperties': False, 'required': ['choice', 'reason'],
              'properties': {'choice': {'type': 'string', 'enum': list('ABCDEF')},
                             'reason': {'type': 'string', 'description': '说明审阅依据，限 120 个汉字。'}}}
    payload['response_format'] = {'type': 'json_schema', 'json_schema': {
        'name': 'independent_vote', 'strict': True, 'schema': schema}}
    return _encode(payload)


def _verified_message(spec, key, result, *, max_output=MAX_OUTPUT):
    """Verify usage, cost, route, generation ID and completeness before parsing text."""
    receipt = _receipt(result, key)
    usage = receipt['usage']
    if (type(max_output) is not int or (max_output != MAX_OUTPUT and not (
            (spec.get('family') == 'GPT' and max_output == AUTHOR_OUTPUT == spec.get('author_max_tokens'))
            or (spec.get('family') == 'Claude' and max_output == BALLOT_OUTPUT == spec.get('ballot_max_tokens'))
            or (spec.get('family') == 'Kimi' and type(spec.get('search_max_tokens')) is int
                and max_output == SEARCH_OUTPUT == spec['search_max_tokens'])))
            or not usage or not 0 < usage['prompt_tokens'] <= MAX_INPUT
            or not 0 < usage['completion_tokens'] <= max_output
            or usage['total_tokens'] != usage['prompt_tokens'] + usage['completion_tokens']):
        raise CloudError('usage_invalid', **receipt)
    cost = Decimal(str(usage['cost']))
    upper = token_cost(spec, usage['prompt_tokens'], usage['completion_tokens'])
    if cost > MAX_COST or cost > upper + Decimal('0.000000001'):
        raise CloudError('cost_exceeded', **receipt)
    # OpenRouter can use a workspace BYOK integration. The account-level check
    # precedes this request. A missing or contradictory receipt cannot certify it.
    byok = [item['is_byok'] for item in (result['usage'], result.get('openrouter_metadata'))
            if isinstance(item, dict) and 'is_byok' in item]
    if not byok or any(value is not False for value in byok) or result.get('is_byok', False) is not False:
        raise CloudError('billing_unconfirmed', **receipt)
    if receipt['actual_model'] not in (spec['model'], spec['canonical_slug']):
        raise CloudError('model_mismatch', **receipt)
    # Some endpoints only identify the serving provider in routing metadata.
    # If both sources are present, never let one override contradictory evidence.
    provider = result.get('provider')
    metadata = result.get('openrouter_metadata')
    endpoints = metadata.get('endpoints') if isinstance(metadata, dict) else None
    available = endpoints.get('available') if isinstance(endpoints, dict) else None
    if available is not None:
        if not isinstance(available, list):
            raise CloudError('response_invalid', **receipt)
        selected = [s for s in available if isinstance(s, dict) and s.get('selected') is True]
        if len(selected) > 1:
            raise CloudError('provider_mismatch', **receipt)
        if selected:
            route = selected[0]
            if route.get('model') not in (spec['model'], spec['canonical_slug']):
                raise CloudError('model_mismatch', **receipt)
            if provider is not None and provider != route.get('provider'):
                raise CloudError('provider_mismatch', **receipt)
            provider = route.get('provider')
    if provider != spec['provider_name'] or key in provider:
        raise CloudError('provider_mismatch', **receipt)
    response_id = diagnostic_id(result.get('id'), key)
    choices = result.get('choices')
    if (not response_id or result.get('error') is not None or not isinstance(choices, list)
            or len(choices) != 1 or not isinstance(choices[0], dict)):
        raise CloudError('response_invalid', **receipt)
    choice = choices[0]
    message = choice.get('message')
    tools = result['usage'].get('server_tool_use_details')
    if tools is not None and (not isinstance(tools, dict) or any(tools.values())):
        raise CloudError('incomplete', **receipt)
    if (choice.get('finish_reason') != 'stop' or choice.get('error') is not None
            or not isinstance(message, dict) or message.get('role') != 'assistant'
            or message.get('tool_calls') or message.get('function_call') or message.get('refusal')
            or not isinstance(message.get('content'), str)):
        raise CloudError('incomplete', **receipt)
    return message['content'], receipt, provider, response_id


def request_vote(spec, messages, key):
    """Return one verified decision. No retries, automatic repair or substitute votes."""
    body = _payload(spec, messages, key)
    result = _exchange('/api/v1/chat/completions', key, body)
    content, receipt, provider, response_id = _verified_message(spec, key, result)
    try:
        vote = _object(content)
    except CloudError:
        raise CloudError('vote_invalid', **receipt) from None
    reason = vote.get('reason')
    if (set(vote) != {'choice', 'reason'} or vote.get('choice') not in tuple('ABCDEF')
            or not isinstance(reason, str) or not reason.strip() or len(reason) > 500
            or key in reason or redact(reason) != reason or re.search(r'[\x00-\x08\x0b-\x1f\ud800-\udfff]', reason)):
        raise CloudError('vote_invalid', **receipt)
    return dict(receipt, provider=provider, response_id=response_id,
                choice=vote['choice'], reason=reason.strip())
