"""Opt-in post-discovery decisions and a second evidence-bound discussion.

An isolated test transport and an explicitly admitted public first study have
distinct capabilities. A saved project alone cannot authorize extra requests.
"""
import json
import re

import joint_autonomous as auto
import joint_engine as engine
import joint_seat_rounds as rounds
from providers import ServiceError

PICK = "补查选读"
DEBATE = "再讨论"


class OfflineAdapter:
    """Explicit capability of an isolated, non-billing test transport only."""


def _protocol(j):
    return (type(j.get("seat_loop_version")) is int and j["seat_loop_version"] == 1
            and j.get("autonomous") == 1 and j.get("seat_protocol") == 2
            and all(j.get(key) == 1 for key in ("seat_flow_version", "seat_action_version",
                    "seat_recovery_version", "seat_output_version", "seat_evidence_version"))
            and j.get("route") == "cloud" and not any(k in j for k in ("refresh", "review"))
            and type(j.get("loop_slots")) is int and 0 <= j["loop_slots"] <= 12
            and isinstance(j.get("loop_calls"), list) and len(j["loop_calls"]) <= j["loop_slots"]
            and ("loop_commercial" not in j or (type(j["loop_commercial"]) is int
                 and j["loop_commercial"] == 1 and j["loop_slots"] == 12)))


def guard(j, client):
    from joint_provider import _Client
    from joint_recovery import _RecoveringClient
    if _protocol(j):
        if "loop_commercial" not in j:
            if isinstance(client, OfflineAdapter) and not isinstance(client, _Client):
                return
        else:
            from joint_runtime import _commercial_enabled
            if isinstance(client, _RecoveringClient) and client.run.get("joint") is j:
                client = client.client
            if (isinstance(client, _Client) and getattr(client, "_loop", False) is True
                    and _commercial_enabled(client._config) and not j.get("private")):
                return
    raise ServiceError("补查复议授权无法核对，未发送请求。", code="joint_budget")


def prepare(run, client, *, slots):
    j = run["joint"]
    if j.get("calls") or j.get("read_calls") or "seat_loop_version" in j:
        raise ServiceError("不可更换正在执行的研究协议。", code="joint_budget")
    fields = dict(seat_loop_version=1, loop_slots=slots, loop_calls=[])
    guard(j | fields, client)
    j.update(fields)


def authorize(j, client, phase, seat):
    guard(j, client)
    if (j["phase"] != 4 or j["pos"] != 0 or len(j["loop_calls"]) >= j["loop_slots"]
            or any(c["phase"] == phase and c["seat"] == seat for c in j["loop_calls"])):
        raise ServiceError("复议步骤已发出或超出预留，未重复调用。", code="joint_budget")


def directory_hash(t):
    return engine.digest([t["seat"], t["late_query"], t["late_leads"]])


def _menu(run, t):
    """Preserve directory numbering, never use a title rule or search rank."""
    seen = {s["url"] for s in run["sources"]
            if s["id"] in t["read"] + t["more_read"] + t["challenge_read"]}
    return {n: row for n, row in enumerate(t["late_leads"], 1) if row["url"] not in seen}


def _bound(run, t):
    rows = t["late_leads"]
    return (t["challenge_decision"] == "补查" and rounds._same_late_plan(run, t)
            and t["late_query"] == t["late_plan"] and t["late_directory_hash"] == directory_hash(t)
            and len(rows) <= 8 and all(auto.web._safe_lead(row) for row in rows)
            and len({s["url"] for s in rows}) == len(rows))


def _new(t):
    return auto._unique(t.get("late_read", []), t.get("challenge_read", []))


def _additions(j):
    traces = j["seat_traces"]
    found = auto._unique(*(_new(t) for t in traces))
    if j.get("loop_commercial") != 1:
        return found
    # A new reader of an existing excerpt does not, on its own, warrant
    # six further paid requests. Preserve that read in the seat's own record.
    prior = {sid for t in traces for key in ("read", "more_read") for sid in t.get(key, [])}
    return [sid for sid in found if sid not in prior]


