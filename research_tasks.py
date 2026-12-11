"""Bounded, process-local research steps; workers never mutate UI session state.

A UI deadline or cancellation abandons a result, not the upstream request. A
worker keeps its slot until it exits. Cancellation prevents new fallback requests
but cannot cancel an HTTP request already sent. No queue or guard reset.
"""
from copy import deepcopy
from contextvars import ContextVar
from dataclasses import dataclass, field
import math
import threading
import time
from uuid import uuid4

_REQUEST_CONTROL = ContextVar('research_request_control', default=None)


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


def _advance(project, visitor):
    from research_workspace import advance_research
    advance_research(project, visitor)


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
        try:
            self.advance(task.project, task.key[0])
        except BaseException:
            # Never expose raw exceptions, uploaded content, or credentials.
            self._failure(task.project, 'background_failure',
                          '本次处理已中断，资料与问题已保留。请稍后手动重试。', unknown=True)
        finally:
            _REQUEST_CONTROL.reset(token)
            with self._lock:
                task.result = task.project
                task.finished_at = self.clock()
                task.done.set()

    def abandon(self, project, visitor):
        """Stop accepting this result without pretending to cancel the HTTP call."""
        with self._lock:
            task = self._tasks.get(self._key(project, visitor))
            if task:
                task.abandoned = True
                task.cancelled.set()
                if not task.done.is_set():
                    project['run']['async_request_outcome_unknown'] = True
                else:
                    self._tasks.pop(task.key, None)

    def poll(self, project, visitor):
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
                # Background browser tabs can poll late. Accept a timely
                # completed result, but never revive a previously abandoned one.
                expired = (task.finished_at > task.deadline if task.done.is_set()
                           else now >= task.deadline)
                if expired:
                    task.abandoned = True
                    task.cancelled.set()
                    if task.done.is_set(): self._tasks.pop(key, None)
                    self._failure(project, 'background_timeout',
                                  '等待服务响应超时，已停止本次等待，资料与问题已保留。'
                                  '上游请求可能仍在执行，请稍后手动重试。', unknown=True)
                    return 'timed_out'
                if task.done.is_set():
                    self._tasks.pop(key, None)
                    result = task.result
                    if result is None:
                        self._failure(project, 'background_failure', '本次处理未返回结果，请稍后手动重试。')
                        return 'failed'
                    result['run'].pop('background_dispatch_token', None)
                    project.clear()
                    project.update(result)
                    return 'merged'
                return 'waiting'
            if run.get('background_dispatch_token'):
                # Another visitor may have retired an expired, uncollected
                # result, or the registry may have restarted. Never resend a
                # step merely because its in-memory task is no longer present.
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
            task = _Task(key, run.get('revision', 0), token, now + self.deadline_seconds,
                         deepcopy(project))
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
