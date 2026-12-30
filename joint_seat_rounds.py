"""Explicit selection protocol for new public studies.

The 31 paid slots are unchanged. A researcher can propose an alternate query
during selection, then choose a title after seeing the first originals. A new
gap raised during analysis gets its own index for the discussion. Only an
explicit choice can fetch an original. The writer and reviewer see late reads.
"""

import json
import re
import unicodedata

import joint_engine as engine
import joint_autonomous as base
from providers import ServiceError


def _lines(raw):
    return [
        unicodedata.normalize("NFKC", x).strip(" *。")
        for x in raw.splitlines()
        if x.strip()
    ]


def _same_title(line, lead):
    # The model sometimes repeats the exact title and publisher instead of
    # emitting a bare ID. Never accept a mere prefix, fuzzy title or list rank.
    def canonical(value):
        return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value)).strip(" *。")

    title = canonical(engine.clean(lead.get("title"), 80))
    byline = canonical(engine.clean(lead.get("publisher"), 14))
    day = canonical(lead.get("published", ""))
    return bool(
        title and canonical(line) in {title, title + byline, title + byline + day}
    )


def select(raw, leads):
    """Accept explicit indices or a verified title paired with its actual ID."""
    lines = _lines(raw)
    if not lines:
        return []
    numbered = [s for s in lines if not s.startswith(("备查|", "备查:"))]
    if not numbered:
        return []
    match = re.fullmatch(
        r"(?:(?:选读|选择|编号|阅读)[ :|*]*)?第?\[?([1-8](?:[ 、,和及]+[1-8]){0,2})\]?篇?(?:\s*\|[^|]+)?",
        numbered[0],
    )
    if match and len(numbered) == 1:
        selected = list(dict.fromkeys(map(int, re.findall("[1-8]", match[1]))))
        return selected if max(selected) <= len(leads) else []
    if len(numbered) > 3:
        return []
    selected = []
    for line in numbered:
        pair = re.fullmatch(r"(?:[1-3][.、]\s*)?([1-8])[.、:]\s*(.+)", line)
        if not pair:
            return []
        n = int(pair[1])
        if n <= len(leads) and _same_title(pair[2], leads[n - 1]) and n not in selected:
            selected.append(n)
    return selected


def _plan(raw):
    plans = [
        base._query(x[3:]) for x in _lines(raw) if x.startswith(("备查|", "备查:"))
    ]
    return plans[0] if len(plans) == 1 else ""


def _title_list(t, prefix, seen, width=60):
    # Keep the directory's original 1-based indices even after exclusion.
    return (
        "\n".join(
            f"{n}. {engine.clean(row['title'], width)} {engine.clean(row['publisher'], 14)} {row['published']}"
            for n, row in enumerate(t[prefix + "leads"], 1)
            if row["url"] not in seen
        )
        or "无可选标题"
    )


def _exclude(run, t, prefix):
    ids = t["read"] + (t.get("more_read", []) if prefix == "challenge_" else [])
    return {r["url"] for r in run["sources"] if r["id"] in ids}


def _decision(raw, *, discussion):
    """Only a complete last-line instruction is actionable."""
    lines = _lines(raw)
    fields = (
        [f.strip() for f in re.split(r"[|:]", lines[-1], maxsplit=3)] if lines else []
    )
    body = "\n".join(raw.strip().splitlines()[:-1])
    if (
        len(fields) == 2
        and fields[0] == "结束"
        and len(re.sub(r"[^a-zA-Z0-9一-鿿]", "", fields[1])) >= 4
        and fields[1] not in ("具体理由", "无需补查", "没有理由", "不必补查")
    ):
        return "结束", "", "", engine.clean(fields[1], 100), body
    if len(fields) == 4 and fields[2] in ("关键", "旁证") and fields[3]:
        action, arg, weight, reason = fields
        if action == "补读" and re.fullmatch("[1-8]", arg):
            return action, arg, weight, engine.clean(reason, 100), body
        if action == "补查" and not discussion and (query := base._query(arg)):
            return action, query, weight, engine.clean(reason, 100), body
    return "未明确", "", "", "未收到可执行的补查决定", raw


