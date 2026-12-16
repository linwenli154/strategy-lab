"""Owner-written, explicitly confirmed editorial notes. Never model inputs."""

from datetime import datetime
import hashlib
import json
import re
from zoneinfo import ZoneInfo
from reporting import public_text, redact

FIELDS = {'name': 40, 'judgment': 1600, 'dissent': 1200, 'plan': 1200}


def _digest(data):
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()
    ).hexdigest()


def _validate_text(name, text):
    if (
        type(text) is not str
        or len(text) > FIELDS[name]
        or re.search(r'[\x00-\x08\x0b-\x1f\x7f\u202a-\u202e\u2066-\u2069]', text)
        or ('\n' in text and name == 'name')
    ):
        raise ValueError('请检查输入长度与特殊字符，署名请保持在一行。')
    if redact(text) != text:
        raise ValueError('请先移除疑似凭据，再确认署名。')
    if name in ('name', 'judgment') and not text.strip():
        raise ValueError('请填写署名和个人判断。')


def validated(ledger, projects):
    """Validate before display and before writing the encrypted owner metadata."""
    if type(ledger) is not dict:
        raise ValueError
    for pid, records in ledger.items():
        if pid not in projects or type(records) is not dict or len(records) > 60:
            raise ValueError
        for basis, item in records.items():
            if (
                not re.fullmatch('[a-f0-9]{64}', basis)
                or type(item) is not dict
                or set(item) != set(FIELDS) | {'at', 'receipt'}
                or not isinstance(item['at'], str)
            ):
                raise ValueError
            datetime.fromisoformat(item['at'])
            for k in FIELDS:
                _validate_text(k, item[k])
            if item['receipt'] != _digest([pid, basis, item['at'], *[item[k] for k in FIELDS]]):
                raise ValueError
    return ledger


def confirm(ledger, pid, basis, values, *, confirmed):
    if confirmed is not True:
        raise ValueError('请先核对本人填写的内容并勾选确认。')
    item = {}
    for k in FIELDS:
        text = values.get(k, '')
        _validate_text(k, text)
        item[k] = text.strip()
    if basis not in ledger.get(pid, {}) and len(ledger.get(pid, {})) >= 60:
        raise ValueError('本项目已保存 60 份个人观点，请先移除不再需要的观点。')
    item['at'] = datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(timespec='seconds')
    item['receipt'] = _digest([pid, basis, item['at'], *[item[k] for k in FIELDS]])
    validated({pid: {basis: item}}, {pid})
    ledger.setdefault(pid, {})[basis] = item
    return item


def withdraw(ledger, pid, basis):
    ledger.get(pid, {}).pop(basis, None)
    if not ledger.get(pid):
        ledger.pop(pid, None)


def attach(doc, pid, ledger):
    """A byline never becomes a vote, an approved amendment or part of the underlying draft."""
    basis = doc['basis']
    item = ledger.get(pid, {}).get(basis)
    if not item:
        return doc
    validated({pid: {basis: item}}, {pid})
    when = datetime.fromisoformat(item['at']).strftime('%Y-%m-%d %H:%M')
    parts = [
        f"署名　{item['name']}　 /　{when}（北京时间）",
        '由用户本人撰写并确认。此附注独立于原始资料及模型审议。',
        '个人判断　' + item['judgment'],
    ]
    if item['dissent']:
        parts.append('异议与保留意见　' + item['dissent'])
    if item['plan']:
        parts.append('验证计划　' + item['plan'])
    return dict(
        doc, author_note=public_text('\n\n'.join(parts)), edition=doc['edition'] + ' · 个人附注 ' + item['receipt'][:8]
    )
