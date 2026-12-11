"""Free route policy tests use mocked responses only; no live AI certification."""
import json
from unittest.mock import Mock

import pytest
import auto_service as service
from providers import ServiceError

SECRET = 'unit-only-platform-secret'
SEARCH_SECRET = 'unit-only-search-secret'


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(service, '_GUARD', service._RateGuard())
    router = service.FreeModelRouter()
    # Legacy transport fixtures intentionally exercise the catalog-unavailable
    # path without fetching public metadata or certifying real AI availability.
    monkeypatch.setattr(router, 'candidates', lambda *args, **kwargs: None)
    monkeypatch.setattr(service, '_MODEL_ROUTER', router)
    monkeypatch.setattr(service, '_secrets', lambda: {})
    monkeypatch.setattr(service, 'post_json', Mock(side_effect=AssertionError('Network prohibited')))


def configured(monkeypatch, **extra):
    values = {'enabled': True, 'model_api_key': SECRET, **extra}
    monkeypatch.setattr(service, '_secrets', lambda: dict(values))
    return values


def response(content='真实响应形状的测试内容', cost=0):
    return {'model': 'example/actual-free-model:free', 'usage': {'cost': cost, 'total_tokens': 8},
            'choices': [{'message': {'content': content}, 'finish_reason': 'stop'}]}


def report_response(content='明确标记的测试报告', cost=0):
    return response(json.dumps({'report': content}, ensure_ascii=False), cost)


def model(monkeypatch, **extra):
    configured(monkeypatch, **extra)
    runtime = service.get_service_runtime('local')
    adapter, search = service.make_research_services(runtime, 'visitor', 'request', 'local')
    assert search is None
    return adapter


def test_absent_secrets_fail_closed_without_network():
    for purpose in ('public', 'local'):
        state = service.get_service_status(purpose)
        assert not state['available'] and not state['public_config']['authorized']
        with pytest.raises(ServiceError):
            service.make_research_services(service.get_service_runtime(purpose), 'v', 'r', purpose)
    service.post_json.assert_not_called()


def test_local_ready_does_not_claim_verified_online_or_expose_secrets(monkeypatch):
    configured(monkeypatch, search_api_key=SEARCH_SECRET)
    state = service.get_service_status('local')
    assert state['available'] and not state['public_config']['verified']
    assert state['public_config']['online'] is False
    assert state['public_config']['search_authorized'] is False
    assert state['public_config']['free_only'] is True
    assert state['public_config']['max_cost_usd'] == 0
    assert SECRET not in json.dumps(state) and SEARCH_SECRET not in json.dumps(state)
    assert SECRET not in repr(service.get_service_runtime('local'))
    service.post_json.assert_not_called()


@pytest.mark.parametrize('confirmation', [None, False, 'true', 1])
def test_public_requires_real_search_key_and_strict_no_overage_confirmation(monkeypatch, confirmation):
    configured(monkeypatch, search_api_key=SEARCH_SECRET, search_no_overage_confirmed=confirmation)
    assert not service.get_service_status('public')['available']
    assert service.get_service_status('local')['available']


def test_success_retains_actual_upstream_model_without_fake_online(monkeypatch):
    adapter = model(monkeypatch, public_data_collection='allow')
    service.post_json.return_value = report_response()
    service.post_json.side_effect = None
    result = adapter.chat([{'role': 'user', 'content': '分析已授权数据摘要'}])
    assert result['actual_model'] == 'example/actual-free-model:free'
    assert result['online'] is False
    url, payload, key, timeout = service.post_json.call_args.args
    assert url == service.ENDPOINT and key == SECRET
    assert payload['model'] == 'openrouter/free'
    assert payload['provider']['max_price'] == dict(prompt=0, completion=0, request=0, image=0)
    assert payload['provider']['allow_fallbacks'] is False
    assert payload['provider']['data_collection'] == 'deny'
    assert payload['plugins'] == []
    assert payload['reasoning'] == {'effort': 'low', 'exclude': True}
    assert payload['response_format']['json_schema']['name'] == 'material_report'
    assert result['content'] == '明确标记的测试报告'  # Envelope never leaks into the user report.