def _needs(run):
    traces = run["joint"]["seat_traces"]
    owners = [i for i, t in enumerate(traces) if t.get("late_plan") and _menu(run, t)]
    needed = len(owners) + (6 if owners or _additions(run["joint"]) else 0)
    return owners, needed


def commercial_order(run):
    """Narrow the admitted itinerary only when the corresponding decision is known."""
    from joint_provider import _AUTONOMOUS_ORDER, _LOOP_ORDER
    j = run["joint"]
    if j["phase"] < 4:
        return list(_LOOP_ORDER)
    base = list(_AUTONOMOUS_ORDER)
    traces = j["seat_traces"]
    if [t["seat"] for t in traces] != [name for _, name in base[:6]]:
        raise ValueError("unverified seat order")
    owners, _ = _needs(run)
    picks = [(PICK, traces[i]["seat"]) for i in owners]
    # A decision can precede its HTTP read by a whole checkpoint. Keep the
    # debate reserved until all such reads resolve, even after a restart.
    discuss = _additions(j) or any("late_read" not in traces[i] for i in owners)
    debate = [(DEBATE, t["seat"]) for t in traces] if discuss else []
    return base[:24] + picks + debate + base[24:]


def _revisit(t):
    r = t.get("rebuttal")
    return (f"{t['seat']} 对{r['target']}的复议（{r['stance']}） {r['text']}" if r else "")


def writer_context(j, quote):
    if not _additions(j):
        return []
    lines = ["补证后再讨论。请依据新增原文修订原有判断，逐项回应关键缺口，保留分歧及行动条件。"
             "主稿引用影响判断的新增原文，讨论本身不可作证。"]
    for t in j["seat_traces"]:
        r = t.get("rebuttal")
        if not r:
            lines.append(t["seat"] + " 未取得有效复议意见。")
        else:
            lines.append(f"{t['seat']} 对{r['target']}的复议（{r['stance']}） " + quote(r["text"], 140))
    return lines


def prompt(run, phase, i, *, excerpts=None):
    j = run["joint"]
    traces = j["seat_traces"]
    t = traces[i]
    head = auto._head(run, phase, i)
    for scale in (1, .75, .5, .3, .15, .08):
        def brief(s):
            if not s or scale == 1:
                return s
            last = re.split(r"(?<=[。！？])\s*(?=\S)", s)[-1]
            return rounds._summary(s, max(len(last) + 4, int(len(s)*scale)))
        shown = {}
        if phase == PICK:
            ids = []
            lines = ["本席质疑 " + brief(t["challenge"]), "本席发现的缺口 " + brief(t["challenge_gap"]),
                     "本席新查询 " + t["late_query"], "目录校验 " + directory_hash(t)]
            for n, row in _menu(run, t).items():
                lines.append(f"{n}. {row['title']} · {row['publisher']} · {row['published']}")
            lines.append('以上仅为候选标题，不能当作事实。按缺口自主选读至多两篇，'
                         '只返回 JSON，selected 为目录编号数组（不合适时留空数组），reason 说明选读或停止理由。')
            lines.append("复议目录 1\n可选编号 " + ",".join(map(str, _menu(run, t))))
        elif phase == DEBATE:
            fresh = _additions(j)
            # No title, unsupported claim, or hidden full article enters the evidence packet.
            own = _new(t)
            others = [sid for sid in auto._unique(fresh, t["cited"], t["challenge_cited"]) if sid not in own]
            own_text, own_ids = auto._packet(run, own, 650 * len(own), excerpts=shown) if own else ("", [])
            shared, shared_ids = auto._packet(
                run, others, 2800 - len(own_text), excerpts=shown, whole_scale=1
            ) if others else ("", [])
            packet = "\n".join(filter(None, (own_text, shared)))
            ids = own_ids + shared_ids
            if not set(fresh) <= set(ids):
                break
            from joint_cross import visible_checks
            lines = ["核对新增正文和此前证据", packet, visible_checks(j, ids), "本席原判断 " + brief(t["opinion"]),
                     "本席缺口或停止依据 " + brief(t["challenge_gap"]),
                     "本席补读 " + (" ".join(own) or "无，请核对他席提供的正文"),
                     "以下意见仅供讨论，不能当作事实。"]
            for n, peer in enumerate(traces):
                lines.append(f"第{n+1}席 {peer['seat']} 回应{peer['responds_to']} " + brief(peer["challenge"]))
                if n < i and peer.get("rebuttal"):
                    lines.append(brief(_revisit(peer)))
            lines.append('针对一位他席的论据更新判断，说明新证据如何改变判断或支持保留意见。'
                         '若能核实关键缺口，先单列带引文的事实句，另句解释判断与保留意见；证据不够则如实说明。'
                         '必须引用自己补读的正文，未补读则引用他席新增正文。逐句带可见编号如[S1]。'
                         '只返回 JSON，peer 为对方席号字符串，stance 选修订、维持或保留，view 为有据回应。')
            peers = [str(n+1) for n, p in enumerate(traces) if n != i and p.get("challenge")]
            lines.append("复议讨论 1\n可回应席 " + (",".join(peers) or "-"))
        else:
            raise ValueError(phase)
        messages = rounds._messages(head, "\n".join(lines))
        if phase == PICK and j.get("loop_commercial") == 1:
            from joint_provider import _LOOP_INPUTS, _OVERHEAD, wire
            from joint_actions52 import response_format
            schema = response_format(messages[1]["content"])
            if len(wire._encode(messages)) + _OVERHEAD + len(wire._encode(schema)) > _LOOP_INPUTS[PICK]:
                continue
        if len(json.dumps(messages, ensure_ascii=False).encode()) <= 16900:
            if excerpts is not None:
                excerpts.update(shown)
            return messages, ids
    raise ServiceError("补查复议材料无法在请求中完整呈现。", code="joint_input")


