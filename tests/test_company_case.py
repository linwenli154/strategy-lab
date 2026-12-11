"""Offline tests: synthetic fixtures are labelled; curated archive checks are not AI calls."""
from copy import deepcopy
from io import BytesIO, StringIO
import csv
import json
from pathlib import Path
import zipfile

import pytest

from company_case import (CaseValidationError, apply_update, build_ai_context,
                          build_report, calculate_case, case_digest, dump_case,
                          export_markdown, import_facts_csv, load_case,
                          preview_update, profit_uplift, validate_ai_answer,
                          validate_case)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError('Company archive tests must never contact external services')
    monkeypatch.setattr('urllib.request.OpenerDirector.open', forbidden)


@pytest.fixture
def archive():
    entity = '仅供离线测试的虚构企业'
    values = {'2024': ['100', '10', '8', '200', '100'],
              '2025': ['110', '11', '22', '250', '125']}
    metrics = ['revenue', 'net_profit', 'operating_cash_flow', 'total_assets', 'total_liabilities']
    facts = []
    for period, row in values.items():
        for metric, value in zip(metrics, row):
            facts.append({'id': 'F_' + metric + '_' + period, 'metric': metric, 'value': value,
                          'unit': '万元', 'currency': 'CNY', 'period': period, 'entity': entity,
                          'scope': '测试集团合并', 'source_id': 'S_fixture', 'page': '测试第1页',
                          'quote': f'明确虚构离线测试资料：{period}年度{metric}为{value}万元。',
                          'verification_status': 'source_excerpt_verified', 'status': 'verified'})
    return {'schema_version': 1, 'case_id': 'synthetic-case', 'title': '虚构测试档案（非真实企业）',
            'entity': entity, 'scope': '测试集团合并', 'periods': ['2024', '2025'],
            'version': 1, 'updated_at': '2026-12-11T00:00:00+00:00', 'sources': [
                {'id': 'S_fixture', 'title': '离线构造测试来源，未访问', 'url': 'https://example.com/offline-fixture.pdf',
                 'published_date': '2026-01-01', 'read_date': '2026-12-11',
                 'verification_status': 'source_excerpt_verified'}], 'facts': facts,
            'findings': [{'id': 'J_fixture', 'kind': 'inference', 'text': '测试收入同比增长。',
                          'refs': ['C_revenue_yoy_2025', 'F_revenue_2025'], 'stale': False}],
            'limits': ['所有数值均为明确构造的离线测试，不是企业事实。'], 'history': [], 'changes': []}


def rows(case):
    return {r['id']: r for r in calculate_case(case)}


def fact(case, metric, year='2025'):
    return next(f for f in case['facts'] if f['metric'] == metric and f['period'] == year)


def test_decimal_calculations_have_formula_input_ids_and_no_float_rounding(archive):
    r = rows(archive)
    assert r['C_revenue_yoy_2025']['value'] == '10.0000'
    assert r['C_net_profit_yoy_2025']['value'] == '10.0000'
    assert r['C_net_profit_margin_2025']['value'] == '10.0000'
    assert r['C_cash_conversion_2024']['value'] == '80.0000'
    assert r['C_cash_conversion_2025']['value'] == '200.0000'
    assert r['C_debt_ratio_2025']['value'] == '50.0000'
    assert r['C_net_profit_margin_2025']['input_ids'] == ['F_net_profit_2025', 'F_revenue_2025']
    assert '净利润' in r['C_net_profit_margin_2025']['formula']
    assert r['C_net_profit_margin_2025']['basis'] == 'source_excerpt_verified'
    fact(archive, 'revenue')['value'] = '0.3'
    fact(archive, 'net_profit')['value'] = '0.1'
    assert rows(archive)['C_net_profit_margin_2025']['value'] == '33.3333'


