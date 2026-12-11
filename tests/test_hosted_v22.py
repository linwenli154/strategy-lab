"""Hosted safeguards. Actual Lua runs on fakeredis/Lupa, not a live paid service.

Test-only dependencies: python -m pip install 'fakeredis[lua]>=2.23,<3'
These tests never assert that any real model, search or Redis account is verified.
"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime
import json
import sys
from types import SimpleNamespace
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

import hosted
from hosted import HostedUnavailable, GlobalBudget, HostedRuntime, RedisRest


def configured(**changes):
    return hosted._config({
        'enabled': True, 'owner_authorized': True, 'provider_hard_limit_confirmed': True,
        'redis_noeviction_confirmed': True, 'provider': 'DeepSeek', 'model': 'mock-model',
        'model_api_key': 'mock-model-secret-not-a-real-key',
        'search_api_key': 'mock-search-secret-not-a-real-key',
        'redis_rest_url': 'https://budget.example.com', 'redis_rest_token': 'mock-redis-secret',
        'signing_key': 'mock-signing-secret-'+'x'*40,
        **changes,
    })


class LuaBackend:
    """Use actual Redis Lua text, executed by the fake server's Lua interpreter."""
    def __init__(self):
        fakeredis = pytest.importorskip('fakeredis', reason='Install fakeredis[lua] for atomic-budget simulations')
        self.client = fakeredis.FakeRedis(decode_responses=True)

    def command(self, *args):
        return self.client.execute_command(*args)


def ready(**changes):
    cfg = configured(**changes)
    backend = LuaBackend()
    budget = GlobalBudget(cfg, backend)
    ledger = budget.initialize_for_owner()
    # Unit-test signing deliberately uses a mock config; it is not an actual validation claim.
    cfg['verification_record'] = hosted._sign_record(cfg, ledger)
    return cfg, backend, hosted.get_hosted_runtime(cfg, backend=backend)


def counters(runtime):
    day = datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%d')
    return runtime.budget.backend.command('HGETALL', runtime.budget.prefix+'day:'+day)


def response(content='OK'):
    return {'choices':[{'message':{'content': content},'finish_reason':'stop'}], 'usage':{'total_tokens':4}}


def test_unconfigured_and_false_flags_fail_closed_without_network(monkeypatch):
    monkeypatch.setenv('STRATEGY_HOSTED_CONFIG', '{}')
    backend = Mock()
    assert hosted.hosted_status(backend=backend)['available'] is False
    backend.command.assert_not_called()
    for field in ('enabled','owner_authorized','provider_hard_limit_confirmed','redis_noeviction_confirmed'):
        assert not hosted.hosted_status(configured(**{field: False}), backend=backend)['available']
    backend.command.assert_not_called()


def test_only_explicit_hosted_namespace_is_read(monkeypatch):
    class Secrets:
        def __getitem__(self, key):
            assert key == 'STRATEGY_HOSTED'
            return {'enabled': False}
    monkeypatch.delenv('STRATEGY_HOSTED_CONFIG', raising=False)
    monkeypatch.setenv('OPENAI_API_KEY', 'unrelated-secret-must-not-be-read')
    monkeypatch.setitem(sys.modules, 'streamlit', SimpleNamespace(secrets=Secrets()))
    assert hosted._read_config() == {'enabled': False}
    monkeypatch.setenv('STRATEGY_HOSTED_CONFIG', '{invalid')
    assert not hosted.hosted_status()['available']


@pytest.mark.parametrize('bad', ['true', 1, None])
def test_enabled_requires_real_boolean(bad):
    assert not hosted.hosted_status({'enabled': bad})['available']


def test_boolean_verification_or_tampered_receipt_never_opens_hosted():
    cfg = configured()
    cfg['verified'] = True
    backend = Mock()
    assert not hosted.hosted_status(cfg, backend=backend)['available']
    backend.command.assert_not_called()
    cfg, backend, runtime = ready()
    cfg['verification_record'] += 'tampered'
    assert not hosted.hosted_status(cfg, backend=backend)['available']