def _json(raw, fields):
    from joint_actions52 import _unique
    try:
        data = json.loads(raw, object_pairs_hook=_unique)
    except (TypeError, ValueError, RecursionError):
        return {}
    return data if type(data) is dict and set(data) == set(fields) else {}


def _choice(run, t, raw):
    row = _json(raw, ("selected", "reason"))
    picked, reason = row.get("selected"), row.get("reason")
    if (type(picked) is not list or len(picked) > 2
            or any(type(n) is not int or n not in _menu(run, t) for n in picked)
            or len(picked) != len(set(picked)) or type(reason) is not str
            or len(reason.strip()) < 4 or rounds._unsupported_reason(run, reason, [])):
        return None
    return row


def _reply(run, i, raw, excerpts):
    j = run["joint"]
    t = j["seat_traces"][i]
    row = _json(raw, ("peer", "stance", "view"))
    peer, stance, view = row.get("peer"), row.get("stance"), row.get("view")
    if (peer not in list("123456") or int(peer) == i+1 or stance not in ("修订", "维持", "保留")
            or type(view) is not str or not view.strip()):
        return None
    other = j["seat_traces"][int(peer)-1]
    if not other["challenge"]:
        return None
    visible = list(excerpts)
    projection = dict(run, sources=[dict(s, text=excerpts[s["id"]], excerpt=excerpts[s["id"]])
                                   for s in run["sources"] if s["id"] in excerpts])
    text, blocked = auto._opinion(projection, view, visible)
    ids = engine._ref_ids(text)
    if (not text or blocked or not set(ids).intersection(_new(t) or _additions(j))
            or rounds._echo(projection, text, t["challenge"] + t["opinion"], visible)):
        return None
    if any(rounds._echo(projection, text, prior["rebuttal"]["text"], visible)
           for prior in j["seat_traces"][:i] if prior.get("rebuttal")):
        return None
    return dict(target=other["seat"], stance=stance, text=text, ids=ids)


