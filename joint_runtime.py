"""Opt-in joint backend. No credentials, clients or locks in a project."""

from hashlib import sha256
from os import getenv
from threading import Lock
from time import monotonic

from providers import ServiceError

_LOCK = Lock()
_LIVE = {}


def _checkpoint(p):
    """Pin the last completed step, excluding mutable UI and worker fields."""
    from joint_engine import digest

    run = p["run"]
    return digest([p["id"], p["data_version"], *(run.get(k) for k in (
        "id", "input_version", "question", "study", "resume_policy", "sources", "joint",
        "metrics", "joint_recovery", "report",
    ))])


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
        max_cost_usd=cfg.budget_usd if cfg else 0,
        auto_review=review,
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
    return client, SearchSession(visitor)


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
    if config and config.budget_usd != run["config"]["max_cost_usd"]:
        raise ServiceError("预算已更改。", code="service_changed")
    key = (visitor, run["id"], route)
    now = monotonic()
    # The existing task pool serializes steps for the same visitor. Do not
    # block other visitors while preflighting a cloud key or loading weights.
    with _LOCK:
        for k, entry in list(_LIVE.items()):
            if now - entry[0] > 900 or (k[0] == visitor and k != key):
                _LIVE.pop(k)
        active = _LIVE.get(key)
        if active and active[1] != epoch:
            _LIVE.pop(key)
            raise ServiceError("授权发生改变。", code="service_changed")
    cloud = route == "cloud"
    if cloud and active and active[3] != _checkpoint(p):
        raise ServiceError("当前资料或进度与已保存的研究不一致，请重新开始。", code="service_changed")
    if cloud and not active and (run["joint"].get("preflight") or run["joint"]["calls"]):
        raise ServiceError("旧授权会话已结束，已停止以免重复计费。", code="service_changed")

    binding = p.get("service_binding")

    def validate():
        current_route, current = _resolve()
        return (
            current_route == route
            and current is not None
            and sha256(current._key.encode()).digest() == epoch
            and current.budget_usd == run["config"]["max_cost_usd"]
            and bool(run["joint"].get("auto_review")) == (getattr(current, "auto_review", False) is True)
            and p.get("run") is run and binding and p.get("service_binding") == binding
            and run.get("input_version") == p.get("data_version")
            and (not run["joint"].get("private") or p.get("material_consent") is True)
        ) or False

    if active:
        services = active[2]
    elif cloud:
        services = preflight(run, lambda: _create(route, config, visitor), validate=validate)
    else:
        services = _create(route, config, visitor)
    try:
        if cloud and not run["joint"].get("preflight"):
            # The task pool merges both absolute counters after a dispatch.
            # Pin the zero baseline now so that merge cannot invalidate an
            # otherwise unchanged checkpoint after the first provider reply.
            run["metrics"].setdefault("model_switches", 0)
            run["joint"]["preflight"] = True
            run["stage"] = "六席授权与费用核对完成"
            run["revision"] += 1
        elif cloud:
            advance_step(run, *services, validate=validate)
        else:
            step(run, *services)
    except Exception:
        with _LOCK:
            _LIVE.pop(key, None)
        raise
    pin = _checkpoint(p) if cloud and run["status"] == "running" else None
    with _LOCK:
        if run["status"] == "running":
            while len(_LIVE) >= 32 and key not in _LIVE:
                _LIVE.pop(next(iter(_LIVE)))
            _LIVE[key] = monotonic(), epoch, services, pin
        else:
            _LIVE.pop(key, None)