def _target(run, body, i):
    rows = [re.fullmatch(r"回应\s*[|:]\s*第?([1-6])席?", x) for x in _lines(body)]
    seats = [int(m[1]) - 1 for m in rows if m]
    if len(seats) != 1 or seats[0] == i:
        return ""
    peer = run["joint"]["seat_traces"][seats[0]]
    return peer["seat"] if peer.get("opinion") else ""


def entry(run, t, phase, i, raw, visible):
    discussion = phase == "讨论"
    key, prefix, label = (
        ("challenge", "challenge_", "challenge_")
        if discussion
        else ("opinion", "more_", "")
    )
    action, arg, weight, reason, body = _decision(raw, discussion=discussion)
    target = _target(run, body, i) if discussion and t.get("opinion") else ""
    if discussion:
        body = "\n".join(
            x
            for x in body.splitlines()
            if not re.fullmatch(r"[ *]*回应\s*[|｜:：]\s*第?[1-6]席?[ *。]*", x)
        )
    substantive = []
    ignored = 0
    for line in re.split(r"(?<=[。！？!?])|\n+", body):
        claim = re.sub(r"[^a-zA-Z0-9一-鿿]", "", re.sub(r"\[S\d+\]", "", line))
        if (
            not claim
            or len(claim) < 7
            or re.fullmatch(
                r"(?:目前|现有|本席|我|公开|原文|相关|仍|暂时|还|尚|无法|不能|没有|资料|材料|证据|依据|信息|不足|充分|支持|同意|不同意|判断|对方|以上|上述|观点|意见|需要|补充|核实|核查|得出|明确|结论|分析|进一步)+",
                claim,
            )
        ):
            ignored += bool(line.strip())
        else:
            substantive.append(line)
    text, blocked = base._opinion(run, "\n".join(substantive), visible)
    blocked += ignored
    selected = []
    if action == "补读":
        n = int(arg)
        leads = t[prefix + "leads"]
        if n <= len(leads) and leads[n - 1]["url"] not in _exclude(run, t, prefix):
            selected.append(n)
    info = {
        key: text,
        key + "_raw": raw,
        label + "decision": action,
        label + "gap": reason,
        label + "cited": engine._ref_ids(text),
        label + "blocked": blocked,
        prefix + "selected": selected,
        prefix + "rule": weight,
    }
    item = dict(
        seat=t["seat"],
        text=text,
        refs=info[label + "cited"],
        issue="" if text else "缺少本席可核对的独立引文",
    )
    if discussion:
        info["responds_to"] = item["target"] = target
    else:
        info["challenge_plan"] = arg if action == "补查" else ""
    return info, item


def _messages(head, text):
    return [
        dict(role="system", content=base._SYSTEM),
        dict(role="user", content=head + text),
    ]


def _evidence_order(j, seat=None):
    # Keep one independent anchor per seat before filling the space with
    # extras. Future challenges must never affect earlier discussion prompts.
    traces = j["seat_traces"]
    anchors = [p["cited"][:1] for p in traces]
    if seat is not None:
        return base._unique(
            traces[seat].get("more_read", []), *anchors, base._shared(traces, seat)
        )
    return base._unique(
        *(p["challenge_read"] for p in traces),
        *anchors,
        *(p["more_read"] for p in traces),
        *(p["challenge_cited"] for p in traces),
        *[p["cited"] for p in traces],
        base._roundup(j),
    )


def _gap_note(t):
    return " ".join(
        (t[k + "gap"][:42] + " " + "、".join(t.get(source + "read", [])))
        for k, weight, source in _needs(t)
        if weight == "关键"
    )