def _verify(run, i, phase, rec):
    from joint_publication import _credentials
    j = run["joint"]
    t = j["seat_traces"][i]
    key = "loop_choice" if phase == PICK else "rebuttal"
    raw = t.get(key + "_raw")
    excerpts = {}
    msgs, ids = prompt(run, phase, i, excerpts=excerpts)
    cost = rec.get("usage", {}).get("cost", 0)
    if (rec.get("phase") != phase or rec["prompt_hash"] != engine.digest(msgs)
            or rec["available"] != ids or not _credentials(j, rec, t["seat"], j["roster"][i]["model"])
            or type(cost) not in (int, float) or not 0 <= cost <= (0.075 if j.get("loop_commercial") else 0)
            or not isinstance(raw, str)
            or (rec["code"] == "ok" and (not raw or rec["response_hash"] != engine.digest(raw)))
            or (rec["code"] != "ok" and raw)):
        return False
    expected = _choice(run, t, raw) if phase == PICK else _reply(run, i, raw, excerpts)
    return engine.digest(t.get(key)) == engine.digest(expected)


def _check_owners(run, owners, enough):
    j = run["joint"]
    for i, t in enumerate(j["seat_traces"]):
        if not t.get("late_plan"):
            if any(k.startswith("late_") for k in t):
                return False
        elif (not _bound(run, t) or not auto._link(run, t, "late_", t["read"] + t["more_read"] + t["challenge_read"])
              or engine.digest(t["late_selected"]) != engine.digest(t.get("loop_choice", {}).get("selected", []))):
            return False
        if (i not in owners or not enough) and ("loop_choice_raw" in t or "loop_choice" in t):
            return False
    return True


def replay(run):
    """Never infer an action or a vote from its position in the log."""
    j = run["joint"]
    from joint_cross import for_run
    if not _protocol(j) or j["checks"] != for_run(run):
        return False
    if j.get("loop_commercial") and not _verified_usage(run):
        return False
    traces = j["seat_traces"]
    owners, needed = _needs(run)
    enough = j["loop_slots"] >= needed
    if not _check_owners(run, owners, enough):
        return False
    expected = [(i, PICK) for i in owners] if enough else []
    if enough and _additions(j):
        expected.extend((i, DEBATE) for i in range(6))
    elif any("rebuttal" in t or "rebuttal_raw" in t for t in traces):
        return False
    return (len(j["loop_calls"]) == len(expected)
            and all(_verify(run, i, phase, rec)
                    for (i, phase), rec in zip(expected, j["loop_calls"])))


def _verified_usage(run):
    from joint_provider import _Client
    from joint_trace_ui import ordered_calls
    from usage_ledger import _amount
    calls = ordered_calls(run["joint"])
    metrics = run["metrics"]
    plan = commercial_order(run)
    if [(c["phase"], c["seat"]) for c in calls] != plan[:len(calls)]:
        return False
    ceiling = float(_Client._AUTONOMOUS_TURN_LIMIT)
    tokens, total, spent = 0, 0, 0
    seen = set()
    for c in calls:
        usage = c.get("usage", {})
        ref = c.get("response_id_hash")
        count, cost = usage.get("total_tokens", 0), usage.get("cost", 0)
        if (c.get("unconfirmed") or c["code"] == "pending" or type(count) is not int or count < 1
                or type(cost) not in (int, float) or not 0 <= cost <= ceiling or "cost" not in usage
                or not isinstance(ref, str) or not re.fullmatch("[a-f0-9]{64}", ref) or ref in seen
                or (c["code"] != "ok" and c.get("verified_receipt") is not True)):
            return False
        seen.add(ref)
        spent += _amount(cost)
        tokens += count
        total = round(total + cost, 10)
    return (len(calls) == metrics["model_calls"] and tokens == metrics["tokens"]
            and total == metrics["actual_reported_usd"] and spent <= _amount(ceiling, limit=True))