@pytest.mark.parametrize('change', [
    {'model':'different-model'}, {'model_api_key':'replacement'}, {'search_api_key':'replacement'},
    {'redis_rest_token':'replacement'}, {'daily_request_limit':90}, {'max_tokens':1000},
    {'max_input_bytes':10000}, {'native_tools': True},
])
def test_configuration_change_invalidates_real_validation_receipt(change):
    cfg, backend, runtime = ready()
    cfg.update(change)
    assert not hosted.hosted_status(cfg, backend=backend)['available']


def test_expired_record_and_lost_ledger_fail_closed():
    cfg, backend, runtime = ready()
    expired = hosted._sign_record(cfg, runtime.budget.ledger, now=0)
    cfg['verification_record'] = expired
    assert not hosted.hosted_status(cfg, backend=backend)['available']
    cfg['verification_record'] = hosted._sign_record(cfg, runtime.budget.ledger)
    backend.command('DEL', runtime.budget.prefix+'ledger')
    assert not hosted.hosted_status(cfg, backend=backend)['available']
    with pytest.raises(HostedUnavailable):
        runtime.budget.reserve('visitor', 'new-request', 'model')


def test_runtime_repr_status_and_public_config_never_include_credentials():
    cfg, backend, runtime = ready()
    public = json.dumps({'status':hosted.hosted_status(cfg,backend=backend), 'config':runtime.config,
                         'runtime':repr(runtime), 'redis':repr(RedisRest('https://example.com','private-redis-key'))})
    for field in hosted.SECRETS:
        assert cfg[field] not in public
    assert runtime.config['estimated_request_usd'] == max(cfg['model_reserve_usd'],cfg['search_reserve_usd'])
    assert runtime.config['max_cost_usd'] <= cfg['daily_budget_usd']


def test_redis_rest_transport_is_structured_and_failures_are_sanitized():
    transport = Mock(return_value=(b'{"result":"PONG"}',{},'https://example.com'))
    backend = RedisRest('https://example.com','mock-token',transport=transport)
    assert backend.command('PING') == 'PONG'
    assert json.loads(transport.call_args.kwargs['data']) == ['PING']
    transport.return_value = (b'{"error":"private-token-secret"}',{},'https://example.com')
    with pytest.raises(HostedUnavailable) as error:
        backend.command('PING')
    assert 'private-token-secret' not in str(error.value)


def test_actual_lua_reservation_is_atomic_under_simulated_concurrent_clients():
    cfg, backend, runtime = ready(daily_request_limit=7, monthly_request_limit=7,
                                 daily_budget_usd=.7, monthly_budget_usd=.7, max_concurrent_requests=100)
    def attempt(i):
        try:
            return runtime.budget.reserve('visitor-'+str(i), 'request-'+str(i), 'model')
        except HostedUnavailable:
            return None
    with ThreadPoolExecutor(max_workers=20) as pool:
        accepted = [x for x in pool.map(attempt, range(70)) if x]
    assert len(accepted) == 7
    assert counters(runtime) == {'requests':'7','cost':'700000'}
    status = hosted.hosted_status(cfg, backend=backend)
    assert status['available'] is False and status['status'] == '体验额度已用完'
    assert status['remaining']['remaining_requests_today'] == 0
    assert status['remaining']['remaining_reserved_usd_month'] == 0


def test_daily_and_monthly_cost_request_caps_are_separate():
    for limits in ({'daily_request_limit':1}, {'monthly_request_limit':1},
                   {'daily_budget_usd':.1}, {'monthly_budget_usd':.1}):
        cfg, backend, runtime = ready(**limits)
        lease = runtime.budget.reserve('a', 'one', 'model'); runtime.budget.release(lease)
        with pytest.raises(HostedUnavailable): runtime.budget.reserve('b','two','model')
        assert counters(runtime) == {'requests':'1','cost':'100000'}


