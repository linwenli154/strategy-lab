"""Offline integration: real archive/UI/calculations, explicitly mocked AI only.

No assertion in this module is evidence of a live provider response. The upload
fixture is also clearly labelled test data and never modifies data/changhong.json.
"""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from streamlit.testing.v1 import AppTest

from company_case import apply_update, calculate_case, load_case
from research_workspace import (advance_research, new_workspace_project,
                                start_research, workspace_report)


@pytest.fixture(autouse=True)
def forbid_external_services(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError('Offline case integration must not access external AI or websites')
    monkeypatch.setattr('urllib.request.OpenerDirector.open', forbidden)
    monkeypatch.setattr('providers.post_json', forbidden)
    monkeypatch.setattr('providers.safe_request', forbidden)
    monkeypatch.setattr('streamlit.secrets', {})
    monkeypatch.delenv('STRATEGY_AUTO_CONFIG', raising=False)


@pytest.fixture
def case():
    return load_case(Path(__file__).resolve().parents[1] / 'data' / 'changhong.json', trusted=True)


@pytest.fixture
def runtime():
    from auto_service import get_service_runtime
    config = deepcopy(get_service_runtime('local').config)
    config.update(authorized=True, online=False, search_authorized=False)
    return SimpleNamespace(available=True, config=config)


def project(case):
    p = new_workspace_project('ai', '离线集成测试：依据档案分析经营情况')
    p.update(company=case['entity'], identity=case['scope'], research_case=deepcopy(case),
             material_consent=True)
    return p


def fixture_model(*answers):
    model = Mock(name='explicit_offline_AI_fixture')
    model.chat.side_effect = [{'content': '【离线模型替身，仅用于测试】' + answer,
                              'actual_model': 'test/offline-case-model:free',
                              'usage': {'total_tokens': 10, 'cost': 0}} for answer in answers]
    model.decide.side_effect = AssertionError('A case follow-up must not invoke the public research planner')
    return model


def no_search():
    search = Mock(name='forbidden_case_search_fixture')
    search.search.side_effect = AssertionError('Case analysis must not search the web')
    return search


def packet(messages):
    content = messages[1]['content']
    return json.loads(content.split('\n', 1)[1].split('\n当前已计算情景（假设）：\n', 1)[0])


def test_case_prompt_keeps_entity_accounting_and_chronological_boundaries(case):
    """Offline prompt/data regression; this does not certify model semantics."""
    from research_workspace import _case_messages
    p = project(case)
    p.update(run={}, submitted_question='比较三年利润率并说明原因')
    messages = _case_messages(p)
    data = packet(messages)
    assert data['entity'] == case['entity']
    assert data['scope'] == case['scope']
    series = data['chronological_metrics']['net_profit_margin']
    assert [(r['period'], r['value']) for r in series] == [
        ('2023', '1.0681'), ('2024', '1.3929'), ('2025', '1.1466')]
    assert all(r['id'] in p['run']['case_allowed_refs'] for r in series)
    system = messages[0]['content']
    for boundary in ('集团合并数字不能归属于任何上市子公司', '不得省略中间年',
                     '不等于分红', '不能单凭它断言盈利质量高', '待核验假设',
                     '当前已计算情景H_', '不能自行拼接、缩写或改写编号'):
        assert boundary in system
    assert '长虹' not in system and '1.0681' not in system


def test_chronological_series_uses_updated_values_not_archived_conclusion(case):
    """Explicit fictional input, held in memory; no AI request or archive write."""
    from company_case import build_ai_context
    from decimal import Decimal
    modified = deepcopy(case)
    target = next(f for f in modified['facts'] if f['id'] == 'F_net_profit_2025')
    target['value'] = str(Decimal(target['value']) * 2)
    data = json.loads(build_ai_context(modified, max_chars=12000))
    rows = data['chronological_metrics']['net_profit_margin']
    assert [r['period'] for r in rows] == ['2023', '2024', '2025']
    assert rows[-1]['value'] == '2.2932'
    calculations = {r['id']: r for r in data['calculations']}
    facts = {f['id'] for f in data['facts']}
    for row in rows:
        assert calculations[row['id']]['value'] == row['value']
        assert set(calculations[row['id']]['input_ids']) <= facts


def app():
    at = AppTest.from_file('app.py').run(timeout=30)
    assert not at.exception
    return at


def module_selector(at):
    matches = [r for r in at.radio if set(r.options) == {'AI 研究', '本地研究'}]
    assert len(matches) == 1
    return matches[0]


def view_selector(at):
    return next(r for r in at.radio if r.label == '研究档案视图')


def active_case_project(at):
    active = at.session_state['workspace_active']['ai']
    return at.session_state['workspace_projects'][active]


def visible_text(at):
    return '\n'.join(str(element.value) for kind in
                     ('title', 'subheader', 'markdown', 'caption', 'info', 'warning', 'error', 'text', 'code')
                     for element in getattr(at, kind))


def open_case_app():
    at = app()
    assert module_selector(at).value == 'AI 研究'
    next(b for b in at.button if b.label == '打开四川长虹研究档案').click().run(timeout=30)
    assert not at.exception
    return at


def test_two_module_home_opens_real_archive_sources_formula_and_one_point_scenario(case):
    with patch('auto_service.make_research_services') as factory:
        at = open_case_app()
        current = active_case_project(at)
        assert current['research_case']['case_id'] == case['case_id']
        assert current['workspace_kind'] == 'ai' and current['run'] is None
        assert '不会发起实时模型调用' in visible_text(at)
        assert set(module_selector(at).options) == {'AI 研究', '本地研究'}
        assert not any('API' in i.label for i in at.text_input)

        view_selector(at).set_value('数据与出处').run(timeout=30)
        assert not at.exception
        assert len(at.dataframe[0].value) == len(case['facts']) == 87
        select = next(x for x in at.selectbox if x.label == '核对一项数据')
        select.set_value('F_net_profit_2025').run(timeout=30)
        assert not at.exception
        expected = next(f for f in case['facts'] if f['id'] == 'F_net_profit_2025')
        assert expected['quote'] in visible_text(at)
        assert expected['page'] in visible_text(at)
        source = next(s for s in case['sources'] if s['id'] == expected['source_id'])
        assert source['title'] in visible_text(at)
        assert any((source.get('pdf_url') or source['url']) in str(item.proto)
                   for item in at.get('link_button'))

        view_selector(at).set_value('计算与情景').run(timeout=30)
        assert not at.exception
        calculations = calculate_case(case)
        index = next(i for i, row in enumerate(calculations) if row['id'] == 'C_net_profit_margin_2025')
        next(x for x in at.selectbox if x.label == '展开一项计算').set_value(index).run(timeout=30)
        assert not at.exception
        assert '净利润 ÷ 营业收入 × 100%' in visible_text(at)
        assert 'F_net_profit_2025' in visible_text(at) and 'F_revenue_2025' in visible_text(at)
        assert next(m for m in at.metric if m.label == '对应新增净利润').value == '1,194,880,693.57 元'
        assert next(n for n in at.number_input if n.label == '净利率提高（百分点）').value == 1.0
        assert '不代表利润预测或已实现收益' in visible_text(at)
        saved_id = current['id']
        module_selector(at).set_value('本地研究').run(timeout=30)
        assert not at.exception
        module_selector(at).set_value('AI 研究').run(timeout=30)
        assert not at.exception and active_case_project(at)['id'] == saved_id
        factory.assert_not_called()


def test_case_start_and_followup_use_local_service_without_public_tools(case, runtime):
    p = project(case)
    first = '收入变化见[C_revenue_yoy_2025]，下一步核对利润转化。'
    second = '承接前次收入问题，净利率见[C_net_profit_margin_2025]。'
    model = fixture_model(first, second); search = no_search()
    with patch('auto_service.get_service_runtime', return_value=runtime) as get_runtime, \
         patch('auto_service.make_research_services', return_value=(model, search)) as factory:
        assert start_research(p, '先解释收入变化')
        assert p['run']['metrics']['model_calls'] == 0
        factory.assert_not_called()
        advance_research(p, 'offline-case-visitor')
        first_id = p['run']['id']
        assert p['run']['status'] == 'completed' and first in p['run']['report']
        assert p['run']['metrics']['model_calls'] == 1
        assert p['run']['case_citation_check']['valid']
        assert p['run']['case_citation_check']['semantic_verified'] is False
        assert p['run']['case_version'] == case['version']
        first_packet = packet(model.chat.call_args.args[0])
        assert first_packet['version'] == case['version']
        assert any(r['id'] == 'C_revenue_yoy_2025' for r in first_packet['calculations'])
        advance_research(p, 'offline-case-visitor')
        assert model.chat.call_count == 1  # A repeated tick cannot repeat the request.

        assert start_research(p, '结合前面的收入分析，继续解释净利率')
        advance_research(p, 'offline-case-visitor')
        assert p['run']['status'] == 'completed' and p['run']['id'] != first_id
        sent = model.chat.call_args.args[0]
        assert any(m['role'] == 'assistant' and first in m['content'] for m in sent)
        assert sent[-1]['content'] == '结合前面的收入分析，继续解释净利率'
        assert '本次没有执行联网检索' in sent[0]['content']
        assert len(json.dumps(sent, ensure_ascii=False).encode()) <= 48000
        assert all(call.kwargs['purpose'] == 'local' for call in get_runtime.call_args_list)
        assert all(call.args[-1] == 'local' for call in factory.call_args_list)
        search.search.assert_not_called(); model.decide.assert_not_called()
    exported = workspace_report(p)
    assert second in exported['markdown']
    assert 'test/offline-case-model:free' in exported['markdown']
    assert '离线模型替身' in exported['markdown']


@pytest.mark.parametrize('bad_answer', ['这是没有任何引用的离线测试回答。',
                                      '已存在引用[F_revenue_2025]也不能掩盖伪造引用[F_not_in_archive]。'])
def test_invalid_case_answer_is_failed_and_never_saved_as_report(case, runtime, bad_answer):
    p = project(case); model = fixture_model(bad_answer, bad_answer); search = no_search()
    with patch('auto_service.get_service_runtime', return_value=runtime), \
         patch('auto_service.make_research_services', return_value=(model, search)):
        assert start_research(p, '离线故障注入：检查无效引用')
        advance_research(p, 'offline-invalid-citation')
        advance_research(p, 'offline-invalid-citation')
    assert p['run']['status'] == 'failed' and p['run']['error_code'] == 'case_citation_invalid'
    assert not p['run'].get('report')
    assert not any(m['role'] == 'assistant' for m in p['chat'])
    assert p['run']['metrics']['model_calls'] == model.chat.call_count == 2
    assert len(p['run']['case_citation_checks']) == 2
    assert p['run']['case_citation_check']['valid'] is False
    assert bad_answer not in json.dumps(p['run']['case_citation_checks'],ensure_ascii=False)
    assert p['research_case']['facts'] == case['facts']
    search.search.assert_not_called()


def test_case_citation_correction_accepts_existing_hypothesis_and_counts_both_responses(case, runtime):
    p=project(case)
    rejected='【明确离线故障注入】情景结果[H_invented]。'
    accepted='【明确离线修正替身】本情景是假设[H_profit_uplift_2025]。'
    model=fixture_model(rejected,accepted)
    with patch('auto_service.get_service_runtime',return_value=runtime), \
         patch('auto_service.make_research_services',return_value=(model,no_search())) as factory:
        assert start_research(p,'假设2025年净利率提高1个百分点')
        advance_research(p,'offline-repair')
        advance_research(p,'offline-repair')
    run=p['run']
    assert run['status']=='completed' and accepted in run['report']
    assert run['metrics']['model_calls']==run['metrics']['model_responses']==2
    assert model.chat.call_count==2 and factory.call_count==1
    assert run['case_citation_repair_requested']
    assert [r['valid'] for r in run['case_citation_checks']]==[False,True]
    assert run['case_citation_checks'][0]['invalid_ref_count']==1
    assert 'H_invented' not in json.dumps(run['case_citation_checks'])
    sent=model.chat.call_args.args[0]
    assert sent[-2]['role']=='assistant' and rejected in sent[-2]['content']
    assert 'H_profit_uplift_2025' in sent[-1]['content']
    assert packet(sent)['version']==case['version']
    assert len(json.dumps(sent,ensure_ascii=False).encode())<=48000
    assert not any(rejected in m['content'] for m in p['chat'])


@pytest.mark.parametrize('code',['authentication_failed','rate_limited','showcase_budget_exhausted','empty_response'])
def test_non_citation_service_failure_never_requests_correction(case,runtime,code):
    from providers import ServiceError
    p=project(case); model=fixture_model()
    model.chat.side_effect=ServiceError('明确离线服务故障',code=code)
    with patch('auto_service.get_service_runtime',return_value=runtime), \
         patch('auto_service.make_research_services',return_value=(model,no_search())):
        assert start_research(p,'离线非引用故障')
        advance_research(p,'offline-no-repair')
    assert model.chat.call_count==1 and p['run']['error_code']==code
    assert not p['run'].get('case_citation_repair_requested')


def test_citation_correction_keeps_transport_budget_rejection_and_exact_count(case,runtime):
    from providers import ServiceError
    p=project(case); model=fixture_model('明确离线无引用答复')
    response=next(model.chat.side_effect)
    model.chat.side_effect=[response,ServiceError('明确离线预算耗尽',code='showcase_budget_exhausted',
        diagnostics={'routing':{'attempts':[],'switches':0}})]
    with patch('auto_service.get_service_runtime',return_value=runtime), \
         patch('auto_service.make_research_services',return_value=(model,no_search())):
        assert start_research(p,'离线预算保护')
        advance_research(p,'offline-budget')
    assert model.chat.call_count==2
    assert p['run']['metrics']['model_calls']==1  # Second call was blocked before transmission.
    assert p['run']['error_code']=='showcase_budget_exhausted'
    assert not p['run']['report'] and not any(m['role']=='assistant' for m in p['chat'])


@pytest.mark.parametrize('boundary',['cancel','deadline','count','disabled','consent','stop'])
def test_citation_correction_respects_stop_deadline_count_service_and_consent(case,runtime,boundary):
    from threading import Event
    from research_tasks import _REQUEST_CONTROL
    from research_workspace import stop_research
    p=project(case); event=Event(); clock=[0.0]
    if boundary=='consent':
        row=deepcopy(case['facts'][0]);row['quote']+='（明确离线测试更新）'
        p['research_case']=apply_update(case,{'facts':[row]})
    model=fixture_model()
    def first(messages):
        if boundary=='cancel': event.set()
        if boundary=='deadline': clock[0]=10.0
        if boundary=='consent': p['material_consent']=False
        if boundary=='stop': stop_research(p)
        return {'content':'明确离线无引用答复','actual_model':'test/offline-model','usage':{'total_tokens':1}}
    model.chat.side_effect=first
    unavailable=SimpleNamespace(available=False,config=runtime.config)
    runtimes=[runtime,runtime,unavailable] if boundary=='disabled' else None
    token=_REQUEST_CONTROL.set((event,10.0,lambda:clock[0]))
    try:
        with patch('auto_service.get_service_runtime',side_effect=runtimes,return_value=runtime), \
             patch('auto_service.make_research_services',return_value=(model,no_search())):
            assert start_research(p,'离线修正边界测试',consent=True)
            if boundary=='count':p['run']['config']['max_model_calls']=1
            advance_research(p,'offline-boundary')
        assert model.chat.call_count==1
        assert not p['run']['report'] and not any(m['role']=='assistant' for m in p['chat'])
        assert p['run']['metrics']['model_calls']==1
        assert p['run']['status']=='paused' if boundary=='consent' else p['run']['status']!='completed'
    finally:
        _REQUEST_CONTROL.reset(token)


def test_citation_correction_refuses_oversized_input_without_sending_or_storing_rejected_body(case,runtime):
    p=project(case); rejected='明确离线超长无引用答复。'*6000
    model=fixture_model(rejected)
    with patch('auto_service.get_service_runtime',return_value=runtime), \
         patch('auto_service.make_research_services',return_value=(model,no_search())):
        assert start_research(p,'离线修正长度上限')
        advance_research(p,'offline-input-limit')
    assert model.chat.call_count==1 and p['run']['error_code']=='input_limit'
    assert p['run']['case_citation_check']['valid'] is False
    assert not p['run']['report'] and rejected not in json.dumps(p,ensure_ascii=False)


def test_user_updated_case_requires_new_consent_and_sends_new_version_values(case, runtime):
    p = project(case)
    model = fixture_model('离线旧版回答[C_revenue_yoy_2025]。', '离线新版回答[F_revenue_2025]。')
    search = no_search()
    with patch('auto_service.get_service_runtime', return_value=runtime) as service, \
         patch('auto_service.make_research_services', return_value=(model, search)) as factory:
        assert start_research(p, '旧版问题'); advance_research(p, 'offline-update')
        original_answer = p['run']['report']
        row = deepcopy(next(f for f in case['facts'] if f['id'] == 'F_revenue_2025'))
        row.update(value='120000000000.00', quote='仅用于离线集成测试的用户修订值：120000000000.00元，非企业真实更新。')
        p['research_case'] = apply_update(case, {'facts': [row]}, note='明确离线用户更新测试')
        p['material_consent'] = False
        new_case = p['research_case']
        assert new_case['version'] == case['version'] + 1
        assert all(f['stale'] for f in new_case['findings'])
        assert next(f for f in new_case['facts'] if f['id'] == row['id'])['verification_status'] == 'user_supplied_unverified'
        previous_calls = (service.call_count, factory.call_count, model.chat.call_count)
        assert not start_research(p, '分析修订后的数据', consent=False)
        assert (service.call_count, factory.call_count, model.chat.call_count) == previous_calls
        assert '允许 AI 分析本次更新' in p['workspace_error']
        assert p['run']['report'] == original_answer
        assert start_research(p, '分析修订后的数据', consent=True)
        advance_research(p, 'offline-update')
        assert p['run']['status'] == 'completed'
        sent = model.chat.call_args.args[0]; current = packet(sent)
        assert current['version'] == new_case['version'] and current['updated_by_user']
        assert next(f for f in current['facts'] if f['id'] == row['id'])['value'] == '120000000000.00'
        assert any(original_answer in m['content'] for m in sent if m['role'] == 'assistant')
        assert '历史对话如与当前版本冲突，以当前版为准' in sent[0]['content']
        search.search.assert_not_called()


def test_revoking_updated_case_consent_stops_before_model_call(case, runtime):
    p = project(case)
    row = deepcopy(case['facts'][0]); row['quote'] += '（明确离线测试修改）'
    p['research_case'] = apply_update(case, {'facts': [row]})
    with patch('auto_service.get_service_runtime', return_value=runtime), \
         patch('auto_service.make_research_services') as factory:
        assert start_research(p, '离线撤销授权测试', consent=True)
        p['material_consent'] = False
        advance_research(p, 'offline-revoked-case')
        assert p['run']['status'] == 'paused'
        factory.assert_not_called()


def test_real_ui_update_preview_then_commit_marks_old_report_and_requires_consent(case, runtime, monkeypatch):
    at = open_case_app(); p = active_case_project(at)
    model = fixture_model('离线旧版解读[C_revenue_yoy_2025]。')
    with patch('auto_service.get_service_runtime', return_value=runtime), \
         patch('auto_service.make_research_services', return_value=(model, no_search())):
        assert start_research(p, '离线界面更新前问题')
        advance_research(p, 'offline-ui-update')
    assert p['run']['status'] == 'completed'
    row = deepcopy(next(f for f in case['facts'] if f['id'] == 'F_revenue_2025'))
    row.update(value='120000000000.00', quote='仅用于离线UI上传测试的修订值120000000000.00元，不是官方数据。')
    raw = json.dumps({'facts': [row]}, ensure_ascii=False).encode()
    upload = SimpleNamespace(name='explicit-offline-update.json', size=len(raw), getvalue=lambda: raw)
    import streamlit as st
    real_uploader = st.file_uploader
    def explicit_upload_fixture(label, *args, **kwargs):
        if label == '上传更新资料（CSV 或 JSON）': return upload
        return real_uploader(label, *args, **kwargs)
    monkeypatch.setattr(st, 'file_uploader', explicit_upload_fixture)
    view_selector(at).set_value('更新与版本').run(timeout=30)
    assert not at.exception
    assert active_case_project(at)['research_case']['version'] == 1
    assert '先核对，再提交' in visible_text(at)
    assert any('120000000000.00' in str(frame.value) for frame in at.dataframe)
    next(b for b in at.button if b.label == '确认更新并重新计算').click().run(timeout=30)
    assert not at.exception
    current = active_case_project(at)
    assert current['research_case']['version'] == 2
    assert current['run']['data_stale']
    assert all(f['stale'] for f in current['research_case']['findings'])
    assert not current['material_consent']
    consent = next(c for c in at.checkbox if c.label == '允许 AI 分析本版更新资料的必要内容')
    assert consent.value is False
    assert '这段解读对应旧版' in visible_text(at)


def test_missing_user_fact_with_no_source_can_be_inspected_without_inventing_a_link(case):
    at = open_case_app(); p = active_case_project(at)
    row = deepcopy(next(f for f in case['facts'] if f['id'] == 'F_revenue_2025'))
    row.update(value=None, source_id='', page='', quote='', status='missing',
               verification_status='user_supplied_unverified', missing_reason='离线测试：用户暂未提供来源')
    p['research_case'] = apply_update(case, {'facts': [row]})
    p['material_consent'] = False
    view_selector(at).set_value('数据与出处').run(timeout=30)
    assert not at.exception
    next(x for x in at.selectbox if x.label == '核对一项数据').set_value(row['id']).run(timeout=30)
    assert not at.exception
    assert '缺失' in visible_text(at)
    assert not any('打开这项数据的原始来源' in str(item.proto) for item in at.get('link_button'))


@pytest.mark.parametrize('reason', ['离线替身：展示已到期', '离线替身：预算账本校验失败',
                                   '离线替身：展示额度已用完'])
def test_enabled_showcase_unavailable_does_not_fall_back_to_free_research(case, reason):
    import auto_service
    from showcase_service import ShowcaseRuntime
    # Dispatch contract only. Actual SQLite and budget behavior have separate tests.
    paid = ShowcaseRuntime(False, reason, {'showcase': True, 'purpose': 'local'}, {})
    p = project(case)
    with patch('showcase_service.get_showcase_setup_status', return_value={'enabled': True}), \
         patch('showcase_service.get_showcase_runtime', return_value=paid) as get_paid, \
         patch('auto_service._secrets', side_effect=AssertionError('Must not read free fallback configuration')) as free_config, \
         patch('auto_service.make_research_services') as factory:
        assert auto_service.get_service_runtime('local') is paid
        status = auto_service.get_service_status('local')
        assert status['enabled'] and not status['available'] and status['reason'] == reason
        assert not start_research(p, '离线预算停止测试')
        assert p['run'] is None
        assert all(call.args == ('local',) for call in get_paid.call_args_list)
        free_config.assert_not_called(); factory.assert_not_called()


def test_showcase_factory_failure_is_propagated_without_free_adapter_dispatch():
    import auto_service
    from providers import ServiceError
    from showcase_service import ShowcaseRuntime
    runtime = ShowcaseRuntime(True, '明确离线运行替身', {'purpose': 'local', 'showcase': True}, {})
    error = ServiceError('明确离线预算拒绝', code='showcase_budget_exhausted')
    with patch('showcase_service.make_showcase_services', side_effect=error) as paid_factory, \
         patch('auto_service._current', side_effect=AssertionError('Free adapter must not start')) as free_current:
        with pytest.raises(ServiceError) as caught:
            auto_service.make_research_services(runtime, 'offline-v', 'offline-r', 'local')
        assert caught.value.code == 'showcase_budget_exhausted'
        paid_factory.assert_called_once_with(runtime, 'offline-v', 'offline-r', 'local')
        free_current.assert_not_called()


def test_disabled_showcase_preserves_existing_free_local_adapter():
    import auto_service
    from providers import ModelAdapter
    values = {'enabled': True, 'model_api_key': 'synthetic-free-test-key-never-live'}
    with patch('showcase_service.get_showcase_setup_status', return_value={'enabled': False}), \
         patch('showcase_service.get_showcase_runtime') as paid_runtime, \
         patch('showcase_service.make_showcase_services') as paid_factory, \
         patch('auto_service._secrets', return_value=values), \
         patch('auto_service._GUARD', auto_service._RateGuard()):
        runtime = auto_service.get_service_runtime('local')
        assert isinstance(runtime, auto_service.ServiceRuntime)
        assert runtime.available and runtime.config['free_only'] is True
        assert not runtime.config.get('showcase') and not runtime.config['online']
        model, search = auto_service.make_research_services(runtime, 'offline-v', 'offline-r', 'local')
        assert isinstance(model, ModelAdapter) and search is None
        paid_runtime.assert_not_called(); paid_factory.assert_not_called()
