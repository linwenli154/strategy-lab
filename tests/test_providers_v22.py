"""Adapter contract/security unit tests. All API responses are simulated here.

These tests never establish real provider access, billing, model quality, or live
tool availability. Opt-in real verification lives in scripts/verify_live.py.
"""
import io
import json
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from providers import (ModelAdapter, SafeRedirect, ServiceError, TavilySearch,
                       make_model, parse_action, resolve_model_endpoint, safe_request)


SECRET = "unit-only-secret-never-live"
TOOLS = [{"type": "function", "function": {"name": "connection_probe",
          "parameters": {"type": "object", "properties": {"ok": {"type": "boolean"}}}}}]


def response(content="OK", *, model="actual/model", **extra):
    message = {"content": content, "reasoning_content": "PRIVATE_PROVIDER_REASONING"}
    message.update(extra)
    return {"model": model, "choices": [{"message": message, "finish_reason": "stop"}],
            "usage": {"total_tokens": 9, "prompt_tokens": 4, "completion_tokens": 5}}


@pytest.mark.parametrize("provider,model,endpoint,region,expected", [
    ("通义千问", "qwen3.7-plus", "https://llm-work.cn-beijing.maas.aliyuncs.com", "cn-beijing",
     "https://llm-work.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/chat/completions"),
    ("通义千问", "qwen3.8-flash", "https://llm-work.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1", "ap-southeast-1",
     "https://llm-work.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1/chat/completions"),
    ("通义千问", "qwen3.7-plus", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1/chat/completions", "ap-southeast-1",
     "https://dashscope-intl.aliyuncs.com/compatible-mode/v1/chat/completions"),
    ("豆包", "doubao-seed-2-1-pro-260915", "", "", "https://ark.cn-beijing.volces.com/api/v3/chat/completions"),
    ("豆包", "ep-account-endpoint", "https://ark.cn-beijing.volces.com/api/v3", "", "https://ark.cn-beijing.volces.com/api/v3/chat/completions"),
    ("Kimi", "kimi-k3.1-pro", "", "", "https://api.moonshot.cn/v1/chat/completions"),
    ("DeepSeek", "deepseek-flash", "https://api.deepseek.com/v1", "", "https://api.deepseek.com/v1/chat/completions"),
    ("OpenRouter", "openrouter/free", "https://openrouter.ai/api/v1", "", "https://openrouter.ai/api/v1/chat/completions"),
])
def test_real_adapter_contract_without_network(provider, model, endpoint, region, expected):
    transport = Mock(return_value=response())
    adapter = ModelAdapter(provider, model, SECRET, endpoint=endpoint, region=region, transport=transport)
    result = adapter.chat([{"role": "user", "content": "example"}])
    url, payload, key, timeout = transport.call_args.args
    assert url == expected and payload["model"] == model and key == SECRET
    assert result["model"] == model and result["actual_model"] == "actual/model"
    assert result["online"] is False
    assert SECRET not in json.dumps(result) and "PRIVATE_PROVIDER_REASONING" not in json.dumps(result)
    assert transport.call_count == 1


