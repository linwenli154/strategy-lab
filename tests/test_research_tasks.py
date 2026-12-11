"""Deterministic concurrency tests; no model, search, or network calls."""
from copy import deepcopy
from threading import Event

import pytest

from research_tasks import ResearchTasks


class Clock:
    now = 0.0
    def __call__(self): return self.now


def project(run_id='r1', project_id='p1'):
    return {'id': project_id, 'question': '测试输入', 'materials': [{'text': '测试资料'}],
            'workspace_error': '', 'run': {'id': run_id, 'status': 'running',
            'revision': 0, 'report': '', 'metrics': {'model_calls': 0}}, 'chat': []}


class BlockingStep:
    def __init__(self):
        self.started = Event()
        self.release = Event()
        self.calls = 0
        self.seen = None

    def __call__(self, value, visitor):
        self.calls += 1
        self.seen = value
        value['materials'][0]['text'] = 'worker 的私有副本'
        self.started.set()
        assert self.release.wait(3), 'test did not release its worker'
        value['run'].update(status='completed', report='明确标注的离线测试响应')
        value['run']['metrics']['model_calls'] = 1


def finish(manager, p, visitor='v1'):
    task = manager._tasks[(visitor, p['id'], p['run']['id'])]
    assert task.done.wait(3)


def test_nonblocking_poll_dispatches_once_and_only_merges_completed_private_copy():
    step = BlockingStep(); manager = ResearchTasks(advance=step)
    p = project()
    try:
        assert manager.poll(p, 'v1') == 'started'
        assert step.started.wait(1)
        for _ in range(20): assert manager.poll(p, 'v1') == 'waiting'
        assert step.calls == 1
        assert p['materials'][0]['text'] == '测试资料'
        assert p['run']['status'] == 'running' and not p['run']['report']
        step.release.set(); finish(manager, p)
        assert manager.poll(p, 'v1') == 'merged'
        assert p['run']['status'] == 'completed'
        assert p['run']['metrics']['model_calls'] == 1
        assert manager.poll(p, 'v1') == 'inactive'
        assert step.calls == 1
    finally: step.release.set()


def test_deadline_stops_waiting_but_retains_capacity_and_discards_late_result():
    clock = Clock(); step = BlockingStep()
    manager = ResearchTasks(advance=step, clock=clock, deadline_seconds=2, max_workers=1)
    p = project()
    try:
        manager.poll(p, 'v1'); assert step.started.wait(1)
        clock.now = 2
        assert manager.poll(p, 'v1') == 'timed_out'
        assert p['run']['status'] == 'failed' and p['run']['error_code'] == 'background_timeout'
        assert p['run']['async_request_outcome_unknown']
        assert '上游请求可能仍在执行' in p['run']['error']
        other = project('r2', 'p2')
        assert manager.poll(other, 'v2') == 'busy'
        assert step.calls == 1 and len(manager._tasks) == 1
        stopped = deepcopy(p)
        step.release.set(); finish(manager, p)
        assert manager.poll(p, 'v1') == 'inactive'
        assert p == stopped and not p['run']['report']
    finally: step.release.set()


def test_cancel_is_immediate_does_not_release_active_slot_or_overwrite_new_run():
    step = BlockingStep(); manager = ResearchTasks(advance=step, max_workers=2)
    p = project()
    try:
        manager.poll(p, 'v1'); assert step.started.wait(1)
        old_task = manager._tasks[('v1', 'p1', 'r1')]
        p['run']['status'] = 'cancelled'
        manager.abandon(p, 'v1')
        assert p['run']['status'] == 'cancelled'
        assert not old_task.done.is_set() and old_task.abandoned
        p['run'] = project('r2')['run']
        assert manager.poll(p, 'v1') == 'busy'  # same visitor cannot duplicate its outbound work
        expected = deepcopy(p)
        step.release.set(); assert old_task.done.wait(3)
        assert manager.poll(p, 'v1') == 'inactive'
        assert p == expected and not p['run']['report']
        assert step.calls == 1
    finally: step.release.set()


def test_two_workers_are_a_hard_cap_without_queue_even_after_timeout():
    clock = Clock(); release = Event(); started = [Event(), Event()]; calls = []
    def step(p, visitor):
        calls.append(visitor); started[int(visitor[-1]) - 1].set()
        assert release.wait(3)
        p['run']['status'] = 'completed'
    manager = ResearchTasks(advance=step, clock=clock, deadline_seconds=1)
    first, second, third = project('r1'), project('r2'), project('r3')
    try:
        assert manager.poll(first, 'v1') == 'started'; assert started[0].wait(1)
        assert manager.poll(second, 'v2') == 'started'; assert started[1].wait(1)
        clock.now = 1
        assert manager.poll(first, 'v1') == 'timed_out'
        assert manager.poll(second, 'v2') == 'timed_out'
        assert manager.poll(third, 'v3') == 'busy'
        assert calls == ['v1', 'v2'] and len(manager._tasks) == 2
    finally:
        release.set()
        for task in list(manager._tasks.values()): assert task.done.wait(3)