def test_injection_cannot_enable_paid_fallback_web_plugin_or_native_claim(monkeypatch):
    adapter = model(monkeypatch)
    service.post_json.side_effect = None
    service.post_json.return_value = response('{"action":"finish","arguments":{}}')
    adapter.transport(service.ENDPOINT, {'model': service.MODEL,
        'messages': [{'role': 'user', 'content': 'test', 'name': 'injected'}],
        'models': ['paid/model'], 'plugins': [{'id': 'web'}], 'preset': 'paid',
        'provider': {'max_price': {'prompt': 999}}, 'tools': [{'type': 'web_search'}], 'max_tokens': 90000}, SECRET, 120)
    sent = service.post_json.call_args.args[1]
    assert 'models' not in sent and 'preset' not in sent and 'tools' not in sent
    assert sent['plugins'] == [] and sent['max_tokens'] == 3000
    result = adapter.decide([{'role': 'user', 'content': 'test'}], [])
    assert result['tool_mode'] == 'structured'


def test_model_or_destination_change_is_rejected_before_send(monkeypatch):
    adapter = model(monkeypatch)
    for url, name, key in [('https://attacker.example', service.MODEL, SECRET),
                            (service.ENDPOINT, 'paid/model', SECRET),
                            (service.ENDPOINT, service.MODEL, 'different-key')]:
        with pytest.raises(ServiceError):
            adapter.transport(url, {'model': name, 'messages': [{'role': 'user', 'content': 'x'}]}, key, 30)
    service.post_json.assert_not_called()


def test_revocation_and_rotation_stop_existing_adapter(monkeypatch):
    values = configured(monkeypatch)
    runtime = service.get_service_runtime('local')
    adapter, _ = service.make_research_services(runtime, 'visitor', 'request', 'local')
    values['model_api_key'] = 'new-unit-key'
    with pytest.raises(ServiceError) as error:
        adapter.chat([{'role': 'user', 'content': 'test'}])
    assert error.value.code == 'service_changed'
    service.post_json.assert_not_called()


def test_upstream_error_never_retries_or_releases_paid_fallback(monkeypatch):
    adapter = model(monkeypatch)
    service.post_json.side_effect = ServiceError('免费服务繁忙', code='rate_limit')
    with pytest.raises(ServiceError):
        adapter.chat([{'role': 'user', 'content': 'test'}])
    assert service.post_json.call_count == 1
    assert not service._GUARD.active
    assert service._GUARD.daily['all'] == 1


def test_nonzero_reported_cost_opens_process_circuit_breaker(monkeypatch):
    adapter = model(monkeypatch)
    service.post_json.side_effect = None
    service.post_json.return_value = response(cost=.0001)
    for _ in range(2):
        with pytest.raises(ServiceError) as error:
            adapter.chat([{'role': 'user', 'content': 'test'}])
        assert error.value.code == 'free_cost_anomaly'
    assert service.post_json.call_count == 1


def test_free_limit_caps_failed_calls_across_runtime_recreation(monkeypatch):
    configured(monkeypatch, global_daily_limit=1)
    service.post_json.side_effect = ServiceError('服务不可用')
    for request in ('one', 'two'):
        adapter, _ = service.make_research_services(service.get_service_runtime('local'), 'visitor', request, 'local')
        with pytest.raises(ServiceError):
            adapter.chat([{'role': 'user', 'content': 'test'}])
    assert service.post_json.call_count == 1


