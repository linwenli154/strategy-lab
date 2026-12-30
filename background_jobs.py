"""One autonomous driver per visitor, independent of Streamlit and browser reruns.

The UI owns the workspace. A driver owns just its generation's encrypted
checkpoint. Only a deliberate start/resume can allocate a new generation.
"""
from copy import deepcopy
from dataclasses import dataclass, field
import threading
import time
from uuid import uuid4

from project_snapshot import dump_project, load_project
from research_tasks import TASKS
from research_workspace import pause_research, stop_research
from visitor_store import ConflictError, StoreError

# Never write back a worker's copy of permissions, files, notes or UI choices.
_OUTPUT = ('run', 'chat', 'company', 'identity', 'workspace_error', 'data_version',
           'last_successful_report', 'status', 'financial_gap')


def _fields(p):
    if p['workspace_kind'] == 'ai' and not p.get('research_case'):
        return (*_OUTPUT, 'financial')
    return _OUTPUT


def _snapshot(p):
    data = {k: p[k] for k in _fields(p) if k in p}
    return dump_project(dict(data, id=p['id'], workspace_kind=p['workspace_kind'],
                             question=p['question'], materials=[], material_consent=False))


def prepare_job(p):
    """Call before saving the workspace, never on a restored unbound run."""
    run = p.get('run') or {}
    if run.get('status') != 'running' or run.get('job_generation'):
        return False
    if not run.get('config') or not p.get('service_binding'):
        pause_research(p, interrupted=True)
        return False
    if run.get('ballot_continuation'):
        from joint_ballot_resume import next_generation
        run['job_generation'] = next_generation(run)
    else:
        run['job_generation'] = uuid4().hex
    run.setdefault('steps_saved', 0)
    return True


@dataclass(repr=False)
class _Job:
    store: object
    token: str
    visitor: str
    generation: str
    project: dict
    lock: threading.Lock = field(default_factory=threading.Lock)
    stopped: threading.Event = field(default_factory=threading.Event)

    def save(self):
        self.store.write_job(self.token, self.generation, _snapshot(self.project))


