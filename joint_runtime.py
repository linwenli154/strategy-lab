"""Opt-in joint backend. No credentials, clients or locks in a project."""

from hashlib import sha256
from os import getenv
import re
from threading import Lock
from time import monotonic

from providers import ServiceError

_LOCK = Lock()
_LIVE = {}
_BALLOT_GRANTS = {}
_BALLOT_USED = set()


def _checkpoint(p):
    """Pin the last completed step, excluding mutable UI and worker fields."""
    from joint_engine import digest

    run = p["run"]
    pin = [p["id"], p["data_version"], *(run.get(k) for k in (
        "id", "input_version", "question", "study", "resume_policy", "sources", "joint",
        "metrics", "joint_recovery", "report",
    ))]
    if run.get("ballot_continuation"):
        pin.extend([run["ballot_continuation"], run.get("job_generation"),
                    run.get("config"), p.get("service_binding")])
    return digest(pin)


def authorize_ballots(p, visitor):
    """Only BackgroundJobs may issue this after claiming the verified server job.

    No client creation or network here. The persistent job slot is the cross-
    process lock. A process-local tombstone also prevents reissuing a spent grant.
    """
    from cloud_transport import CloudError
    from engine import prepare_run_config
    from joint_ballot_resume import next_generation
    from joint_provider import _ballot_receipts
    from joint_publication import interrupted_draft
    from research_workspace import _resume_policy, service_binding

    denied = ServiceError("无法核对原稿与剩余六席授权，未发出新请求。", code="service_changed")
    try:
        run = p["run"]
        j = run["joint"]
        route, config = _resolve()
        if (route != "cloud" or getattr(config, "public_lifetime", False) is not True
                or not config.auto_review or not isinstance(visitor, str) or not visitor.strip()):
            raise denied
        cfg = settings()
        limits = prepare_run_config(cfg)
        if run["config"]["max_model_calls"] == 25:
            limits["max_model_calls"] = 25
        if (not run["id"] or p["workspace_kind"] != "ai" or p.get("research_case") or p.get("study_example")
                or run["status"] != "running" or run.get("step_open") or run.get("async_request_outcome_unknown")
                or run.get("data_stale") or run["input_version"] != p["data_version"]
                or not re.fullmatch("[a-f0-9]{32}", run["ballot_continuation"])
                or run["job_generation"] != next_generation(run)
                or run["job_generation"] == run["ballot_continuation"]
                or p["service_binding"] != service_binding(cfg) or run["config"] != limits
                or run["resume_policy"] != _resume_policy(cfg, limits)
                or run.get("report") or j["route"] != "cloud" or j["auto_review"] is not True
                or j.get("private") or j["preflight"] is not True or j.get("source_probe_pending")
                or j["phase"] != 5 or j["pos"] != 0 or j["votes"] or "refresh" in j or "review" in j
                or j["web_writer"] != 2 or not j.get("held_edition") or not j["publication"].get("web_report")
                or j["opinion_protocol"] != 1 or not interrupted_draft(dict(run, status="failed"))):
            raise denied
        _ballot_receipts(run)
        pin = _checkpoint(p)
        epoch = sha256(config._key.encode()).digest()
        key = visitor, run["id"], route
        with _LOCK:
            if run["id"] in _BALLOT_USED or any(k[1] == run["id"] for k in _LIVE):
                raise denied
            _BALLOT_USED.add(run["id"])
            _BALLOT_GRANTS[key] = (monotonic(), epoch, pin)
    except (KeyError, TypeError, IndexError, ValueError, AttributeError, OverflowError, CloudError):
        raise denied from None
    return True


def resumable(p):
    """A restored file alone never grants authority to resume cloud work.

    Even a matching checkpoint must pass the visitor check in advance().
    """
    run = p["run"]
    if run.get("async_request_outcome_unknown"):
        return False
    if not run["joint"].get("preflight"):
        return bool(p.get("service_binding") and run.get("config") and not run["joint"].get("calls"))
    pin = _checkpoint(p)
    with _LOCK:
        return any(key[1:] == (run["id"], "cloud") and monotonic() - entry[0] <= 900
                   and entry[3] == pin for key, entry in _LIVE.items())


def _resolve():
    if getenv("STRATEGY_JOINT_LOCAL") == "1":
        return "local", None
    from joint_provider import load_config

    config = load_config()
    if config and config.allow_public:
        return "cloud", config
    return "", None


def _turn_limit(cfg):
    # The service has one cumulative budget, while each individual study
    # retains the original, stricter admission and per-request checks.
    return min(0.30, cfg.budget_usd) if cfg else 0


def settings():
    route, cfg = _resolve()
    if not route:
        return None
    review = route == "cloud" and getattr(cfg, "auto_review", False) is True
    return dict(
        provider="Joint" + route.title(),
        model="six",
        endpoint="joint://" + route,
        open_question=True,
        joint_route=route,
        # Use the joint report for the MLX launcher and hosted commercial route.
        publication_version=1 if route == "cloud" or getenv("STRATEGY_LOCAL_MLX") == "1" else None,
        authorized=True,
        online=True,
        context_authorized=False,
        search_authorized=False,
        purpose="public",
        estimated_request_usd=0,
        max_cost_usd=_turn_limit(cfg),
        auto_review=review,
        **({"opinion_protocol": 1, "opinion_format": 2} if review else {}),
        max_model_calls=32 if review or (route == "local" and getenv("STRATEGY_LOCAL_MLX") == "1") else 25,
        max_tools=9 if review else 6,
        max_rounds=4,
    )


