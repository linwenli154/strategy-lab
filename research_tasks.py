"""Bounded, process-local research steps; workers never mutate UI session state.

A UI deadline or cancellation abandons a result, not the upstream request. A
worker keeps its slot until it exits. Cancellation prevents new fallback requests
but cannot cancel an HTTP request already sent. No queue or guard reset.
"""
from copy import deepcopy
from collections import OrderedDict
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import partial
import math
import re
import threading
import time
from uuid import uuid4

_REQUEST_CONTROL = ContextVar('research_request_control', default=None)
_REQUEST_PROGRESS = ContextVar('research_request_progress', default=None)

_STAGES = {
    ('catalog','started'):'正在核验可用模型',
    ('catalog','completed'):'可用模型核验完成',
    ('catalog','failed'):'可用模型核验未完成',
    ('model','started'):'正在等待模型响应',
    ('model','completed'):'已收到模型响应',
    ('model','failed'):'模型请求未完成',
    ('search','started'):'正在联网检索',
    ('search','completed'):'联网检索完成',
    ('search','failed'):'联网检索未完成',
}


def _model_name(value):
    if (isinstance(value,str) and len(value)<=200
            and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.:+@-]*',value)
            and not re.search(r'(?i)(sk-|tvly-|api[_-]?key|password|secret)',value)):
        return value
    return None


class _Progress:
    """Only a bounded allowlist of request metadata may cross worker boundaries."""
    def __init__(self, run, *, before_dispatch=None):
        self.before_dispatch = before_dispatch
        metrics=run.get('metrics',{})
        self.baseline={key:metrics.get(key,0) if type(metrics.get(key,0)) is int
                       and 0<=metrics.get(key,0)<=10**6 else 0
                       for key in ('model_calls','model_switches')}
        self.lock=threading.Lock()
        self.events=OrderedDict()
        self.stage=''

    def publish(self, kind, event, *, token=None, requested_model=None,
                actual_model=None, http_status=None):
        if not isinstance(kind,str) or not isinstance(event,str) or (kind,event) not in _STAGES: return None
        if token is not None and not isinstance(token,str): return None
        with self.lock:
            if event=='started':
                if token is not None:
                    # A repeated start using the same token is idempotent.
                    return token if token in self.events and self.events[token]['kind']==kind else None
                if len(self.events)>=16: return None
                token='request-'+str(len(self.events)+1)
                record={'kind':kind,'state':'started'}
                self.events[token]=record
                name=_model_name(requested_model)
                if kind=='model' and name: record['requested_model']=name
            else:
                record=self.events.get(token)
                if record is None or record['kind']!=kind: return None
                record['state']=event
            name=_model_name(actual_model)
            if kind=='model' and name: record['actual_model']=name
            if type(http_status) is int and 100<=http_status<=599:
                record['http_status']=http_status
            self.stage=_STAGES[(kind,event)]
            return token

    def snapshot(self):
        with self.lock:
            if not self.events: return None
            events=[dict(row) for row in self.events.values()]
            models=[row for row in events if row['kind']=='model']
            requested=[row['requested_model'] for row in models if row.get('requested_model')]
            switches=sum(a!=b for a,b in zip(requested,requested[1:]))
            return {'stage':self.stage,
                    'model_calls':self.baseline['model_calls']+len(models),
                    'model_calls_in_step':len(models),
                    'model_switches':self.baseline['model_switches']+switches,
                    'catalog_calls_in_step':sum(row['kind']=='catalog' for row in events),
                    'search_calls_in_step':sum(row['kind']=='search' for row in events),
                    'requested_models':list(dict.fromkeys(requested)),
                    'actual_models':list(dict.fromkeys(row['actual_model'] for row in models if row.get('actual_model'))),
                    'in_flight':sum(row['state']=='started' for row in events),
                    'events':events}


def publish_request_progress(kind, event, *, token=None, requested_model=None,
                             actual_model=None, http_status=None):
    """Call at the outbound boundary; never pass prompts, keys, or error bodies.

    started returns a task-local token; use it for completed/failed. Outside a
    managed worker this is a no-op. Metadata does not imply a usable AI report.
    """
    progress=_REQUEST_PROGRESS.get()
    if progress is None: return None
    return progress.publish(kind,event,token=token,requested_model=requested_model,
                            actual_model=actual_model,http_status=http_status)


def checkpoint_model_intent(family, prompt_hash):
    """A managed job records intent before transmission, never a receipt."""
    progress = _REQUEST_PROGRESS.get()
    if progress is not None and progress.before_dispatch is not None:
        remaining_request_seconds()
        progress.before_dispatch(family, prompt_hash)
        remaining_request_seconds()


def remaining_request_seconds():
    """Cooperative outbound boundary, shared by every attempt of one step."""
    control = _REQUEST_CONTROL.get()
    if control is None:
        return math.inf
    cancelled, deadline, clock = control
    from providers import ServiceError
    if cancelled.is_set():
        raise ServiceError('研究已停止，未发送后续模型请求。', code='research_cancelled')
    remaining = deadline - clock()
    if remaining <= 0:
        raise ServiceError('本次等待已超时，未发送后续模型请求。', code='background_timeout')
    return remaining


