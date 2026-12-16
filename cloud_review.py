"""Read-only public case review. This module cannot dispatch requests or read keys."""

from datetime import datetime
from decimal import Decimal
import json
from pathlib import Path

from cloud_budget import check_price, token_cost, MAX_INPUT, MAX_OUTPUT, MAX_COST
from cloud_catalog import ROSTER, matches_route
from independent_panel import digest
from providers import diagnostic_id, now
from reporting import redact
from signoff import OPTIONS
from study_examples import fingerprint, report_for

ROOT = Path(__file__).resolve().parent / '.strategy_runtime' / 'day26'
REVISION_ROOT = ROOT.with_name('day28')
CASE = {'code': 'changhong', 'benchmark_version': 1}
SEATS = ('GPT', 'Claude', 'Gemini', 'Grok', 'DeepSeek', 'Kimi')
STATUSES = {
    'waiting': '尚未请求',
    'unavailable': '端点未核准',
    'not_listed': '专用凭据未确认此型号',
    'reserved': '已预留，回执待核',
    'stopped': '提前停止，未请求',
    'received': '回执有效',
    'http_401': '身份验证失败',
    'http_402': '额度不足',
    'http_403': '访问受限',
    'http_404': '未找到合规端点',
    'http_429': '请求受限',
    'timeout': '等待超时',
    'network_error': '连接失败',
    'response_invalid': '响应无法核对',
    'incomplete': '回答未完成',
    'model_mismatch': '返回型号不符',
    'provider_mismatch': '服务商不符',
    'billing_unconfirmed': '计费渠道待核',
    'usage_invalid': '用量待核',
    'cost_exceeded': '费用异常',
    'vote_invalid': '意见无效',
    'duplicate': '回执重复',
    'error': '请求未通过核验',
}
NOT_SENT = {'waiting', 'stopped', 'unavailable', 'not_listed'}


def public_case(p):
    return p.get('study_example') == CASE


def brief():
    """No visitor state, user text, uploaded material or earlier votes in this interface."""
    doc = report_for({'study_example': dict(CASE)})
    lines = [doc['subject'] + '　' + doc['period'], doc['question'], doc['summary']]
    for section in doc['sections'][:3]:
        lines += [section['title'], section['body'], ' | '.join(section['columns'])]
        lines.extend(' | '.join(row) for row in section['rows'])
        lines.append(section['note'])
    lines.extend('　'.join(row) for row in doc['checks'])
    lines += ['研究限制及待核事项', *doc['gaps']]
    for ref in doc['sources']:
        lines.extend((f'[{ref["id"]}] {ref["title"]}', ref['locator'], ref['excerpt']))
    return {'version': fingerprint(doc), 'text': '\n'.join(lines)}


def manuscript(revision=False):
    if revision:
        from dispute_review import packet
        data = packet()
        if any(issue['decision']['pending'] for issue in data['issues']):
            raise ValueError('仍有未决事项，暂缓复审。')
        return data['revised']
    return brief()


def original_receipts():
    from dispute_review import archive
    return {seat['receipt_hash'] for seat in archive()['original']['seats']}


def messages(revision=False):
    options = '\n'.join(f'{k} {decision} · {why}' for k, (decision, why) in OPTIONS.items())
    return [
        {
            'role': 'system',
            'content': '独立审阅四川长虹上市公司财务摘要。只依据本次资料检查论据与复算，'
            '表格按亿元四舍五入，精确原值优先。不得假称已阅读链接原文，不要替其他人投票。',
        },
        {
            'role': 'user',
            'content': manuscript(revision)['text']
            + '\n请选择一项。\n'
            + options
            + '\n仅输出 JSON，choice 为一个选项字母，reason 用不超过 120 个汉字解释，'
            '至少指出一项可核对的数据、公式或具体缺口，引用资料时列明编号。',
        },
    ]


def new_record(rows, *, revision=False):
    record = dict(
        schema=2 if revision else 1,
        inspected=now(),
        version=manuscript(revision)['version'],
        prompt=digest(messages(revision)),
        catalog=rows,
        votes=[dict(status='waiting' if s['ok'] else 'unavailable') for s in rows],
    )
    summary(record)
    return record


def _check(condition):
    if not condition:
        raise ValueError('会审记录与本版公开稿不符或记录不完整。')


def _amount(usage):
    _check(
        isinstance(usage, dict)
        and set(usage) == {'prompt_tokens', 'completion_tokens', 'total_tokens', 'cost'}
    )
    _check(
        all(
            type(usage[x]) is int and usage[x] >= 0
            for x in ('prompt_tokens', 'completion_tokens', 'total_tokens')
        )
    )
    _check(type(usage['cost']) in (int, float))
    cost = Decimal(str(usage['cost']))
    _check(cost.is_finite() and cost >= 0)
    return cost