def _create(route, config, visitor):
    from joint_search import SearchSession

    if route == "cloud":
        from joint_provider import make_client

        client = make_client(config)
    else:
        from joint_local import make_client

        client = make_client()
    session = SearchSession(visitor)
    if route == "cloud" and getattr(config, "public_lifetime", False) is True:
        session.enable_public_search()
    return client, session


_NOTICES = {
    "visitor_limit": "每位访客每天可发起 2 次完整研究，当前名额已用完或已预留。北京时间零点重置，仍可保存问题和阅读已有报告。",
    "http_402": "平台研究余额不足，已暂停新的模型请求。可先保存问题，已有报告仍可下载。",
    "http_403": "云端服务暂未授权本次请求，请联系网站维护者。",
    "turn_daily_limit": "今天剩余的调用次数不够完成这一轮。可先保存问题。每天北京时间零点重置次数，启动研究还需服务授权有效、余额充足。",
    "turn_busy": "有其他研究正在使用本轮所需的额度。请稍后再试，已有报告仍可下载。",
    "turn_budget": "当前可用额度不足以完成这一轮。请联系网站维护者，已有报告仍可下载。",
    "turn_expired": "本轮中断时间过长，未使用的额度已释放。请查看已保留的研究进度。",
    "ledger_unavailable": "暂时无法核对研究额度，已暂停新的调用。请联系网站维护者。",
    "account_mismatch": "研究额度需要重新核对，已暂停新的调用。请联系网站维护者。",
    "insufficient": "研究服务余额不足，已停止调用。请联系网站维护者。",
    "preflight_unavailable": "暂时无法连接研究服务，尚未发出研究请求。请稍后再试。",
}


def explain(code):
    if code in ("http_401", "key_invalid", "expired", "key_limit"):
        return "六模型研究的服务授权暂不可用，请联系网站维护者。问题与已有资料已保留，无需重复提交。"
    return _NOTICES.get(code, "")


def capacity_message(*, refresh=False):
    """Read-only hint. Admission on the worker remains authoritative."""
    route, cfg = _resolve()
    if route != "cloud":
        return ""
    from joint_provider import availability

    slots = 7 if refresh else (32 if getattr(cfg, "auto_review", False) else 25)
    code = availability(cfg, slots)
    if code in ('expired', 'key_invalid'):
        return '六模型服务授权暂不可用。可先选择「仅创建项目」保存问题，已有报告仍可下载。'
    if not code and not refresh and getattr(cfg, 'public_lifetime', False):
        import streamlit as st
        import joint_visitor_quota as quota
        from cloud_transport import CloudError
        if st.session_state.get('_quota_unavailable'):
            return explain("ledger_unavailable")
        visitor = st.session_state.get('workspace_visitor')
        try:
            if visitor and not quota.available(visitor):
                return explain("visitor_limit")
        except CloudError as exc:
            return explain(exc.code)
    return explain(code)


def _release(services):
    from joint_provider import release_turn
    release_turn(services[0])


def discard(run, visitor):
    if (run.get("joint") or {}).get("route") == "cloud":
        with _LOCK:
            _BALLOT_GRANTS.pop((visitor, run["id"], "cloud"), None)
            entry = _LIVE.pop((visitor, run["id"], "cloud"), None)
        if entry:
            _release(entry[2])


def _probe_sources(run, searcher, validate):
    """Warm this turn's public search cache before any model request is sent."""
    from research_tasks import remaining_request_seconds

    def check():
        remaining_request_seconds()
        if not validate():
            raise ServiceError("研究授权已变更，未发送模型请求。", code="service_changed")

    check()
    found = searcher.probe_company(run)
    check()
    if type(found) is not bool:
        raise ServiceError("暂时无法核对公开资料，未发送模型请求。", code="service_changed")
    run["joint"].pop("source_probe_pending")
    run["revision"] += 1
    if found:
        run["stage"] = "准备生成六席检索词"
    else:
        run.update(status="failed", stage="缺少证据", error="未取得可读的公开资料。请补充资料再研究。")


