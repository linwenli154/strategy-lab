"""One autonomous driver per visitor, independent of Streamlit and browser reruns.

The UI owns the workspace. A driver owns just its generation's encrypted
checkpoint. Only a deliberate start/resume can allocate a new generation.
"""
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import dataclass, field
import re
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


def _pause_step(p, *, interrupted=False):
    pending = bool(p['run'].get('pending_model_request'))
    if pause_research(p, interrupted=interrupted or pending) and pending:
        p['workspace_error'] = '上次模型请求的结果未确认，已保留此前进度并阻止重发。请先核对回执和费用。'
        p['run']['log'][-1]['result'] = p['workspace_error']


def _cloud(p):
    return (p.get('run', {}).get('joint') or {}).get('route') == 'cloud'


def _bind_store(library, *, ballot=False):
    """A Streamlit tab may outlive a watched module. Keep its exact database and visit."""
    from visitor_store import VisitorStore

    store = library.store
    cls = type(store)
    previous = (cls.__module__, cls.__name__) == (VisitorStore.__module__, VisitorStore.__name__)
    # Older ballot continuations also used a wrapper with a different
    # start_job signature. Preserve their existing same-path upgrade.
    if cls is not VisitorStore and (previous or (ballot and not isinstance(store, VisitorStore))):
        store = VisitorStore(store.path, clock=store.clock)
    if not all(callable(getattr(store, name, None)) for name in (
            'driver_lock', 'take_restart_proof', 'freeze_job', 'generation_used')):
        raise StoreError('后台正在更新，暂不能安全启动研究。')
    if store is not library.store:
        library.store = store


def _confirmed(p):
    run = p['run']
    joint = run.get('joint') or {}
    return (_cloud(p) and p['workspace_kind'] == 'ai' and joint.get('autonomous') == 1
            and joint.get('seat_flow_version') == 1 and joint.get('preflight') is True
            and bool(joint.get('calls')) and not joint.get('private')
            and run.get('status') == 'running' and run.get('step_open') is False
            and not any(run.get(k) for k in ('pending_model_request', 'pending_action', 'data_stale',
                                              'async_request_outcome_unknown', 'background_dispatch_token',
                                              'request_progress', 'ballot_continuation')))


