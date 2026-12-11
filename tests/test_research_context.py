"""Local context sizing and record-integrity tests; no network or model calls."""
from copy import deepcopy
import json

import pytest

from providers import ServiceError, research_response_format
from research_context import PREFIX, build_research_messages


def state():
    return {'company': '广东顶固集创家居股份有限公司', 'identity': '300749.SZ，上市公司合并',
            'question': '分析近三年财务状况和投资路径', 'dates': {'periods': ['2023', '2024', '2025']},
            'plan': [{'id': 't1', 'status': 'in_progress', 'question': '核对财务报表',
                      'tools': ['read', 'extract'], 'depends_on': []}],
            'facts': [], 'calculations': [], 'last_result': {}, 'sources': [],
            'search_results': [], 'recent_conversation': [], 'context_limits': []}


def decoded(messages):
    assert messages[0]['role'] == 'system' and messages[1]['role'] == 'user'
    return json.loads(messages[1]['content'].removeprefix(PREFIX))


def size(messages):
    return len(json.dumps(messages, ensure_ascii=False).encode('utf-8'))


def fact(number=1, quote='2025 年营业收入 846,889,988.87 元。'):
    return {'id': f'F{number}', 'company': '广东顶固集创家居股份有限公司', 'metric': '营业收入',
            'value': '846889988.87', 'unit': '元', 'currency': '人民币', 'period': '2025',
            'period_type': '完整财年', 'scope': '合并', 'source_id': 'S1', 'locator': '第 74 页',
            'quote': quote, 'status': 'verified', 'reasons': []}


def test_small_state_keeps_complete_financial_records_and_does_not_mutate_input():
    snapshot = state(); snapshot['facts'] = [fact()]
    snapshot['calculations'] = [{'id': 'C1', 'input_ids': ['F1'], 'value': '8468899.8887',
                                'formula': '846889988.87 × 0.01', 'status': 'valid'}]
    original = deepcopy(snapshot)
    messages = build_research_messages('只使用当前证据', snapshot)
    assert decoded(messages) == snapshot == original
    assert size(messages) <= 50000


def test_large_chinese_pdf_preserves_current_page_window_not_document_beginning():
    snapshot = state()
    window = '第74页 合并利润表 单位：人民币元\n' + ''.join(
        f'2025 年营业收入第 {i} 行 846,889,988.87 元；本行为测试排版数据。\n' for i in range(600))
    snapshot['sources'] = [{'id': 'S1', 'url': 'https://example.com/report.pdf',
        'title': '年度报告', 'text': '第一页：与当前财务定位无关的目录。\n' * 2000, 'truncated': True}]
    snapshot['last_result'] = {'source_id': 'S1', 'page': 74, 'cached': True, 'text': window}
    before = deepcopy(snapshot)
    messages = build_research_messages('只提取完整原文行。' * 100, snapshot)
    sent = decoded(messages)
    assert size(messages) <= 50000
    assert snapshot == before
    assert sent['last_result']['source_id'] == 'S1' and sent['last_result']['page'] == 74
    assert sent['last_result']['text'].startswith('第74页 合并利润表')
    assert '第一页' not in sent['last_result']['text']
    assert 'text' not in sent['sources'][0]
    assert sent['sources'][0]['context_text_in_last_result'] is True
    assert sent['last_result']['text'] in window
    assert sent['last_result']['text'].endswith(('\n', '。', '；'))
    assert sent['last_result']['context_original_characters']['text'] == len(window)
    assert any('省略部分未提供' in note for note in sent['context_limits'])


def test_duplicate_extraction_result_keeps_full_canonical_facts_and_error_flags():
    snapshot = state()
    snapshot['facts'] = [fact(i, '2025年完整原文财务数据 846889988.87 元。' * 20) for i in range(15)]
    snapshot['last_result'] = {'facts': deepcopy(snapshot['facts']), 'needs_followup': True,
                               'error': '部分来源需要核对'}
    messages = build_research_messages('research', snapshot)
    sent = decoded(messages)
    assert sent['facts'] == snapshot['facts']
    assert sent['last_result']['fact_ids'] == [f'F{i}' for i in range(15)]
    assert 'facts' not in sent['last_result'] and sent['last_result']['needs_followup']
    assert sent['last_result']['error'] == snapshot['last_result']['error']
    assert size(messages) <= 50000