@pytest.mark.parametrize("provider,endpoint,region", [
    ("DeepSeek", "https://openrouter.ai/api/v1/chat/completions", ""),
    ("OpenRouter", "https://api.deepseek.com/chat/completions", ""),
    ("Kimi", "https://api.moonshot.ai/v1/chat/completions", ""),
    ("豆包", "https://ark.cn-beijing.volces.com.attacker.example/api/v3/chat/completions", ""),
    ("豆包", "https://ark.cn-beijing.volces.com/api/coding/v3/chat/completions", ""),
    ("通义千问", "https://dashscope.aliyuncs.com.attacker.example/compatible-mode/v1/chat/completions", ""),
    ("通义千问", "https://llm-x.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/chat/completions", "ap-southeast-1"),
    ("通义千问", "https://llm-x.not-a-region.maas.aliyuncs.com/compatible-mode/v1/chat/completions", ""),
    ("通义千问", "https://maas.aliyuncs.com/compatible-mode/v1/chat/completions", ""),
    ("通义千问", "https://llm-x.cn-beijing.maas.aliyuncs.com/api/v1/models", ""),
    ("DeepSeek", "https://api.deepseek.com/chat/completions?key=hidden", ""),
    ("DeepSeek", "https://api.deepseek.com/chat/completions#fragment", ""),
    ("DeepSeek", "https://user:pass@api.deepseek.com/chat/completions", ""),
    ("Kimi", "https://api.moonshot.cn:8080/v1/chat/completions", ""),
    ("兼容 API", "https://127.0.0.1/v1/chat/completions", ""),
])
def test_provider_region_and_credential_origin_never_cross(provider, endpoint, region):
    transport = Mock()
    with pytest.raises(ServiceError):
        ModelAdapter(provider, "model", SECRET, endpoint=endpoint, region=region, transport=transport)
    transport.assert_not_called()


@pytest.mark.parametrize("region", ["cn-beijing", "ap-southeast-1", "cn-hongkong", "us-east-1", "eu-central-1", "ap-northeast-1"])
def test_supported_qwen_workspace_regions(region):
    endpoint = f"https://llm-test.{region}.maas.aliyuncs.com/compatible-mode/v1/chat/completions"
    assert resolve_model_endpoint("通义千问", endpoint, region) == endpoint


def test_custom_provider_preserves_safe_version_query_compatibility():
    endpoint = "https://example.com/deployments/my-model/chat/completions?api-version=2026-01-01"
    assert resolve_model_endpoint("兼容 API", endpoint) == endpoint
    with pytest.raises(ServiceError):
        resolve_model_endpoint("兼容 API", endpoint + "&api_key=SECRET")


def test_make_model_preserves_configured_region_and_full_endpoint():
    config = {"provider": "通义千问", "model": "qwen3.7-plus", "region": "cn-hongkong",
              "endpoint": "https://llm-test.cn-hongkong.maas.aliyuncs.com/compatible-mode/v1/chat/completions"}
    adapter = make_model(config, SECRET)
    assert adapter.endpoint == config["endpoint"]
    with pytest.raises(ServiceError) as error:
        make_model(dict(config, region="cn-beijing"), SECRET)
    assert error.value.code == "region_mismatch"


def test_kimi_reasoning_configuration_is_explicit_and_never_raises_token_budget():
    model = make_model({"provider": "Kimi", "model": "kimi-k3.1-pro",
                        "max_tokens": 256, "reasoning_effort": "high"}, SECRET)
    model.transport = Mock(return_value=response())
    model.chat([])
    payload = model.transport.call_args.args[1]
    assert payload["reasoning_effort"] == "high" and payload["max_completion_tokens"] == 256
    with pytest.raises(ServiceError):
        make_model({"provider": "Kimi", "model": "kimi-k3.1-pro", "reasoning_effort": "none"}, SECRET)


@pytest.mark.parametrize("provider,model", [("通义千问", "qwen3.7-plus"), ("豆包", "doubao-seed-2-1-pro-260915"), ("Kimi", "kimi-k3.1-pro")])
def test_provider_specific_payloads(provider, model):
    transport = Mock(return_value=response(tool_calls=[{"function": {"name": "connection_probe", "arguments": '{"ok":true}'}}]))
    adapter = ModelAdapter(provider, model, SECRET, max_tokens=2048, transport=transport)
    result = adapter.decide([], TOOLS)
    payload = transport.call_args.args[1]
    assert result["tool_mode"] == "native" and result["arguments"] == {"ok": True}
    assert payload["tool_choice"] == "auto"
    if provider == "Kimi":
        assert payload["max_completion_tokens"] == 2048 and payload["reasoning_effort"] == "low"
        assert not {"thinking", "max_tokens", "enable_thinking", "temperature"} & payload.keys()
    elif provider == "通义千问":
        assert payload["enable_thinking"] is False and "thinking" not in payload
        assert payload["parallel_tool_calls"] is False
    else:
        assert payload["thinking"] == {"type": "disabled"}
        assert payload["parallel_tool_calls"] is False