@dataclass
class _Task:
    key: tuple
    revision: int
    token: str
    deadline: float
    project: dict
    done: threading.Event = field(default_factory=threading.Event)
    cancelled: threading.Event = field(default_factory=threading.Event)
    abandoned: bool = False
    finished_at: float | None = None
    result: dict | None = None
    progress: _Progress | None = None


def _advance(project, visitor):
    from research_workspace import advance_research
    advance_research(project, visitor)


def _release_foreground(run, visitor):
    # The persistent driver owns its own pause/resume policy. Volatile
    # visits have no such driver to return unused capacity on a stop.
    if not run.get('job_generation') and (run.get('joint') or {}).get('route') == 'cloud':
        from joint_runtime import discard
        discard(run, visitor)


class ResearchTasks:
    def __init__(self, *, advance=None, clock=time.monotonic,
                 deadline_seconds=65, max_workers=2):
        if not math.isfinite(deadline_seconds) or not 0 < deadline_seconds <= 300:
            raise ValueError('Invalid research wait deadline')
        if not isinstance(max_workers, int) or not 1 <= max_workers <= 2:
            raise ValueError('Research worker limit must be one or two')
        self.advance = advance or _advance
        self.clock = clock
        self.deadline_seconds = deadline_seconds
        self.max_workers = max_workers
        self._lock = threading.Lock()
        self._tasks = {}
        self._retired_progress = OrderedDict()

    @staticmethod
    def _apply_progress(run, snapshot, *, restore_metrics=False):
        if snapshot is None: return
        run['request_progress']=deepcopy(snapshot)
        if restore_metrics:
            metrics=run.setdefault('metrics',{})
            # Absolute counts from the dispatch baseline, never increments.
            # Final engine/routing accounting may already contain these calls.
            for key in ('model_calls','model_switches'):
                metrics[key]=max(metrics.get(key,0),snapshot[key])
            actual=run.setdefault('actual_models',[])
            for name in snapshot['actual_models']:
                if name not in actual: actual.append(name)

    def _retire_progress(self, task):
        snapshot=task.progress.snapshot() if task.progress else None
        if snapshot is not None:
            self._retired_progress[task.token]=(task.key,task.revision,snapshot)
            self._retired_progress.move_to_end(task.token)
            while len(self._retired_progress)>32:
                self._retired_progress.popitem(last=False)

    @staticmethod
    def _key(project, visitor):
        return (visitor, project['id'], project['run']['id'])

    @staticmethod
    def _failure(project, code, message, *, unknown=False):
        project['run'].update(status='failed', busy=False, error=message,
                              error_code=code, async_request_outcome_unknown=unknown)
        project['workspace_error'] = message

    def _work(self, task):
        token = _REQUEST_CONTROL.set((task.cancelled, task.deadline, self.clock))
        progress_token = _REQUEST_PROGRESS.set(task.progress)
        try:
            self.advance(task.project, task.key[0])
        except BaseException:
            # Never expose raw exceptions, uploaded content, or credentials.
            self._failure(task.project, 'background_failure',
                          '本次处理已中断，资料与问题已保留。请稍后手动重试。', unknown=True)
        finally:
            _REQUEST_PROGRESS.reset(progress_token)
            _REQUEST_CONTROL.reset(token)
            with self._lock:
                task.result = task.project
                task.finished_at = self.clock()
                abandoned = task.abandoned
                task.done.set()
            if abandoned:
                _release_foreground(task.project['run'], task.key[0])

    def abandon(self, project, visitor, *, keep_completed=False):
        """Stop accepting this result without pretending to cancel the HTTP call."""
        with self._lock:
            task = self._tasks.get(self._key(project, visitor))
            if task:
                # Resume keeps the research ID. A late cancellation must never
                # reach a different generation or a newer step of that research.
                run = project['run']
                if (run.get('job_generation') != task.project['run'].get('job_generation')
                        or (run.get('job_generation') and run.get('background_dispatch_token') != task.token)):
                    return False
                # Pause may collect an already finished step. Revocation and
                # cancellation must instead discard even a ready result.
                if keep_completed and task.done.is_set() and not task.abandoned:
                    return True
                if (project['run'].get('background_dispatch_token')==task.token
                        and project['run'].get('revision',0)==task.revision):
                    self._apply_progress(project['run'],task.progress.snapshot(),restore_metrics=True)
                task.abandoned = True
                task.cancelled.set()
                if not task.done.is_set():
                    project['run']['async_request_outcome_unknown'] = True
                    # The worker may still be reserving capacity or awaiting
                    # a receipt. It retires the turn after its final step.
                    return
                else:
                    self._tasks.pop(task.key, None)
        if not keep_completed:
            _release_foreground(project['run'], visitor)

    def wait_for_step(self, project, visitor, timeout):
        """Used by the background driver only. Never hold the slot lock while waiting."""
        with self._lock:
            task = self._tasks.get(self._key(project, visitor))
        if task:
            task.done.wait(timeout)

    def draining(self, visitor):
        """An interrupted call still holds its physical slot until it exits."""
        with self._lock:
            for key, task in list(self._tasks.items()):
                if key[0] == visitor and task.abandoned:
                    if not task.done.is_set():
                        return True
                    del self._tasks[key]
        return False

    def poll(self, project, visitor, *, before_dispatch=None):
        """Dispatch one step or merge its completed snapshot; never wait for I/O."""
        key = self._key(project, visitor)
        now = self.clock()
        with self._lock:
            # Discard obsolete results, but keep all unfinished workers counted.
            for other_key, other in list(self._tasks.items()):
                if other_key != key and other_key[0] == visitor:
                    other.abandoned = True
                    other.cancelled.set()
                if other_key != key and other.done.is_set() and (
                        other.abandoned or now >= other.deadline):
                    self._retire_progress(other)
                    del self._tasks[other_key]
            task = self._tasks.get(key)
            run = project['run']
            if run.get('status') != 'running':
                if task:
                    task.abandoned = True
                    task.cancelled.set()
                    if task.done.is_set(): self._tasks.pop(key, None)
                return 'inactive'
            if task:
                if (task.abandoned or run.get('revision', 0) != task.revision
                        or run.get('background_dispatch_token') != task.token):
                    task.abandoned = True
                    task.cancelled.set()
                    if task.done.is_set(): self._tasks.pop(key, None)
                    self._failure(project, 'background_stale',
                                  '研究状态已变化，本次旧结果不会写入。请手动重新开始。',
                                  unknown=not task.done.is_set())
                    return 'discarded'
                progress=task.progress.snapshot()
                self._apply_progress(run,progress)
                # Background browser tabs can poll late. Accept a timely
                # completed result, but never revive a previously abandoned one.
                expired = (task.finished_at > task.deadline if task.done.is_set()
                           else now >= task.deadline)
                if expired:
                    confirmed = False
                    if task.done.is_set() and run.get('pending_model_request'):
                        from joint_recovery import collect_late_receipt
                        confirmed = collect_late_receipt(run, task.result)
                    self._apply_progress(run,progress,restore_metrics=True)
                    task.abandoned = True
                    task.cancelled.set()
                    if task.done.is_set(): self._tasks.pop(key, None)
                    message = '等待服务响应超时，已停止本次等待，资料与问题已保留。'
                    if confirmed:
                        message += '已核对并记录本次用量，未采纳迟到的答复，也未重发请求。'
                    elif run.get('pending_model_request'):
                        message += '本次模型请求的结果未确认，已阻止重发。请先核对回执和费用。'
                    else:
                        message += '上游请求可能仍在执行，请稍后手动重试。'
                    self._failure(project, 'background_timeout', message, unknown=not confirmed)
                    return 'timed_out'
                if task.done.is_set():
                    self._tasks.pop(key, None)
                    result = task.result
                    if result is None:
                        self._failure(project, 'background_failure', '本次处理未返回结果，请稍后手动重试。')
                        return 'failed'
                    self._apply_progress(result['run'],progress,restore_metrics=True)
                    result['run'].pop('background_dispatch_token', None)
                    # The meeting has its own lifecycle, grants, and versions.
                    # A late main-research step may never roll those back.
                    if 'council' in project:
                        result['council'] = project['council']
                    project.clear()
                    project.update(result)
                    return 'merged'
                return 'waiting'
            if run.get('background_dispatch_token'):
                # Another visitor may have retired an expired, uncollected
                # result, or the registry may have restarted. Never resend a
                # step merely because its in-memory task is no longer present.
                retired=self._retired_progress.get(run['background_dispatch_token'])
                if retired and retired[:2]==(key,run.get('revision',0)):
                    self._retired_progress.pop(run['background_dispatch_token'],None)
                    self._apply_progress(run,retired[2],restore_metrics=True)
                self._failure(project, 'background_result_expired',
                              '本次处理记录已过期，未重新发送请求。资料与问题已保留，请手动重新开始。',
                              unknown=True)
                return 'discarded'
            # Completed-but-uncollected tasks count too. The registry and live
            # workers can never grow beyond this cap; there is no waiting queue.
            if len(self._tasks) >= self.max_workers or any(k[0] == visitor for k in self._tasks):
                self._failure(project, 'background_busy',
                              '当前仍有研究请求在处理，请稍后手动重试。资料与问题已保留。')
                return 'busy'
            token = uuid4().hex
            run['background_dispatch_token'] = token
            run.pop('request_progress',None)
            task = _Task(key, run.get('revision', 0), token, now + self.deadline_seconds,
                         deepcopy({k:v for k,v in project.items() if k!='council'}))
            journal = partial(before_dispatch, token) if before_dispatch is not None else None
            task.progress=_Progress(run, before_dispatch=journal)
            self._tasks[key] = task
            worker = threading.Thread(target=self._work, args=(task,),
                                      name='strategy-research-step', daemon=True)
            try:
                worker.start()
            except RuntimeError:
                del self._tasks[key]
                run.pop('background_dispatch_token', None)
                self._failure(project, 'background_unavailable', '研究服务暂时繁忙，请稍后手动重试。')
                return 'failed'
            return 'started'


TASKS = ResearchTasks()
