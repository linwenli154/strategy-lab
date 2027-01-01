"""Bounded recovery inside one authorized step, before the model send boundary.

The guard never issues a new credential, replay token or model allowance. Recovery
runs under the original cancellation/deadline and uses the live client's ledger.
"""

from contextvars import ContextVar
import re
from time import sleep

from cloud_transport import CloudError
from providers import ServiceError, now
from research_tasks import remaining_request_seconds

_ACTIVE = ContextVar("joint_recovery", default=None)
_MAX_RECOVERIES = 6
_TRANSIENT = frozenset(("timeout", "network_error"))
_DELAYS = (0.35, 1.4)


def _reject():
    raise ServiceError("研究资料、授权或服务已变更，未继续发送。", code="service_changed")


def _scope(run):
    from joint_engine import digest

    return digest([run.get(k) for k in (
        "id", "question", "input_version", "job_generation", "revision",
        "config", "resume_policy", "sources", "joint", "metrics",
    )])


def _check(run, validate):
    remaining_request_seconds()
    cfg = run.get("config") or {}
    if (run.get("status") != "running" or run.get("data_stale")
            or run.get("async_request_outcome_unknown") or run.get("pending_model_request")
            or cfg.get("authorized") is not True
            or cfg.get("provider") != "JointCloud"
            or run.get("joint", {}).get("route") != "cloud"):
        _reject()
    if validate is not None and validate() is False:
        _reject()


def _attempt(run, validate, call, kind, dispatched=lambda: False):
    """Only known transient, pre-dispatch failures with no response qualify."""
    scope = _scope(run)
    events = run.get("joint_recovery", [])
    delays = _DELAYS[:1] if kind == "public_read" else _DELAYS
    transient = _TRANSIENT | {"official_incomplete"} if kind == "public_read" else _TRANSIENT
    for index in range(len(delays) + 1):
        _check(run, validate)
        if _scope(run) != scope:
            _reject()
        cfg, metrics = run["config"], run["metrics"]
        resource, limit = ("tool_calls", "max_tools") if kind == "public_read" else ("model_calls", "max_model_calls")
        if metrics[resource] >= cfg[limit] or metrics["actual_reported_usd"] >= cfg["max_cost_usd"]:
            raise ServiceError("已达到本轮授权上限。", code="joint_budget")
        try:
            return call()
        except (CloudError, ServiceError) as exc:
            if (dispatched() or index == len(delays) or not isinstance(events, list)
                    or len(events) >= _MAX_RECOVERIES or exc.code not in transient
                    or getattr(exc, "usage", None) is not None or getattr(exc, "actual_model", "")
                    or any(getattr(exc, "diagnostics", {}).values()) or getattr(exc, "http_status", None)
                    or remaining_request_seconds() < delays[index] + 1):
                raise
            _check(run, validate)
            if _scope(run) != scope:
                _reject()
            events = run.setdefault("joint_recovery", [])
            if len(events) >= _MAX_RECOVERIES:
                raise
            event = dict(time=now(), step=run.get("revision", 0), kind=kind, cause=exc.code,
                         attempt=index + 1, model_calls=run["metrics"]["model_calls"])
            events.append(event)
            run.setdefault("log", []).append(dict(
                time=event["time"], action="自动续跑", model_calls=event["model_calls"],
                result=("公开来源连接中断，在原限额内重读。" if kind == "public_read"
                        else "发送前连接中断，重新核对授权后继续当前步骤。"),
            ))
            sleep(delays[index])


def managing_reads():
    return _ACTIVE.get() is not None


def read_public(call):
    """For an idempotent GET within the same metered search turn."""
    context = _ACTIVE.get()
    if context is None:
        return call()
    run, validate = context
    return _attempt(run, validate, call, "public_read")


class _RecoveringClient:
    def __init__(self, run, client, validate):
        self.run = run
        self.models = client.models
        self.client = client
        self.validate = validate

    def chat(self, family, messages, *, on_send):
        sent = False
        scope = _scope(self.run)

        def dispatch():
            nonlocal sent
            from joint_engine import digest
            from research_tasks import checkpoint_model_intent

            if sent:
                raise CloudError("duplicate")
            sent = True
            _check(self.run, self.validate)
            if _scope(self.run) != scope:
                _reject()
            checkpoint_model_intent(family, digest(messages))
            _check(self.run, self.validate)
            if _scope(self.run) != scope:
                _reject()
            on_send()

        return _attempt(self.run, self.validate,
                        lambda: self.client.chat(family, messages, on_send=dispatch),
                        "model_connect", lambda: sent)


def recovering_client(run, client, *, validate=None):
    """Put this *inside* a receipt recorder so unsent attempts are not receipts."""
    return _RecoveringClient(run, client, validate)


def preflight(run, create, *, validate=None):
    """Repeat only a preflight connection failure. Never retry denied access."""
    return _attempt(run, validate, create, "preflight")