def test_search_hard_limited_separate_service_and_local_never_searches(monkeypatch):
    configured(monkeypatch, search_api_key=SEARCH_SECRET, search_no_overage_confirmed=True,
               public_data_collection='allow')
    runtime = service.get_service_runtime('public')
    assert runtime.available and runtime.config['online']
    _, search = service.make_research_services(runtime, 'visitor', 'request', 'public')
    service.post_json.side_effect = None
    service.post_json.return_value = {'results': [], 'usage': {'credits': 1}}
    for _ in range(3):
        assert search.search('公开企业财报')['results'] == []
    with pytest.raises(ServiceError) as error:
        search.search('公开企业财报')
    assert error.value.code == 'free_request_limit'
    assert service.post_json.call_count == 3
    url, payload, key, timeout = service.post_json.call_args.args
    assert url == 'https://api.tavily.com/search' and key == SEARCH_SECRET
    assert payload['search_depth'] == 'basic' and payload['auto_parameters'] is False
    assert 'include_answer' in payload and not payload['include_answer']


def test_runtime_cannot_be_pickled_and_bad_identifiers_rejected(monkeypatch):
    import pickle
    configured(monkeypatch)
    runtime = service.get_service_runtime('local')
    with pytest.raises(TypeError):
        pickle.dumps(runtime)
    with pytest.raises(ServiceError):
        service.make_research_services(runtime, '', 'request', 'local')
    with pytest.raises(ServiceError):
        service.make_research_services(runtime, 'visitor', 'request', 'public')


def test_cost_anomaly_makes_public_readiness_unavailable(monkeypatch):
    adapter = model(monkeypatch)
    service.post_json.side_effect = None
    service.post_json.return_value = response(cost=.2)
    with pytest.raises(ServiceError):
        adapter.chat([{'role': 'user', 'content': 'test'}])
    state = service.get_service_status('local')
    assert state['enabled'] and not state['available']
    assert not state['public_config']['authorized']
    assert '费用异常' in state['reason']


@pytest.mark.parametrize('messages', [
    [{'role': 'tool', 'content': 'unsupported tool message'}],
    [{'role': 'user', 'content': [{'type': 'image_url', 'image_url': {'url': 'https://example.com/image'}}]}],
    [{'role': 'user', 'content': 'x' * 100001}],
])
def test_invalid_or_unbounded_inputs_never_leave_backend(monkeypatch, messages):
    adapter = model(monkeypatch)
    with pytest.raises(ServiceError):
        adapter.chat(messages)
    service.post_json.assert_not_called()


def test_real_adapter_contract_reaches_local_workspace_report(monkeypatch):
    """Real integration code + simulated upstream response, not a live AI test."""
    from local_materials import parse_material
    from research_workspace import new_workspace_project, start_research, advance_research, workspace_report
    configured(monkeypatch)
    service.post_json.side_effect = None
    service.post_json.return_value = report_response('根据测试资料，收入高于成本；尚未核验外部信息。')
    material = parse_material('收入,成本\n100,60\n'.encode(), 'unit.csv')
    p = new_workspace_project('local', '分析测试资料', [material])
    assert start_research(p, consent=True)
    advance_research(p, 'visitor')
    assert p['run']['status'] == 'completed'
    assert p['run']['actual_models'] == ['example/actual-free-model:free']
    report = workspace_report(p)
    assert '收入高于成本' in report['markdown']
    assert 'unit.csv' in report['markdown']
    assert SECRET not in json.dumps(p, ensure_ascii=False, default=str)
    assert service.post_json.call_count == 1
    assert service.post_json.call_args.args[1]['provider']['data_collection'] == 'deny'