def test_opaque_ark_endpoint_does_not_infer_thinking_capability():
    transport = Mock(return_value=response())
    ModelAdapter("豆包", "ep-only-account-knows-model", SECRET, transport=transport).chat([])
    assert "thinking" not in transport.call_args.args[1]


def test_json_fallback_is_never_labelled_native_and_uses_actual_routed_model():
    transport = Mock(return_value=response('{"action":"connection_probe","arguments":{"ok":true}}', model="vendor/routed-free"))
    adapter = ModelAdapter("OpenRouter", "openrouter/free", SECRET, native_tools=True, transport=transport)
    result = adapter.decide([], TOOLS)
    assert result["tool_mode"] == "structured"
    assert result["model"] == "openrouter/free" and result["actual_model"] == "vendor/routed-free"
    assert transport.call_count == 1  # no hidden retry or cross-provider fallback


@pytest.mark.parametrize("content", [None, "", "  ", [], {}])
def test_connection_rejects_empty_or_reasoning_only_answers(content):
    adapter = ModelAdapter("Kimi", "kimi-k3.1-pro", SECRET, transport=Mock(return_value=response(content)))
    with pytest.raises(ServiceError) as error:
        adapter.test_connection()
    assert error.value.code == "empty_response"


def test_connection_uses_bounded_thinking_budget_and_does_not_claim_tools():
    transport = Mock(return_value=response())
    adapter = ModelAdapter("Kimi", "kimi-k3.1-pro", SECRET, transport=transport)
    result = adapter.test_connection()
    assert transport.call_args.args[1]["max_completion_tokens"] == 2048
    assert "tools" not in transport.call_args.args[1]
    assert result["status"] == "已验证" and "不代表所有工具" in result["note"]
    assert "tool_mode" not in result and "PRIVATE_PROVIDER_REASONING" not in json.dumps(result)


def test_truncated_reasoning_never_claims_connection_or_retries():
    data = response(""); data["choices"][0]["finish_reason"] = "length"
    transport = Mock(return_value=data)
    adapter = ModelAdapter("Kimi", "kimi-k3.1-pro", SECRET, max_tokens=128, transport=transport)
    with pytest.raises(ServiceError) as error:
        adapter.test_connection()
    assert error.value.code == "output_truncated"
    assert transport.call_args.args[1]["max_completion_tokens"] == 128
    assert transport.call_count == 1
    assert error.value.diagnostics['actual_model'] == 'actual/model'
    assert error.value.diagnostics['usage']['total_tokens'] == 9
    assert 'cost' not in error.value.diagnostics['usage']


@pytest.mark.parametrize("data", [None, {}, {"choices": []}, {"choices": [{"message": []}]}])
def test_malformed_model_responses_are_safe_errors(data):
    with pytest.raises(ServiceError):
        ModelAdapter("DeepSeek", "deepseek-flash", SECRET, transport=Mock(return_value=data)).chat([])


def test_safe_metadata_excludes_reasoning_untrusted_usage_and_secret_echo():
    data = response(model=SECRET)
    data["usage"] = {"cost": float("nan"), "prompt_tokens": 10**500, "total_tokens": 9,
                     "completion_tokens": True, "secret": SECRET}
    result = ModelAdapter("DeepSeek", "deepseek-flash", SECRET, transport=Mock(return_value=data)).chat([])
    assert result["actual_model"] is None and result["usage"] == {"total_tokens": 9}
    assert SECRET not in json.dumps(result) and "PRIVATE_PROVIDER_REASONING" not in json.dumps(result)


