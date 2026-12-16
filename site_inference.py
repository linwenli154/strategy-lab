"""Small, bounded on-site Q&A. No agent tools, network prompts or generated arithmetic."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request

from providers import ServiceError

MODEL = 'Qwen/Qwen2.5-0.5B-Instruct-Q4_K_M'
_REV = '9217f5db79a29953eb74d5343926648285ec7e67'
_URL = ('https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/' + _REV
        + '/qwen2.5-0.5b-instruct-q4_k_m.gguf')
_SHA = '74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db'
_SIZE = 491400032
_state = 'idle'
_retry = 0
_gate = threading.Lock()
_in_use = threading.Lock()


def _cache():
    from service_usage import workspace_directory
    return workspace_directory() / 'inference' / (_SHA + '.gguf')


class _Redirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        address = urlsplit(newurl)
        host = address.hostname or ''
        if (address.scheme != 'https' or address.username is not None or address.password is not None
                or address.port not in (443, None)
                or not (host in ('hf.co', 'huggingface.co') or host.endswith(('.hf.co', '.huggingface.co')))):
            raise ValueError('Model source changed')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _valid(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size != _SIZE:
        return False
    with path.open('rb') as src:
        return hashlib.file_digest(src, 'sha256').hexdigest() == _SHA


def _install(path):
    """Fixed public data file only. No account tokens, telemetry or model-supplied code."""
    folder = path.parent
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if folder.is_symlink() or folder.stat().st_uid != os.getuid() or folder.stat().st_mode & 0o077:
        raise PermissionError
    if _valid(path):
        return
    client = build_opener(_Redirect)
    request = Request(_URL, headers={'Accept-Encoding': 'identity'})
    deadline = time.monotonic() + 240
    temp = None
    try:
        with client.open(request, timeout=30) as response, tempfile.NamedTemporaryFile(dir=folder, delete=False) as out:
            temp = Path(out.name)
            if response.status != 200:
                raise ValueError
            while out.tell() <= _SIZE:
                if time.monotonic() > deadline:
                    raise TimeoutError
                block = response.read(min(1 << 20, _SIZE - out.tell() + 1))
                if not block:
                    break
                out.write(block)
        if not _valid(temp):
            raise ValueError('Model integrity check failed')
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def _prepare():
    global _state, _retry
    try:
        path = _cache()
        _install(path)
        # Verify the runtime and ABI in a disposable process before offering the route.
        _generate(path, dict(system='用中文回复。', prompt='请说你好。'), 40)
        state = 'ready'
    except Exception:
        state = 'unavailable'
    with _gate:
        _state, _retry = state, time.monotonic() + 600


def warmup():
    """Only invoked by the enabled free deployment. Never block startup or a guest."""
    global _state
    if (sys.platform != 'linux' or platform.machine() != 'x86_64'
            or importlib.util.find_spec('xllamacpp') is None):
        return 'off'
    with _gate:
        if _state in ('idle', 'unavailable') and time.monotonic() >= _retry:
            _state = 'preparing'
            threading.Thread(target=_prepare, daemon=True, name='public-model-init').start()
        return _state


def _prior(run):
    answers = [m.get('content', '') for m in run.get('conversation', [])
               if m.get('role') == 'assistant' and not m.get('sensitive')]
    if not answers:
        return ''
    return '上轮建议仅供衔接：' + re.sub(r'\[S\d+\]', '', answers[-1].split('AI 核查建议\n')[-1])[:110] + '\n'


def task_for(run, local):
    """Route narrow, independently checkable tasks only. Never trim away a long user constraint."""
    question = run.get('question', '').strip()
    if not question or len(question) > 240:
        return
    refs = []
    check = None
    if local:
        check = run.get('table_check')
        if not check or len(check['text']) > 190 or len(check['labels']) != 1:
            return
        system = '你是经营分析助手，使用中文给出建议，不要添加数字。'
        datum = check['text']
        found = re.fullmatch(r'按「(.+?)」比较全部 \d+ 行，(最大|最小)值为 (.+?)，对应「(.+?)」为(.+)。', datum)
        if found:
            metric, side, value, dim, name = found.groups()
            quantity = re.fullmatch(r'(.+?)[（(]([^()（）]+)[）)]', metric)
            if quantity:
                metric, unit = quantity.groups()
                value += unit
            rank = ('最多' if side == '最大' else '最少') if metric.endswith('数') else side
            datum = f'{name}{metric}{rank}，共{value}。'
        dispatch = ('发货' in question and '门店' in check['text'] and re.search('安排|建议|拣货|调度', question))
        if dispatch and not re.search(r'若|假设|时限|时间|小时|优先级|成本|排除|库存|约束|[0-9]', question):
            # A bounded restatement of the calculated rank, plus one suggestion.
            # Do not let a small model improvise dates, times or shipment volumes.
            system = '请用一句话给出具体发货建议，保留原始店名和数量。'
            prompt = datum + '如何安排拣货？'
            check = dict(check, dispatch=True, query=question, datum=datum)
        else:
            prompt = '问题：' + question + '\n已知：' + datum + '\n请完整复述项目名称和数值，只回答用户所问。'
    elif not run.get('public_free_qa'):
        return
    elif brief := run.get('verified_brief'):
        refs = brief['sources']
        if not refs or len(brief['summary']) > 250:
            return
        system = '用一句中文给出下一步具体核查建议。只讲核查方法，请勿列举数值。'
        method = ('请具体说明如何通过股东权益变动表核查加权平均净资产收益率的分母。'
                  if brief['mode'] == 'roe' else '请具体说明如何结合应收账款和经营现金流核查利润的含金量。')
        # Numeric conclusions are published separately. A short method question
        # keeps this model from copying or inventing amounts in the suggestion.
        focus = re.sub(r'[（(][0-9]{6}[)）]|[0-9]+年', '', question)
        prompt = _prior(run) + '研究问题：' + focus + '\n'
        if brief['mode'] == 'roe' and re.search('分红|日期|月份|事项|时点', question):
            system = '用一句话给出具体核查建议，直接回答本轮问题，不要重复上轮答案。'
            evidence = next((name + '公告和报表附注' for name in ('回购', '增发', '转股') if name in question),
                            '分红决议和实施公告')
            prompt += f'用“建议核对{evidence}中的”开头给出一句具体建议。'
        else:
            prompt += '计算和出处已列好。只回答这个方法问题：' + method + '以“建议核对”开头，限六十字。'
    else:
        scope = run.get('study', {}).get('scope', {})
        if scope.get('kind') != 'industry' or re.search('同比|增长|增速|预测|比较|对比|原因|趋势|战略|分析', question):
            return
        rows = [r for r in run.get('evidence_audit', []) if r.get('scope', '').startswith('国家统计局')
                and not (r.get('alert') or r.get('blocked')) and r.get('entity') in question
                and r['metric'].removeprefix(r['entity']) in question]
        if len(rows) != 1:
            return
        row = rows[0]
        if set(re.findall(r'(?:19|20)\d\d', question)) - {row['year']}:
            return
        refs = [row['source_id']]
        fact = row['values'][row['year']] + row['unit']
        check = dict(fact=fact, metric=row['metric'], year=row['year'])
        system = '只依据国家统计局公报摘录，用中文直接回答问题，保留年份、完整指标名称、原值和单位。'
        prompt = (f"公报原值：{row['year']}年{row['metric']}{fact}。\n用户问题：{question}\n"
                  '只写一句话。不要写链接或引用编号。')
    originals = {s['id'] for s in run.get('sources', []) if s.get('official_excerpt')}
    if not set(refs) <= originals or len(prompt) > 680:
        return
    return dict(system=system, prompt=prompt, refs=list(refs), check=check)


def prepare(run, local):
    return task_for(run, local) if _state == 'ready' else None


class _Truncated(ValueError):
    def __init__(self, result):
        self.usage = dict(prompt_tokens=result['input_tokens'], completion_tokens=result['output_tokens'],
                          total_tokens=result['input_tokens'] + result['output_tokens'], cost=0)


def _generate(path, payload, seconds):
    if not _valid(path):
        raise ValueError('Missing or changed model')
    env = dict(PATH='/usr/bin:/bin', HOME=str(path.parent), LANG='C.UTF-8',
               OMP_NUM_THREADS='2', OPENBLAS_NUM_THREADS='1')
    child = Path(__file__).with_name('site_worker.py').resolve()
    data = subprocess.run([sys.executable, '-I', '-B', str(child), str(path)],
                          cwd=path.parent, env=env, input=json.dumps(payload).encode(),
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=seconds)
    output = json.loads(data.stdout)
    if (not isinstance(output.get('content'), str) or not output['content'].strip()
            or len(output['content']) > 900 or type(output.get('truncated')) is not bool
            or not all(type(output.get(k)) is int and 0 < output[k] <= limit
                       for k, limit in [('input_tokens', 904), ('output_tokens', 120)])):
        raise ValueError('Invalid model result')
    if output['truncated']:
        raise _Truncated(output)
    return output


def infer(task, retry, seconds):
    # Keep one worker in memory. An overlapping guest can wait within the
    # original request deadline, leaving at least five seconds for inference.
    deadline = time.monotonic() + seconds
    if not _in_use.acquire(blocking=False):
        wait = min(15, seconds - 5)
        if wait <= 0 or not _in_use.acquire(timeout=wait):
            raise ServiceError('站内模型正忙，请稍后重试。', code='site_busy')
        seconds = deadline - time.monotonic()
    if seconds <= 0:
        _in_use.release()
        raise ServiceError('站内模型正忙，请稍后重试。', code='site_busy')
    try:
        from research_tasks import remaining_request_seconds
        seconds = min(seconds, remaining_request_seconds())
        message = task['prompt']
        system = task['system']
        check = task.get('check') or {}
        if retry and check.get('dispatch'):
            system = '你是一位仓储主管。请根据已知的订单情况给出一句具体建议，不能自行添加数字。'
            message = '问题：' + check['query'] + '\n已知：' + check['datum'] + '\n先写店名和数量，再提出一条安排拣货顺序的具体建议。'
        elif retry:
            message += '\n请重答，只写核对结果要求的内容，不加任何额外数据。'
        out = _generate(_cache(), dict(system=system, prompt=message), seconds)
    except ServiceError:
        raise
    except _Truncated as exc:
        raise ServiceError('站内回答未完整生成，已拦截。', code='response_truncated',
                           diagnostics=dict(actual_model=MODEL, usage=exc.usage)) from None
    except subprocess.CalledProcessError:
        raise ServiceError('站内模型进程未完成，请稍后重试。', code='site_worker_failed') from None
    except Exception:
        raise ServiceError('站内模型未能完成这次解读，请稍后重试。', code='site_unavailable') from None
    finally:
        _in_use.release()
    # Source binding is mechanical. The model never chooses or fabricates a reference.
    answer = out['content'].strip()
    if task['refs']:
        answer += ' ' + ''.join('[' + ref + ']' for ref in task['refs'])
    return dict(content=answer, actual_model=MODEL,
                usage=dict(prompt_tokens=out['input_tokens'], completion_tokens=out['output_tokens'],
                           total_tokens=out['input_tokens'] + out['output_tokens'], cost=0))


def issue(task, answer):
    """Run before the existing coverage and calculation checks."""
    body = re.sub(r'\[S\d+\]', '', answer).strip()
    if re.search(r'https?://|<\||\[|\]', body) or re.findall(r'\[(S\d+)\]', answer) != task['refs']:
        return '来源超出本轮范围。'
    check = task['check']
    if not check and task['refs']:
        if re.search(r'[?？]|^(?:请问|如何|怎样|能否)', body):
            return '请写出具体核查建议，不要反问。'
        if '上轮建议仅供衔接：' + body in task['prompt']:
            return '本轮建议应回答新的问题。'
    if check and 'fact' in check:
        raw = re.sub(r'\s+', '', body)
        if (check['fact'] not in raw or check['metric'] not in raw.replace('行业', '').replace('的', '') or check['year'] not in raw
                or re.search(r'\d|%|％', raw.replace(check['fact'], '').replace(check['year'], ''))):
            return '请只复述已核对的指标、数值与单位。'
    if check and 'labels' in check:
        rest = re.sub(r'(?m)^\s*[1-9][.、]\s+', '', body).replace(check['labels'][0], '')
        numbers = re.findall(r'[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?', rest)
        if (set(numbers) != {check['value']} or re.search('[%％]', rest) or check['labels'][0] not in body
                or re.search(r'最大值', check['text']) and re.search('最少|最低|最小', body)
                or re.search(r'最小值', check['text']) and re.search('最多|最高|最大', body)
                or (check.get('dispatch') or '发货安排' in task['prompt']) and not re.search(r'优先|建议|拣货|先执行|先处理|出库|备货|打包', body)):
            return '请只使用已核对的项目与数值。'
    return ''