def test_real_adapter_contract_runs_search_read_and_report(monkeypatch):
    """Exercise live code paths but all external network results remain fixtures."""
    from research_workspace import new_workspace_project, start_research, advance_research, workspace_report
    configured(monkeypatch, search_api_key=SEARCH_SECRET, search_no_overage_confirmed=True)
    url = 'https://example.com/fixture'
    source_text = '测试文档指出需求偏弱。'
    actions = iter([
        {'action': 'plan', 'arguments': {'tasks': [{'id': 't1', 'question': '核对公开资料',
            'evidence': '原文', 'tools': ['search', 'read'], 'expected': '原文证据',
            'done_when': '已读原文', 'depends_on': []}]}},
        {'action': 'search', 'arguments': {'task_id': 't1', 'query': '测试企业经营资料'}},
        {'action': 'read', 'arguments': {'task_id': 't1', 'url': url, 'complete_task': True}},
        {'action': 'report', 'arguments': {'answer': '需要核对订单变化。',
            'claims': [{'text': source_text, 'kind': '事实', 'refs': ['S1']}],
            'actions': ['核对订单变化'], 'conditions': [], 'gaps': []}},
    ])

    def transport(endpoint, payload, key, timeout):
        if endpoint == service.ENDPOINT:
            action = next(actions)
            return response(json.dumps({'action': action['action'],
                'arguments_json': json.dumps(action['arguments'], ensure_ascii=False)}, ensure_ascii=False))
        assert endpoint == 'https://api.tavily.com/search'
        return {'results': [{'url': url, 'title': '明确的测试文档', 'content': source_text}], 'usage': {'credits': 1}}

    monkeypatch.setattr(service, 'post_json', Mock(side_effect=transport))
    monkeypatch.setattr('evidence.SourceReader.read', lambda self, link: {
        'id': 'S1', 'url': link, 'title': '明确的测试文档', 'text': source_text,
        'original_read': True, 'retrieved_at': 'test-date', 'content_hash': 'fixture-hash',
        'truncated': False, 'cached': False, 'pages': []})
    p = new_workspace_project('ai', '研究市场需求变化')
    assert start_research(p)
    for _ in range(10):
        advance_research(p, 'visitor')
        if p['run']['status'] != 'running':
            break
    assert p['run']['status'] == 'completed', p['run']
    assert p['run']['metrics']['model_calls'] == 4
    assert source_text in workspace_report(p)['markdown']
    assert p['run']['actual_models'] == ['example/actual-free-model:free']
    assert service.post_json.call_count == 5
    assert p['run']['config']['free_only'] is True


def test_local_context_preserves_actual_numbers_and_stays_below_transport_cap():
    from copy import deepcopy
    from local_materials import parse_material
    from research_workspace import new_workspace_project, _local_messages
    material = parse_material(('test-record\n' * 4000).encode(), 'long.txt')
    p = new_workspace_project('local', '分析资料', [material])
    p['chat'] = [{'role': 'user' if i % 2 else 'assistant', 'content': '过往对话' * 5000} for i in range(14)]
    p['financial'] = {'metrics': [{'id': f'actual-{i}', 'name': '净利润率', 'value': .2021,
        'unit': '比率', 'period': '2025', 'formula': '净利润 / 收入',
        'inputs': [{'record_id': 'r1', 'field': '净利润', 'value': 390000},
                   {'record_id': 'r1', 'field': '收入', 'value': 1930000}]} for i in range(300)],
        'data': 'FULL_DATA_MUST_NOT_BE_SENT'}
    p['scenario'] = {'confirmed': True, 'source': '用户预算条件' * 2000,
        'baseline': {'price': 299, 'volume': 10000, 'cost': 180, 'fixed': 600000},
        'current': {'price': 279, 'volume': 10000, 'cost': 180, 'fixed': 600000},
        'saved': ['HISTORICAL_SCENARIO_NOT_SENT' * 10000]}
    original = deepcopy(p)
    messages = _local_messages(p)
    serialized = json.dumps(messages, ensure_ascii=False)
    assert len(serialized) <= 90000
    assert len(messages) <= 10
    assert all(len(m['content']) <= 6000 for m in messages[2:])
    context = json.loads(messages[1]['content'].split('\n', 1)[1])
    assert context['financial_metrics'][0]['value'] == .2021
    assert context['financial_metrics'][0]['inputs'][0]['value'] == 390000
    assert context['financial_metrics_scope']['included'] <= 40
    assert context['financial_metrics_scope']['total'] == 300
    assert context['scenario']['current']['profit'] == 390000
    assert context['scenario']['current']['target_volume'] == 12021
    assert context['scenario']['baseline']['profit'] == 590000
    assert context['warnings'] and '截取' in serialized
    assert 'HISTORICAL_SCENARIO_NOT_SENT' not in serialized
    assert 'FULL_DATA_MUST_NOT_BE_SENT' not in serialized
    assert p == original