def _check_vote(row, vote, seen):
    _check(
        set(vote) == {'status', 'actual_model', 'provider', 'response_id', 'choice', 'reason', 'usage', 'at'}
    )
    _check(
        vote['actual_model'] in (row['model'], row['canonical_slug'])
        and vote['provider'] == row['provider_name']
    )
    rid = diagnostic_id(vote['response_id'])
    _check(rid and rid not in seen and vote['choice'] in OPTIONS)
    seen.add(rid)
    why = vote['reason']
    _check(isinstance(why, str) and why.strip() and len(why) <= 500 and redact(why) == why)
    usage = vote['usage']
    amount = _amount(usage)
    n, m = usage['prompt_tokens'], usage['completion_tokens']
    _check(0 < n <= MAX_INPUT and 0 < m <= MAX_OUTPUT and n + m == usage['total_tokens'])
    upper = token_cost(row, n, m)
    _check(amount <= MAX_COST and amount <= upper + Decimal('.000000001'))


def summary(record):
    """Count only independently verified, unique receipts for the current public version."""
    _check(
        set(record) == {'schema', 'inspected', 'version', 'prompt', 'catalog', 'votes'}
        and type(record['schema']) is int and record['schema'] in (1, 2)
    )
    _check(datetime.fromisoformat(record['inspected']).tzinfo is not None)
    revision = record['schema'] == 2
    prompt = messages(revision)
    _check(record['version'] == manuscript(revision)['version'] and record['prompt'] == digest(prompt))
    rows, votes = record['catalog'], record['votes']
    _check(len(rows) == len(votes) == len(ROSTER) == len(SEATS) == 6)
    _check(tuple(r['family'] for r in rows) == SEATS)
    _check(len({r['canonical_slug'] for r in rows}) == 6 and len({r['model'] for r in rows}) == 6)
    seen = set()
    blocked = original_receipts() if revision else set()
    cost = Decimal(0)
    requests = unknown = agreed = 0
    for row, vote in zip(rows, votes):
        _check(
            matches_route(row) and type(row['ok']) is bool and row['ok'] == (row['status'] == 'catalog_ok')
        )
        _check(not row['ok'] or check_price(row, prompt))
        status = vote['status']
        _check(status in STATUSES and (status == 'unavailable') == (not row['ok']))
        if status in NOT_SENT:
            _check(set(vote) == {'status'})
            continue
        _check(datetime.fromisoformat(vote['at']).tzinfo is not None)
        requests += 1
        if status == 'received':
            if revision:
                vote = dict(vote)
                _check(vote.pop('manuscript', None) == record['version'])
                _check(vote.pop('prompt', None) == record['prompt'])
                _check(digest(vote['response_id']) not in blocked)
            _check_vote(row, vote, seen)
            agreed += int(vote['choice'] == 'A')
        else:
            _check(set(vote) <= {'status', 'at', 'usage', 'actual_model'})
            _check('actual_model' not in vote or diagnostic_id(vote['actual_model']))
        if vote.get('usage') is None:
            unknown += 1
        else:
            cost += _amount(vote['usage'])
    return dict(
        valid=len(seen),
        agreed=agreed,
        complete=len(seen) == 6,
        unanimous=agreed == 6,
        attempts=requests,
        unpriced=unknown,
        known_usd=format(cost, 'f'),
        eligible=sum(r['ok'] for r in rows),
    )


def read_record(root=None, *, revision=False):
    """Once a trial starts, never obscure it with a newer catalogue-only check."""
    if root is None:
        root = REVISION_ROOT if revision else ROOT
    trial = root / 'trial'
    path = trial / 'review.json' if trial.exists() else root / 'catalog.json'
    if not path.exists() and not trial.exists():
        return None
    try:
        _check(path.stat().st_size < 100000)
        wrapped = json.loads(path.read_text(encoding='utf-8'))
        record = wrapped['record']
        _check(digest(record) == wrapped['digest'])
        _check(record['schema'] == (2 if revision else 1))
        totals = summary(record)
        _check(not totals['attempts'] or path.parent == trial)
        return record
    except (ValueError, KeyError, TypeError, OSError, AttributeError, RecursionError, ArithmeticError):
        raise ValueError('无法核对本版公开稿的云端会审记录，暂不展示投票。') from None


def public_result(record):
    """No account data, raw provider request IDs or private project references."""
    from changhong_finance import review_checks

    totals = summary(record)
    seats = []
    for row, v in zip(record['catalog'], record['votes']):
        status = v['status']
        seat = dict(family=row['family'], status=STATUSES[status])
        if status == 'received':
            seat.update(
                model=v['actual_model'],
                provider=v['provider'],
                choice=OPTIONS[v['choice']][0],
                reason=v['reason'],
                receipt_hash=digest(v['response_id']),
            )
        if v.get('usage'):
            seat['usage'] = v['usage']
        if v.get('at'):
            seat['at'] = v['at']
        seats.append(seat)
    return dict(
        scope='四川长虹 600839 公开财务摘要，不含项目修订、上传资料与私人追问',
        manuscript=manuscript(record['schema'] == 2),
        prompt_sha256=record['prompt'],
        checked=record['inspected'],
        totals=totals,
        seats=seats,
        # A separate, reproducible annotation. Never part of the submitted prompt or a ballot.
        post_review_checks=review_checks() if totals['complete'] and record['schema'] == 1 else None,
    )