def _body(run, phase, i, scale):
    j = run["joint"]
    traces = j.get("seat_traces", [])
    if phase == "检索":
        return (
            f"自行选择适合问题的公开研究方向，可核实{engine.ROLES[i][1]}。只输出一条检索式，"
            "用主题加两三个具体关键词，空格分隔，不超过35字。勿包含个人、私密信息或网址。"
        ), []
    if phase == "主笔":
        packet, ids = base._packet(
            run, _evidence_order(j), max(1830, int(2600 * scale))
        )
        opinions = []
        for t in traces:
            width = int(140 * scale)
            opinions.append(
                f"{t['seat']} 独立意见 {t['opinion'][:width] or '待核'} "
                + (" 关键缺口 " + _gap_note(t) if _gap_note(t) else "")
                + f"回应{t['responds_to'] or '未指定'} {t['challenge'][:width] or '待核'}"
                + (
                    " 争议新增原文 " + " ".join(t["challenge_read"])
                    if t["challenge_read"]
                    else ""
                )
            )
        return (
            "公开原文摘录\n"
            + packet
            + "\n独立意见和讨论（不可充当事实）\n"
            + "\n".join(opinions)
            + "\n先回答用户，按问题选择经营、战略、财务或投资视角。区分事实、推断和待核事项，"
            "说明成因、风险、不同解释和行动条件。对照新增原文修正判断，保留有依据的分歧。"
            "缺少数据只作定性分析，禁止虚构数字。每句开头逐字复制一个可见原文编号，"
            "不得以他人意见代替引文。写四到六个完整短段，重要内容优先，避免重复。"
        ), ids
    t = traces[i]
    intro = "你的查询：" + t["query"] + "\n"
    if phase == "选读":
        return (
            intro
            + "选读任务，仅返回你选中的编号。禁止复述标题、撰写摘要、编造资料。\n"
            + _title_list(t, "", set(), 80)
            + "\n标题不是证据。第一行只输出一至三个编号，用英文逗号隔开，不要超过三个。"
            "没有合适资料写放弃。若仍有缺口，可另起一行写 备查｜新检索词，以便你在读完后选择新原文。"
            "不要复述标题或写额外内容。"
        ), []
    if phase not in ("分析", "讨论"):
        raise ValueError(phase)
    discussion = phase == "讨论"
    prefix = "challenge_" if discussion else "more_"
    choices = _title_list(t, prefix, _exclude(run, t, prefix), int(50 * scale))
    others = ""
    if discussion and t["opinion"]:
        shared = _evidence_order(j, i)
        peers = "\n".join(
            f"第{k + 1}席 {p['seat']} {p['opinion'][: int(126 * scale)] or '缺少独立引文'}"
            for k, p in enumerate(traces)
        )
        earlier = "\n".join(
            f"{p['seat']} 回应{p['responds_to']} {p['challenge'][: int(75 * scale)]}"
            for p in traces[:i]
            if p["challenge"] and p["responds_to"]
        )
        others = (
            "\n各席独立意见与已发生的讨论（不作证据）\n"
            + peers
            + "\n"
            + earlier
            + "\n你的补读原文："
            + ("、".join(t["more_read"]) or "无")
            + (
                "。此前缺口：" + t["gap"] + "。请明确引用新增原文，说明它能否弥补该缺口"
                if t["more_read"]
                else ""
            )
            + "。先核对补读内容，自选另一位有引文的同事，回应其论据，指出关键假设或反证并修正自己的判断。"
            "首行仅写 回应｜对方席位数字，第二行开始写正文。"
        )
    else:
        shared = base._unique(t["read"], t.get("more_read", []) if discussion else [])
        others = "\n请独立判断，说明最重要的依据、因果条件、反例和不确定性。"
    packet, ids = base._packet(run, shared, int((2440 if discussion else 2600) * scale))
    decision = (
        "\n候选标题（仅供选择，不能引用）\n"
        + choices
        + "\n不写前言和标题。正文每句必须以可见的原文编号如[S1]开头，共两到三句，约150至210字。未读到原文时明示缺口，不要猜测。"
        "最后单独写一行决定。无需补证写 结束｜停止理由，理由至少四字，指出具体依据或局限。"
        "要读一篇候选写 补读｜序号｜关键或旁证｜具体缺口。"
        "关键表示缺少此证就无法作核心判断，其余为旁证，二选一。"
    )
    if not discussion:
        decision += (
            "如需另搜新候选供讨论时选择，写 补查｜新检索词｜关键或旁证｜具体缺口。"
        )
    if discussion and t.get("challenge_plan"):
        intro += (
            "你在分析中提出补查：" + t["challenge_plan"] + "。缺口：" + t["gap"] + "\n"
        )
    return intro + "可引用的公开原文摘录\n" + packet + others + decision, ids