def test_same_request_is_not_charged_or_sent_again_after_release():
    cfg, backend, runtime = ready()
    downstream = Mock(return_value=response())
    hosted.guarded_model(runtime,'v','stable-node',transport=downstream).chat([{'role':'user','content':'hello'}])
    with pytest.raises(HostedUnavailable, match='已经受理'):
        hosted.guarded_model(runtime,'v','stable-node',transport=downstream).chat([{'role':'user','content':'hello'}])
    assert downstream.call_count == 1
    assert counters(runtime)['requests'] == '1'
    assert backend.command('ZCARD',runtime.budget.prefix+'leases') == 0


def test_reusing_same_adapter_does_not_create_new_request_ids_implicitly():
    cfg, backend, runtime = ready()
    downstream=Mock(return_value=response())
    model=hosted.guarded_model(runtime,'v','stable-node',transport=downstream)
    model.chat([{'role':'user','content':'hello'}])
    with pytest.raises(HostedUnavailable,match='已经受理'):
        model.chat([{'role':'user','content':'hello'}])
    assert downstream.call_count==1 and counters(runtime)['requests']=='1'


def test_failure_retains_reservation_and_releases_concurrency_lease():
    cfg, backend, runtime = ready()
    downstream = Mock(side_effect=hosted.ServiceError('连接超时'))
    with pytest.raises(hosted.ServiceError):
        hosted.guarded_model(runtime,'v','first',transport=downstream).chat([{'role':'user','content':'hello'}])
    assert counters(runtime) == {'requests':'1','cost':'100000'}
    assert backend.command('ZCARD',runtime.budget.prefix+'leases') == 0
    with pytest.raises(HostedUnavailable, match='已经受理'):
        hosted.guarded_model(runtime,'v','first',transport=downstream).chat([{'role':'user','content':'hello'}])
    assert downstream.call_count == 1


def test_concurrency_and_lease_expiry_without_budget_refund():
    cfg, backend, runtime = ready(max_concurrent_requests=1)
    lease = runtime.budget.reserve('a','first','model')
    with pytest.raises(HostedUnavailable, match='其他研究'):
        runtime.budget.reserve('b','second','model')
    assert counters(runtime)['requests'] == '1'
    backend.command('ZADD', runtime.budget.prefix+'leases', 1, lease)
    assert runtime.budget.reserve('b','second','model')
    assert counters(runtime)['requests'] == '2'


@pytest.mark.parametrize('limits', [{'visitor_requests_per_minute':1}, {'visitor_requests_per_day':1}])
def test_per_visitor_limits_do_not_reset_global_budget(limits):
    cfg, backend, runtime = ready(**limits)
    lease = runtime.budget.reserve('a','first','model'); runtime.budget.release(lease)
    with pytest.raises(HostedUnavailable, match='访问者'):
        runtime.budget.reserve('a','second','model')
    runtime.budget.reserve('b','third','model')
    assert counters(runtime)['requests'] == '2'


def test_backend_failure_prevents_provider_call():
    cfg, backend, runtime = ready()
    runtime.budget.backend = Mock()
    runtime.budget.backend.command.side_effect = TimeoutError('secret-not-shown')
    downstream = Mock(return_value=response())
    with pytest.raises(HostedUnavailable) as error:
        hosted.guarded_model(runtime,'v','node',transport=downstream).chat([{'role':'user','content':'hello'}])
    downstream.assert_not_called()
    assert 'secret-not-shown' not in str(error.value)


def test_release_failure_keeps_lease_conservatively_without_raising():
    cfg, backend, runtime = ready()
    lease=runtime.budget.reserve('v','node','model')
    bad=Mock();bad.command.side_effect=TimeoutError()
    runtime.budget.backend=bad
    runtime.budget.release(lease)
    assert backend.command('ZCARD',runtime.budget.prefix+'leases') == 1


def test_server_caps_output_reasoning_and_input_before_reservation():
    cfg, backend, runtime = ready(max_input_bytes=1000,max_tokens=256)
    downstream = Mock(return_value=response())
    model=hosted.guarded_model(runtime,'v','node',transport=downstream)
    payload={'model':cfg['model'],'messages':[{'role':'user','content':'hello'}],
             'max_tokens':8000,'max_completion_tokens':9000,'thinking':{'budget_tokens':10000}}
    model.transport(model.endpoint,payload,cfg['model_api_key'],40)
    sent=downstream.call_args.args[1]
    assert sent['max_tokens']==sent['max_completion_tokens']==sent['thinking']['budget_tokens']==256
    assert payload['max_tokens']==8000
    too_big=hosted.guarded_model(runtime,'v','large',transport=downstream)
    with pytest.raises(HostedUnavailable, match='输入上限'):
        too_big.chat([{'role':'user','content':'中文'*1000}])
    assert counters(runtime)['requests']=='1' and downstream.call_count==1