def collect_late_receipt(run, result):
    """Reconcile a finished worker's one billed request, never its late answer.

    The caller already owns the worker token and revision. Only copy accounting
    from the in-process engine, never from a file, progress event or old tab.
    """
    from joint_engine import _wire_fields
    from joint_provider import matches_model

    try:
        marker = run["pending_model_request"]
        late = result["run"]
        before, after = run["joint"], late["joint"]
        if (before["route"] != "cloud" or after["route"] != "cloud"
                or marker["revision"] != run.get("revision", 0)
                or any(run[key] != late[key] for key in ("id", "job_generation", "input_version"))):
            return False
        buckets = ("calls", "read_calls", "loop_calls")
        changed = [k for k in buckets if before.get(k, []) != after.get(k, [])]
        if len(changed) != 1:
            return False
        bucket = changed[0]
        if not after[bucket] or after[bucket][:-1] != before[bucket]:
            return False
        previous = before["calls"] + before.get("read_calls", []) + before.get("loop_calls", [])
        row = after[bucket][-1]
        metrics = run["metrics"]
        if any(k in j for j in (before, after) for k in ("loop_commercial", "loop_calls", "seat_loop_version")):
            from joint_reopen import _protocol, commercial_order, _verified_usage
            if (not all(_protocol(j) and j.get("loop_commercial") == 1 for j in (before, after))
                    or commercial_order(run)[len(previous)] != (row["phase"], row["seat"])
                    or not _verified_usage(run) or not _verified_usage(late)):
                return False
        usage = row["usage"]
        cost, tokens = usage["cost"], usage["total_tokens"]
        ref = row["response_id_hash"]
        # Rejection of the answer never grants billing authority. Only the
        # provider's separately verified debit can survive that rejection.
        rejected = row["code"] in ("incomplete", "response_invalid") and row.get("verified_receipt") is True
        if (row["seat"] != marker["seat"] or row["prompt_hash"] != marker["prompt_hash"]
                or (row["code"] != "ok" and not rejected) or not re.fullmatch("[a-f0-9]{64}", ref)
                or any(c.get("response_id_hash") == ref for c in previous)
                or not matches_model(row["seat"], row["actual"])
                or not matches_model(row["seat"], row["requested"])
                or row["phase"] not in ("检索", "选读", "分析", "讨论", "主笔", "表决", "修订", "复审", "补查选读", "再讨论")
                or (row["phase"] in ("补查选读", "再讨论")) != (bucket == "loop_calls")
                or (row["phase"] == "选读") != (bucket == "read_calls")
                or type(tokens) is not int or tokens < 1 or type(cost) not in (int, float)
                or not 0 <= cost <= run["config"]["max_cost_usd"]
                or metrics["model_calls"] != len(previous)
                or late["metrics"]["model_calls"] != len(previous) + 1
                or late["metrics"]["tokens"] != metrics["tokens"] + tokens
                or late["metrics"]["actual_reported_usd"] != round(metrics["actual_reported_usd"] + cost, 10)):
            return False
        record = {key: row[key] for key in ("phase", "seat", "prompt_hash", "requested", "actual")}
        record.update(at=marker["at"], code="background_timeout", response_id_hash=ref,
                      usage=dict(total_tokens=tokens, cost=cost))
        if rejected:
            record.update(receipt_code=row["code"], verified_receipt=True)
            _wire_fields(record, row.get("finish_reason"), row.get("max_tokens"), usage)
        before[bucket].append(record)
        metrics.update(model_calls=len(previous) + 1, tokens=metrics["tokens"] + tokens,
                       actual_reported_usd=late["metrics"]["actual_reported_usd"])
        run.pop("pending_model_request")
        run["step_open"] = False
        return True
    except (KeyError, TypeError, ValueError, AttributeError, IndexError, ArithmeticError):
        return False


def advance_step(run, client, searcher, *, validate=None, model_retry=True):
    """Advance one logical step. Never replay a completed step or an outbound POST."""
    from joint_engine import step
    from joint_search import SearchSession

    if run.get("status") != "running":
        return
    if run["joint"]["route"] != "cloud":
        return step(run, client, searcher)
    _check(run, validate)
    if model_retry and not isinstance(client, _RecoveringClient):
        client = recovering_client(run, client, validate=validate)

    def lookup(*args, **kwargs):
        # Real SearchSession calls recover at the underlying metered read.
        # External recorders can wrap it, but never replay a whole paid step.
        if isinstance(SearchSession, type) and isinstance(searcher, SearchSession):
            return searcher(*args, **kwargs)
        return read_public(lambda: searcher(*args, **kwargs))

    if isinstance(SearchSession, type) and isinstance(searcher, SearchSession):
        lookup.seat_session = searcher
        select = getattr(searcher, 'prefer_existing_articles', None)
        if select is not None:
            lookup.prefer_existing_articles = select
    token = _ACTIVE.set((run, validate))
    try:
        step(run, client, lookup)
        # Source adapters may collapse transient lookup failures to missing
        # evidence. Re-check cancels/revocations before accepting their result.
        if run.get("status") == "running":
            _check(run, validate)
    finally:
        _ACTIVE.reset(token)