def compose(run, phase, i, head):
    # Rebuild from the same chronological slice during publication verification.
    for scale in (1, 0.89, 0.76, 0.62, 0.48, 0.35):
        text, ids = _body(run, phase, i, scale)
        messages = _messages(head, text)
        if len(json.dumps(messages, ensure_ascii=False).encode()) <= 16900:
            return messages, ids
    raise ServiceError("本轮材料超过限额。", code="joint_input")


def _directory(session, run, t, prefix, previous):
    # Reuse only this researcher's own directory, never a host-picked article.
    plan = t[prefix + "plan"]
    if plan:
        t[prefix + "query"] = plan
        t[prefix + "leads"] = base._find(session, run, t, prefix, plan)
        if run["metrics"]["tool_calls"] < run["config"]["max_tools"]:
            run["metrics"]["tool_calls"] += 1
    else:
        t[prefix + "query"] = t[previous + "query"]
        t[prefix + "leads"] = list(t[previous + "leads"])
        t[prefix + "index_events"] = ["沿用本席候选，未发新查询"]


def _originals(run, session, t, prefix):
    if prefix and t[prefix + "selected"] and not t[prefix + "plan"]:
        if run["metrics"]["tool_calls"] >= run["config"]["max_tools"]:
            t[prefix + "error"] = "本轮查阅次数已用完"
            t[prefix + "read"] = []
            return
        run["metrics"]["tool_calls"] += 1
    t[prefix + "read"] = base._read(session, run, t, prefix)
    if prefix and not t[prefix + "selected"]:
        decision = t["decision" if prefix == "more_" else "challenge_decision"]
        if decision == "补读":
            t[prefix + "error"] = t.get(prefix + "error") or "未选中新的有效编号"


def advance(run, client, session, phase, i):
    j = run["joint"]
    if phase == "检索":
        return base._step(run, client, session, phase, i)
    traces = j["seat_traces"]
    t = traces[i]
    if phase == "选读":
        if "leads" not in t:
            return base._step(run, client, session, phase, i)
        if "selector" not in t:
            raw, _ = engine._call(run, client, i, phase)
            t.update(
                selector=raw,
                selected=select(raw, t["leads"]),
                more_plan=_plan(raw),
            )
            run["stage"] = "读取所选原文 · " + t["seat"]
            return False
        if "read" not in t:
            _originals(run, session, t, "")
            if t["query"]:
                run["metrics"]["tool_calls"] += 1
            j["search_log"].append(
                dict(
                    seat=t["seat"],
                    query=t["query"],
                    ids=t["read"],
                    error="" if t["read"] else t.get("error") or "没有已读取的原文",
                )
            )
        if i == 5 and not any(x.get("read") or x.get("more_plan") for x in traces):
            run.update(
                status="failed",
                stage="未取得可核对原文",
                error="六席未读到原文且未提出备查词，已停止后续调用并保留查询与选择记录。",
            )
            return False
        return
    analysis = phase == "分析"
    prefix, previous, key, group = (
        ("more_", "", "opinion", "findings")
        if analysis
        else ("challenge_", "more_", "challenge", "challenges")
    )
    if prefix + "leads" not in t:
        _directory(session, run, t, prefix, previous)
        if t[prefix + "plan"]:
            run["stage"] = ("独立核对" if analysis else "复核争议") + " · " + t["seat"]
            return False
    if key not in t:
        raw, visible = engine._call(run, client, i, phase)
        info, item = entry(run, t, phase, i, raw, visible)
        t.update(info)
        j[group].append(item)
        if t[prefix + "selected"]:
            run["stage"] = "补读指定原文 · " + t["seat"]
            return False
    if prefix + "read" not in t:
        _originals(run, session, t, prefix)
    if i == 5:
        from joint_cross import for_run

        j["checks"] = for_run(run)
        if not any(
            x.get("read") or x.get("more_read") or x.get("challenge_read")
            for x in traces
        ):
            run.update(
                status="failed",
                stage="未取得可核对原文",
                error="尚无可核对原文，已保留各席选择并停止后续请求。",
            )
            return False


