"""Synthetic transport tests and real local SQLite transactions; no live AI."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import pickle
import sqlite3
import threading
from unittest.mock import Mock

import pytest

import showcase_service as service
from providers import ServiceError, report_response_format, research_response_format

KEY = 'synthetic-showcase-key-never-live'
SEARCH = 'synthetic-search-key-never-live'


class FrozenTime(datetime):
    @classmethod
    def now(cls, tz=None):
        value = datetime(2026, 12, 11, 12, tzinfo=timezone.utc)
        return value if tz is not None else value.replace(tzinfo=None)


def catalog():
    return {'data': [{'id': model, 'context_length': 1000000,
        'supported_parameters': ['max_tokens', 'response_format', 'structured_outputs'],
        'pricing': {'prompt': str(prompt / 1000000), 'completion': str(completion / 1000000)}}
        for model, _, prompt, completion in service.MODELS]}


def key_info():
    return {'data': {'limit': 1.8, 'usage': 0, 'limit_remaining': 1.8,
                     'include_byok_in_limit': True, 'limit_reset': None,
                     'byok_usage': 0, 'byok_usage_daily': 0,
                     'byok_usage_weekly': 0, 'byok_usage_monthly': 0,
                     'expires_at': '2026-12-12T15:59:59Z'}}


def response(model=None, content=None, cost=.001):
    return {'model': model or service.MODELS[0][0], 'id': 'synthetic-request-1',
            'usage': {'cost': cost, 'prompt_tokens': 10, 'completion_tokens': 12},
            'choices': [{'finish_reason': 'stop', 'message': {'content': content or
                         json.dumps({'report': '测试报告：收入300，成本160。'})}}]}


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(service, 'LEDGER_DIR', tmp_path / 'ledger')
    monkeypatch.setattr(service, 'datetime', FrozenTime)
    monkeypatch.setattr(service, '_secrets', lambda: {})
    monkeypatch.setattr(service, '_free_secrets', lambda: {})
    monkeypatch.setattr(service, 'post_json', Mock(side_effect=AssertionError('No real network')))
    monkeypatch.setattr(service, 'safe_request', Mock(side_effect=AssertionError('No real network')))
    monkeypatch.setattr(service, 'remaining_request_seconds', lambda: 60)


def setup(monkeypatch, *, enable=True, **extra):
    values = {'enabled': False, 'initialize_ledger': True, 'owner_authorized': True,
              'provider_limit_confirmed': True, 'single_instance_confirmed': True,
              'ledger_id': 'unit-event-20261212', 'expires_at': '2026-12-12T15:59:59Z',
              'model_api_key': KEY, **extra}
    free = {'model_api_key': KEY, 'search_api_key': SEARCH, 'search_no_overage_confirmed': True}
    monkeypatch.setattr(service, '_secrets', lambda: dict(values))
    monkeypatch.setattr(service, '_free_secrets', lambda: dict(free))
    service.initialize_showcase_ledger()
    if enable: values.update(enabled=True, initialize_ledger=False)
    monkeypatch.setattr(service, '_get_json', lambda url, timeout, key='':
                        key_info() if url == service.KEY_URL else catalog())
    return values, free


def adapter(monkeypatch, purpose='local'):
    values, free = setup(monkeypatch)
    runtime = service.get_showcase_runtime(purpose)
    model, search = service.make_showcase_services(runtime, 'visitor', 'run', purpose)
    return model, search, values, free


def ledger():
    return service.ShowcaseLedger(service._settings())


def test_default_disabled_no_creation_or_network():
    assert not service.get_showcase_runtime().available
    assert not service.get_showcase_setup_status()['can_initialize']
    assert not service.LEDGER_DIR.exists()
    service.post_json.assert_not_called(); service.safe_request.assert_not_called()


def test_public_readiness_never_initializes_even_when_flag_true(monkeypatch):
    values = {'enabled': False, 'initialize_ledger': True, 'owner_authorized': True,
        'provider_limit_confirmed': True, 'single_instance_confirmed': True,
        'ledger_id': 'unit-initialize-1', 'expires_at': '2026-12-12T15:59:59Z', 'model_api_key': KEY}
    monkeypatch.setattr(service, '_secrets', lambda: values)
    assert service.get_showcase_setup_status()['can_initialize']
    assert not service.get_showcase_runtime('local').available
    assert not service.LEDGER_DIR.exists()
    service.initialize_showcase_ledger()
    assert ledger().snapshot()['requests'] == 0
    assert not service.get_showcase_runtime('local').available
    with pytest.raises(ServiceError) as error: service.initialize_showcase_ledger()
    assert error.value.code == 'showcase_ledger_exists'


@pytest.mark.parametrize('name', ['owner_authorized', 'provider_limit_confirmed', 'single_instance_confirmed'])
def test_every_authorization_must_be_boolean_true(monkeypatch, name):
    values, _ = setup(monkeypatch)
    values[name] = 'true'
    assert not service.get_showcase_runtime('local').available
    with pytest.raises(ServiceError): service.initialize_showcase_ledger()


def test_initialization_enabled_refused_and_existing_db_never_replaced(monkeypatch):
    values, _ = setup(monkeypatch)
    original = ledger().path.read_bytes()
    values['initialize_ledger'] = True
    with pytest.raises(ServiceError): service.initialize_showcase_ledger()
    assert ledger().path.read_bytes() == original


def test_missing_deleted_and_relocated_ledger_fail_closed(monkeypatch):
    values, _ = setup(monkeypatch)
    path = ledger().path
    path.unlink()
    assert not service.get_showcase_runtime('local').available
    assert not path.exists()
    values['ledger_id'] = 'another-valid-event'
    assert not service.get_showcase_runtime('local').available
    assert not ledger().path.exists()


@pytest.mark.parametrize('sql', [
    'UPDATE state SET count=0,total=0',
    'DELETE FROM reservations',
    "UPDATE state SET ledger_id='forged-ledger'",
    "UPDATE state SET active=''",
    'UPDATE reservations SET reserve=1',
])
def test_field_and_journal_tampering_blocks_without_reinitializing(monkeypatch, sql):
    setup(monkeypatch)
    item = ledger(); item.reserve('v', 'r', service.MODELS[0][0])
    with sqlite3.connect(item.path) as db: db.execute(sql)
    assert not service.get_showcase_runtime('local').available
    with pytest.raises(ServiceError): item.reserve('v', 'r', service.MODELS[0][0])


def test_reservations_survive_runtime_recreation_and_release_is_not_refund(monkeypatch):
    setup(monkeypatch)
    first = ledger(); token = first.reserve('v', 'r', service.MODELS[0][0]); first.release(token)
    rebuilt = service.ShowcaseLedger(service._settings())
    assert rebuilt.snapshot() == {'requests': 1, 'reserved_usd': .05, 'active': False, 'blocked': False}
    assert service.get_showcase_runtime('local').config['reserved_usd'] == .05


def test_interrupted_lease_blocks_after_restart_without_expiring(monkeypatch):
    setup(monkeypatch)
    ledger().reserve('v', 'r', service.MODELS[0][0])
    with pytest.raises(ServiceError) as error:
        ledger().reserve('different', 'different', service.MODELS[0][0])
    assert error.value.code == 'showcase_busy'
    assert ledger().snapshot()['requests'] == 1


def test_real_sqlite_atomic_concurrent_reservations_admit_one(monkeypatch):
    setup(monkeypatch)
    barrier = threading.Barrier(6)
    def reserve(index):
        barrier.wait()
        try: return ledger().reserve(str(index), str(index), service.MODELS[0][0])
        except ServiceError as error: return error.code
    with ThreadPoolExecutor(max_workers=6) as pool:
        values = list(pool.map(reserve, range(6)))
    assert values.count('showcase_busy') == 5
    assert ledger().snapshot()['requests'] == 1


def test_global_40_and_run_12_limits_survive_new_objects(monkeypatch):
    setup(monkeypatch)
    for index in range(40):
        item = ledger(); token = item.reserve('v', 'run-' + str(index // 12), service.MODELS[0][0])
        item.release(token)
    assert ledger().snapshot()['reserved_usd'] == 2
    with pytest.raises(ServiceError) as error: ledger().reserve('v', 'new', service.MODELS[0][0])
    assert error.value.code == 'showcase_budget_exhausted'
    assert not service.get_showcase_runtime('local').available


def test_per_run_12_independent_of_global_limit(monkeypatch):
    setup(monkeypatch)
    for _ in range(12):
        item = ledger(); token = item.reserve('v', 'same', service.MODELS[0][0]); item.release(token)
    with pytest.raises(ServiceError) as error: ledger().reserve('v', 'same', service.MODELS[0][0])
    assert error.value.code == 'showcase_run_limit'
    assert ledger().snapshot()['requests'] == 12


def test_configuration_rotation_expiry_and_no_secret_export(monkeypatch):
    values, _ = setup(monkeypatch)
    runtime = service.get_showcase_runtime('local')
    assert runtime.available
    safe = json.dumps(runtime.config) + repr(runtime) + json.dumps(service.get_showcase_setup_status())
    assert KEY not in safe and SEARCH not in safe and str(service.LEDGER_DIR) not in safe
    with pytest.raises(TypeError): pickle.dumps(runtime)
    values['model_api_key'] = 'rotated'
    assert not service.get_showcase_runtime('local').available
    values['model_api_key'] = KEY; values['expires_at'] = '2026-12-10T00:00:00Z'
    assert not service.get_showcase_runtime('local').available


def test_explicit_existing_key_only_and_public_search_readiness(monkeypatch):
    values, free = setup(monkeypatch, use_existing_model_key=True, model_api_key='ignored')
    assert service.get_showcase_runtime('local').available
    free['search_no_overage_confirmed'] = False
    assert not service.get_showcase_runtime('public').available
    assert service.get_showcase_runtime('local').available
    values['use_existing_model_key'] = False
    assert not service.get_showcase_runtime('local').available


def test_real_adapter_returns_parsed_test_report_and_records_actual_response(monkeypatch):
    model, _, _, _ = adapter(monkeypatch)
    send = Mock(return_value=response()); monkeypatch.setattr(service, 'post_json', send)
    result = model.chat([{'role': 'user', 'content': '测试数据分析'}])
    assert result['content'].startswith('测试报告')
    assert result['actual_model'] == 'openai/gpt-4.1-mini'
    assert result['routing']['switches'] == 0
    assert ledger().snapshot()['reserved_usd'] == .05
    sent = send.call_args.args[1]
    assert sent['response_format'] == report_response_format()
    assert sent['model'] == 'openai/gpt-4.1-mini'
    assert sent['provider']['only'] == ['openai']
    assert sent['provider']['max_price'] == {'prompt': .40, 'completion': 1.60, 'request': 0, 'image': 0}
    assert sent['provider']['data_collection'] == 'deny'
    assert sent['provider']['require_parameters'] is True
    assert sent['provider']['allow_fallbacks'] is False
    assert 'reasoning' not in sent
    assert sent['max_tokens'] == 2000 and sent['plugins'] == []


def test_one_fallback_keeps_context_and_reserves_both_physical_requests(monkeypatch):
    model, _, _, _ = adapter(monkeypatch)
    send = Mock(side_effect=[ServiceError('synthetic rate limit', code='rate_limited', http_status=429),
                            response(service.MODELS[1][0])])
    monkeypatch.setattr(service, 'post_json', send)
    result = model.chat([{'role': 'system', 'content': 'keep'}, {'role': 'user', 'content': 'same evidence'}])
    assert result['routing']['switches'] == 1
    assert len(result['routing']['attempts']) == 2
    assert result['actual_model'] == 'qwen/qwen3.5-flash-02-23'
    assert ledger().snapshot()['requests'] == 2
    assert ledger().snapshot()['reserved_usd'] == .10
    first, second = [call.args[1] for call in send.call_args_list]
    assert first['messages'] == second['messages']
    assert first['response_format'] == second['response_format']
    assert first['model'] == 'openai/gpt-4.1-mini' and 'reasoning' not in first
    assert second['model'] == 'qwen/qwen3.5-flash-02-23'
    assert second['provider']['only'] == ['alibaba']
    assert second['provider']['max_price'] == {'prompt': .065, 'completion': .26, 'request': 0, 'image': 0}
    assert second['reasoning'] == {'enabled': False, 'exclude': True}
    assert all(call.args[3] <= 25 for call in send.call_args_list)


@pytest.mark.parametrize('code', ['auth_error', 'quota_exhausted', 'platform_rate_limited',
                                  'research_cancelled', 'output_truncated'])
def test_auth_shared_quota_cancel_and_truncation_never_switch(monkeypatch, code):
    model, _, _, _ = adapter(monkeypatch)
    send = Mock(side_effect=ServiceError('synthetic safe error', code=code))
    monkeypatch.setattr(service, 'post_json', send)
    with pytest.raises(ServiceError) as error: model.chat([{'role': 'user', 'content': 'test'}])
    assert error.value.code == code
    assert len(error.value.diagnostics['routing']['attempts']) == 1
    assert send.call_count == 1 and ledger().snapshot()['reserved_usd'] == .05


@pytest.mark.parametrize('change', [
    {'limit': None}, {'limit': 50}, {'limit': True}, {'usage': -1}, {'usage': float('nan')},
    {'limit_reset': 'daily'}, {'include_byok_in_limit': False}, {'limit_remaining': .01},
    {'usage': 1, 'limit_remaining': 1.8}, {'expires_at': '2026-12-10T00:00:00Z'},
])
def test_key_verification_fails_before_any_paid_dispatch(monkeypatch, change):
    model, _, _, _ = adapter(monkeypatch)
    info = key_info(); info['data'].update(change)
    monkeypatch.setattr(service, '_get_json', lambda url, timeout, key='': info if url == service.KEY_URL else catalog())
    with pytest.raises(ServiceError) as error: model.chat([{'role': 'user', 'content': 'test'}])
    assert error.value.diagnostics['routing']['attempts'] == []
    service.post_json.assert_not_called()
    assert ledger().snapshot()['requests'] == 0


def test_catalog_price_and_schema_fail_closed(monkeypatch):
    model, _, _, _ = adapter(monkeypatch)
    data = catalog(); data['data'][0]['pricing']['prompt'] = '1'
    data['data'][1]['supported_parameters'].remove('structured_outputs')
    monkeypatch.setattr(service, '_get_json', lambda *args: data)
    with pytest.raises(ServiceError) as error: model.chat([{'role': 'user', 'content': 'test'}])
    assert error.value.code == 'showcase_models_unavailable'
    service.post_json.assert_not_called()


def test_report_validation_and_output_length_failure_never_fabricate(monkeypatch):
    model, _, _, _ = adapter(monkeypatch)
    value = response(content='not JSON'); value['choices'][0]['finish_reason'] = 'length'
    monkeypatch.setattr(service, 'post_json', Mock(return_value=value))
    with pytest.raises(ServiceError) as error: model.chat([{'role': 'user', 'content': 'test'}])
    assert error.value.code == 'output_truncated'
    assert error.value.diagnostics['actual_model'] == service.MODELS[0][0]
    assert error.value.diagnostics['usage']['cost'] == .001
    assert ledger().snapshot()['reserved_usd'] == .05


@pytest.mark.parametrize('cost', [.051, float('nan'), -1, True])
def test_invalid_or_excessive_cost_persistently_blocks_service(monkeypatch, cost):
    model, _, _, _ = adapter(monkeypatch)
    monkeypatch.setattr(service, 'post_json', Mock(return_value=response(cost=cost)))
    with pytest.raises(ServiceError) as error: model.chat([{'role': 'user', 'content': 'test'}])
    assert error.value.code == 'showcase_cost_anomaly'
    assert ledger().snapshot()['blocked']
    assert not service.get_showcase_runtime('local').available


def test_no_reported_cost_remains_unknown_not_faked_zero(monkeypatch):
    model, _, _, _ = adapter(monkeypatch)
    value = response(); value['usage'].pop('cost')
    monkeypatch.setattr(service, 'post_json', Mock(return_value=value))
    result = model.chat([{'role': 'user', 'content': 'test'}])
    assert 'cost' not in result['usage']
    assert ledger().snapshot()['reserved_usd'] == .05


def test_cancellation_between_attempts_prevents_backup(monkeypatch):
    model, _, _, _ = adapter(monkeypatch)
    def cancelled(): raise ServiceError('stopped', code='research_cancelled')
    def first(*args):
        monkeypatch.setattr(service, 'remaining_request_seconds', cancelled)
        raise ServiceError('busy', code='rate_limited')
    send = Mock(side_effect=first); monkeypatch.setattr(service, 'post_json', send)
    with pytest.raises(ServiceError) as error: model.chat([{'role': 'user', 'content': 'test'}])
    assert error.value.code == 'research_cancelled'
    assert send.call_count == 1 and ledger().snapshot()['requests'] == 1


def test_policy_injection_removed_and_complete_payload_size_checked(monkeypatch):
    model, _, _, _ = adapter(monkeypatch)
    send = Mock(return_value=response()); monkeypatch.setattr(service, 'post_json', send)
    payload = {'model': service.MODELS[0][0], 'messages': [{'role': 'user', 'content': 'test'}],
               'response_format': report_response_format(), 'max_tokens': 100000,
               'models': ['expensive/forged'], 'plugins': [{'id': 'web'}],
               'provider': {'data_collection': 'allow', 'max_price': {'prompt': 999}}}
    model.transport(service.ENDPOINT, payload, KEY, 50)
    sent = send.call_args.args[1]
    assert 'models' not in sent and sent['plugins'] == []
    assert sent['provider']['data_collection'] == 'deny'
    assert sent['max_tokens'] == 2000
    payload['messages'][0]['content'] = '中' * 20000
    with pytest.raises(ServiceError) as error: model.transport(service.ENDPOINT, payload, KEY, 50)
    assert error.value.code == 'input_limit'
    assert send.call_count == 1


def test_public_action_contract_preserved_and_local_search_absent(monkeypatch):
    model, search, _, _ = adapter(monkeypatch, 'public')
    content = json.dumps({'action': 'complete_task', 'arguments_json': json.dumps({'task_id': 't1', 'summary': 'test'})})
    monkeypatch.setattr(service, 'post_json', Mock(return_value=response(content=content)))
    result = model.decide([{'role': 'user', 'content': 'test'}], [])
    assert result['action'] == 'complete_task'
    assert service.post_json.call_args.args[1]['response_format'] == research_response_format()
    assert search is not None
    runtime = service.get_showcase_runtime('local')
    _, local_search = service.make_showcase_services(runtime, 'v', 'r', 'local')
    assert local_search is None


def test_search_uses_existing_key_basic_free_only_and_revocation(monkeypatch):
    import auto_service
    monkeypatch.setattr(auto_service, '_GUARD', auto_service._RateGuard())
    _, search, _, free = adapter(monkeypatch, 'public')
    send = Mock(return_value={'results': []}); monkeypatch.setattr(service, 'post_json', send)
    search.transport('https://api.tavily.com/search', {'query': 'test', 'search_depth': 'advanced'}, SEARCH, 30)
    assert send.call_args.args[1]['search_depth'] == 'basic'
    assert send.call_args.args[1]['auto_parameters'] is False
    assert ledger().snapshot()['requests'] == 0
    free['search_no_overage_confirmed'] = False
    with pytest.raises(ServiceError): search.transport('https://api.tavily.com/search', {'query': 'test'}, SEARCH, 30)
    assert send.call_count == 1


def test_safe_get_rejects_redirect_and_has_no_raw_error_body(monkeypatch):
    monkeypatch.setattr(service, 'safe_request', Mock(return_value=(b'{"data":{}}', {}, 'https://other.invalid')))
    with pytest.raises(ServiceError) as error: service._get_json(service.KEY_URL, 5, KEY)
    assert KEY not in str(error.value)


def test_model_timeout_preserves_budget_and_never_third_attempt(monkeypatch):
    model, _, _, _ = adapter(monkeypatch)
    send = Mock(side_effect=ServiceError('timeout', code='request_deadline_exceeded'))
    monkeypatch.setattr(service, 'post_json', send)
    with pytest.raises(ServiceError) as error: model.chat([{'role': 'user', 'content': 'test'}])
    assert send.call_count == 2
    assert len(error.value.diagnostics['routing']['attempts']) == 2
    assert ledger().snapshot()['reserved_usd'] == .1


@pytest.mark.parametrize('source', ['openrouter_key_limit', 'openrouter_credits',
                                  'openrouter_in_flight_budget', 'openrouter_free_tier_daily'])
def test_known_account_limit_never_switches_even_if_error_label_is_rate_limited(monkeypatch, source):
    model, _, _, _ = adapter(monkeypatch)
    send = Mock(side_effect=ServiceError('safe error', code='rate_limited', http_status=429,
                                         diagnostics={'limit_source': source}))
    monkeypatch.setattr(service, 'post_json', send)
    with pytest.raises(ServiceError) as error: model.chat([{'role': 'user', 'content': 'test'}])
    assert send.call_count == 1
    assert error.value.diagnostics['limit_source'] == source


def test_safe_wire_bytes_include_default_json_spacing_and_schema(monkeypatch):
    model, _, _, _ = adapter(monkeypatch)
    send = Mock(return_value=response()); monkeypatch.setattr(service, 'post_json', send)
    model.chat([{'role': 'user', 'content': 'test'}])
    wire = send.call_args.args[1]
    exact = len(json.dumps(wire, ensure_ascii=False).encode())
    monkeypatch.setattr(service, 'MAX_INPUT_BYTES', exact - 1)
    with pytest.raises(ServiceError) as error: model.chat([{'role': 'user', 'content': 'test'}])
    assert error.value.code == 'input_limit'
    assert send.call_count == 1


def test_existing_future_supplier_key_can_outlive_ledger_bound_event(monkeypatch):
    model, _, _, _ = adapter(monkeypatch)
    info = key_info(); info['data']['expires_at'] = '2027-03-11T00:00:00Z'
    monkeypatch.setattr(service, '_get_json', lambda url, timeout, key='':
                        info if url == service.KEY_URL else catalog())
    send = Mock(return_value=response()); monkeypatch.setattr(service, 'post_json', send)
    result = model.chat([{'role': 'user', 'content': 'test'}])
    assert result['content'].startswith('测试报告')
    assert send.call_count == 1
    assert service.get_showcase_runtime('local').config['expires_at'] == '2026-12-12T15:59:59+00:00'
    assert ledger().snapshot()['reserved_usd'] == .05


@pytest.mark.parametrize('expires', ['invalid', '2027-03-11', '2027-03-11T00:00:00',
                                    '2026-12-11T12:00:00Z', '2026-12-10T00:00:00Z', 123, True])
def test_supplier_invalid_or_expired_timestamp_stops_before_model(monkeypatch, expires):
    model, _, _, _ = adapter(monkeypatch)
    info = key_info(); info['data']['expires_at'] = expires
    monkeypatch.setattr(service, '_get_json', lambda url, timeout, key='':
                        info if url == service.KEY_URL else catalog())
    with pytest.raises(ServiceError) as error: model.chat([{'role': 'user', 'content': 'test'}])
    assert error.value.code == 'showcase_key_unverified'
    assert ledger().snapshot()['requests'] == 0
    service.post_json.assert_not_called()


def test_future_supplier_key_does_not_extend_application_event_deadline(monkeypatch):
    model, _, values, _ = adapter(monkeypatch)
    class AfterEvent(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 12, 16, tzinfo=timezone.utc)
    monkeypatch.setattr(service, 'datetime', AfterEvent)
    with pytest.raises(ServiceError): model.chat([{'role': 'user', 'content': 'test'}])
    service.post_json.assert_not_called()
    assert not service.get_showcase_runtime('local').available
    values['expires_at'] = '2027-03-11T00:00:00Z'
    assert not service.get_showcase_runtime('local').available


def test_nullable_supplier_expiry_does_not_disable_application_deadline(monkeypatch):
    model, _, _, _ = adapter(monkeypatch)
    info = key_info(); info['data']['expires_at'] = None
    monkeypatch.setattr(service, '_get_json', lambda url, timeout, key='':
                        info if url == service.KEY_URL else catalog())
    send = Mock(return_value=response()); monkeypatch.setattr(service, 'post_json', send)
    model.chat([{'role': 'user', 'content': 'test'}])
    assert send.call_count == 1
    assert service.get_showcase_runtime('local').config['expires_at'] == '2026-12-12T15:59:59+00:00'


def platform_only_adapter(monkeypatch):
    model, _, values, _ = adapter(monkeypatch)
    values['platform_only_billing_confirmed'] = True
    info = key_info()
    info['data'].update(include_byok_in_limit=False, expires_at='2027-03-11T00:00:00Z')
    monkeypatch.setattr(service, '_get_json', lambda url, timeout, key='':
                        info if url == service.KEY_URL else catalog())
    return model, values, info


def test_confirmed_platform_only_accepts_existing_key_without_byok_budget_inclusion(monkeypatch):
    model, _, _ = platform_only_adapter(monkeypatch)
    value = response(); value['usage']['is_byok'] = False
    send = Mock(return_value=value); monkeypatch.setattr(service, 'post_json', send)
    assert model.chat([{'role': 'user', 'content': 'test'}])['content'].startswith('测试报告')
    assert send.call_count == 1
    assert ledger().snapshot()['reserved_usd'] == .05
    assert not ledger().snapshot()['blocked']
    sent = send.call_args.args[1]
    assert sent['provider']['only'] == ['openai']
    assert sent['provider']['allow_fallbacks'] is False
    assert sent['provider']['data_collection'] == 'deny'
    assert sent['max_tokens'] == 2000 and sent['plugins'] == []


@pytest.mark.parametrize('confirmed', [None, False, 'true', 1])
def test_platform_only_requires_explicit_boolean_confirmation(monkeypatch, confirmed):
    model, values, _ = platform_only_adapter(monkeypatch)
    values['platform_only_billing_confirmed'] = confirmed
    with pytest.raises(ServiceError) as error: model.chat([{'role': 'user', 'content': 'test'}])
    assert error.value.code == 'showcase_key_limit'
    service.post_json.assert_not_called()
    assert ledger().snapshot()['requests'] == 0


@pytest.mark.parametrize('field', ['byok_usage', 'byok_usage_daily', 'byok_usage_weekly', 'byok_usage_monthly'])
@pytest.mark.parametrize('value', [None, .000001, -1, float('nan'), False, 'invalid'])
def test_platform_only_rejects_missing_invalid_or_nonzero_byok_usage(monkeypatch, field, value):
    model, _, info = platform_only_adapter(monkeypatch)
    if value is None: info['data'].pop(field)
    else: info['data'][field] = value
    with pytest.raises(ServiceError) as error: model.chat([{'role': 'user', 'content': 'test'}])
    assert error.value.code == 'showcase_billing_unverified'
    assert error.value.diagnostics['routing']['attempts'] == []
    service.post_json.assert_not_called()
    assert ledger().snapshot()['requests'] == 0


@pytest.mark.parametrize('included', [None, 'true', 1, 0])
def test_platform_confirmation_does_not_accept_unknown_key_inclusion_flag(monkeypatch, included):
    model, _, info = platform_only_adapter(monkeypatch)
    info['data']['include_byok_in_limit'] = included
    with pytest.raises(ServiceError) as error: model.chat([{'role': 'user', 'content': 'test'}])
    assert error.value.code == 'showcase_key_limit'
    service.post_json.assert_not_called()


@pytest.mark.parametrize('evidence', [None, True, 'false', 0])
def test_platform_only_uncertain_or_byok_response_persistently_stops_service(monkeypatch, evidence):
    model, _, _ = platform_only_adapter(monkeypatch)
    value = response()
    if evidence is not None: value['usage']['is_byok'] = evidence
    send = Mock(return_value=value); monkeypatch.setattr(service, 'post_json', send)
    with pytest.raises(ServiceError) as error: model.chat([{'role': 'user', 'content': 'test'}])
    assert error.value.code == 'showcase_billing_unverified'
    assert error.value.diagnostics['actual_model'] == service.MODELS[0][0]
    assert send.call_count == 1  # Unknown billing must not trigger the backup.
    assert ledger().snapshot()['blocked'] and ledger().snapshot()['reserved_usd'] == .05
    assert not service.get_showcase_runtime('local').available


def test_platform_only_contradictory_response_billing_evidence_stops(monkeypatch):
    model, _, _ = platform_only_adapter(monkeypatch)
    value = response(); value['usage']['is_byok'] = False
    value['openrouter_metadata'] = {'is_byok': True}
    monkeypatch.setattr(service, 'post_json', Mock(return_value=value))
    with pytest.raises(ServiceError) as error: model.chat([{'role': 'user', 'content': 'test'}])
    assert error.value.code == 'showcase_billing_unverified'
    assert ledger().snapshot()['blocked']


def test_platform_only_accepts_explicit_router_metadata_without_inventing_usage_flag(monkeypatch):
    model, _, _ = platform_only_adapter(monkeypatch)
    value = response(); value['openrouter_metadata'] = {'is_byok': False}
    monkeypatch.setattr(service, 'post_json', Mock(return_value=value))
    assert model.chat([{'role': 'user', 'content': 'test'}])['content'].startswith('测试报告')
    assert not ledger().snapshot()['blocked']


def test_platform_only_backup_rechecks_new_byok_usage_before_dispatch(monkeypatch):
    model, _, info = platform_only_adapter(monkeypatch)
    def first(*args):
        info['data']['byok_usage'] = .01
        raise ServiceError('synthetic limited', code='rate_limited', http_status=429)
    send = Mock(side_effect=first); monkeypatch.setattr(service, 'post_json', send)
    with pytest.raises(ServiceError) as error: model.chat([{'role': 'user', 'content': 'test'}])
    assert error.value.code == 'showcase_billing_unverified'
    assert send.call_count == 1
    assert ledger().snapshot()['reserved_usd'] == .05
    assert len(error.value.diagnostics['routing']['attempts']) == 1


def test_platform_only_still_rejects_cost_above_reservation(monkeypatch):
    model, _, _ = platform_only_adapter(monkeypatch)
    value = response(cost=.051); value['usage']['is_byok'] = False
    monkeypatch.setattr(service, 'post_json', Mock(return_value=value))
    with pytest.raises(ServiceError) as error: model.chat([{'role': 'user', 'content': 'test'}])
    assert error.value.code == 'showcase_cost_anomaly'
    assert ledger().snapshot()['blocked']


def test_qwen_reasoning_is_model_specific_when_only_backup_is_available(monkeypatch):
    model, _, _, _ = adapter(monkeypatch)
    data = catalog(); data['data'] = [row for row in data['data'] if row['id'].startswith('qwen/')]
    monkeypatch.setattr(service, '_get_json', lambda url, timeout, key='':
                        key_info() if url == service.KEY_URL else data)
    send = Mock(return_value=response('qwen/qwen3.5-flash-02-23'))
    monkeypatch.setattr(service, 'post_json', send)
    result = model.chat([{'role': 'user', 'content': 'test'}])
    sent = send.call_args.args[1]
    assert sent['model'] == 'qwen/qwen3.5-flash-02-23'
    assert sent['reasoning'] == {'enabled': False, 'exclude': True}
    assert result['actual_model'] == sent['model']
    assert send.call_count == 1 and ledger().snapshot()['reserved_usd'] == .05


def test_new_primary_does_not_reset_previous_qwen_reservation(monkeypatch):
    model, _, _, _ = adapter(monkeypatch)
    previous = ledger()
    token = previous.reserve('old-visitor', 'old-run', 'qwen/qwen3.5-flash-02-23')
    previous.release(token)
    monkeypatch.setattr(service, 'post_json', Mock(return_value=response('openai/gpt-4.1-mini')))
    result = model.chat([{'role': 'user', 'content': 'test'}])
    assert result['actual_model'] == 'openai/gpt-4.1-mini'
    assert ledger().snapshot()['requests'] == 2 and ledger().snapshot()['reserved_usd'] == .10
    with sqlite3.connect(ledger().path) as db:
        assert db.execute('SELECT model FROM reservations ORDER BY seq').fetchall() == [
            ('qwen/qwen3.5-flash-02-23',), ('openai/gpt-4.1-mini',)]