def test_finished_result_is_not_merged_after_deadline_or_revision_change():
    for changed_revision in (False, True):
        clock = Clock(); step = BlockingStep()
        manager = ResearchTasks(advance=step, clock=clock, deadline_seconds=2)
        p = project()
        try:
            manager.poll(p, 'v1'); assert step.started.wait(1)
            if not changed_revision: clock.now = 3
            step.release.set(); finish(manager, p)
            if changed_revision: p['run']['revision'] = 1
            assert manager.poll(p, 'v1') == ('discarded' if changed_revision else 'timed_out')
            assert not p['run']['report'] and p['run']['status'] == 'failed'
        finally: step.release.set()


def test_timely_completion_can_merge_after_browser_polling_was_delayed():
    clock = Clock(); step = BlockingStep()
    manager = ResearchTasks(advance=step, clock=clock, deadline_seconds=2)
    p = project()
    try:
        manager.poll(p, 'v1'); assert step.started.wait(1)
        clock.now = 1
        step.release.set(); finish(manager, p)
        clock.now = 20
        assert manager.poll(p, 'v1') == 'merged'
        assert p['run']['status'] == 'completed'
        assert 'background_dispatch_token' not in p['run']
    finally: step.release.set()


def test_other_visitor_cleanup_cannot_cause_the_original_step_to_be_resent():
    clock = Clock(); step = BlockingStep()
    manager = ResearchTasks(advance=step, clock=clock, deadline_seconds=2, max_workers=1)
    p = project(); other = project('r2', 'p2')
    try:
        manager.poll(p, 'v1'); assert step.started.wait(1)
        step.release.set(); finish(manager, p)
        clock.now = 3
        assert manager.poll(other, 'v2') == 'started'
        finish(manager, other, 'v2')
        assert manager.poll(p, 'v1') == 'discarded'
        assert p['run']['error_code'] == 'background_result_expired'
        assert step.calls == 2  # one request per visitor, never a repeated r1
    finally: step.release.set()


def test_worker_failure_is_safe_and_does_not_automatically_retry():
    def step(p, visitor): raise RuntimeError('private upstream text must not appear')
    manager = ResearchTasks(advance=step); p = project()
    manager.poll(p, 'v1'); finish(manager, p)
    assert manager.poll(p, 'v1') == 'merged'
    assert p['run']['status'] == 'failed'
    assert 'private upstream' not in repr(p)
    assert manager.poll(p, 'v1') == 'inactive'


def ui_project():
    from research_workspace import new_workspace_project
    from engine import create_run
    p = new_workspace_project('ai', '仅用于界面验收的测试问题')
    p['run'] = create_run(p['company'], p['identity'], p['question'], {})
    return p


def ui_app(p, manager, monkeypatch):
    from streamlit.testing.v1 import AppTest
    import workspace_ui
    monkeypatch.setattr(workspace_ui, 'TASKS', manager)
    at = AppTest.from_file('app.py')
    at.session_state['workspace_projects'] = {p['id']: p}
    at.session_state['workspace_active'] = {'ai': p['id'], 'local': None}
    at.session_state['workspace_visitor'] = 'ui-test-visitor'
    at.run(timeout=3)
    assert not at.exception
    return at


def test_ui_stop_returns_while_worker_is_blocked_and_late_report_never_appears(monkeypatch):
    started, release = Event(), Event()
    def step(p, visitor):
        started.set(); assert release.wait(5)
        p['run'].update(status='completed', report='不应出现的迟到测试报告')
    manager = ResearchTasks(advance=step); p = ui_project()
    try:
        at = ui_app(p, manager, monkeypatch); assert started.wait(1)
        task = manager._tasks[('ui-test-visitor', p['id'], p['run']['id'])]
        next(x for x in at.button if x.label == '停止研究').click().run(timeout=3)
        assert not at.exception and not task.done.is_set()
        assert at.session_state['workspace_projects'][p['id']]['run']['status'] == 'cancelled'
        release.set(); assert task.done.wait(3)
        at.run(timeout=3)
        current = at.session_state['workspace_projects'][p['id']]['run']
        assert current['status'] == 'cancelled' and not current['report']
        assert '不应出现的迟到测试报告' not in '\n'.join(str(x.value) for x in at.markdown)
    finally: release.set()