def test_kimi_completion_budget_is_capped_without_adding_incompatible_token_field():
    cfg, backend, runtime=ready(provider='Kimi',model='kimi-k3.1-pro',max_tokens=512)
    downstream=Mock(return_value=response())
    model=hosted.guarded_model(runtime,'v','kimi-node',transport=downstream)
    model.test_connection()
    payload=downstream.call_args.args[1]
    assert payload['max_completion_tokens']==512
    assert 'max_tokens' not in payload
    assert payload['reasoning_effort']=='low'


def test_unverified_endpoint_model_or_credential_cannot_be_substituted():
    cfg, backend, runtime=ready()
    downstream=Mock(return_value=response())
    m=hosted.guarded_model(runtime,'v','node',transport=downstream)
    for url,key,payload in [('https://other.example.com',cfg['model_api_key'],{'model':cfg['model']}),
                            (m.endpoint,'other-key',{'model':cfg['model']}),
                            (m.endpoint,cfg['model_api_key'],{'model':'other'})]:
        with pytest.raises(HostedUnavailable):m.transport(url,payload,key,40)
    downstream.assert_not_called()
    assert counters(runtime)=={}


def test_owner_verification_needs_authorization_and_actual_mocked_success():
    cfg=configured(enabled=False)
    backend=LuaBackend()
    model=Mock(side_effect=[response(),response('{"action":"plan","arguments":{"ok":true}}')])
    search=Mock(return_value={'results':[{'url':'https://example.com/report','title':'Example'}]})
    with pytest.raises(HostedUnavailable,match='明确授权'):
        hosted.verify_hosted_services(cfg,backend=backend,model_transport=model,search_transport=search)
    model.assert_not_called(); search.assert_not_called()
    result=hosted.verify_hosted_services(cfg,authorize=True,backend=backend,model_transport=model,search_transport=search)
    assert model.call_count==2 and search.call_count==1
    assert result['status']=='已验证' and 'mock-model-secret' not in json.dumps(result)
    cfg.update(enabled=True,verification_record=result['verification_record'])
    assert hosted.hosted_status(cfg,backend=backend)['available']
    runtime=hosted.get_hosted_runtime(cfg,backend=backend)
    assert counters(runtime)=={'requests':'3','cost':'220000'}


def test_failed_owner_probe_never_issues_receipt_or_retries():
    cfg=configured(enabled=False);backend=LuaBackend()
    model=Mock(side_effect=hosted.ServiceError('认证失败'));search=Mock()
    with pytest.raises(hosted.ServiceError):
        hosted.verify_hosted_services(cfg,authorize=True,backend=backend,model_transport=model,search_transport=search)
    assert model.call_count==1;search.assert_not_called()
    assert not hosted.hosted_status({**cfg,'enabled':True},backend=backend)['available']


def test_read_only_budget_status_never_resets_counters():
    cfg, backend, runtime=ready()
    lease=runtime.budget.reserve('v','node','model');runtime.budget.release(lease)
    before=counters(runtime)
    for _ in range(3):
        assert hosted.hosted_status(cfg,backend=backend)['remaining']['remaining_requests_today']==99
    assert counters(runtime)==before


def test_cli_supports_owner_verify_without_implicit_authorization(monkeypatch,capsys):
    probe=Mock(side_effect=HostedUnavailable('维护者须明确授权'))
    monkeypatch.setattr(hosted,'verify_hosted_services',probe)
    with pytest.raises(SystemExit) as exc:hosted.main(['verify'])
    assert exc.value.code==1
    assert probe.call_args.kwargs['authorize'] is False