def advance(p, visitor):
    from joint_engine import step
    from joint_recovery import advance_step, preflight
    from joint_recheck import enabled as local_review

    run = p["run"]
    route, config = _resolve()
    if (
        not route
        or not run.get("config")
        or run.get("status") != "running"
        or run.get("async_request_outcome_unknown")
        or run.get("data_stale")
        or run.get("input_version") != p.get("data_version")
        or run["config"].get("authorized") is not True
        or route != run["joint"]["route"]
        or run["config"]["provider"] != "Joint" + route.title()
        or p["workspace_kind"] != "ai"
        or p.get("research_case")
        or bool(run["joint"].get("auto_review")) != (route == "cloud" and getattr(config, "auto_review", False) is True)
        or run["metrics"]["model_calls"] >= (32 if run["joint"].get("auto_review") or local_review(run) else 25)
    ):
        raise ServiceError("联合研究配置已更改，请重新开始。", code="service_changed")
    epoch = sha256(config._key.encode()).digest() if config else None
    if config and _turn_limit(config) != run["config"]["max_cost_usd"]:
        raise ServiceError("预算已更改。", code="service_changed")
    key = (visitor, run["id"], route)
    continuing = bool(run.get("ballot_continuation"))
    if continuing and (route != "cloud" or getattr(config, "public_lifetime", False) is not True
                       or run["joint"]["phase"] != 5 or run["metrics"]["model_calls"] >= 25):
        raise ServiceError("仅可继续原稿尚未发送的表决。", code="service_changed")
    now = monotonic()
    # The existing task pool serializes steps for the same visitor. Do not
    # block other visitors while preflighting a cloud key or loading weights.
    retired = []
    with _LOCK:
        for k, entry in list(_LIVE.items()):
            if now - entry[0] > 900 or (k[0] == visitor and k != key):
                retired.append(_LIVE.pop(k)[2])
        active = _LIVE.get(key)
        grant = _BALLOT_GRANTS.pop(key, None) if continuing and not active else None
        if active and active[1] != epoch:
            retired.append(_LIVE.pop(key)[2])
    for old in retired:
        _release(old)
    if active and active[1] != epoch:
        raise ServiceError("授权发生改变。", code="service_changed")
    cloud = route == "cloud"
    if cloud and active and active[3] != _checkpoint(p):
        raise ServiceError("当前资料或进度与已保存的研究不一致，请重新开始。", code="service_changed")
    if continuing and not active:
        if not grant or now - grant[0] > 900 or grant[1:] != (epoch, _checkpoint(p)):
            raise ServiceError("本轮续审授权已失效，未重发此前请求。", code="service_changed")
    elif cloud and not active and (run["joint"].get("preflight") or run["joint"]["calls"]):
        raise ServiceError("旧授权会话已结束，已停止以免重复计费。", code="service_changed")

    binding = p.get("service_binding")

    def validate():
        current_route, current = _resolve()
        return (
            current_route == route
            and current is not None
            and sha256(current._key.encode()).digest() == epoch
            and _turn_limit(current) == run["config"]["max_cost_usd"]
            and current.budget_usd == config.budget_usd
            and (not continuing or getattr(current, "public_lifetime", False) is True)
            and bool(run["joint"].get("auto_review")) == (getattr(current, "auto_review", False) is True)
            and p.get("run") is run and binding and p.get("service_binding") == binding
            and run.get("input_version") == p.get("data_version")
            and (not run["joint"].get("private") or p.get("material_consent") is True)
        ) or False

    if active:
        services = active[2]
    elif cloud:
        def create_turn():
            from joint_provider import _admit_ballots, admit_turn
            pair = _create(route, config, visitor)
            if continuing:
                _admit_ballots(pair[0], run)
            else:
                admit_turn(pair[0], run, visitor=visitor)
            return pair
        services = preflight(run, create_turn, validate=validate)
    else:
        services = _create(route, config, visitor)
    try:
        if continuing and not active:
            run["metrics"].setdefault("model_switches", 0)
            run["stage"] = "原稿与剩余六席费用核对完成"
            run["revision"] += 1
        elif cloud and not run["joint"].get("preflight"):
            # The task pool merges both absolute counters after a dispatch.
            # Pin the zero baseline now so that merge cannot invalidate an
            # otherwise unchanged checkpoint after the first provider reply.
            run["metrics"].setdefault("model_switches", 0)
            run["joint"]["preflight"] = True
            run["joint"]["isolate_timeout"] = 1
            run["stage"] = "六席授权与费用核对完成"
            run["revision"] += 1
            # Keep the lookup on a separate worker deadline from admission and
            # the first paid request. Its pending flag is pinned by _checkpoint.
            joint = run["joint"]
            if (getattr(config, "public_lifetime", False) is True
                    and "refresh" not in joint and not joint.get("private")
                    and not joint.get("public_archive") and not run.get("sources")):
                joint["source_probe_pending"] = True
                run["stage"] = "正在核对公开资料来源"
        elif cloud and run["joint"].get("source_probe_pending"):
            _probe_sources(run, services[1], validate)
        elif cloud:
            advance_step(run, *services, validate=validate)
        else:
            step(run, *services)
    except Exception:
        with _LOCK:
            _LIVE.pop(key, None)
        _release(services)
        raise
    pin = _checkpoint(p) if cloud and run["status"] == "running" else None
    retired = []
    with _LOCK:
        if run["status"] == "running":
            while len(_LIVE) >= 32 and key not in _LIVE:
                retired.append(_LIVE.pop(next(iter(_LIVE)))[2])
            _LIVE[key] = monotonic(), epoch, services, pin
        else:
            _LIVE.pop(key, None)
            retired.append(services)
    for old in retired:
        _release(old)