def test_changed_last_result_financial_record_is_not_deduplicated():
    snapshot = state(); snapshot['facts'] = [fact()]
    latest = fact(); latest['status'] = 'needs_review'; latest['reasons'] = ['币种待核对']
    snapshot['last_result'] = {'facts': [latest], 'needs_followup': True}
    sent = decoded(build_research_messages('research', snapshot))
    assert sent['last_result']['facts'] == [latest]
    assert sent['facts'] == [fact()]


def test_sources_searches_history_shrink_before_current_read_window():
    snapshot = state()
    current = '第 8 页 2025 年收入 846,889,988.87 元。\n'
    snapshot['last_result'] = {'source_id': 'S1', 'page': 8, 'text': current}
    snapshot['sources'] = [{'id': f'S{i}', 'url': f'https://example.com/{i}.pdf',
                            'text': '旧原文目录。\n' * 5000} for i in range(1, 9)]
    snapshot['search_results'] = [{'url': f'https://example.com/search/{i}', 'title': '公开原文',
                                  'snippet': '搜索摘要不能代替原文。\n' * 300} for i in range(12)]
    snapshot['recent_conversation'] = [{'role': 'user', 'content': '过往讨论。\n' * 2000} for _ in range(10)]
    snapshot['last_successful_report'] = {'run_id': 'earlier', 'report': '旧回答并非证据。\n' * 3000,
                                        'provenance': '历史模型回答，不是新证据'}
    sent_messages = build_research_messages('research', snapshot)
    sent = decoded(sent_messages)
    assert sent['last_result'] == snapshot['last_result']
    assert sent['company'] == snapshot['company'] and sent['plan'] == snapshot['plan']
    assert [s['id'] for s in sent['sources']] == [f'S{i}' for i in range(1, 9)]
    assert [r['url'] for r in sent['search_results']] == [r['url'] for r in snapshot['search_results']]
    assert sent['last_successful_report']['run_id'] == 'earlier'
    assert sent['context_limits'] and size(sent_messages) <= 50000


def test_json_escaping_multibyte_text_and_transport_headroom_are_counted():
    snapshot = state()
    snapshot['last_result'] = {'source_id': 'S1', 'page': 72, 'text':
        '合并报表："2025"\\人民币元 1,234,567,890.123456。\n' * 3000}
    messages = build_research_messages('只输出一个合法动作。' * 200, snapshot)
    assert size(messages) <= 50000
    # Include the adapter's final instruction and the actual outer schema/policy
    # to verify the helper leaves space within the showcase's 60 KB wire limit.
    messages.append({'role': 'system', 'content': '严格输出 action 和 arguments_json，仅一个动作。' * 10})
    payload = {'model': 'openai/gpt-4.1-mini', 'messages': messages, 'max_tokens': 2000,
               'response_format': research_response_format(), 'stream': False, 'plugins': [],
               'provider': {'only': ['openai'], 'data_collection': 'deny', 'require_parameters': True,
                            'allow_fallbacks': False, 'max_price': {'prompt': .4, 'completion': 1.6}}}
    assert len(json.dumps(payload, ensure_ascii=False).encode()) < 60000
    sent = decoded(messages[:2])['last_result']['text']
    assert sent.endswith(('。', '\n'))
    assert sent.count('1,234,567,890.123456') == sent.count('合并报表')


def test_cannot_fit_complete_financial_records_fails_instead_of_dropping_fields():
    snapshot = state(); snapshot['facts'] = [fact(i, '完整财务证据。' * 1000) for i in range(10)]
    original = deepcopy(snapshot)
    with pytest.raises(ServiceError) as error: build_research_messages('research', snapshot)
    assert error.value.code == 'context_limit'
    assert snapshot == original


def test_oversized_unbroken_read_row_is_not_cut_through_numeric_value():
    snapshot = state()
    snapshot['last_result'] = {'source_id': 'S1', 'page': 77,
                               'text': '1234567890' * 10000}
    with pytest.raises(ServiceError) as error: build_research_messages('research', snapshot)
    assert error.value.code == 'context_limit'


@pytest.mark.parametrize('limit', [0, -1, True, 1000, '50000'])
def test_invalid_byte_limits_are_rejected(limit):
    with pytest.raises(ServiceError) as error: build_research_messages('research', state(), limit)
    assert error.value.code == 'context_limit'


def test_system_and_current_question_are_never_silently_truncated():
    snapshot = state(); snapshot['question'] = '完整问题' * 20000
    with pytest.raises(ServiceError): build_research_messages('research', snapshot)
    with pytest.raises(ServiceError): build_research_messages('系统要求' * 20000, state())