def test_unit_conversion_and_negative_profit_are_explicit(archive):
    f = fact(archive, 'revenue'); f.update(value='1.1', unit='百万元')
    assert rows(archive)['C_net_profit_margin_2025']['value'] == '10.0000'
    fact(archive, 'net_profit')['value'] = '-11'
    assert rows(archive)['C_net_profit_margin_2025']['value'] == '-10.0000'
    assert rows(archive)['C_cash_conversion_2025']['status'] == 'unavailable'
    fact(archive, 'net_profit', '2024')['value'] = '-10'
    assert rows(archive)['C_net_profit_yoy_2025']['value'] is None


@pytest.mark.parametrize('field,value,reason', [
    ('scope', '测试母公司', '范围'), ('entity', '测试上市子公司', '主体'),
    ('currency', 'USD', '币种'), ('unit', '人', '单位'), ('value', '0', '不大于零'),
])
def test_incompatible_or_zero_denominator_never_produces_margin(archive, field, value, reason):
    fact(archive, 'revenue')[field] = value
    result = rows(archive)['C_net_profit_margin_2025']
    assert result['value'] is None and result['status'] == 'unavailable'
    assert reason in result['reason']


def test_missing_value_and_absent_metric_are_not_zero(archive):
    fact(archive, 'net_profit').update(value=None, status='missing', verification_status='unverified', missing_reason='测试缺失')
    archive['facts'] = [f for f in archive['facts'] if f['metric'] != 'operating_cash_flow']
    r = rows(archive)
    assert r['C_net_profit_margin_2025']['value'] is None
    assert r['C_cash_conversion_2025']['value'] is None
    assert '测试缺失' in r['C_net_profit_margin_2025']['reason']
    assert '缺少' in r['C_cash_conversion_2025']['reason']


def test_duplicate_metric_is_conflict_not_arbitrary_last_row(archive):
    duplicate = deepcopy(fact(archive, 'revenue')); duplicate.update(id='F_conflict', value='999')
    archive['facts'].append(duplicate)
    assert rows(archive)['C_net_profit_margin_2025']['status'] == 'unavailable'
    assert '多个输入' in rows(archive)['C_net_profit_margin_2025']['reason']


def test_no_yoy_over_nonconsecutive_years(archive):
    archive['periods'] = ['2023', '2025']
    for f in archive['facts']:
        if f['period'] == '2024': f['period'] = '2023'
    archive['findings'] = []
    assert not any(r['metric'].endswith('_yoy') for r in calculate_case(archive))
    archive['findings'] = [{'id': 'J_bad', 'text': '测试缺年度', 'kind': 'inference', 'refs': ['C_revenue_yoy_2025']}]
    with pytest.raises(CaseValidationError): validate_case(archive)


def test_profit_scenario_is_one_percentage_point_not_one_percent_growth(archive):
    scenario = profit_uplift(archive, '2025', '1')
    assert scenario['value'] == '11000.00' and scenario['unit'] == '元'
    assert scenario['input_ids'] == ['F_revenue_2025']
    assert '不是预测' in scenario['assumption']
    assert profit_uplift(archive, '2025', '-0.5')['value'] == '-5500.00'
    with pytest.raises(CaseValidationError): profit_uplift(archive, '2025', '101')


def test_json_roundtrip_is_valid_but_upload_cannot_self_claim_verification(archive, tmp_path):
    encoded = dump_case(archive)
    reopened = load_case(encoded)
    assert reopened['imported_unverified']
    assert all(f['verification_status'] == 'user_supplied_unverified' for f in reopened['facts'])
    assert reopened['findings'][0]['stale']
    assert rows(reopened)['C_revenue_yoy_2025']['value'] == '10.0000'
    assert rows(reopened)['C_revenue_yoy_2025']['basis'] == 'user_supplied_unverified'
    path = tmp_path / 'fixture.json'; path.write_bytes(encoded)
    trusted = load_case(path, trusted=True)
    assert not trusted['imported_unverified']
    assert trusted['facts'][0]['verification_status'] == 'source_excerpt_verified'
    with pytest.raises(CaseValidationError): load_case(encoded, trusted=True)