def _verify_workspace(library, saved):
    """The caller's in-memory project is not an authorization record."""
    from project_library import decode_workspace

    row = library.store.load(library.token)
    if not row or row.revision != library.revision or row.expires_at != library.expires_at:
        raise ConflictError('项目已更新或过期。')
    state = decode_workspace(row.payload)
    project = state['workspace_projects'].get(saved['id'])
    run = (project or {}).get('run') or {}
    if (state['workspace_active']['ai'] != saved['id'] or not project
            or project.get('research_case') or project.get('study_example')
            or project.get('materials') or project.get('material_consent')
            or project['question'] != saved['question'] or project['data_version'] != saved['data_version']
            or run.get('revision', 0) > saved['run'].get('revision', 0)
            or run.get('data_stale') or run.get('async_request_outcome_unknown')
            or any(run.get(k) != saved['run'].get(k)
                   for k in ('id', 'job_generation', 'status', 'input_version', 'question'))):
        raise ConflictError('原工作区和研究进度不一致，未自动继续。')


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
    lease: ExitStack | None = None

    def _storage(self, operation, *args, **kwargs):
        """Only repeat same-generation reads and replacements, never admission or a task."""
        for delay in (.05, .15, None):
            try:
                return operation(self.token, self.generation, *args, **kwargs)
            except ConflictError:
                # Deletion, replacement and expiry are final even during backoff.
                raise
            except StoreError:
                if delay is None or self.stopped.wait(delay):
                    raise

    def active(self):
        return self._storage(self.store.job_active)

    def save(self):
        options = {}
        if self.lease and _confirmed(self.project):
            from joint_runtime import restart_proof
            proof = restart_proof(self.project, self.visitor)
            if proof:
                options['restart_proof'] = proof
        self._storage(self.store.write_job, _snapshot(self.project), **options)

    def before_dispatch(self, token, family, prompt_hash):
        """Write only metadata to the driver copy. A merged step replaces this marker."""
        from cloud_catalog import ROSTER
        from providers import ServiceError, now
        from research_tasks import remaining_request_seconds

        with self.lock:
            remaining_request_seconds()
            run = self.project['run']
            if (self.stopped.is_set() or run.get('status') != 'running'
                    or run.get('job_generation') != self.generation
                    or run.get('background_dispatch_token') != token
                    or run.get('pending_model_request') or not run.get('step_open')
                    or not isinstance(prompt_hash, str) or not re.fullmatch('[a-f0-9]{64}', prompt_hash)
                    or family not in {seat['family'] for seat in ROSTER}):
                raise ServiceError('本步已经变化，未发送模型请求。', code='service_changed')
            run['pending_model_request'] = dict(seat=family, at=now(), prompt_hash=prompt_hash,
                                                revision=run.get('revision', 0))
            try:
                self.save()
            except (StoreError, ValueError):
                raise ServiceError('无法保存本次请求记录，未发送模型请求。', code='service_changed') from None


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
            if job.lease:
                job.lease.close()
                job.lease = None

    def submit(self, p, library):
        run = p['run']
        if run['status'] != 'running' or not run.get('config') or not p.get('service_binding'):
            raise ValueError('未确认研究配置')
        generation = run['job_generation']
        if _cloud(p) or run.get('ballot_continuation'):
            _bind_store(library, ballot=bool(run.get('ballot_continuation')))
            if self is JOBS:
                import research_tasks
                if (self.tasks is not research_tasks.TASKS
                        or not callable(getattr(research_tasks, 'checkpoint_model_intent', None))):
                    raise StoreError('后台任务组件正在更新，未发送请求。')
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
                with ExitStack() as stack:
                    if _cloud(p):
                        lease = job.store.driver_lock(job.token, generation)
                        if lease is None:
                            raise ConflictError('任务已在运行。')
                        stack.enter_context(lease)
                    job.store.start_job(job.token, generation, _snapshot(p),
                                        expected_revision=library.revision)
                    if _cloud(p):
                        job.lease = stack.pop_all()
            self._jobs[job.visitor] = job
        self._launch(job, p)

    def _launch(self, job, p):
        try:
            threading.Thread(target=self._drive, args=(job,), daemon=True,
                             name='strategy-research-driver').start()
            return True
        except RuntimeError:
            self._retire(job)
            pause_research(p)
            p['workspace_error'] = '未能启动后台任务，请稍后继续。'
            return False

    def _rejoin(self, saved, blob, library, action):
        """Take a closed server step once. A live owner keeps driving without us."""
        from joint_runtime import discard, restore_checkpoint
        from providers import ServiceError

        generation = saved['run']['job_generation']
        store, token = library.store, library.token
        if action:
            def freeze(payload):
                latest = load_project(payload)
                run = latest['run']
                if (latest['id'] != saved['id'] or run.get('job_generation') != generation
                        or run.get('id') != saved['run']['id']):
                    raise ConflictError('任务已更新')
                if run['status'] == 'running':
                    if action == 'stop':
                        stop_research(latest)
                    else:
                        _pause_step(latest, interrupted=bool(run.get('step_open')))
                saved.clear()
                saved.update(latest)
                return _snapshot(latest)

            store.freeze_job(token, generation, freeze, expected_revision=library.revision)
            return False
        with ExitStack() as stack:
            lease = store.driver_lock(token, generation)
            if lease is None:
                return True
            stack.enter_context(lease)
            if store.load_job(token, generation) != blob:
                # A concurrent driver finished while we were acquiring the lock.
                return True
            if not _confirmed(saved):
                return False
            _verify_workspace(library, saved)
            with self._lock:
                if library.visitor in self._jobs or len(self._jobs) >= self.tasks.max_workers:
                    return True
                proof = store.take_restart_proof(token, generation, blob,
                                                 expected_revision=library.revision)
                if not proof:
                    return False
                job = _Job(store, token, library.visitor, generation, deepcopy(saved))
                try:
                    restored = restore_checkpoint(job.project, job.visitor, proof)
                except ServiceError:
                    restored = False
                if restored is not True:
                    _pause_step(saved)
                    saved['workspace_error'] = '未能核对原研究授权与剩余额度，已保留进度，未重发请求。'
                    store.write_job(token, generation, _snapshot(saved))
                    return False
                job.lease = stack.pop_all()
                self._jobs[job.visitor] = job
        if not self._launch(job, saved):
            discard(job.project['run'], job.visitor)
            return False
        return True

    def _advance(self, job):
        run = job.project['run']
        before = run.get('request_progress')
        if (run.get('joint') or {}).get('route') == 'cloud':
            result = self.tasks.poll(job.project, job.visitor, before_dispatch=job.before_dispatch)
        else:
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
                    if job.stopped.is_set() or not job.active():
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
        """Attach to the driver, reclaim a verified closed step, or freeze progress."""
        if action not in (None, 'pause', 'stop'):
            raise ValueError('无效操作')
        run = p.get('run') or {}
        generation = run.get('job_generation')
        if not generation or run.get('status') != 'running':
            return False
        if _cloud(p):
            _bind_store(library)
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
                        _pause_step(job.project)
                    else:
                        stop_research(job.project)
                    job.save()
            self._retire(job)
        # Sample liveness *before* reading. If the driver exits during a
        # read, the next sync picks up its last committed step.
        live = job is not None and not job.stopped.is_set()
        blob = library.store.load_job(library.token, generation)
        if not blob and _cloud(p) and action != 'stop':
            # Never launch on a read. Only offer the normal in-session resume
            # path if this generation never crossed the atomic start boundary.
            used = library.store.generation_used(library.token, generation,
                                                 expected_revision=library.revision)
            joint = run['joint']
            uncertain = (used or live or bool(run.get('steps_saved') or run.get('step_open')
                         or run.get('pending_model_request') or run.get('background_dispatch_token')
                         or run.get('request_progress') or run.get('async_request_outcome_unknown')
                         or run.get('ballot_continuation') or joint.get('preflight')
                         or joint.get('calls') or joint.get('read_calls') or joint.get('loop_calls')
                         or (run.get('metrics') or {}).get('model_calls')))
            _pause_step(p, interrupted=uncertain)
            if uncertain:
                p['workspace_error'] = '后台记录缺失，无法确认请求状态。已停止重发，请核对回执和费用。'
            elif run.get('config') and p.get('service_binding'):
                p['workspace_error'] = '后台任务尚未启动，未发送模型请求。可继续当前研究。'
            else:
                p['workspace_error'] = '后台任务尚未启动，原会话授权已失效。'
            return True
        if blob:
            saved = load_project(blob)
            incoming = saved['run']
            if (p['id'] != saved['id'] or incoming.get('job_generation') != generation
                    or incoming['id'] != run['id'] or incoming.get('revision', 0) < run.get('revision', 0)
                    or incoming.get('input_version') != run.get('input_version')):
                raise ConflictError('任务已更新')
            if not live and incoming['status'] == 'running' and _cloud(saved):
                live = self._rejoin(saved, blob, library, action)
            for k in _fields(p):
                if k in saved:
                    p[k] = saved[k]
        if p['run']['status'] == 'running' and (not live or not blob or action):
            if action == 'stop':
                stop_research(p)
            else:
                _pause_step(p, interrupted=bool(p['run'].get('step_open')))
                if not p.get('workspace_error'):
                    p['workspace_error'] = '后台任务已中断，已恢复上次保存的进度。'
        return p['run']['status'] != 'running'


JOBS = BackgroundJobs()