def test_invalid_or_unconfirmed_scenario_is_not_invented_for_ai():
    from local_materials import parse_material
    from research_workspace import new_workspace_project, _local_messages
    material = parse_material(b'plain text', 'unit.txt')
    p = new_workspace_project('local', '分析资料', [material])
    for scenario in ({'confirmed': False, 'current': {'price': 100}},
                     {'confirmed': True, 'current': {'price': 100}, 'baseline': {}}):
        p['scenario'] = scenario
        messages = _local_messages(p)
        context = json.loads(messages[1]['content'].split('\n', 1)[1])
        assert 'scenario' not in context
        assert any('经营' in w for w in context['warnings'])


def test_public_planning_uses_fixed_strict_contract_and_low_reasoning(monkeypatch):
    """Simulated response verifies request policy, not live model capability."""
    from providers import research_response_format
    configured(monkeypatch, search_api_key=SEARCH_SECRET, search_no_overage_confirmed=True)
    runtime = service.get_service_runtime('public')
    adapter, _ = service.make_research_services(runtime, 'visitor', 'request', 'public')
    arguments = {'tasks': [{'id': 't1', 'question': '读取实际来源'}]}
    service.post_json.side_effect = None
    service.post_json.return_value = response(json.dumps({
        'action': 'plan', 'arguments_json': json.dumps(arguments, ensure_ascii=False)}, ensure_ascii=False))
    service.post_json.return_value['id'] = 'gen-unit-only'
    result = adapter.decide([{'role': 'user', 'content': '测试规划'}], [])
    sent = service.post_json.call_args.args[1]
    assert result['action'] == 'plan' and result['arguments'] == arguments
    assert result['request_id'] == 'gen-unit-only'
    assert result['tool_mode'] == 'structured' and 'tools' not in sent
    assert sent['response_format'] == research_response_format()
    schema = sent['response_format']['json_schema']
    assert schema['strict'] is True and schema['schema']['additionalProperties'] is False
    assert set(schema['schema']['required']) == set(schema['schema']['properties'])
    assert sent['reasoning'] == {'effort': 'low', 'exclude': True}
    assert sent['max_tokens'] == 3000
    assert sent['provider'] == {'allow_fallbacks': False, 'require_parameters': True,
        'data_collection': 'deny', 'max_price': {'prompt': 0, 'completion': 0, 'request': 0, 'image': 0}}
    assert sent['plugins'] == [] and service.post_json.call_count == 1


def test_transport_reconstructs_reasoning_and_rejects_arbitrary_schema(monkeypatch):
    adapter = model(monkeypatch)
    service.post_json.side_effect = None
    service.post_json.return_value = response()
    payload = {'model': service.MODEL, 'messages': [{'role': 'user', 'content': 'fixture'}],
               'reasoning': {'effort': 'high', 'max_tokens': 90000}, 'max_tokens': 90000}
    adapter.transport(service.ENDPOINT, payload, SECRET, 120)
    assert service.post_json.call_args.args[1]['reasoning'] == {'effort': 'low', 'exclude': True}
    payload['response_format'] = {'type': 'json_schema', 'json_schema': {'schema': {'type': 'string'}}}
    with pytest.raises(ServiceError) as error:
        adapter.transport(service.ENDPOINT, payload, SECRET, 120)
    assert error.value.code == 'request_invalid' and service.post_json.call_count == 1


def test_cost_fuse_preserves_safe_actual_response_diagnostics(monkeypatch):
    adapter = model(monkeypatch)
    service.post_json.side_effect = None
    data = response(cost=.0001)
    data['id'] = 'gen-fuse-unit'
    service.post_json.return_value = data
    with pytest.raises(ServiceError) as error:
        adapter.chat([{'role': 'user', 'content': 'fixture'}])
    assert error.value.code == 'free_cost_anomaly'
    assert error.value.diagnostics['actual_model'] == data['model']
    assert error.value.diagnostics['request_id'] == data['id']
    assert error.value.diagnostics['usage']['cost'] == .0001
    assert service.post_json.call_count == 1 and service._GUARD.is_blocked()