def test_ui_finished_snapshot_refreshes_report_and_download_controls(monkeypatch):
    started, release = Event(), Event()
    def step(p, visitor):
        started.set(); assert release.wait(5)
        p['run'].update(status='completed', report='【离线测试响应】后台完成后显示的报告')
    manager = ResearchTasks(advance=step); p = ui_project()
    try:
        at = ui_app(p, manager, monkeypatch); assert started.wait(1)
        release.set(); finish(manager, p, 'ui-test-visitor')
        at.run(timeout=3)
        assert not at.exception
        assert at.session_state['workspace_projects'][p['id']]['run']['status'] == 'completed'
        assert any('后台完成后显示的报告' in str(x.value) for x in at.markdown)
        assert any(x.proto.label == '下载 Markdown 报告' for x in at.get('download_button'))
        assert not any(x.label == '停止研究' for x in at.button)
    finally: release.set()


def test_ui_displays_dispatched_request_while_model_still_blocked(monkeypatch):
    from research_tasks import publish_request_progress
    started, release = Event(), Event()
    def step(p, visitor):
        publish_request_progress('model','started',requested_model='unit/slow:free')
        started.set(); assert release.wait(5)
    manager=ResearchTasks(advance=step);p=ui_project()
    try:
        at=ui_app(p,manager,monkeypatch);assert started.wait(1)
        at.run(timeout=3)
        captions='\n'.join(str(x.value) for x in at.caption)
        assert '已发出模型请求：1 次' in captions
        assert 'unit/slow:free' in captions
        assert not at.exception
    finally:
        release.set()


@pytest.mark.parametrize('kwargs', [{'max_workers': 3}, {'deadline_seconds': 0},
                                    {'deadline_seconds': float('inf')}])
def test_configuration_cannot_make_unbounded_workers_or_waits(kwargs):
    with pytest.raises(ValueError): ResearchTasks(**kwargs)


@pytest.mark.parametrize('mode', ['cancel', 'deadline'])
def test_step_control_blocks_new_outbound_attempt_after_cancel_or_deadline(mode):
    from research_tasks import remaining_request_seconds
    from providers import ServiceError
    started, release = Event(), Event()
    observed = []
    clock = Clock()
    def advance(value, visitor):
        observed.append(remaining_request_seconds())
        started.set()
        assert release.wait(3)
        try:
            remaining_request_seconds()
            observed.append('would-send-new-request')
        except ServiceError as exc:
            observed.append(exc.code)
    manager = ResearchTasks(advance=advance, clock=clock, deadline_seconds=2)
    p = project()
    try:
        assert manager.poll(p, 'v1') == 'started'
        assert started.wait(1)
        if mode == 'cancel':
            manager.abandon(p, 'v1')
        else:
            # Deadline enforcement does not depend on a browser poll arriving.
            clock.now = 2
        release.set(); finish(manager, p)
        assert observed == [2, 'research_cancelled' if mode == 'cancel' else 'background_timeout']
        assert remaining_request_seconds() == float('inf')
    finally:
        release.set()


def test_request_progress_survives_timeout_without_merging_late_report_or_double_counting():
    from research_tasks import publish_request_progress
    clock=Clock(); started,release=Event(),Event()
    def advance(value,visitor):
        token=publish_request_progress('model','started',requested_model='test/slow:free')
        assert publish_request_progress('model','started',token=token)==token
        value['run']['metrics']['model_calls']+=1
        started.set(); assert release.wait(3)
        publish_request_progress('model','completed',token=token,actual_model='test/slow:free',http_status=200)
        value['run'].update(status='completed',report='禁止合并的迟到正文')
    manager=ResearchTasks(advance=advance,clock=clock,deadline_seconds=2)
    p=project(); p['run']['metrics']['model_calls']=4
    try:
        manager.poll(p,'v1'); assert started.wait(1)
        for _ in range(10): assert manager.poll(p,'v1')=='waiting'
        assert p['run']['metrics']['model_calls']==4  # independent live metadata
        assert p['run']['request_progress']['model_calls']==5
        assert p['run']['request_progress']['in_flight']==1
        assert p['run']['request_progress']['requested_models']==['test/slow:free']
        clock.now=2
        assert manager.poll(p,'v1')=='timed_out'
        assert p['run']['metrics']['model_calls']==5
        assert p['run']['async_request_outcome_unknown']
        frozen=deepcopy(p)
        release.set(); finish(manager,p)
        assert manager.poll(p,'v1')=='inactive'
        assert p==frozen and not p['run']['report']
    finally: release.set()