def test_update_preview_commit_history_and_stale_are_nonmutating(archive):
    before = deepcopy(archive)
    replacement = deepcopy(fact(archive, 'revenue')); replacement['value'] = '120'
    update = {'facts': [replacement]}
    preview = preview_update(archive, update)
    assert preview[0]['before']['value'] == '110' and preview[0]['after']['value'] == '120'
    assert archive == before
    new = apply_update(archive, update, note='明确测试修订', timestamp='2026-12-12T00:00:00+00:00')
    assert archive == before and new['version'] == 2 and new['updated_by_user']
    assert fact(new['history'][0], 'revenue')['value'] == '110'
    assert fact(new, 'revenue')['verification_status'] == 'user_supplied_unverified'
    assert new['findings'][0]['stale'] and new['changes'][0]['items'][0]['after']['status'] == 'needs_review'
    assert rows(new)['C_revenue_yoy_2025']['value'] == '20.0000'
    assert '已过期' in export_markdown(new) and '用户导入或更新' in export_markdown(new)
    assert case_digest(new) != case_digest(archive)
    assert load_case(dump_case(new))['history'][0]['version'] == 1


def test_changed_source_invalidates_dependent_provenance_and_new_year_is_recorded(archive):
    source = deepcopy(archive['sources'][0]); source['title'] = '用户修订来源'
    new_fact = deepcopy(fact(archive, 'revenue')); new_fact.update(id='F_revenue_2026', period='2026', value='130')
    result = apply_update(archive, {'sources': [source], 'facts': [new_fact]})
    assert result['periods'] == ['2024', '2025', '2026']
    assert all(f['verification_status'] == 'user_supplied_unverified' for f in result['facts'])
    assert any(d['collection'] == 'periods' for d in result['changes'][0]['items'])
    assert rows(result)['C_revenue_yoy_2026']['status'] == 'valid'
    assert rows(result)['C_net_profit_margin_2026']['status'] == 'unavailable'


def test_noop_does_not_create_version_and_repeated_updates_keep_every_history(archive):
    c = validate_case(archive)
    assert apply_update(c, {'facts': [deepcopy(c['facts'][0])]}) == c
    for value in ('120', '130', '140'):
        row = deepcopy(fact(c, 'revenue')); row['value'] = value
        c = apply_update(c, {'facts': [row]})
    assert c['version'] == 4
    assert [fact(old, 'revenue')['value'] for old in c['history']] == ['110', '120', '130']
    assert len(c['changes']) == 3


def test_csv_is_validated_user_input_and_missing_stays_null(archive):
    row = deepcopy(fact(archive, 'revenue')); row['value'] = ''
    out = StringIO(); writer = csv.DictWriter(out, fieldnames=list(row)); writer.writeheader(); writer.writerow(row)
    imported = import_facts_csv(out.getvalue().encode('utf-8-sig'))
    assert imported[0]['value'] is None and imported[0]['status'] == 'missing'
    assert imported[0]['verification_status'] == 'user_supplied_unverified'
    result = apply_update(archive, {'facts': imported})
    assert rows(result)['C_net_profit_margin_2025']['value'] is None
    with pytest.raises(CaseValidationError): import_facts_csv('id,value\nF1,2\n')
    with pytest.raises(CaseValidationError): import_facts_csv(out.getvalue().replace('id,metric', 'id,api_key'))


@pytest.mark.parametrize('url', ['http://example.com/report', 'https://localhost/report',
    'https://127.0.0.1/report', 'https://10.0.0.1/report', 'https://user:pass@example.com/report',
    'https://example.com/report?api_key=credential', 'https://example.com/report?token=credential'])
def test_source_urls_cannot_hide_local_or_credential_destinations(archive, url):
    archive['sources'][0]['url'] = url
    with pytest.raises(CaseValidationError): validate_case(archive)


@pytest.mark.parametrize('value', [1.2, 'NaN', 'Infinity', '1e100', '9' * 100, True])
def test_invalid_decimal_types_do_not_enter_calculation(archive, value):
    fact(archive, 'revenue')['value'] = value
    with pytest.raises(CaseValidationError): validate_case(archive)


