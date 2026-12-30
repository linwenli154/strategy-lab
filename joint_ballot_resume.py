"""Continue a stopped, still verifiable public manuscript at its first ballot.

There is no bearer token in this module. The background owner must independently
reconstruct this result from its last job, take its slot exactly once, and then
get readmission from the normal lifetime spending ledger.
"""
import re

import joint_engine as engine
from joint_publication import interrupted_draft
from project_snapshot import load_project
from providers import ServiceError


def _eligible(run):
    j = run.get("joint") or {}
    calls = j.get("calls") or []
    return bool(
        run.get("status") == "failed" and run.get("stage") == "主笔未返回可审议稿件"
        and not run.get("async_request_outcome_unknown") and not run.get("step_open")
        and not run.get("data_stale") and not run.get("ballot_continuation")
        and not run.get("report") and not run.get("report_supported")
        and re.fullmatch("[0-9a-f]{32}", str(run.get("job_generation")))
        and j.get("route") == "cloud" and j.get("auto_review") and j.get("preflight")
        and j.get("publication_version") == 1 and j.get("opinion_protocol") == 1
        and not j.get("private") and not j.get("votes") and not j.get("publication")
        and not any(k in j for k in ("refresh", "review", "held_edition", "web_writer"))
        and j.get("phase") == 4 and j.get("pos") == 0
        and run.get("metrics", {}).get("model_calls") == len(calls) == 19
        and all(c.get("code") == "ok" and c.get("response_id_hash") for c in calls)
        and len({c["response_id_hash"] for c in calls}) == 19
        and calls[-1].get("phase") == "主笔" and j.get("draft")
        and engine.digest(j["draft"]) == calls[-1].get("response_hash")
        and run.get("sources") and all(s.get("article_binding") and not s.get("joint_upload")
                                       for s in run["sources"])
    )


def _assemble(run):
    from general_sources import verified
    j = run["joint"]
    if (not _eligible(run) or j["seal"] != engine.digest(engine._selection(run))
            or not all(verified(s, j["target"]) for s in run["sources"])):
        return False
    raw = j["draft"]
    j.update(web_writer=2, held_edition=j["seal"])
    engine._freeze(run, raw, j["calls"][-1]["available"])
    if not (j.get("publication") or {}).get("web_report") or j.get("author_raw") != raw:
        return False
    engine._move(j, run)
    if not interrupted_draft(run):
        return False
    for idx in range(6):
        messages, _ = engine._prompt(run, "表决", idx)
        if j["draft"] not in messages[1]["content"]:
            return False
    return True


def prepare(p, library, *, sending=False):
    """Use the server copy, never the user's exported report or session ID alone."""
    from research_workspace import _reconnect
    old = p.get("run") or {}
    generation = old.get("ballot_continuation" if sending else "job_generation")
    if (not library or p.get("workspace_kind") != "ai" or p.get("research_case")
            or p.get("study_example") or old.get("data_stale") or old.get("async_request_outcome_unknown")
            or not generation or (not sending and not _eligible(old))):
        return None
    try:
        blob = library.store.load_job(library.token, generation)
        if not blob:
            return None
        saved = load_project(blob)
        run = saved["run"]
        if (saved["id"] != p["id"] or saved["workspace_kind"] != "ai"
                or saved["data_version"] != p["data_version"] or run["input_version"] != p["data_version"]
                or run["job_generation"] != generation or run["id"] != old["id"]
                or run["question"] != old["question"] or run["study"] != old["study"]
                or run["metrics"] != old["metrics"] or run["sources"] != old["sources"]
                or (not sending and run["joint"] != old["joint"])
                or not _assemble(run)):
            return None
        work = dict(p, run=run)
        if not _reconnect(work):
            return None
        run.update(status="running", busy=False, error="", revision=run["revision"]+1,
                   ballot_continuation=generation)
        for k in ("job_generation", "request_progress", "background_dispatch_token", "completed_at", "error_code"):
            run.pop(k, None)
        if sending:
            run["job_generation"] = next_generation(run)
            if run != old or work["service_binding"] != p.get("service_binding"):
                return None
        return work
    except (KeyError, IndexError, TypeError, ValueError, ServiceError, AttributeError):
        return None


def next_generation(run):
    return engine.digest(["web-ballots", run["ballot_continuation"], run["id"]])[:32]


def restore_unclaimed(p, library):
    """An interrupted UI save does not imply a worker claim. Never send on read."""
    run = p.get("run") or {}
    prior = run.get("ballot_continuation")
    if (not prior or not run.get("job_generation") or run.get("status") not in ("running", "paused")
            or run.get("async_request_outcome_unknown") or run.get("data_stale")
            or run.get("job_generation") != next_generation(run)
            or run.get("metrics", {}).get("model_calls") != 19
            or not library.store.job_active(library.token, prior)):
        return False
    # A successful atomic claim has already replaced this exact predecessor.
    blob = library.store.load_job(library.token, prior)
    if not blob:
        return False
    saved = load_project(blob)
    old = saved["run"]
    if (saved["id"] != p["id"] or saved["data_version"] != p["data_version"]
            or old.get("job_generation") != prior or not _eligible(old)
            or old["id"] != run["id"] or run["joint"].get("held_edition") != old["joint"]["seal"]
            or old["joint"]["calls"] != run["joint"]["calls"]):
        return False
    p.update(run=old, service_binding=None, workspace_error="")
    return True