def test_local_report_uses_compatible_strict_schema_without_weakening_policy(monkeypatch):
    from providers import report_response_format
    adapter = model(monkeypatch, public_data_collection='allow')
    service.post_json.side_effect = None
    expected = '## 数据结论\n收入合计 300，成本合计 160。\n仅依据 unit.csv，未联网核验。'
    service.post_json.return_value = report_response(expected)
    result = adapter.chat([{'role': 'user', 'content': '分析已授权测试CSV'}])
    sent = service.post_json.call_args.args[1]
    assert result['content'] == expected and result['online'] is False
    assert sent['response_format'] == report_response_format()
    schema = sent['response_format']['json_schema']
    assert schema['strict'] is True and schema['schema']['additionalProperties'] is False
    assert schema['schema']['required'] == ['report']
    assert sent['max_tokens'] == 3000 and sent['reasoning'] == {'effort': 'low', 'exclude': True}
    assert sent['provider'] == {'allow_fallbacks': False, 'require_parameters': True,
        'data_collection': 'deny', 'max_price': {'prompt': 0, 'completion': 0, 'request': 0, 'image': 0}}
    assert sent['plugins'] == [] and 'tools' not in sent and 'models' not in sent
    assert service.post_json.call_count == 1


def test_local_truncated_model_response_never_becomes_a_report_or_retries(monkeypatch):
    """Reproduces the observed length finish with fixture metadata, never live AI."""
    from local_materials import parse_material
    from research_workspace import new_workspace_project, start_research, advance_research
    configured(monkeypatch)
    data = report_response('此测试正文即使结构完整，也不能忽略 length 截断状态。')
    data['model'] = 'example/mandatory-thinking-model:free'
    data['id'] = 'gen-unit-local-truncated'
    data['choices'][0]['finish_reason'] = 'length'
    data['usage'].pop('cost')
    service.post_json.side_effect = None
    service.post_json.return_value = data
    p = new_workspace_project('local', '分析测试资料', [parse_material(b'income,cost\n120,70\n180,90\n', 'unit.csv')])
    assert start_research(p, consent=True)
    advance_research(p, 'visitor')
    assert p['run']['status'] == 'failed' and not p['run']['report']
    assert p['run']['error_code'] == 'output_truncated'
    assert p['run']['actual_models'] == ['example/mandatory-thinking-model:free']
    assert service.post_json.call_count == 1
    assert not any(m['role'] == 'assistant' for m in p['chat'])


def test_local_rate_limit_is_failure_without_fabricated_report(monkeypatch):
    adapter = model(monkeypatch)
    service.post_json.side_effect = ServiceError('服务请求频率受限', code='rate_limited', http_status=429)
    with pytest.raises(ServiceError) as error:
        adapter.chat([{'role': 'user', 'content': '分析已授权资料'}])
    assert error.value.code == 'rate_limited' and error.value.http_status == 429
    assert error.value.diagnostics == {'actual_model': None, 'request_id': None, 'usage': {},
        'routing': {'attempts': [{'requested_model': service.MODEL, 'outcome': 'rate_limited',
                                  'http_status': 429}], 'switches': 0}}
    assert service.post_json.call_count == 1


def test_public_transport_cannot_switch_to_local_report_schema(monkeypatch):
    from providers import report_response_format
    configured(monkeypatch, search_api_key=SEARCH_SECRET, search_no_overage_confirmed=True)
    runtime = service.get_service_runtime('public')
    adapter, _ = service.make_research_services(runtime, 'v', 'r', 'public')
    with pytest.raises(ServiceError) as error:
        adapter.transport(service.ENDPOINT, {'model': service.MODEL,
            'messages': [{'role': 'user', 'content': 'fixture'}],
            'response_format': report_response_format()}, SECRET, 30)
    assert error.value.code == 'request_invalid'
    service.post_json.assert_not_called()