def test_unknown_fields_duplicate_keys_unsafe_values_and_forged_refs_fail_closed(archive):
    for object_key in ('api_key', 'config', 'calculations'):
        malformed = deepcopy(archive); malformed[object_key] = 'not-allowed'
        with pytest.raises(CaseValidationError): dump_case(malformed)
    with pytest.raises(CaseValidationError): load_case('{"version":1,"version":2}')
    malformed = deepcopy(archive); malformed['findings'][0]['refs'] = ['F_unknown']
    with pytest.raises(CaseValidationError): validate_case(malformed)
    malformed = deepcopy(archive); malformed['facts'][0]['quote'] = 'Bearer TESTCREDENTIAL123456'
    with pytest.raises(CaseValidationError): validate_case(malformed)
    malformed = deepcopy(archive); malformed['sources'][0]['local_path'] = '../secrets.toml'
    with pytest.raises(CaseValidationError): validate_case(malformed)


def test_bounded_ai_context_reports_omissions_and_has_no_history(archive):
    archive['facts'][0]['quote'] = '明确离线测试长原文。' * 500
    large = json.loads(build_ai_context(archive))
    assert 'F_revenue_2024' in large['excerpt_truncated']
    assert len(large['facts'][0]['quote']) <= 1000
    small_text = build_ai_context(archive, max_chars=1800)
    small = json.loads(small_text)
    assert len(small_text) <= 1800 and small['omitted']['facts'] > 0
    assert 'history' not in small and 'changes' not in small
    assert all(set(r['input_ids']) <= {f['id'] for f in small['facts']} for r in small['calculations'])
    assert '不把模型生成的数值称为程序计算' in small['instruction']


def test_ai_reference_validation_is_not_semantic_validation(archive):
    result = validate_ai_answer(archive, '测试净利率见[C_net_profit_margin_2025]，收入见[F_revenue_2025]。')
    assert result['valid'] and not result['semantic_verified']
    assert not validate_ai_answer(archive, '没有引用的回答')['valid']
    unknown = validate_ai_answer(archive, '测试[F_missing]与[F_revenue_2025]')
    assert not unknown['valid'] and unknown['invalid_refs'] == ['F_missing']
    assert not validate_ai_answer(archive, {'report': '测试', 'refs': [123]})['valid']
    assert not validate_ai_answer(archive, '测试[F_revenue_2025]', allowed_refs=[])['valid']
    fact(archive, 'net_profit').update(value=None, status='missing')
    assert not validate_ai_answer(archive, '测试[C_net_profit_margin_2025]')['valid']


def test_scenario_reference_requires_recalculable_assumptions(archive):
    answer = '测试提升情景[H_profit_uplift_2025]'
    assert not validate_ai_answer(archive, answer)['valid']
    assert not validate_ai_answer(archive, answer, allowed_refs=['H_profit_uplift_2025'])['valid']
    scenario = profit_uplift(archive, '2025', '1')
    assert validate_ai_answer(archive, answer, scenario=scenario)['valid']
    fact(archive, 'revenue').update(value=None, status='missing')
    assert not validate_ai_answer(archive, answer, scenario=scenario)['valid']


def test_report_uses_actual_values_and_exports_with_existing_docx_writer(archive):
    report = build_report(archive)
    assert report['metadata']['mode'] == 'evidence_archive'
    assert report['metadata']['data_version'] == 1
    assert '不是本次实时联网生成' in report['markdown']
    assert 'F_revenue_2025' in report['markdown'] and '10.0000%' in report['markdown']
    assert '测试第1页' in report['markdown'] and 'https://example.com/offline-fixture.pdf' in report['markdown']
    from reporting import export_docx
    payload = export_docx(report)
    with zipfile.ZipFile(BytesIO(payload)) as doc:
        text = doc.read('word/document.xml').decode('utf-8')
    assert '虚构测试档案' in text and 'F_revenue_2025' in text