@pytest.mark.parametrize("status,upstream_code,expected", [
    (400, "BadRequest", "request_invalid"), (401, "InvalidKey", "authentication_failed"),
    (402, "", "quota_exhausted"), (403, "AllocationQuota.FreeTierOnly", "free_quota_exhausted"),
    (403, "Arrearage", "quota_exhausted"), (403, "AccessDenied", "access_denied"),
    (404, "ModelNotFound", "model_unavailable"), (429, "RateLimit", "rate_limited"),
    (503, "InternalError", "upstream_unavailable"),
])
def test_http_errors_classify_without_returning_upstream_secret(status, upstream_code, expected):
    raw = json.dumps({"error": {"code": upstream_code, "message": SECRET}, "key": SECRET}).encode()
    failure = urllib.error.HTTPError("https://api.deepseek.com/chat/completions", status, SECRET, {}, io.BytesIO(raw))
    opener = Mock(); opener.open.side_effect = failure
    with patch("providers.public_url"), patch("providers.urllib.request.build_opener", return_value=opener):
        with pytest.raises(ServiceError) as error:
            safe_request("https://api.deepseek.com/chat/completions", headers={"Authorization": "Bearer " + SECRET})
    assert error.value.code == expected and error.value.http_status == status
    assert SECRET not in str(error.value)


def test_credentialled_redirect_remains_blocked():
    request = urllib.request.Request("https://api.deepseek.com/chat/completions", headers={"Authorization": "Bearer " + SECRET})
    with patch("providers.public_url"):
        with pytest.raises(ServiceError):
            SafeRedirect().redirect_request(request, None, 302, "Found", {}, "https://openrouter.ai/api/v1/chat/completions")


