"""Bound the model's evidence window without altering stored research records.

This module makes no requests. It keeps whole financial records and trims only
unstructured context at complete line/sentence boundaries. Omitted source text
remains in the run's source cache and must be requested again when needed.
"""
from __future__ import annotations

from copy import deepcopy
import json
import re

from providers import ServiceError


PREFIX = '当前执行状态与证据数据：\n'


def _messages(system, state):
    return [{'role': 'system', 'content': system},
            {'role': 'user', 'content': PREFIX + json.dumps(state, ensure_ascii=False, default=str)}]


def _size(system, state):
    # Match the transport's ordinary JSON spacing, including escaped inner JSON.
    return len(json.dumps(_messages(system, state), ensure_ascii=False).encode('utf-8'))


def _note(state, text):
    notes = state.setdefault('context_limits', [])
    if not isinstance(notes, list):
        raise _limit_error()
    if text not in notes:
        notes.append(text)


def _limit_error():
    return ServiceError('当前完整任务与财务记录超出单次分析范围，请缩小问题或分段读取原文；'
                        '未截断财务字段，也未发送超限模型请求。', code='context_limit')


def _units(text):
    # Do not split decimal points, signs, thousands separators, or table rows.
    # A long unbroken line is omitted as a whole, never sliced through a number.
    return [part for line in text.splitlines(keepends=True)
            for part in re.split(r'(?<=[。！？；])', line) if part]


def _prefix(text, byte_limit):
    parts = []
    used = 0
    for part in _units(text):
        length = len(part.encode('utf-8'))
        if used + length > byte_limit:
            break
        parts.append(part)
        used += length
    return ''.join(parts)


def _excerpt(state, row, field, byte_limit):
    text = row.get(field)
    if not isinstance(text, str) or len(text.encode('utf-8')) <= byte_limit:
        return
    row[field] = _prefix(text, byte_limit)
    row.setdefault('context_original_characters', {}).setdefault(field, len(text))
    fields = row.setdefault('context_omitted_fields', [])
    if field not in fields:
        fields.append(field)
    _note(state, '部分原文、搜索摘要或历史回答仅提供完整行/句摘录；省略部分未提供给本轮模型，'
                '不得声称已读。需要更多依据时按来源 ID 和当前页码重新定位读取。')


def _deduplicate_result(state):
    result = state.get('last_result')
    if not isinstance(result, dict):
        return
    source_id = result.get('source_id')
    if source_id and isinstance(result.get('text'), str) and result['text']:
        for source in state.get('sources', []):
            if isinstance(source, dict) and source.get('id') == source_id and 'text' in source:
                # The latest selected page/window takes precedence over page 1.
                source.pop('text')
                source['context_text_in_last_result'] = True
                _note(state, '当前来源全文不在 sources 中重复发送；last_result.text 是本轮当前读取页或窗口，'
                            'source_id、page 和来源元信息保持有效；其他页未包含在该窗口中。')
    if isinstance(result.get('facts'), list):
        canonical = {f.get('id'): f for f in state.get('facts', []) if isinstance(f, dict) and f.get('id')}
        rows = result['facts']
        if rows and all(isinstance(row, dict) and row.get('id') in canonical
                        and row == canonical[row['id']] for row in rows):
            result['fact_ids'] = [row['id'] for row in rows]
            result.pop('facts')
            result['context_records_in_facts'] = True
            _note(state, 'last_result 中重复的财务记录仅保留编号；完整字段、数值、原句和校验理由仍在 facts。')


def build_research_messages(system, snapshot, max_bytes=50_000):
    """Return system/user messages whose complete JSON is within max_bytes.

    Reserve transport headroom separately (50 KB messages for a 60 KB payload).
    Never mutate snapshot, discard financial facts/calculations, or alter the
    company, question, plan and current task. If these complete records alone do
    not fit, fail before a model request instead of truncating their JSON/data.
    """
    if (not isinstance(system, str) or not isinstance(snapshot, dict)
            or type(max_bytes) is not int or max_bytes < 1024):
        raise _limit_error()
    state = deepcopy(snapshot)
    _deduplicate_result(state)
    if _size(system, state) <= max_bytes:
        return _messages(system, state)

    sources = [s for s in state.get('sources', []) if isinstance(s, dict)]
    searches = [s for s in state.get('search_results', []) if isinstance(s, dict)]
    for row in sources:
        _excerpt(state, row, 'text', 2048)
    for row in searches:
        _excerpt(state, row, 'snippet', 1024)
    if _size(system, state) <= max_bytes:
        return _messages(system, state)

    prior = state.get('last_successful_report')
    if isinstance(prior, dict):
        _excerpt(state, prior, 'report', 4096)
    conversation = state.get('recent_conversation')
    if isinstance(conversation, list):
        while len(conversation) > 1 and _size(system, state) > max_bytes:
            conversation.pop(0)
            _note(state, '更早的完整历史对话已省略；当前问题、任务、财务事实和计算记录保持完整。')
    if _size(system, state) <= max_bytes:
        return _messages(system, state)

    # Preserve IDs/URLs/titles and all financial records; raw excerpts have lower
    # priority than the current selected read window and its exact page marker.
    for row in sources:
        _excerpt(state, row, 'text', 0)
    for row in searches:
        _excerpt(state, row, 'snippet', 0)
    if isinstance(prior, dict):
        _excerpt(state, prior, 'report', 0)
    if isinstance(conversation, list) and conversation and _size(system, state) > max_bytes:
        conversation.clear()
        _note(state, '历史对话已省略以保留当前读取窗口；不能将未提供的旧回答当作证据。')

    result = state.get('last_result')
    if _size(system, state) > max_bytes and isinstance(result, dict) and isinstance(result.get('text'), str):
        original = result['text']
        units = _units(original)
        _excerpt(state, result, 'text', 0)
        # Choose the longest prefix of whole units by measuring final messages,
        # not character counts. Escapes and multibyte Chinese are both included.
        low, high = 0, len(units)
        while low < high:
            middle = (low + high + 1) // 2
            result['text'] = ''.join(units[:middle])
            if _size(system, state) <= max_bytes:
                low = middle
            else:
                high = middle - 1
        result['text'] = ''.join(units[:low])
        if original.strip() and not result['text'].strip():
            raise _limit_error()
    if _size(system, state) > max_bytes:
        raise _limit_error()
    return _messages(system, state)