class BackgroundJobs:
    """Single-host supervisor. Every actual request uses the existing bounded pool."""
    def __init__(self, tasks=TASKS):
        self.tasks = tasks
        self._lock = threading.Lock()
        self._jobs = {}

    def _find(self, visitor, generation):
        with self._lock:
            job = self._jobs.get(visitor)
            return job if job and job.generation == generation else None

    def _retire(self, job):
        with self._lock:
            if self._jobs.get(job.visitor) is job:
                del self._jobs[job.visitor]

    def submit(self, p, library):
        run = p['run']
        if run['status'] != 'running' or not run.get('config') or not p.get('service_binding'):
            raise ValueError('未确认研究配置')
        generation = run['job_generation']
        job = _Job(library.store, library.token, library.visitor, generation,
                   deepcopy({k:v for k,v in p.items() if k not in ('council','workspace_export','case_export')}))
        with self._lock:
            old = self._jobs.get(job.visitor)
            if old and old.generation == generation:
                return
            if (old and not old.stopped.is_set()) or len(self._jobs) >= self.tasks.max_workers:
                pause_research(p)
                p['workspace_error'] = '后台任务已满，进度已保留。请稍后继续。'
                return
            if run.get('ballot_continuation'):
                from joint_ballot_resume import prepare
                from joint_runtime import authorize_ballots
                from providers import ServiceError
                from visitor_store import VisitorStore
                # Streamlit can keep an instance of the previous implementation
                # in an already open tab even after the module has been updated.
                if not isinstance(job.store, VisitorStore):
                    job.store = VisitorStore(job.store.path, clock=job.store.clock)
                if not prepare(p, library, sending=True):
                    raise ConflictError('原稿或此前回执无法核对，未继续审议。')
                job.store.start_job(job.token, generation, _snapshot(p), expected_revision=library.revision,
                                    predecessor=run['ballot_continuation'])
                try:
                    authorize_ballots(job.project, job.visitor)
                except ServiceError:
                    pause_research(p)
                    p['workspace_error'] = '未取得本轮剩余六席的授权，没有重发前序请求。'
                    return
            else:
                job.store.start_job(job.token, generation, _snapshot(p),
                                    expected_revision=library.revision)
            self._jobs[job.visitor] = job
        try:
            threading.Thread(target=self._drive, args=(job,), daemon=True,
                             name='strategy-research-driver').start()
        except RuntimeError:
            self._retire(job)
            pause_research(p)
            p['workspace_error'] = '未能启动后台任务，请稍后继续。'

    def _advance(self, job):
        run = job.project['run']
        before = run.get('request_progress')
        result = self.tasks.poll(job.project, job.visitor)
        run = job.project['run']
        if result == 'merged':
            if run['status'] in {'running', 'needs_clarification', 'completed', 'complete', 'partial'}:
                run['steps_saved'] += 1
            run['step_open'] = False
            if run['status'] == 'running':
                run.pop('request_progress', None)
        if result not in ('waiting', 'started') or before != run.get('request_progress'):
            job.save()
        return result

    def _drive(self, job):
        # The controller wakes on the worker's completion even with no tabs open.
        p = job.project
        try:
            draining_until = time.monotonic() + self.tasks.deadline_seconds
            while not job.stopped.is_set():
                with job.lock:
                    if job.stopped.is_set() or not job.store.job_active(job.token, job.generation):
                        return
                    if self.tasks.draining(job.visitor):
                        if time.monotonic() >= draining_until:
                            pause_research(p)
                            p['workspace_error'] = '上次请求仍未退出，本轮未发出新请求。请稍后继续。'
                            job.save()
                            return
                        waiting = True
                    else:
                        waiting = False
                        run = p['run']
                        if not run.get('background_dispatch_token'):
                            # Commit the outbound boundary before invoking a provider.
                            pending = (run.get('pending_action') or {}).get('action')
                            run['step_open'] = pending in (None, 'search', 'read')
                            if run['step_open']:
                                job.save()
                        result = self._advance(job)
                        if p['run']['status'] != 'running':
                            return
                if waiting:
                    job.stopped.wait(.15)
                elif result in ('waiting', 'started'):
                    self.tasks.wait_for_step(p, job.visitor, .25)
        except (StoreError, ValueError):
            # Leave the last authenticated checkpoint intact. Re-entry will
            # pause there instead of silently resending an uncertain request.
            pass
        finally:
            with job.lock:
                if not job.stopped.is_set() and p['run'].get('background_dispatch_token'):
                    self.tasks.abandon(p, job.visitor)
                job.stopped.set()
            self._retire(job)
            if p['run'].get('joint') and p['run'].get('status') != 'paused':
                from joint_runtime import discard
                discard(p['run'], job.visitor)

    def detach(self, p, library):
        """Revoke/delete without accepting a worker result that raced the action."""
        generation = (p.get('run') or {}).get('job_generation')
        if not generation:
            return
        job = self._find(library.visitor, generation)
        if job:
            with job.lock:
                job.stopped.set()
                self.tasks.abandon(job.project, job.visitor)
            self._retire(job)
        library.store.drop_job(library.token, generation)

    def sync(self, p, library, *, action=None):
        """Read committed outputs or freeze the current step. Never dispatch here."""
        if action not in (None, 'pause', 'stop'):
            raise ValueError('无效操作')
        run = p.get('run') or {}
        generation = run.get('job_generation')
        if not generation or run.get('status') != 'running':
            return False
        if (run.get('input_version', p['data_version']) != p['data_version']
                or run.get('case_version') != (p.get('research_case') or {}).get('version')):
            previous = library.store.load_job(library.token, generation)
            if previous:
                stored = load_project(previous)['run']
                if any(stored.get(k) != run.get(k) for k in ('id', 'input_version', 'case_version')):
                    raise ConflictError('任务已更新')
            self.detach(p, library)
            stop_research(p)
            p['workspace_error'] = '研究资料已更新，已停止旧任务。请按新资料重新开始研究。'
            return True
        job = self._find(library.visitor, generation)
        if job and action:
            with job.lock:
                if not job.stopped.is_set() and job.project['run']['status'] == 'running':
                    job.stopped.set()
                    if self.tasks.abandon(job.project, job.visitor, keep_completed=action == 'pause'):
                        self._advance(job)
                    if action == 'pause':
                        pause_research(job.project)
                    else:
                        stop_research(job.project)
                    job.save()
            self._retire(job)
        # Sample liveness *before* reading. If the driver exits during a
        # read, the next sync picks up its last committed step.
        live = job is not None and not job.stopped.is_set()
        blob = library.store.load_job(library.token, generation)
        if blob:
            saved = load_project(blob)
            incoming = saved['run']
            if (p['id'] != saved['id'] or incoming.get('job_generation') != generation
                    or incoming['id'] != run['id'] or incoming.get('revision', 0) < run.get('revision', 0)
                    or incoming.get('input_version') != run.get('input_version')):
                raise ConflictError('任务已更新')
            for k in _fields(p):
                if k in saved:
                    p[k] = saved[k]
        if p['run']['status'] == 'running' and (not live or not blob or action):
            if action == 'stop':
                stop_research(p)
            else:
                pause_research(p, interrupted=bool(p['run'].get('step_open')))
                if not p.get('workspace_error'):
                    p['workspace_error'] = '后台任务已中断，已恢复上次保存的进度。'
        return p['run']['status'] != 'running'


JOBS = BackgroundJobs()