def test_private_dns_still_blocked_before_network():
    with patch("providers.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("10.0.0.1", 443))]), patch("providers.urllib.request.build_opener") as opener:
        with pytest.raises(ServiceError):
            safe_request("https://example.com/v1/chat/completions")
    opener.assert_not_called()


@pytest.mark.parametrize("data", [{}, {"error": {"message": SECRET}}, {"results": None}, {"results": {}}, []])
def test_tavily_missing_result_contract_is_not_success(data):
    with pytest.raises(ServiceError) as error:
        TavilySearch(SECRET, transport=Mock(return_value=data)).search("test")
    assert error.value.code == "search_response_invalid" and SECRET not in str(error.value)


def test_tavily_only_returns_public_sources_and_safe_usage():
    data = {"results": [None, {"url": "http://example.com"}, {"url": "https://127.0.0.1"},
                        {"url": "https://example.com/report", "title": "Report", "content": "snippet"}],
            "usage": {"credits": 1, "secret": SECRET}}
    transport = Mock(return_value=data)
    result = TavilySearch(SECRET, transport=transport).search("test", max_results=1)
    assert len(result["results"]) == 1 and not result["results"][0]["original_read"]
    assert result["usage"] == {"credits": 1} and SECRET not in json.dumps(result)
    assert transport.call_args.args[1]["search_depth"] == "basic"


def test_live_script_has_new_providers_and_requires_explicit_authorization():
    script = Path(__file__).resolve().parents[1] / "scripts" / "verify_live.py"
    result = subprocess.run([sys.executable, str(script), "--provider", "Kimi", "--model", "kimi-k3.1-pro"],
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 2 and "未发出请求" in result.stderr


@pytest.mark.parametrize('arguments', ['[]', 'null', 'true', 'not json', 1])
def test_strict_envelope_rejects_non_object_tool_arguments(arguments):
    with pytest.raises(ServiceError):
        parse_action(json.dumps({'action': 'search', 'arguments_json': arguments}))


def test_strict_envelope_preserves_numbers_and_rejects_extra_fields():
    arguments = {'record_ids': ['F1', 'F2'], 'percentage_points': 1.25, 'quote': '实际资料原文'}
    envelope = {'action': 'calculate', 'arguments_json': json.dumps(arguments, ensure_ascii=False)}
    assert parse_action(json.dumps(envelope, ensure_ascii=False)) == {'action': 'calculate', 'arguments': arguments}
    with pytest.raises(ServiceError):
        parse_action(json.dumps(dict(envelope, unexpected='not allowed')))


def test_invalid_action_keeps_real_response_metadata_but_no_content_or_reasoning():
    data = response('not valid JSON; ' + SECRET)
    data['id'] = 'gen-response-unit'
    transport = Mock(return_value=data)
    adapter = ModelAdapter('OpenRouter', 'openrouter/free', SECRET, native_tools=False,
                           structured_research=True, transport=transport)
    with pytest.raises(ServiceError) as error:
        adapter.decide([{'role': 'user', 'content': 'test'}], [])
    assert error.value.diagnostics == {'actual_model': 'actual/model',
        'request_id': 'gen-response-unit', 'usage': data['usage']}
    assert SECRET not in str(error.value) + json.dumps(error.value.diagnostics)
    assert 'PRIVATE_PROVIDER_REASONING' not in json.dumps(error.value.diagnostics)
    assert 'cost' not in error.value.diagnostics['usage']
    assert transport.call_count == 1


def test_truncated_response_cannot_echo_key_through_metadata():
    data = response('', model=SECRET)
    data['id'] = SECRET
    data['choices'][0]['finish_reason'] = 'length'
    data['usage']['cost'] = float('nan')
    with pytest.raises(ServiceError) as error:
        ModelAdapter('OpenRouter', 'openrouter/free', SECRET,
            transport=Mock(return_value=data)).chat([])
    assert error.value.code == 'output_truncated'
    assert error.value.diagnostics['actual_model'] is None
    assert error.value.diagnostics['request_id'] is None
    assert 'cost' not in error.value.diagnostics['usage']
    assert SECRET not in json.dumps(error.value.diagnostics)


def test_http_error_diagnostics_do_not_invent_response_or_zero_cost():
    failure = ServiceError('无效密钥', code='authentication_failed', http_status=401)
    with pytest.raises(ServiceError) as error:
        ModelAdapter('OpenRouter', 'openrouter/free', SECRET,
                     transport=Mock(side_effect=failure)).chat([])
    assert error.value.code == 'authentication_failed' and error.value.http_status == 401
    assert error.value.diagnostics == {'actual_model': None, 'request_id': None, 'usage': {}}


@pytest.mark.parametrize('content', ['plain unstructured report', '[]', '{}',
    '{"report":17}', '{"report":"", "extra":"unexpected"}', '{"report":""}'])
def test_structured_local_report_rejects_bad_envelope_without_fallback(content):
    data = response(content)
    data['id'] = 'gen-unit-bad-report'
    transport = Mock(return_value=data)
    adapter = ModelAdapter('OpenRouter', 'openrouter/free', SECRET,
                           structured_report=True, transport=transport)
    with pytest.raises(ServiceError) as error:
        adapter.chat([{'role': 'user', 'content': 'test'}])
    assert error.value.code in {'report_invalid', 'empty_response'}
    assert error.value.diagnostics['request_id'] == 'gen-unit-bad-report'
    assert error.value.diagnostics['actual_model'] == 'actual/model'
    assert 'cost' not in error.value.diagnostics['usage']
    assert transport.call_count == 1


def test_legacy_chat_keeps_plain_text_and_original_request_contract():
    transport = Mock(return_value=response('原有普通文字回答'))
    adapter = ModelAdapter('OpenRouter', 'openrouter/free', SECRET, transport=transport)
    messages = [{'role': 'user', 'content': 'test'}]
    answer = adapter.chat(messages)
    assert answer['content'] == '原有普通文字回答'
    payload = transport.call_args.args[1]
    assert payload['messages'] == messages and 'response_format' not in payload



def test_free_routing_diagnostics_survive_success_and_parse_failure_without_secrets():
    attempts = [{'requested_model': 'unit/a:free', 'outcome': 'rate_limited', 'http_status': 429,
                 'raw': SECRET},
                {'requested_model': 'unit/b:free', 'outcome': 'response', 'request_id': 'gen-test-b'}]
    data = response(json.dumps({'report': '仅为离线测试正文'}))
    data['_routing'] = {'attempts': attempts, 'switches': 999, 'secret': SECRET}
    adapter = ModelAdapter('OpenRouter', 'openrouter/free', SECRET, transport=Mock(return_value=data),
                           structured_report=True)
    result = adapter.chat([{'role': 'user', 'content': '测试'}])
    assert len(result['routing']['attempts']) == 2
    assert result['routing']['switches'] == 1
    assert SECRET not in json.dumps(result)
    data['choices'][0]['finish_reason'] = 'length'
    with pytest.raises(ServiceError) as error:
        adapter.chat([{'role': 'user', 'content': '测试'}])
    assert error.value.diagnostics['routing'] == result['routing']


def test_free_routing_error_preserves_attempts_and_redacts_identifiers():
    error = ServiceError('请求受限', code='rate_limited', diagnostics={
        'routing': {'attempts': [{'requested_model': 'unit/a:free', 'outcome': 'rate_limited'},
                                 {'requested_model': SECRET, 'outcome': 'rate_limited'}]}})
    adapter = ModelAdapter('OpenRouter', 'openrouter/free', SECRET, transport=Mock(side_effect=error))
    with pytest.raises(ServiceError) as caught:
        adapter.chat([{'role': 'user', 'content': '测试'}])
    assert len(caught.value.diagnostics['routing']['attempts']) == 1
    assert SECRET not in json.dumps(caught.value.diagnostics)


@pytest.mark.parametrize('source', ['openrouter_free_tier_per_minute', 'openrouter_free_tier_daily',
                                    'openrouter_free_tier_per_day'])
def test_shared_free_limit_is_not_mislabeled_as_one_model_limit(source):
    from providers import _service_http_error
    body = json.dumps({'error': {'code': 429, 'message': SECRET,
                                'metadata': {'limit_source': source, 'raw': SECRET}}}).encode()
    error = _service_http_error(429, body)
    assert error.code == 'platform_rate_limited'
    assert error.diagnostics['limit_source'] == source
    assert SECRET not in str(error) + json.dumps(error.diagnostics)


def test_provider_capacity_remains_eligible_for_bounded_model_switch():
    from providers import _service_http_error
    body = json.dumps({'error': {'code': 429, 'metadata': {
        'limit_source': 'upstream_provider_shared_pool'}}}).encode()
    error = _service_http_error(429, body)
    assert error.code == 'rate_limited'
    assert error.diagnostics['limit_source'] == 'upstream_provider_shared_pool'


@pytest.mark.parametrize('content', [
    '{"action":"search","arguments":{}}',
    '{"action":"search","arguments_json":"{}","extra":"ignored?"}',
    '{"action":"execute_code","arguments_json":"{}"}',
    '{"action":"search","arguments_json":{}}',
    '{"action":"search","arguments_json":"[]"}',
    '```json\n{"action":"search","arguments_json":"{}"}\n```',
])
def test_json_mode_planning_still_requires_exact_registered_action_envelope(content):
    adapter=ModelAdapter('OpenRouter','openrouter/free',SECRET,structured_research=True,
                         native_tools=False,transport=Mock(return_value=response(content)))
    with pytest.raises(ServiceError) as error:
        adapter.decide([{'role':'user','content':'仅为离线结构测试'}],[])
    assert error.value.code=='action_invalid'


def test_all_five_physical_attempts_are_retained_in_safe_routing_diagnostics():
    from providers import response_diagnostics
    data=response('OK')
    data['_routing']={'attempts':[{'requested_model':f'unit/model-{i}:free','outcome':'rate_limited'}
                                 for i in range(5)],'switches':4}
    safe=response_diagnostics(data,SECRET)
    assert len(safe['routing']['attempts'])==5 and safe['routing']['switches']==4