def test_additional_ratios_and_profit_bridge_are_recalculated_and_checked(archive):
    def add(metric, year, value):
        row = deepcopy(fact(archive, 'revenue', year))
        row.update(id='F_' + metric + '_' + year, metric=metric, value=value,
                   quote='明确虚构离线测试补充指标：' + value + '万元。')
        archive['facts'].append(row)
    for metric, before, after in [('total_profit', '13', '16'), ('income_tax_expense', '3', '5'),
                                  ('attributable_net_profit', '1', '2'), ('restricted_cash', '20', '30'),
                                  ('cash_and_bank', '50', '100'), ('segment_it_products_revenue', '20', '30'),
                                  ('segment_it_products_cost', '18', '24')]:
        add(metric, '2024', before); add(metric, '2025', after)
    result = rows(archive)
    assert result['C_attributable_profit_share_2025']['value'] == '18.1818'
    assert result['C_restricted_cash_ratio_2025']['value'] == '30.0000'
    assert result['C_operating_cash_flow_yoy_2025']['value'] == '175.0000'
    assert result['C_total_profit_change_2025']['value'] == '30000.00'
    assert result['C_income_tax_expense_change_2025']['value'] == '20000.00'
    assert result['C_net_profit_change_2025']['value'] == '10000.00'
    bridge = result['C_net_profit_bridge_2025']
    assert bridge['value'] == '10000.00' and bridge['unit'] == '元'
    assert len(bridge['input_ids']) == 6 and bridge['reconciliation_difference'] == '0'
    assert result['C_segment_it_products_revenue_yoy_2025']['value'] == '50.0000'
    assert result['C_segment_it_products_gross_margin_2025']['value'] == '20.0000'
    assert '30000.00元' in export_markdown(archive) and '30000.00%' not in export_markdown(archive)
    fact(archive, 'net_profit')['value'] = '12'
    broken = rows(archive)['C_net_profit_bridge_2025']
    assert broken['value'] is None and broken['status'] == 'unavailable'
    assert broken['reconciliation_difference'] == '-10000'


def test_curated_archive_context_keeps_core_calculations_with_real_input_records():
    # Reads the local curated archive; no new source fetch or external model invocation.
    path = Path(__file__).resolve().parents[1] / 'data' / 'changhong.json'
    case = load_case(path, trusted=True)
    core_metrics = {'revenue_yoy', 'net_profit_yoy', 'net_profit_margin', 'cash_conversion', 'debt_ratio'}
    expected = {r['id'] for r in calculate_case(case) if r['metric'] in core_metrics}
    assert len(expected) == 13
    case_facts = {f['id']: f for f in case['facts']}
    for budget in (24000, 18000, 12000):
        encoded = build_ai_context(case, budget); context = json.loads(encoded)
        assert len(encoded) <= budget
        assert expected <= {r['id'] for r in context['calculations']}
        included = {f['id']: f for f in context['facts']}
        assert {'F_revenue_2025', 'F_net_profit_2025', 'F_operating_cash_flow_2025',
                'F_total_assets_2025', 'F_total_liabilities_2025'} <= set(included)
        assert all(set(r['input_ids']) <= set(included) for r in context['calculations'])
        assert all(f['value'] == case_facts[f['id']]['value'] for f in included.values())
        assert context['omitted']['facts'] == len(case['facts']) - len(included)
    result = rows(case)
    assert result['C_net_profit_margin_2025']['value'] == '1.1466'
    assert result['C_net_profit_bridge_2025']['value'] == '-183043943.44'
    assert result['C_net_profit_bridge_2025']['reconciliation_difference'] == '0.00'
    for finding in case['findings']:
        for ref in finding['refs']:
            if ref.startswith('C_'): assert result[ref]['status'] == 'valid'


def test_history_limit_refuses_new_version_instead_of_deleting_older_evidence(archive):
    case = archive
    for number in range(20):
        replacement = deepcopy(fact(case, 'revenue')); replacement['value'] = str(120 + number)
        case = apply_update(case, {'facts': [replacement]})
    before = dump_case(case)
    replacement = deepcopy(fact(case, 'revenue')); replacement['value'] = '999'
    with pytest.raises(CaseValidationError, match='不自动删除历史'):
        apply_update(case, {'facts': [replacement]})
    assert dump_case(case) == before and len(case['history']) == 20