def _request(run, client, i, phase):
    j = run["joint"]
    t = j["seat_traces"][i]
    excerpts = {}
    raw, _ = engine._call(run, client, i, phase, excerpts=excerpts)
    key = "loop_choice" if phase == PICK else "rebuttal"
    t[key + "_raw"] = raw
    parsed = _choice(run, t, raw) if phase == PICK else _reply(run, i, raw, excerpts)
    if parsed:
        t[key] = parsed
    if phase == PICK:
        t["late_selected"] = parsed["selected"] if parsed else []
        if not t["late_selected"]:
            t.update(late_read=[], late_error="本席决定不选读" if parsed else "选读回复无效，未代选")
    run["stage"] = phase + " · " + t["seat"]


def _pause(run):
    run.update(status="failed", stage="补证记录待核对",
               error="目录、已发请求或原文记录无法一致核对，已停止，未重复发出。")
    return True


def advance(run, client, session):
    """One request or read per checkpoint. All six see the completed first debate."""
    # The cloud recovery wrapper exposes the authenticated reader separately
    # from its search callable, just as in the initial autonomous read.
    session = getattr(session, "seat_session", session)
    j = run["joint"]
    traces = j["seat_traces"]
    if (len(j["calls"]) != 18 or len(j["read_calls"]) != 6 or len(traces) != 6
            or run["metrics"]["model_calls"] != 24 + len(j["loop_calls"])
            or run.get("pending_model_request") or run.get("async_request_outcome_unknown")
            or any(c.get("code") == "pending" or c.get("unconfirmed") for c in j["loop_calls"])):
        return _pause(run)
    owners, needed = _needs(run)
    enough = j["loop_slots"] >= needed
    done = 0
    for i, t in enumerate(traces):
        if not t.get("late_plan"):
            continue
        if not _bound(run, t):
            return _pause(run)
        if not enough or i not in owners:
            t.update(late_selected=[], late_read=[], late_error=t.get("late_error") or (
                "复议预留不足，未发出请求" if not enough else "无可选新增原文"))
            continue
        if "loop_choice_raw" not in t:
            if done != len(j["loop_calls"]):
                return _pause(run)
            _request(run, client, i, PICK)
            return True
        if (done >= len(j["loop_calls"]) or not _verify(run, i, PICK, j["loop_calls"][done])
                or engine.digest(t.get("late_selected")) != engine.digest(t.get("loop_choice", {}).get("selected", []))):
            return _pause(run)
        done += 1
        if "late_read" not in t:
            from joint_cross import for_run
            t["late_read"] = auto._read(session, run, t, "late_")
            j["checks"] = for_run(run)
            run["stage"] = "核对新增原文 · " + t["seat"]
            return True
    if not _check_owners(run, owners, enough):
        return _pause(run)
    if enough and _additions(j):
        for i, t in enumerate(traces):
            if "rebuttal_raw" not in t:
                if done != len(j["loop_calls"]):
                    return _pause(run)
                _request(run, client, i, DEBATE)
                return True
            if done >= len(j["loop_calls"]) or not _verify(run, i, DEBATE, j["loop_calls"][done]):
                return _pause(run)
            done += 1
    if done != len(j["loop_calls"]):
        return _pause(run)
    return False


def limitations(j):
    additions = set(_additions(j))
    issues = []
    # The directory, automatically assembled review appendix and scope list
    # also contain IDs. Only the original answer and its accepted text count.
    sections = j.get("publication", {}).get("sections", [])
    core = sections[0]["text"] if sections and sections[0]["title"] in ("核心判断与依据", "补证后的主笔判断") else ""
    written = set(engine._ref_ids(j.get("author_raw", ""))) & set(engine._ref_ids(core))
    for t in j["seat_traces"]:
        if t.get("late_plan") and not t.get("loop_choice") and (
                "预留不足" in t.get("late_error", "") or "loop_choice_raw" in t):
            issues.append(t["seat"] + " · 目录选读未确认")
        if additions and not t.get("rebuttal"):
            issues.append(t["seat"] + " · 缺少有新增引文的复议意见")
        if t.get("challenge_rule") == "关键" and _new(t) and not written.intersection(_new(t)):
            issues.append(t["seat"] + " · 主稿未引用本席关键补证")
    if additions and not written.intersection(additions):
        issues.append("主稿未吸收新增原文")
    return issues
