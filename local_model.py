"""Opt-in local MLX inference. No endpoint, credentials or paid fallback."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess
import threading

from providers import ServiceError
from research_tasks import publish_request_progress, remaining_request_seconds
from service_usage import metered_request

ROOT = Path(__file__).resolve().parent
INSTALL = ROOT / 'output' / 'dev' / 'day05-mlx'
MODEL = 'mlx-community/Qwen3-1.7B-4bit'
_DEVICE = threading.Lock()


@dataclass(frozen=True)
class LocalRuntime:
    config: dict
    available: bool
    reason: str
    enabled: bool = True


def local_runtime(purpose):
    # Explicit launch profile. Missing credentials never enable another route.
    if os.environ.get('STRATEGY_LOCAL_MLX') != '1':
        return None
    ready = all((INSTALL / f).is_file() for f in (
        'env/bin/python', 'model/config.json', 'model/model.safetensors',
        'model/tokenizer.json', 'model/tokenizer_config.json'))
    limit = os.environ.get('STRATEGY_LOCAL_DAILY_LIMIT', '40')
    daily = min(40, int(limit)) if limit.isascii() and limit.isdecimal() and len(limit) <= 6 else 0
    cfg = dict(provider='MLX', endpoint='local://mlx', purpose=purpose, model=MODEL,
               authorized=ready, local_inference=True, online=False, free_only=True,
               search_authorized=False, data_collection='deny', native_tools=False,
               max_model_calls=2, max_search_calls=0, max_tools=0, max_rounds=1,
               max_cost_usd=0, daily_cost_usd=0, estimated_request_usd=0,
               global_daily_limit=daily, visitor_daily_limit=min(daily, 20), timeout=55, verified=False)
    return LocalRuntime(cfg, ready, '本机推理，不联网检索。' if ready else '本机模型尚未安装完整。')


PANEL_CALLS = 9
EXCHANGE_PHASES = ('challenge', 'reply')


def panel_available():
    from scripts.panel_mlx import ready
    return (os.environ.get('STRATEGY_LOCAL_MLX') == '1'
            and os.environ.get('STRATEGY_LOCAL_PANEL') == '1' and ready())


VOTE_OPTIONS = 6


def remaining_calls(visitor):
    """Advisory only. The ledger still checks each dispatch atomically."""
    from auto_service import _identifier
    from service_usage import DATABASE
    from usage_ledger import UsageLedger
    runtime=local_runtime('local')
    if not runtime or not runtime.available:
        return 0
    stats=UsageLedger(DATABASE).summary('mlx',_identifier(visitor),_identifier('council-view'))
    if stats['blocked']:
        raise ServiceError('本机调用已暂停。',code='usage_blocked')
    return max(0,min(runtime.config['global_daily_limit']-stats['daily_calls'],
                     runtime.config['visitor_daily_limit']-stats['visitor_daily_calls']))


def council_call(messages, visitor, call_id, model, *, purpose='local', vote=False):
    """One metered, non-replayable local request. Never select a cloud fallback."""
    from auto_service import make_research_services
    from scripts.panel_mlx import identities
    spec = next((m for m in identities() if m['model']==model), None)
    if (spec is None or not panel_available() or type(vote) is not bool
            or purpose not in ('local', 'public') or not isinstance(call_id,str) or not call_id.strip()):
        raise ServiceError('指定的本机参审服务不可用，未派发。', code='service_changed')
    local = local_runtime(purpose)
    if not isinstance(local, LocalRuntime) or not local.available:
        raise ServiceError('本机服务未启用。', code='service_changed')
    service, _ = make_research_services(local, visitor, 'council:'+call_id, purpose)
    request = dict(model=model, phase='vote' if vote else 'meeting',
                   options=VOTE_OPTIONS if vote else 0, sequence=1)
    reply = service._chat(messages, request)
    if (reply['actual_model']!=model or reply['revision']!=spec['revision']
            or reply['weight_sha256']!=spec['weight_sha256']
            or any(type(reply['usage'][k]) is not int or reply['usage'][k]<=0
                   for k in ('prompt_tokens','completion_tokens'))
            or (vote and (reply['usage']['completion_tokens']!=1
                          or len(reply['content'])!=1 or not 0<=ord(reply['content'])-65<VOTE_OPTIONS))):
        raise ServiceError('回执中的模型、用量或选项不匹配。', code='response_invalid',
                           diagnostics=reply)
    return reply


def _infer(messages, seconds, *, panel=None):
    # Private stdin, no server socket. The child does not inherit app secrets.
    env = dict(PATH='/usr/bin:/bin', HOME=str(INSTALL), HF_HUB_OFFLINE='1',
               HF_HUB_DISABLE_TELEMETRY='1', TOKENIZERS_PARALLELISM='false')
    script = 'panel_mlx.py' if panel else 'mlx_answer.py'
    payload = dict(panel, messages=messages) if panel else messages
    try:
        child = subprocess.run(
            [str(INSTALL / 'env/bin/python'), '-I', str(ROOT / 'scripts' / script)],
            input=json.dumps(payload, ensure_ascii=False).encode(), cwd=INSTALL, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=seconds, check=True)
        data = json.loads(child.stdout)
    except subprocess.TimeoutExpired:
        raise ServiceError('本机推理超时。请缩短问题或资料后重试。', code='timeout') from None
    except (OSError, ValueError, subprocess.SubprocessError):
        raise ServiceError('本机推理未能完成，请检查模型文件和运行环境。', code='local_runtime_error') from None
    if not isinstance(data, dict):
        raise ServiceError('本机模型响应无效。', code='response_invalid')
    if data.get('error') == 'input_limit':
        raise ServiceError('资料超过本机模型上下文，请缩短资料或减少文件。', code='input_limit')
    if panel:
        from scripts.panel_mlx import BUILDS
        spec = BUILDS[panel['model']]
        if (data.get('revision') != spec['revision']
                or data.get('weight_sha256') != spec['files']['model.safetensors']):
            raise ServiceError('无法核对本机模型版本。', code='response_invalid')
    if (data.get('model') != (panel['model'] if panel else MODEL) or not isinstance(data.get('text'), str)
            or any(type(data.get(k)) is not int or data[k] <= 0 for k in ('prompt_tokens','completion_tokens'))):
        raise ServiceError('无法核对本机模型的响应记录。', code='response_invalid')
    return data


class LocalModel:
    def __init__(self, runtime, visitor, run, purpose):
        if not runtime.available or purpose != runtime.config.get('purpose'):
            raise ServiceError('本机模型不可用。', code='service_unavailable')
        self.visitor, self.run, self.purpose = visitor, run, purpose

    def panel_chat(self, messages, *, model, phase, sequence, options=0):
        from scripts.panel_mlx import BUILDS
        if not panel_available() or model not in BUILDS or phase not in ('select', 'submit', 'read'):
            raise ServiceError('三模型服务当前不可用。', code='service_changed')
        return self._chat(messages, dict(model=model, phase=phase, options=options, sequence=sequence))

    def challenge_chat(self, messages, *, model, sequence):
        """One of two ordered calls on a distinct challenge ledger ID."""
        from scripts.panel_mlx import BUILDS
        if (not panel_available() or model not in BUILDS or type(sequence) is not int
                or not 1 <= sequence <= len(EXCHANGE_PHASES)):
            raise ServiceError('本机质询服务当前不可用。', code='service_changed')
        return self._chat(messages, dict(model=model, phase=EXCHANGE_PHASES[sequence-1],
                                         options=0, sequence=sequence))

    def _check_panel(self, sequence, limits):
        from service_usage import DATABASE
        from usage_ledger import UsageLedger
        stats = UsageLedger(DATABASE).summary('mlx', self.visitor, self.run)
        if stats['model_calls'] != sequence - 1 or stats['pending_calls']:
            raise ServiceError('本轮请求与保存的回执不一致，已停止以避免重复调用。', code='panel_invalid')
        remaining = limits['max_model_calls'] - stats['model_calls']
        if (stats['daily_calls'] + remaining > limits['global_daily_limit']
                or stats['visitor_daily_calls'] + remaining > limits['visitor_daily_limit']):
            label = {PANEL_CALLS:'三模型研究', 2:'双向质询', 1:'本次审议'}[limits['max_model_calls']]
            raise ServiceError(f'今日剩余次数不足以完成{label}，未发送本次请求。', code='free_rate_limit')


    def chat(self, messages):
        return self._chat(messages, None)

    def _chat(self, messages, panel):
        requested = panel['model'] if panel else MODEL
        attempts, diagnostics = [], {}
        try:
            from auto_service import get_service_runtime
            current = get_service_runtime(self.purpose)
            if not isinstance(current, LocalRuntime) or not current.available:
                raise ServiceError('研究服务已更改，未发送本次请求。', code='service_changed')
            if (not isinstance(messages, list) or not messages
                    or any(not isinstance(m, dict) or m.get('role') not in ('user','assistant','system')
                           or not isinstance(m.get('content'), str) for m in messages)
                    or sum(len(m['content']) for m in messages) > 90_000):
                raise ServiceError('研究内容无效或过长，请缩小资料范围。', code='input_limit')
            clean = [dict(role=m['role'], content=m['content'].replace('<|', '＜|')) for m in messages]
            limits = current.config
            if panel:
                if panel['phase'] in ('vote','meeting'):
                    if not panel_available() or limits['max_model_calls']<1:
                        raise ServiceError('本机参审服务已停用。', code='service_changed')
                    limits = dict(limits, max_model_calls=1)
                elif panel['phase'] in EXCHANGE_PHASES:
                    if limits['max_model_calls'] < len(EXCHANGE_PHASES):
                        raise ServiceError('本轮无法完成双向质询。', code='free_request_limit')
                    limits = dict(limits, max_model_calls=len(EXCHANGE_PHASES))
                else:
                    limits = dict(limits, max_model_calls=PANEL_CALLS)
                for message in clean:
                    message['content'] = message['content'].replace('<', '＜')
            remaining_request_seconds()
            if not _DEVICE.acquire(blocking=False):
                raise ServiceError('本机正在处理其他研究，请稍后再试。', code='local_busy')
            try:
                if panel:
                    self._check_panel(panel['sequence'], limits)
                with metered_request('mlx', self.visitor, self.run, 'model', limits) as receipt:
                    seconds = min(current.config['timeout'], remaining_request_seconds())
                    progress = publish_request_progress('model', 'started', requested_model=requested)
                    attempt = {'requested_model': requested, 'outcome': 'response'}
                    attempts.append(attempt)
                    data = _infer(clean, seconds, panel=panel) if panel else _infer(clean, seconds)
                    actual = data['model']
                    usage = {k: data[k] for k in ('prompt_tokens', 'completion_tokens')}
                    usage.update(cost=0, total_tokens=usage['prompt_tokens'] + usage['completion_tokens'])
                    attempt.update(actual_model=actual, cost=0)
                    diagnostics.update(actual_model=actual, usage=usage)
                    receipt.update(actual_model=actual, cost_usd=0)
                    expected = 'choice' if panel and panel['phase'] in ('select','vote') else 'stop'
                    if panel:
                        diagnostics.update({k: data[k] for k in ('revision','weight_sha256','finish_reason')})
                    if data.get('finish_reason') != expected:
                        raise ServiceError('本机模型未完整回答，请缩小问题范围。', code='response_truncated')
                    if not data['text'].strip():
                        raise ServiceError('本机模型没有返回有效内容。', code='empty_response')
                    publish_request_progress('model', 'completed', token=progress, actual_model=actual)
                    return dict(content=data['text'].strip(), **diagnostics,
                                routing=dict(attempts=attempts, switches=0))
            finally:
                _DEVICE.release()
        except ServiceError as exc:
            if attempts:
                attempts[-1]['outcome'] = exc.code
                publish_request_progress('model', 'failed', token=progress,
                                         actual_model=diagnostics.get('actual_model'))
            diagnostics['routing'] = dict(attempts=attempts, switches=0)
            raise ServiceError(str(exc), code=exc.code, diagnostics=diagnostics) from None