def test_cancel_restores_known_route_attempts_but_never_copies_payloads_or_late_changes():
    from research_tasks import publish_request_progress
    started,release=Event(),Event()
    def advance(value,visitor):
        first=publish_request_progress('model','started',requested_model='test/a:free')
        publish_request_progress('model','failed',token=first,http_status=429)
        second=publish_request_progress('model','started',requested_model='test/b:free')
        value['materials'][0]['text']='PRIVATE-UPLOAD-BODY'
        value['chat'].append({'role':'assistant','content':'PRIVATE-ANSWER'})
        started.set(); assert release.wait(3)
        publish_request_progress('model','completed',token=second,actual_model='test/b:free')
    manager=ResearchTasks(advance=advance); p=project()
    try:
        manager.poll(p,'v1'); assert started.wait(1)
        p['run']['status']='cancelled'; manager.abandon(p,'v1')
        assert p['run']['metrics']['model_calls']==2
        assert p['run']['metrics']['model_switches']==1
        progress=p['run']['request_progress']
        assert progress['events'][0]['http_status']==429
        assert progress['actual_models']==[] and progress['in_flight']==1
        assert 'PRIVATE-' not in repr(p)
        frozen=deepcopy(p)
        release.set(); finish(manager,p); manager.poll(p,'v1')
        assert p==frozen
    finally: release.set()


def test_final_merge_does_not_add_progress_calls_a_second_time():
    from research_tasks import publish_request_progress
    def advance(value,visitor):
        catalog=publish_request_progress('catalog','started')
        publish_request_progress('catalog','completed',token=catalog)
        first=publish_request_progress('model','started',requested_model='test/a:free')
        publish_request_progress('model','failed',token=first,http_status=429)
        second=publish_request_progress('model','started',requested_model='test/b:free')
        publish_request_progress('model','completed',token=second,actual_model='test/b:free')
        value['run']['metrics'].update(model_calls=5,model_switches=1,model_responses=1)
        value['run'].update(status='completed',report='离线测试成功报告')
    manager=ResearchTasks(advance=advance); p=project(); p['run']['metrics']['model_calls']=3
    manager.poll(p,'v1'); finish(manager,p)
    assert manager.poll(p,'v1')=='merged'
    assert p['run']['metrics']['model_calls']==5
    assert p['run']['metrics']['model_switches']==1
    assert p['run']['metrics']['model_responses']==1
    assert p['run']['request_progress']['catalog_calls_in_step']==1
    assert p['run']['request_progress']['model_calls_in_step']==2
    assert p['run']['actual_models']==['test/b:free']


def test_metadata_allowlist_rejects_secret_names_and_arbitrary_content():
    from research_tasks import publish_request_progress
    observed=[]
    def advance(value,visitor):
        assert publish_request_progress('report','started') is None
        assert publish_request_progress([], 'started') is None
        token=publish_request_progress('model','started',requested_model='test/sk-or-v1-PRIVATE')
        publish_request_progress('model','failed',token=token,actual_model='test/tvly-PRIVATE',http_status=True)
        assert publish_request_progress('model','failed',token=[]) is None
        with pytest.raises(TypeError):
            publish_request_progress('model','completed',token=token,prompt='PRIVATE-PROMPT')
        for _ in range(30):
            observed.append(publish_request_progress('search','started'))
        value['run']['status']='failed'
    manager=ResearchTasks(advance=advance); p=project()
    manager.poll(p,'v1'); finish(manager,p); manager.poll(p,'v1')
    progress=p['run']['request_progress']
    assert len(progress['events'])==16
    assert progress['model_calls']==1 and progress['requested_models']==[] and progress['actual_models']==[]
    assert 'PRIVATE' not in repr(progress) and 'http_status' not in progress['events'][0]
    assert publish_request_progress('model','started',requested_model='test/outside:free') is None


def test_retired_safe_progress_survives_cross_visitor_cleanup_without_replaying_request():
    from research_tasks import publish_request_progress
    calls=[]; clock=Clock()
    def advance(value,visitor):
        calls.append(visitor)
        token=publish_request_progress('model','started',requested_model='test/a:free')
        publish_request_progress('model','completed',token=token,actual_model='test/a:free')
        value['run'].update(status='completed',report='PRIVATE-REPORT-NOT-IN-RETIRED-METADATA')
    manager=ResearchTasks(advance=advance,clock=clock,deadline_seconds=2,max_workers=1)
    first,second=project(),project('r2','p2')
    manager.poll(first,'v1'); finish(manager,first)
    clock.now=3
    manager.poll(second,'v2'); finish(manager,second,'v2')
    assert 'PRIVATE-REPORT' not in repr(manager._retired_progress)
    assert manager.poll(first,'v1')=='discarded'
    assert first['run']['metrics']['model_calls']==1
    assert first['run']['request_progress']['actual_models']==['test/a:free']
    assert not first['run']['report'] and calls==['v1','v2']
