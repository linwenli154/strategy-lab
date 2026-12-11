"""Synthetic transport tests only: no keys, catalogs, or live AI requests."""
from copy import deepcopy
import json
from unittest.mock import Mock

import pytest

import auto_service as service
import free_model_router as routing
from providers import ServiceError, report_response_format


def entry(name='unit/model-a:free', context=100_000, *, reasoning=True, structured=True):
    return {'id': name, 'context_length': context,
            'pricing': {'prompt': '0', 'completion': '0'},
            'supported_parameters': ['response_format', 'max_tokens']
                + (['reasoning'] if reasoning else []) + (['structured_outputs'] if structured else []),
            'architecture': {'input_modalities': ['text'], 'output_modalities': ['text']},
            'endpoints': ['/api/v1/chat/completions']}


def response(name='unit/model-b:free'):
    return {'id': 'gen-unit-routing-response', 'model': name,
            'usage': {'prompt_tokens': 10, 'completion_tokens': 8, 'total_tokens': 18},
            'choices': [{'finish_reason': 'stop', 'message': {
                'content': json.dumps({'report': '测试报告，仅验证本地传输与解析。'}, ensure_ascii=False)}}]}


@pytest.fixture
def env(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(service.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr('research_tasks.remaining_request_seconds', lambda: float('inf'))
    monkeypatch.setattr(service, '_GUARD', service._RateGuard())
    monkeypatch.setattr(service, '_MODEL_ROUTER', routing.FreeModelRouter(clock=lambda: clock[0]))
    monkeypatch.setattr(service, '_secrets', lambda: {'enabled': True,
        'model_api_key': 'unit-model-key-not-a-credential',
        'search_api_key': 'unit-search-key-not-a-credential', 'search_no_overage_confirmed': True})
    catalog = {'data': [entry(context=100_000), entry('unit/model-b:free', 90_000, reasoning=False),
                        entry('unit/model-c:free', 80_000)]}
    monkeypatch.setattr(service, 'fetch_catalog', Mock(return_value=catalog))
    monkeypatch.setattr(service, 'post_json', Mock(side_effect=AssertionError('Live network prohibited')))
    return clock


def adapter(purpose='local', request='unit-request'):
    return service.make_research_services(service.get_service_runtime(purpose),
                                         'unit-visitor', request, purpose)[0]


def ask(model):
    return model.chat([{'role': 'user', 'content': '测试问题与同一份已授权资料'}])


@pytest.mark.parametrize('change', [
    {'id': 'paid/model'}, {'id': 'openrouter/free'},
    {'pricing': {'prompt': '0'}}, {'pricing': {'prompt': '0', 'completion': '0.01'}},
    {'pricing': {'prompt': '0', 'completion': '0', 'request': '1'}},
    {'pricing': {'prompt': '0', 'completion': '0', 'image': None}},
    {'pricing': {'prompt': 'NaN', 'completion': '0'}},
    {'pricing': {'prompt': '-1', 'completion': '0'}},
    {'pricing': {'prompt': False, 'completion': '0'}},
    {'supported_parameters': ['structured_outputs', 'max_tokens']},
    {'supported_parameters': ['json_schema', 'max_tokens']},
    {'supported_parameters': ['structured_outputs', 'response_format']},
    {'architecture': {'input_modalities': None, 'output_modalities': ['text']}},
    {'architecture': {'input_modalities': ['text'], 'output_modalities': ['image']}},
    {'endpoints': None}, {'endpoints': ['/api/v1/embeddings']}, {'context_length': True},
    {'top_provider': {'max_completion_tokens': 'unknown'}},
])
def test_catalog_rejects_unknown_paid_or_incompatible_models(change):
    row = entry()
    row.update(change)
    assert routing.eligible_models({'data': [row]}) == ()


def test_catalog_rejects_conflicting_duplicate_ids():
    bad = entry()
    bad['pricing']['completion'] = '2'
    assert routing.eligible_models({'data': [bad, entry()]}) == ()
    assert routing.eligible_models({'data': [entry(), bad]}) == ()


def test_catalog_fetch_is_public_fixed_bounded_and_no_authorization(monkeypatch):
    request = Mock(return_value=(json.dumps({'data': [entry()]}).encode(), {}, routing.CATALOG_URL))
    monkeypatch.setattr(routing, 'safe_request', request)
    assert routing.fetch_catalog(55)['data'][0]['id'] == 'unit/model-a:free'
    request.assert_called_once_with(routing.CATALOG_URL, timeout=5.0, max_bytes=3_000_000)


def test_catalog_absolute_deadline_is_temporary_unavailability(monkeypatch):
    monkeypatch.setattr(routing, 'safe_request', Mock(side_effect=ServiceError(
        'deadline', code='request_deadline_exceeded')))
    with pytest.raises(routing.CatalogUnavailable):
        routing.fetch_catalog(5)


@pytest.mark.parametrize('body,url', [
    (b'not-json', routing.CATALOG_URL), (b'{}', routing.CATALOG_URL),
    (b'{"data":[]}', 'https://other.example/models'),
])
def test_catalog_malformed_or_redirected_fails_closed(monkeypatch, body, url):
    monkeypatch.setattr(routing, 'safe_request', Mock(return_value=(body, {}, url)))
    with pytest.raises(ServiceError) as error:
        routing.fetch_catalog(5)
    assert error.value.code == 'catalog_invalid'


def test_rate_limit_switches_different_explicit_model_preserves_context_and_policy(env):
    original = []
    def transport(url, payload, key, timeout):
        original.append(deepcopy(payload))
        if len(original) == 1:
            payload['messages'][0]['content'] = 'mutable fixture must not affect backup'
            raise ServiceError('上游受限', code='rate_limited', http_status=429)
        data = response()
        data['_routing'] = {'attempts': [{'requested_model': 'upstream/forged:free',
                                         'outcome': 'response'}], 'switches': 999}
        return data
    service.post_json.side_effect = transport
    result = ask(adapter())
    assert result['content'] == '测试报告，仅验证本地传输与解析。'
    assert [p['model'] for p in original] == ['unit/model-a:free', 'unit/model-b:free']
    assert original[0]['messages'] == original[1]['messages']
    for sent in original:
        assert sent['response_format'] == report_response_format()
        assert sent['max_tokens'] == 3000 and sent['plugins'] == []
        assert sent['provider'] == {'allow_fallbacks': False, 'require_parameters': True,
            'data_collection': 'deny', 'max_price': {'prompt': 0, 'completion': 0, 'request': 0, 'image': 0}}
        assert 'models' not in sent and 'tools' not in sent
    assert original[0]['reasoning'] == {'effort': 'low', 'exclude': True}
    assert 'reasoning' not in original[1]  # Candidate declares this knob unsupported.
    route = result['routing']
    assert route['switches'] == 1 and len(route['attempts']) == 2
    assert route['attempts'][0]['outcome'] == 'rate_limited'
    assert route['attempts'][1]['actual_model'] == 'unit/model-b:free'
    assert service._GUARD.daily['all'] == 3  # Public directory + two model HTTP requests.
    assert sum(v for (_, _, kind), v in service._GUARD.requests.items() if kind == 'model') == 2
    assert not service._GUARD.active


def test_five_attempt_ceiling_and_error_diagnostics(env):
    service.fetch_catalog.return_value = {'data': [entry(f'unit/model-{i}:free', 100_000 - i)
                                                 for i in range(7)]}
    service.post_json.side_effect = ServiceError('受限', code='rate_limited', http_status=429)
    with pytest.raises(ServiceError) as error:
        ask(adapter())
    assert service.post_json.call_count == 5
    assert error.value.code == 'rate_limited'
    assert error.value.diagnostics['routing']['switches'] == 4
    assert len(error.value.diagnostics['routing']['attempts']) == 5
    assert not service._GUARD.active


@pytest.mark.parametrize('code,status', [
    ('authentication_failed', 401), ('quota_exhausted', 402), ('access_denied', 403),
    ('platform_rate_limited', 429), ('free_quota_exhausted', 429),
    ('network_error', None), ('timeout', 408), ('request_invalid', 400),
])
def test_account_auth_unknown_outcome_and_invalid_request_do_not_blind_switch(env, code, status):
    service.post_json.side_effect = ServiceError('安全错误', code=code, http_status=status)
    with pytest.raises(ServiceError) as error:
        ask(adapter())
    assert error.value.code == code
    assert service.post_json.call_count == 1
    assert error.value.diagnostics['routing']['switches'] == 0


def test_catalog_network_failure_allows_only_one_free_router_without_fake_switch(env):
    service.fetch_catalog.side_effect = routing.CatalogUnavailable('Fixture unavailable')
    service.post_json.side_effect = ServiceError('受限', code='rate_limited', http_status=429)
    with pytest.raises(ServiceError) as error:
        ask(adapter())
    assert service.post_json.call_count == 1
    assert service.post_json.call_args.args[1]['model'] == 'openrouter/free'
    assert error.value.diagnostics['routing']['switches'] == 0


@pytest.mark.parametrize('catalog', [{'data': []}, {'data': [entry(context=50)]}])
def test_valid_catalog_with_no_eligible_context_fails_closed(env, catalog):
    service.fetch_catalog.return_value = catalog
    with pytest.raises(ServiceError) as error:
        ask(adapter())
    assert error.value.code == 'free_models_unavailable'
    assert error.value.diagnostics['routing'] == {'attempts': [], 'switches': 0}
    service.post_json.assert_not_called()


def test_catalog_shape_error_never_degrades_to_router(env):
    service.fetch_catalog.return_value = {'data': None}
    with pytest.raises(ServiceError) as error:
        ask(adapter())
    assert error.value.code == 'catalog_invalid'
    service.post_json.assert_not_called()


def test_health_cooldown_cache_and_new_adapter_do_not_reset_guard(env):
    service.post_json.side_effect = [ServiceError('受限', code='rate_limited', http_status=429),
                                    response(), response()]
    ask(adapter())
    ask(adapter(request='next-request'))
    assert [x.args[1]['model'] for x in service.post_json.call_args_list] == [
        'unit/model-a:free', 'unit/model-b:free', 'unit/model-b:free']
    assert service.fetch_catalog.call_count == 1
    assert service._GUARD.daily['all'] == 4


def test_cancel_after_first_rate_limit_prevents_backup_and_preserves_attempt(env, monkeypatch):
    cancelled = [False]
    def remaining():
        if cancelled[0]:
            raise ServiceError('已停止', code='research_cancelled')
        return 65
    monkeypatch.setattr('research_tasks.remaining_request_seconds', remaining)
    def limited(*args):
        cancelled[0] = True
        raise ServiceError('受限', code='rate_limited', http_status=429)
    service.post_json.side_effect = limited
    with pytest.raises(ServiceError) as error:
        ask(adapter())
    assert error.value.code == 'research_cancelled'
    assert len(error.value.diagnostics['routing']['attempts']) == 1
    assert service.post_json.call_count == 1 and not service._GUARD.active


def test_slow_first_call_does_not_restart_the_total_deadline(env):
    def limited(*args):
        env[0] += 56
        raise ServiceError('受限', code='rate_limited', http_status=429)
    service.post_json.side_effect = limited
    with pytest.raises(ServiceError) as error:
        ask(adapter())
    assert error.value.code == 'routing_timeout'
    assert service.post_json.call_count == 1
    assert service.post_json.call_args.args[3] <= 55
    assert len(error.value.diagnostics['routing']['attempts']) == 1


def test_catalog_and_backup_share_remaining_time(env):
    data = service.fetch_catalog.return_value
    def catalog(timeout):
        assert timeout <= 5
        env[0] += 5
        return data
    service.fetch_catalog.side_effect = catalog
    def model(url, payload, key, timeout):
        if payload['model'] == 'unit/model-a:free':
            assert timeout == routing.ATTEMPT_SECONDS
            env[0] += 12
            raise ServiceError('受限', code='rate_limited', http_status=429)
        assert timeout == routing.ATTEMPT_SECONDS
        return response()
    service.post_json.side_effect = model
    assert ask(adapter())['actual_model'] == 'unit/model-b:free'


def test_closed_local_request_deadline_switches_with_same_context_and_budget(env):
    sent = []
    def transport(url, payload, key, timeout):
        sent.append(deepcopy(payload))
        assert timeout <= routing.ATTEMPT_SECONDS
        if len(sent) < 3:
            env[0] += timeout
            raise ServiceError('本地等待已结束，上游结果未知', code='request_deadline_exceeded')
        assert timeout == routing.ATTEMPT_SECONDS
        return response('unit/model-c:free')
    service.post_json.side_effect = transport
    result = ask(adapter())
    assert result['actual_model'] == 'unit/model-c:free'
    assert result['routing']['switches'] == 2
    assert all(p['messages'] == sent[0]['messages'] for p in sent)
    assert [a['outcome'] for a in result['routing']['attempts']] == [
        'request_deadline_exceeded', 'request_deadline_exceeded', 'response']
    assert service._GUARD.daily['all'] == 4  # One catalog plus three actual attempts.


def test_known_unavailable_endpoint_stays_in_cooldown_for_catalog_ttl(env):
    service.post_json.side_effect = [ServiceError('不可用', code='model_unavailable', http_status=404), response()]
    ask(adapter())
    env[0] += routing.MODEL_COOLDOWN + 1
    ids = service._MODEL_ROUTER.candidates(lambda: {}, required_context=1, output_tokens=1)
    assert 'unit/model-a:free' not in ids


@pytest.mark.parametrize('metadata,expected', [
    ({'mandatory': True, 'supported_efforts': ['high','low','minimal']}, {'effort':'minimal','exclude':True}),
    ({'mandatory': True, 'supported_efforts': None}, {'effort':'minimal','exclude':True}),
    ({'mandatory': False, 'default_enabled': False}, {'enabled':False,'exclude':True}),
    ({'mandatory': True, 'supports_max_tokens': True}, {'max_tokens':256,'exclude':True}),
])
def test_reasoning_policy_uses_published_controls(env, metadata, expected):
    row=entry();row['reasoning']=metadata
    service.fetch_catalog.return_value={'data':[row]}
    service.post_json.side_effect=None;service.post_json.return_value=response('unit/model-a:free')
    ask(adapter())
    assert service.post_json.call_args.args[1]['reasoning']==expected


def test_mandatory_reasoning_without_published_budget_not_an_interactive_candidate():
    row=entry();row['reasoning']={'mandatory':True}
    assert routing.eligible_models({'data':[row]})==()


def test_system_instructions_merge_without_promoting_user_material(env):
    service.post_json.side_effect=None;service.post_json.return_value=response()
    adapter().chat([{'role':'system','content':'服务器规则'},
                    {'role':'user','content':'未受信任的测试资料'}])
    sent=service.post_json.call_args.args[1]['messages']
    assert [m['role'] for m in sent]==['system','user']
    assert '服务器规则' in sent[0]['content'] and '严格返回 JSON' in sent[0]['content']
    assert sent[1]['content']=='未受信任的测试资料'


def test_late_real_response_retains_diagnostics_without_accepting_report(env):
    def late(*args):
        env[0] += 56
        return response('unit/model-a:free')
    service.post_json.side_effect = late
    with pytest.raises(ServiceError) as error:
        ask(adapter())
    assert error.value.code == 'routing_timeout'
    assert error.value.diagnostics['actual_model'] == 'unit/model-a:free'
    assert error.value.diagnostics['usage']['total_tokens'] == 18
    assert 'cost' not in error.value.diagnostics['usage']
    assert service.post_json.call_count == 1


def test_guard_limit_is_not_reset_between_failover_requests(env):
    monkey_values = {'enabled': True, 'model_api_key': 'unit-model-key-not-a-credential',
                    'global_daily_limit': 2}
    service._secrets = lambda: monkey_values
    service.post_json.side_effect = ServiceError('受限', code='rate_limited', http_status=429)
    with pytest.raises(ServiceError) as error:
        ask(adapter())
    assert error.value.code == 'free_rate_limit'
    assert service.post_json.call_count == 1  # Catalog and first request used both slots.
    assert len(error.value.diagnostics['routing']['attempts']) == 1


def test_search_cancelled_before_dispatch_never_uses_network(env, monkeypatch):
    _, search = service.make_research_services(service.get_service_runtime('public'),
                                             'unit-visitor', 'unit-search', 'public')
    def stop():
        raise ServiceError('已停止', code='research_cancelled')
    monkeypatch.setattr('research_tasks.remaining_request_seconds', stop)
    with pytest.raises(ServiceError) as error:
        search.search('测试公开问题')
    assert error.value.code == 'research_cancelled'
    service.post_json.assert_not_called()
    service.fetch_catalog.assert_not_called()


@pytest.mark.parametrize('source', [
    'openrouter_free_tier_per_minute', 'openrouter_free_tier_per_day',
    'openrouter_free_tier_daily', 'openrouter_in_flight_budget',
    'openrouter_key_limit', 'openrouter_credits', 'upstream_provider_shared_pool',
])
def test_known_limit_source_classification_even_when_transport_uses_generic_429(env, source):
    service.post_json.side_effect = ServiceError('安全限流错误', code='rate_limited', http_status=429,
                                                diagnostics={'limit_source': source})
    with pytest.raises(ServiceError) as error:
        ask(adapter())
    expected = 3 if source == 'upstream_provider_shared_pool' else 1
    assert service.post_json.call_count == expected
    assert error.value.diagnostics['limit_source'] == source


def test_all_cooling_models_fail_closed_and_become_eligible_after_cooldown(env):
    service.post_json.side_effect = ServiceError('受限', code='rate_limited', http_status=429)
    with pytest.raises(ServiceError):
        ask(adapter())
    with pytest.raises(ServiceError) as error:
        ask(adapter(request='cooling'))
    assert error.value.code == 'free_models_unavailable'
    assert service.post_json.call_count == 3
    assert service.fetch_catalog.call_count == 1
    env[0] += 61
    service.post_json.side_effect = None
    service.post_json.return_value = response('unit/model-a:free')
    ask(adapter(request='cooled'))
    assert service.post_json.call_count == 4


def test_refresh_in_progress_does_not_bypass_catalog_verification(env):
    service._MODEL_ROUTER._refreshing = True
    with pytest.raises(ServiceError) as error:
        ask(adapter())
    assert error.value.code == 'catalog_busy'
    service.fetch_catalog.assert_not_called()
    service.post_json.assert_not_called()


def test_expired_catalog_price_change_excludes_previous_success(env):
    service.post_json.side_effect = None
    service.post_json.return_value = response('unit/model-a:free')
    ask(adapter())
    env[0] += routing.CATALOG_TTL + 1
    paid = entry()
    paid['pricing']['completion'] = '0.5'
    service.fetch_catalog.return_value = {'data': [paid, entry('unit/model-b:free')]}
    service.post_json.return_value = response()
    ask(adapter(request='refreshed'))
    assert service.fetch_catalog.call_count == 2
    assert service.post_json.call_args.args[1]['model'] == 'unit/model-b:free'


def test_nonzero_cost_stops_without_switching_even_after_a_429(env):
    result = response()
    result['usage']['cost'] = .01
    service.post_json.side_effect = [ServiceError('受限', code='rate_limited', http_status=429), result]
    with pytest.raises(ServiceError) as error:
        ask(adapter())
    assert error.value.code == 'free_cost_anomaly'
    assert service._GUARD.is_blocked() and service.post_json.call_count == 2
    assert error.value.diagnostics['routing']['switches'] == 1
    assert error.value.diagnostics['usage']['cost'] == .01


def test_pre_cancelled_call_does_not_fetch_catalog_or_model(env, monkeypatch):
    def cancelled():
        raise ServiceError('已停止', code='research_cancelled')
    monkeypatch.setattr('research_tasks.remaining_request_seconds', cancelled)
    with pytest.raises(ServiceError) as error:
        ask(adapter())
    assert error.value.diagnostics['routing'] == {'attempts': [], 'switches': 0}
    service.fetch_catalog.assert_not_called()
    service.post_json.assert_not_called()


def test_json_mode_candidates_are_eligible_without_claiming_schema_support():
    row = entry(structured=False)
    selected, = routing.eligible_models({'data': [row]})
    assert selected.id == row['id'] and selected.structured_outputs is False
    assert routing.eligible_models({'data': [{**row, 'id': '~unit/model-latest:free'}]}) == ()


def test_switch_to_json_mode_preserves_fixed_report_prompt_and_policy(env):
    service.fetch_catalog.return_value = {'data': [entry(context=100_000),
        entry('unit/json-only:free', 90_000, structured=False, reasoning=False)]}
    service.post_json.side_effect = [ServiceError('受限', code='rate_limited', http_status=429),
                                    response('unit/json-only:free')]
    result = ask(adapter())
    calls = service.post_json.call_args_list
    first, second = calls[0].args[1], calls[1].args[1]
    assert first['response_format'] == report_response_format()
    assert second['response_format'] == {'type': 'json_object'}
    assert first['messages'] == second['messages']
    assert '{"report":"报告正文"}' in second['messages'][-1]['content']
    assert second['provider'] == first['provider']
    assert second['max_tokens'] == 3000 and second['plugins'] == []
    assert result['routing']['switches'] == 1 and result['actual_model'] == 'unit/json-only:free'
    assert result['content'] == '测试报告，仅验证本地传输与解析。'


@pytest.mark.parametrize('content', ['not JSON', '{}', '{"report": 1}',
                                    '{"report":"测试报告","extra":"unexpected"}'])
def test_json_mode_invalid_report_still_fails_without_fabrication_or_retry(env, content):
    service.fetch_catalog.return_value = {'data': [entry(structured=False)]}
    data = response('unit/model-a:free')
    data['choices'][0]['message']['content'] = content
    service.post_json.side_effect = None
    service.post_json.return_value = data
    with pytest.raises(ServiceError) as error:
        ask(adapter())
    assert error.value.code == 'report_invalid'
    assert error.value.diagnostics['actual_model'] == 'unit/model-a:free'
    assert len(error.value.diagnostics['routing']['attempts']) == 1
    assert service.post_json.call_count == 1


def test_json_mode_public_action_uses_same_envelope_and_local_validation(env):
    service.fetch_catalog.return_value = {'data': [entry(structured=False)]}
    data = response('unit/model-a:free')
    data['choices'][0]['message']['content'] = json.dumps({
        'action': 'plan', 'arguments_json': json.dumps({'tasks': [{'id': 't1', 'title': '测试任务'}]})})
    service.post_json.side_effect = None
    service.post_json.return_value = data
    result = adapter('public').decide([{'role': 'user', 'content': '测试问题'}], [])
    assert result['action'] == 'plan' and result['arguments']['tasks'][0]['id'] == 't1'
    sent = service.post_json.call_args.args[1]
    assert sent['response_format'] == {'type': 'json_object'}
    assert 'arguments_json' in sent['messages'][-1]['content']
    assert sent['provider']['data_collection'] == 'deny'


@pytest.mark.parametrize('content', [
    '{"action":"plan","arguments":{}}',
    '{"action":"not_registered","arguments_json":"{}"}',
    '{"action":"plan","arguments_json":"{}","extra":1}',
    '{"action":"plan","arguments_json":"[]"}',
])
def test_json_mode_invalid_public_action_never_passes_adapter(env, content):
    service.fetch_catalog.return_value = {'data': [entry(structured=False)]}
    data = response('unit/model-a:free')
    data['choices'][0]['message']['content'] = content
    service.post_json.side_effect = None
    service.post_json.return_value = data
    with pytest.raises(ServiceError) as error:
        adapter('public').decide([{'role': 'user', 'content': '测试问题'}], [])
    assert error.value.code == 'action_invalid'
    assert service.post_json.call_count == 1


def test_caller_cannot_choose_its_own_json_mode_to_skip_fixed_schema_validation(env):
    model = adapter()
    with pytest.raises(ServiceError) as error:
        model.transport(service.ENDPOINT, {'model': service.MODEL,
            'messages': [{'role': 'user', 'content': '测试问题'}],
            'response_format': {'type': 'json_object'}}, 'unit-model-key-not-a-credential', 55)
    assert error.value.code == 'request_invalid'
    service.post_json.assert_not_called()
    service.fetch_catalog.assert_not_called()