def linked(run, t):
    if any(k.startswith("retry_") for k in t) or t["more_plan"] != _plan(t["selector"]):
        return False
    for prefix, previous in (("more_", ""), ("challenge_", "more_")):
        plan = t[prefix + "plan"]
        if t[prefix + "query"] != (plan or t[previous + "query"]):
            return False
        if not plan and t[prefix + "leads"] != t[previous + "leads"]:
            return False
        if t[prefix + "read"] and not t[prefix + "selected"]:
            return False
    return True


def _needs(t):
    for key, weight, prefix in (
        ("", "more_rule", "more_"),
        ("challenge_", "challenge_rule", "challenge_"),
    ):
        action = t.get(key + "decision")
        if action in ("补读", "补查"):
            yield key, t.get(weight), ("challenge_" if action == "补查" else prefix)


def _addresses(gap, excerpt, judgment):
    """Require specific shared terms. A topical hit alone is never proof."""
    if re.search(
        r"无法核实|不能验证|尚无依据|缺乏依据|无法判断|证据不足|尚待核实|未能核实",
        judgment,
    ):
        return False
    skip = {
        "尚需",
        "需查",
        "核实",
        "核查",
        "验证",
        "需要",
        "相关",
        "重要",
        "关键",
        "资料",
        "用户",
        "企业",
        "公司",
        "是否",
        "仍需",
        "信息",
        "缺少",
        "佐证",
        "情况",
        "证据",
        "依据",
        "数据",
        "进一步",
        "公开",
        "披露",
        "问题",
        "缺口",
        "原文",
        "确认",
        "不足",
        "判断",
        "缺乏",
        "计划",
    }
    for piece in re.split(r"以及|[，,、和与及；;]", gap):
        terms = set(re.findall(r"(?=([一-鿿]{2}))", piece)) - skip
        if terms and not any(x in excerpt and x in judgment for x in terms):
            return False
    return any(
        x in excerpt and x in judgment
        for x in set(re.findall(r"(?=([一-鿿]{2}))", gap)) - skip
    )


def _checked(t, prefix, gap, docs, reviews):
    for sid in t.get(prefix + "read", []):
        if prefix == "more_" and sid in docs:
            for line in re.split(r"(?<=[。！？!?])", t.get("challenge", "")):
                if sid in engine._ref_ids(line) and _addresses(
                    gap, docs[sid][0]["excerpt"], line
                ):
                    return True
        for row in reviews:
            if (
                "issue" not in row
                and row.get("seat") == t["seat"]
                and row.get("sid") == sid
                and _addresses(gap, row.get("quote", ""), row.get("text", ""))
            ):
                return True
    return False


def limitations(j, *, critical, docs=None, reviews=()):
    result = []
    for t in j["seat_traces"]:
        for key, weight, source in _needs(t):
            if (weight == "关键") != critical:
                continue
            gap = t[key + "gap"]
            if t.get(source + "read"):
                if not critical or _checked(t, source, gap, docs or {}, reviews):
                    continue
                reason = "取得原文，但缺少本席针对该缺口的后续有效引文"
            else:
                reason = t.get(source + "error") or "没有选读到新增原文"
            result.append(f"{t['seat']} · {gap}（{reason}）")
    return list(dict.fromkeys(result))
