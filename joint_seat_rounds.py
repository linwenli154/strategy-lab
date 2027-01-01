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


def select(raw, leads, *, strict=False):
    """Accept explicit indices or a verified title paired with its actual ID."""
    lines = _lines(raw)
    if not lines:
        return []
    numbered = [s for s in lines if not s.startswith(("备查|", "备查:"))]
    if not numbered:
        return []
    if strict:
        if 1 < len(numbered) <= 3 and all(re.fullmatch("[1-8]", x) for x in numbered):
            selected = list(dict.fromkeys(map(int, numbered)))
            return selected if max(selected) <= len(leads) else []
        if re.search(r"[1-8]\s*\|\s*\d", numbered[0]):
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


def _plan(raw, *, bounded=False):
    plans = [
        base._query(x[3:], bounded=bounded) for x in _lines(raw) if x.startswith(("备查|", "备查:"))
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


def _structured(j):
    return (
        j.get("route") == "cloud"
        and j.get("seat_evidence_version") == 1
        and j.get("seat_action_version") == 1
    )


def recovery_slot(j, i):
    """A seat can replan in its scheduled selection turn, never via another model request."""
    if j.get("seat_recovery_version") != 1 or not _structured(j):
        return False
    t = j["seat_traces"][i]
    if t.get("leads") or i >= len(j.get("calls", [])):
        return False
    rec = j["calls"][i]
    if rec.get("phase") != "检索" or rec.get("seat") != t["seat"]:
        return False
    if t.get("query"):
        return (j.get("seat_flow_version") == 1 and rec.get("code") == "ok"
                and t.get("empty_lookup") is True and t.get("leads") == []
                and t.get("error") == base.NO_CANDIDATES)
    if rec.get("code") in ("timeout", "network_error"):
        return rec.get("unconfirmed") is True
    return rec.get("code") in (
        "ok", "incomplete", "response_invalid", "http_429", "http_502", "http_503", "http_504",
    )


_ACTIONS = {
    "结束": "结束", "停止": "结束", "停止补查": "结束",
    "补读": "补读", "补充阅读": "补读", "追加选读": "补读",
    "补查": "补查", "补搜": "补查", "补充检索": "补查", "重新检索": "补查",
}
_COMMAND = re.compile(
    r"(?:^|[;。,!?\s])\s*(?:[-•]|\d+[.、])?\s*[*]*(?:(?:决定|决策|动作)[* ]*[:|][* ]*)?"
    r"(" + "|".join(_ACTIONS) + r")[* ]*[:|]"
)


def _action_fields(line, command):
    """Accept harmless label variants without inferring a choice from prose."""
    action = _ACTIONS[command[1]]
    tail = line[command.end():]
    fields = [f.strip(" *") for f in (
        tail.split("|") if "|" in tail or action == "结束" else tail.split(":", 2)
    )]
    if len(fields) == 3 and action != "结束":
        arg, weight, reason = fields
        weight = {"核心": "关键", "辅助": "旁证", "非关键": "旁证"}.get(weight, weight)
        if action == "补读":
            match = re.fullmatch(r"(?:编号\s*:?\s*)?第?([1-8])篇?", arg)
            arg = match[1] if match else ""
        else:
            arg = re.sub(r"^(?:搜索词|检索词|关键词)\s*:\s*", "", arg).strip('“”"「」')
            if (
                not base.web.search._text(arg, 68)
                or base._BAD.search(base.check_text(arg)) or base.web._PRIVATE.search(base.check_text(arg))
                or base.web.search._UNSAFE.search(arg)
                or re.fullmatch(r"(?:一组)?(?:新|公开)?(?:检索词|搜索词|关键词)", arg)
            ):
                return []
        fields = [arg, weight, reason]
    return [action, *fields]


def _decision(raw, *, discussion, strict=False, structured=False, recovery=False, bounded=False, flow=False, reopen=False):
    """Only a complete last-line instruction is actionable."""
    if recovery:
        from joint_actions52 import separate
        body, directive, note = separate(raw, discussion=discussion, bounded=bounded, flow=flow, reopen=reopen)
        if not directive:
            return "未明确", "", "", note, body
        raw = body + "\n" + directive
    elif structured and raw.lstrip().startswith("{"):
        from joint_actions52 import unpack

        raw = unpack(raw, discussion=discussion)
    lines = _lines(raw)
    fields = (
        [f.strip() for f in re.split(r"[|:]", lines[-1], maxsplit=3)] if lines else []
    )
    body = "\n".join(raw.strip().splitlines()[:-1])
    if structured and lines:
        commands = [m for line in lines for m in _COMMAND.finditer(line)]
        if len(commands) > 1:
            return "未明确", "", "", "收到多个决定，未代为选择", raw
        last = _COMMAND.match(lines[-1])
        fields = _action_fields(lines[-1], last) if last else []
        if fields:
            reason = fields[-1]
            if (
                (not bounded and len(reason) > 100)
                or not re.search(r"[a-zA-Z一-鿿]{2}", _GAP_WORDS.sub(" ", reason))
                or re.fullmatch(r"(?:一个)?(?:具体)?(?:待核指标|事件|停止依据|停止理由)", reason)
            ):
                return "未明确", "", "", "未说明具体指标、事件或局限", raw
    elif strict and lines:
        if any(re.match(r"^(?:结束|补读|补查)\s*[:|]", line) for line in lines[:-1]):
            return "未明确", "", "", "收到多个决定，未代为选择", raw
        # A colon inside an explicit bar-delimited field belongs to its text.
        if re.match(r"^(?:结束|补读|补查)\s*\|", lines[-1]):
            fields = [item.strip() for item in lines[-1].split("|")]
            if len(fields) == 4 and fields[0] == "补查":
                fields[1] = re.sub(r"^(?:搜索词|检索词|关键词)\s*:\s*", "", fields[1]).strip('“”"「」')
    if (
        len(fields) == 2
        and fields[0] == "结束"
        and len(re.sub(r"[^a-zA-Z0-9一-鿿]", "", fields[1])) >= 4
        and fields[1] not in ("具体理由", "无需补查", "没有理由", "不必补查")
    ):
        return "结束", "", "", engine.clean(fields[1], len(fields[1]) if bounded else 100), body
    if len(fields) == 4 and fields[2] in ("关键", "旁证") and fields[3]:
        action, arg, weight, reason = fields
        cleaned = engine.clean(reason, len(reason) if bounded else 100)
        if action == "补读" and re.fullmatch("[1-8]", arg):
            return action, arg, weight, cleaned, body
        if action == "补查" and (query := base._query(arg, bounded=flow)):
            if not discussion or (structured and _title_request(query, flow=flow, reopen=reopen)):
                return action, query, weight, cleaned, body
    return "未明确", "", "", "未收到可执行的补查决定", raw


def _peer_label(line):
    line = unicodedata.normalize("NFKC", line).strip(" *。")
    return re.fullmatch(r"(?:[-•] *)?[*]*(?:回应|回复|质询)(?:对象)?[* ]*(?:[:|]|(?=第))\s*(.*)", line)


def _target(run, body, i):
    if _structured(run["joint"]):
        labels = [m[1] for line in body.splitlines() if (m := _peer_label(line))]
        if len(labels) != 1:
            return ""
        label = labels[0].strip(" *").casefold()
        matches = []
        for k, t in enumerate(run["joint"]["seat_traces"], 1):
            name = re.escape(t["seat"].casefold())
            if re.fullmatch(rf"{name}|第?{k}席?(?:\s*(?:\({name}\)|{name}))?", label):
                matches.append((k, t))
        if len(matches) != 1 or matches[0][0] == i + 1:
            return ""
        peer = matches[0][1]
        return peer["seat"] if peer.get("opinion") else ""
    rows = [re.fullmatch(r"回应\s*[|:]\s*第?([1-6])席?", x) for x in _lines(body)]
    seats = [int(m[1]) - 1 for m in rows if m]
    if len(seats) != 1 or seats[0] == i:
        return ""
    peer = run["joint"]["seat_traces"][seats[0]]
    return peer["seat"] if peer.get("opinion") else ""


def _echo(run, line, previous, visible):
    """Detect a copied label, excerpt or repeated claim, not its conclusion."""
    def plain(s):
        clean = re.sub(r"\[S\d+\]", "", unicodedata.normalize("NFKC", s))
        return re.sub(r"[^a-z0-9一-鿿]", "", clean.casefold())

    claim = plain(line)
    if not claim or re.fullmatch(
        r"(?:我认为|我觉得|本席认为|这是|这点|这|是|一个|一项|非常|很|值得|重要|"
        r"特别|高度|注意|重视|关注|考虑|认真|讨论|的问题|的|问题|情况|事项|观点|风险)+",
        claim,
    ):
        return True
    if previous and claim in plain(previous):
        return True
    # An excerpt copied under the wrong number is still a copy. Do not use
    # later additions to the common pool to re-judge an earlier response.
    for s in run["sources"]:
        if s["id"] not in visible:
            continue
        publisher = plain(engine.clean(s.get("publisher", ""), 13))
        date = plain(engine.clean(s.get("published_at", ""), 10))
        text = claim.removeprefix(publisher).removeprefix(date)
        packet = plain(engine.clean(s.get("title", ""), 28) + engine._excerpt(s))
        if not text or text in packet or text in plain(s.get("title", "")):
            return True
    return False


def _unsupported_reason(run, reason, visible):
    """Keep unverifiable claims in the raw trace, out of later prompts."""
    from joint_manuscript import _unsafe_citation

    if base._BAD.search(base.check_text(reason)) or _unsafe_citation(reason, set(visible)):
        return True
    if run.get("joint", {}).get("seat_flow_version") == 1:
        from joint_actions52 import numeric_match

        # Decision reasons need no source ID. An explicit ID always restricts
        # the evidence, even when the right number is in another visible row.
        excerpts = {s["id"]: engine._excerpt(s) for s in run["sources"] if s["id"] in visible}
        return not numeric_match(reason, excerpts, flow=True, allow_unreferenced=True)
    quantities = re.compile(r"(?<![\d.])\d+(?:\.\d+)?\s*(?:%|倍|(?:万|亿)?(?:元|吨|台|辆|件))")
    cited = set(engine._ref_ids(reason)) or set(visible)
    def values(body):
        text = unicodedata.normalize("NFKC", body)
        return {re.sub(r"\s+", "", q) for q in quantities.findall(text)}
    requested = values(reason)
    if not requested:
        return False
    observed = set()
    for source in run["sources"]:
        if source["id"] in cited and source["id"] in visible:
            observed.update(values(engine._excerpt(source)))
    return not requested.issubset(observed)


def entry(run, t, phase, i, raw, visible, *, excerpts=None):
    if excerpts is not None:
        # The event log keeps the original document. Evaluate only the exact
        # passages in this request, not unseen text from a later or longer read.
        visible = [sid for sid in visible if excerpts.get(sid)]
        run = dict(run, sources=[
            dict(s, text=excerpts[s["id"]], excerpt=excerpts[s["id"]]) if s["id"] in visible else s
            for s in run["sources"]
        ])
    discussion = phase == "讨论"
    structured = _structured(run["joint"])
    key, prefix, label = (
        ("challenge", "challenge_", "challenge_")
        if discussion
        else ("opinion", "more_", "")
    )
    strict = run["joint"].get("seat_evidence_version") == 1
    bounded = run["joint"].get("seat_output_version") == 1
    flow = run["joint"].get("seat_flow_version") == 1
    reopen = run["joint"].get("seat_loop_version") == 1
    action, arg, weight, reason, body = _decision(
        raw, discussion=discussion, strict=strict, structured=structured,
        recovery=structured and run["joint"].get("seat_recovery_version") == 1, bounded=bounded,
        flow=flow, reopen=reopen,
    )
    if strict and action != "未明确" and _unsupported_reason(run, reason, visible):
        action, arg, weight, reason = "未明确", "", "", "决定含有无法核对的引文或数值"
    if strict and (
        arg in ("新检索词", "检索词", "关键词") or reason in (
            "停止理由", "结束理由", "停止的具体依据或局限", "具体依据或局限",
            "具体缺口", "证据缺口", "待核问题", "尚缺的具体证据", "具体停止理由",
        )
    ):
        action, arg, weight, reason = "未明确", "", "", "只复述了决定格式"
    target = _target(run, body, i) if discussion and t.get("opinion") else ""
    previous = t.get("opinion") if discussion else ""
    if structured:
        # Even an invalid instruction may contain a real reference. It cannot
        # count as an independent judgment when the control line is rejected.
        body = "\n".join(
            line for line in body.splitlines()
            if not _peer_label(line)
            and not _COMMAND.match(unicodedata.normalize("NFKC", line).strip())
        )
        if target:
            peer = next(p for p in run["joint"]["seat_traces"] if p["seat"] == target)
            previous += "\n" + peer["opinion"]
    elif discussion:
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
            or (run["joint"].get("seat_evidence_version") == 1
                and _echo(run, line, previous, visible))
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
        elif structured:
            action, weight, reason = "未明确", "", "补读编号不在本席可选的未读候选中"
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
    if structured and run["joint"].get("seat_recovery_version") == 1:
        from joint_actions52 import separate
        note = separate(raw, discussion=discussion, bounded=bounded, flow=flow, reopen=reopen)[2]
        if action == "未明确" and not note:
            note = "动作未通过核验，未发起新查阅"
        if discussion and (not target or (flow and not text)):
            note = (note + "；" if note else "") + (
                "未确认有效的他席回应对象" if not target else "缺少可核对的回应引文"
            )
            if action in ("补查", "补读"):
                info.update(challenge_decision="未明确", challenge_selected=[], challenge_rule="",
                            challenge_gap="未确认跨席回应，未发起补证")
                action = "未明确"
        info[label + "diagnostic"] = note
    item = dict(
        seat=t["seat"],
        text=text,
        refs=info[label + "cited"],
        issue="" if text else "缺少本席可核对的独立引文",
    )
    if discussion:
        info["responds_to"] = item["target"] = target
        if action == "补查" and structured:
            new, title = _title_request(arg, flow=flow, reopen=reopen)
            previous = (t.get("query"), t.get("more_query"), t.get("challenge_query"))
            if flow:
                previous += (t.get("recover_query"),)
                def key_for_query(value):
                    return unicodedata.normalize("NFKC", value or "").casefold().split()
                repeated = any(key_for_query(old) == key_for_query(new) for old in previous)
            else:
                repeated = new in previous
            if repeated:
                info.update(challenge_decision="未明确", challenge_rule="",
                            challenge_gap="检索式重复，未作为新补查")
            else:
                info.update(late_plan=new, late_title=title, late_rule=weight)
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
        *(p.get("late_read") or p["challenge_read"] for p in traces),
        *anchors,
        *(p["more_read"] for p in traces),
        *(p["challenge_cited"] for p in traces),
        *[p["cited"] for p in traces],
        base._roundup(j),
    )


def _gap_note(t, *, detail=False, width=100, flow=False):
    if detail:
        notes = []
        for k, weight, source in _needs(t, flow=flow):
            question = t[k + "gap"]
            if width is not None and len(question) > width:
                question = question[:width] + "…"
            refs = "".join(f"[{sid}]" for sid in t.get(source + "read", []))
            notes.append(f"{weight} {question} {refs or '未取得新原文'}")
        return "；".join(dict.fromkeys(notes))
    return " ".join(
        (t[k + "gap"][:42] + " " + "、".join(t.get(source + "read", [])))
        for k, weight, source in _needs(t, flow=flow)
        if weight == "关键"
    )


def _summary(text, width):
    """Quote only entire statements. A summary is never additional evidence."""
    if len(text) <= width:
        return text
    marker = "（节选）"
    lines = [s.strip() for s in re.split(r"(?<=[。！？!?])|\n+", text) if s.strip()]
    short = "".join(base._whole(lines, width-len(marker)))
    return marker + short if short else "（整句过长未转述）"


def _body(run, phase, i, scale, *, excerpts=None):
    j = run["joint"]
    traces = j.get("seat_traces", [])
    structured = _structured(j)
    bounded = j.get("seat_output_version") == 1

    def quote(value, previous):
        if not bounded:
            return value[:int(previous * scale)]
        # Preserve short minority views even if a much longer intervention
        # from another seat forces the request to shrink. Never omit a whole
        # view or cut away its final qualification to squeeze into the wire.
        if scale == 1 or not value:
            return value
        last = next((s.strip() for s in reversed(re.split(r"(?<=[。！？!?])|\n+", value))
                     if s.strip()), "")
        minimum = len(last) + len("（节选）")
        return _summary(value, max(minimum, int(len(value) * scale)))

    if phase == "检索":
        if j.get("seat_intent_version") == 1:
            if base.web.offer_publishers(run):
                return (f"从{engine.ROLES[i][1]}角度自行选一个可验证的方向和合适的公开来源。"
                        "主体由系统添加。查国内公开报道可用央视网或中国新闻网，分别以「央视库 」或「中新库 」开头，"
                        "合并主体后检索式限28字符。查开放论文用「学术库 」，查世行报告用「世行库 」。"
                        "查普通网页不加前缀。只选一种。禁止个人、私密信息、附件、网址和检索指令。"
                        "只输出一行中英文关键词，用空格分隔，最多68字符。不要复述问题、解释或列清单。"), []
            return (f"围绕问题独立拟定可检验的方向，可核实{engine.ROLES[i][1]}。只写一行中英文公开检索词，"
                    "保留专业术语，可用原文语言和来源类型。系统会补上主体。用空格分隔，整式最多68字符。"
                    "检索开放论文或世行报告可在词首加「学术库 」或「世行库 」。"
                    "禁止个人、私密信息、附件内容、网址和检索指令。"), []
        return (
            f"自行选择适合问题的公开研究方向，可核实{engine.ROLES[i][1]}。只输出一条检索式，"
            "用主题加两三个具体关键词，空格分隔，不超过35字。勿包含个人、私密信息或网址。"
        ), []
    if phase == "主笔":
        # Reserve room for six cited anchors and up to twelve supplements,
        # ahead of uncited items. Only shrink the discussion summaries.
        packet, ids = base._packet(
            run, _evidence_order(j), 2600 if structured else max(1830, int(2600 * scale)),
            excerpts=excerpts, whole_scale=scale
        )
        opinions = []
        for t in traces:
            width = int(140 * scale)
            if structured:
                note = _gap_note(t, detail=True, width=None if bounded else int(80 * scale),
                                 flow=j.get("seat_flow_version") == 1)
                if bounded and scale < 1:
                    note = quote(note, 80)
                opinions.append(
                    f"{t['seat']} 独立意见 {quote(t['opinion'], 140) or '待核'} "
                    f"回应{t['responds_to'] or '未指定'} {quote(t['challenge'], 140) or '待核'}"
                    + (" 补证问题 " + note if note else "")
                )
                continue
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
        if j.get("seat_loop_version") == 1:
            from joint_reopen import writer_context
            from joint_cross import visible_checks
            packet += "\n" + visible_checks(j, ids)
            opinions.extend(writer_context(j, quote))
        return (
            "公开原文摘录\n"
            + packet
            + "\n独立意见和讨论（不可充当事实）\n"
            + "\n".join(opinions)
            + ("\n逐项对照补证问题和对应原文。引用能改变结论的补证，说明如何修正判断，"
               "未证实的关键前提明确列为待核，不能用假设代替。" if structured else "")
            + "\n先回答用户，按问题选择经营、战略、财务或投资视角。区分事实、推断和待核事项，"
            "说明成因、风险、不同解释和行动条件。对照新增原文修正判断，保留有依据的分歧。"
            "缺少数据只作定性分析，禁止虚构数字。每句开头逐字复制一个可见原文编号，"
            "不得以他人意见代替引文。"
            + ("重要内容优先，避免重复。" if bounded else "写四到六个完整短段，重要内容优先，避免重复。")
        ), ids
    t = traces[i]
    intro = "你的查询：" + t["query"] + "\n"
    if phase == "选读":
        if recovery_slot(j, i):
            reason = ("原检索式「" + t["query"] + "」没有候选。请换一个方向，不能原样重查。"
                      if t.get("query") else "首轮未取得可用检索式，没有可选标题。")
            return (
                reason + "请你根据原问题重新确定公开检索方向，"
                "并亲自指定一个标题必须包含的具体词。只读唯一匹配的原文，零项或多项均不代选。"
                "新检索词限35字，用空格分隔。标题词限二至十二个汉字或英文字母。"
                "勿含个人信息、私密内容、文件或网址。只返回一行“新检索词#标题词”或“放弃”，"
                "替换占位词，不加引号和说明。"
            ), []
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
    if recovery_slot(j, i):
        intro = "你在选读时重新提出的查询：" + (t["recover_query"] or "无") + "\n"
    discussion = phase == "讨论"
    prefix = "challenge_" if discussion else "more_"
    choices = _title_list(t, prefix, _exclude(run, t, prefix), int(50 * scale))
    others = ""
    if discussion and t["opinion"]:
        shared = _evidence_order(j, i)
        peers = "\n".join(
            f"第{k + 1}席 {p['seat']} {quote(p['opinion'], 126) or '缺少独立引文'}"
            for k, p in enumerate(traces)
        )
        earlier = "\n".join(
            f"{p['seat']} 回应{p['responds_to']} {quote(p['challenge'], 75)}"
            for p in traces[:i]
            if p["challenge"] and p["responds_to"]
        )
        others = (
            "\n各席独立意见与已发生的讨论（不作证据）\n" + peers + "\n" + earlier
        )
        if not structured:
            others += (
                "\n你的补读原文："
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
        if not shared and recovery_slot(j, i):
            others = "\n没有读到可核对的原文。只说明缺口，不作事实判断或引用。"
    budget = int((2440 if discussion else 2600) * scale)
    if structured and discussion and t.get("more_read"):
        # A single owner-selected source can contain 550 characters. Never
        # resolve an early gap against text cropped out of the owner's view.
        packet, ids = base._packet(run, t["more_read"], 650, excerpts=excerpts)
        rest = [sid for sid in shared if sid not in ids]
        if rest:
            body, extra = base._packet(run, rest, max(860, budget - len(packet)),
                                       excerpts=excerpts, whole_scale=scale)
            packet += "\n" + body
            ids.extend(extra)
        others += (
            f"\n你提出的补证问题：{t['gap']}。正文首句以[{t['more_read'][0]}]开头，"
            "直接说明原文显示的事实和对判断的影响。无法证实时写明仍待核的事项。"
        )
    else:
        packet, ids = base._packet(run, shared, budget, excerpts=excerpts, whole_scale=scale)
    if structured and discussion and t["opinion"]:
        others += "\n回应一位同事的具体论据，指出关键假设或反证并更新自己的判断。"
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
    if j.get("seat_evidence_version") == 1:
        # Avoid suggesting a misleading S1 or an impossible follow-up action.
        decision = "\n候选标题（仅供选择，不能引用）\n" + choices
    if discussion and t.get("challenge_plan"):
        intro += (
            "你在分析中提出补查：" + t["challenge_plan"] + "。缺口：" + t["gap"] + "\n"
        )
    return intro + "可引用的公开原文摘录\n" + packet + others + decision, ids


def _instructions(run, phase, i, ids):
    """Short output contract for new studies. Never rewrite a saved prompt."""
    if run["joint"].get("seat_evidence_version") != 1:
        return ""
    if phase == "选读":
        if recovery_slot(run["joint"], i):
            return ""
        return "\n直接写编号，按最值得读到次要排序。无关可放弃。最多选三项。"
    if phase == "主笔":
        if run["joint"].get("seat_output_version") == 1:
            from joint_provider import complex_question
            scope = ("逐项展开相关的行业、经营、财务、投资或战略分析，交代传导机制与替代解释。"
                     if complex_question(run) else "聚焦问题直接作答，有争议或证据冲突时展开分析。")
            return ("\n自行按问题复杂度、证据范围和分歧组织篇幅。" + scope +
                    "每句以来源编号开头，保留关键反证、分歧、行动前提及未决缺口。"
                    "标注节选的内容不代表完整意见，不要补全省略部分。不要凑篇幅。")
        return "\n正文限六句，每句一个有出处的判断，直接从引文编号开始，不要复制标题或原文。"
    if phase not in ("分析", "讨论"):
        return ""
    owner = run["joint"]["seat_traces"][i]
    address = ""
    peers = []
    if phase == "讨论" and owner.get("opinion"):
        peers = [str(k + 1) for k, t in enumerate(run["joint"]["seat_traces"])
                 if k != i and t.get("opinion")]
        if peers:
            address = "第一行只写回应｜数字，对方从" + "、".join(peers) + "中自选。不得重复原意见。"
    evidence = ("每句开头只用可见引文编号" + "、".join("[" + s + "]" for s in ids)
                if ids else "尚无原文，只说明缺口，不可猜测或引用")
    prefix = "more_" if phase == "分析" else "challenge_"
    seen = _exclude(run, owner, prefix)
    choices = [str(n) for n, row in enumerate(owner[prefix + "leads"], 1)
               if row["url"] not in seen]
    if _structured(run["joint"]):
        peer = ""
        if phase == "讨论":
            peer = ("peer 自选下方一位有引文的他席，填席号。回应对方论据，勿复述原意见。"
                    if peers else "无可回应席，peer 填 -。")
        actions = []
        if choices:
            actions.append("有匹配的未读原文时选补读并附一个编号")
        if phase == "分析":
            actions.append("候选未覆盖缺口时选补查，query 填一组公开检索词，勿含隐私或网址")
        else:
            actions.append("讨论引出新缺口可选补查，query 严格填 新检索词#标题必含词，"
                           "井号后用二至十二字指定选读标准。只读唯一符合的新标题，终审再判断。勿含隐私或网址")
        actions.append("已有充分依据或只能作有限判断时选结束")
        if run["joint"].get("seat_recovery_version") == 1:
            view = ("view 用两句独立判断，逐句换行，" if ids else "view ")
            flexible = run["joint"].get("seat_output_version") == 1
            lookup = ("补查时 query 写 新检索词#标题必含词，井号后用二至六字具体词，只读唯一命中的新标题。"
                      if phase == "讨论" else "补查时 query 填能检验缺口的新方向词。")
            if phase == "讨论" and run["joint"].get("seat_flow_version") == 1:
                lookup = (
                    "质疑引出新缺口才选补查，query 写 新检索词#标题必含词。"
                    "标题条件可用 + 连接两个同时必含的词，用 ; 指定一组备选条件。"
                    "每词二至十二字，整个 query 至多68字。先按首选条件，未唯一命中时才按备选，"
                    "只读唯一命中的未读原文，终审据此回应。原缺口仍需补读时选目录编号。"
                )
            if phase == "讨论" and run["joint"].get("seat_loop_version") == 1:
                lookup = ("讨论出现缺口时可选补查，query 只填新检索词，不加井号或标题条件。"
                          "检索后你会看到新目录，可自主选读或拒读，读后再与他席讨论。")
            if ids and flexible:
                view = "view 按证据充分展开判断、条件、反证和分歧，逐句换行，"
            return (
                "\n仅返回 JSON。" + peer
                + view + evidence
                + "。只依据正文，不使用标题里的数据。区分事实、推断与局限。"
                "action 只选一个，证据足以作有限判断时选结束。需要补证，关键指会推翻核心判断的缺口，"
                "旁证指其他限制。补读选未读编号。只有补查才会执行 query，其他动作请留空。"
                + lookup
                + (("可在新检索词前加一个前缀自主选源，央视库、中新库、学术库或世行库，"
                    "前缀后加空格。报道目录合并主体后限28字符。"
                    if base.web.offer_publishers(run) else "可用「学术库 」或「世行库 」前缀选库。")
                   if flexible else "")
                + "不要提供隐私或网址。"
                + ("reason 交代具体缺口或停止依据。" if flexible else "reason 写四至三十字说明具体缺口或停止依据。")
                + "\n指令版本 52.1\n可选编号 " + (",".join(choices) or "-")
                + "\n可回应席 " + (",".join(peers) or "-")
            )
        return (
            "\n仅返回一个符合约定的 JSON 对象。" + peer
            + "view 写两至三句，共不超过180字，逐句换行，" + evidence
            + "。区分原文事实、推断与局限。勿照抄标题或摘录。"
            + "action 根据已读材料只选一项。" + "。".join(actions) + "。"
            + "未发起检索时 query 留空。importance 仅缺证会改变核心判断时填关键，"
            "其余补证填旁证，结束时留空。reason 用至少四字写明一个待核指标、事件或具体停止依据。"
            + "\n指令版本 52\n可选编号 " + (",".join(choices) or "-")
            + "\n可回应席 " + (",".join(peers) or "-")
        )
    options = ["结束｜具体依据或局限"]
    if choices:
        options.append("补读｜序号｜关键或旁证｜具体缺口（序号只选" + "、".join(choices) + "之一）")
    if phase == "分析":
        options.append("补查｜新检索词｜关键或旁证｜具体缺口")
    importance = "缺证会推翻核心判断才选关键，否则选旁证。" if len(options) > 1 else ""
    if run["joint"].get("route") == "local":
        actions = ["结束｜说明目前能判断到哪一步"]
        if choices:
            actions.append("补读｜序号只选" + "、".join(choices) + "之一，选关键或旁证，再写待核事项")
        if phase == "分析":
            actions.append("补查｜自己写一组搜索词，选关键或旁证，再写待核事项")
        return (
            "\n" + address + "正文一句，不超过70字，" + evidence + "。"
            "说明这对决策有何影响。不得把标题或摘抄当作判断。下一行自主决定，任选一项。"
            + importance + "两行都用句号结束。\n" + "\n".join(actions)
        )
    return (
        "\n" + address + "正文二至三句，合计不超过180字，" + evidence + "。不得把标题、摘抄或空泛认同作为判断。"
        "最后另写一行决定。用至少四字说明具体指标或事件。" + importance +
        "只输出一种，替换占位词，决定后停止。\n" + "\n".join(options)
    )


def compose(run, phase, i, head, *, excerpts=None):
    # Rebuild from the same chronological slice during publication verification.
    scales = (1, 0.89, 0.76, 0.62, 0.48, 0.35)
    if run["joint"].get("seat_output_version") == 1:
        scales += (0.28, 0.22, 0.16, 0.10, 0.06)
    for scale in scales:
        shown = {} if excerpts is not None else None
        text, ids = _body(run, phase, i, scale, excerpts=shown)
        messages = _messages(head, text + _instructions(run, phase, i, ids))
        if len(json.dumps(messages, ensure_ascii=False).encode()) <= 16900:
            if excerpts is not None:
                excerpts.update(shown)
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


def _title_request(arg, *, flow=False, reopen=False):
    guarded = base.check_text(arg)
    if reopen:
        # Selection follows discovery. Never send a condition, URL or private term.
        if (not flow or "#" in arg or not base._query(arg, bounded=True)
                or not base.web._keyword_text(arg) or base.web._PRIVATE_NOUN.search(guarded)
                or base.web._ENGLISH_PRIVATE.search(guarded)
                or arg in ("新检索词", "检索词", "关键词", "放弃")):
            return None
        return arg, ""
    query, sep, phrase = arg.partition("#")
    query, phrase = query.strip(), phrase.strip()
    if flow:
        if (not sep or not base._query(query, bounded=True)
                or not base.web._keyword_text(arg) or base.web._PRIVATE_NOUN.search(guarded)
                or base.web._ENGLISH_PRIVATE.search(guarded)
                or query in ("新检索词", "检索词", "关键词", "放弃")):
            return None
        clauses = [part.strip() for part in phrase.split(";")]
        if len(clauses) > 2:
            return None
        plans = []
        for clause in clauses:
            words = [word.strip() for word in clause.split("+")]
            if len(words) > 2 or len(set(map(str.casefold, words))) != len(words) or any(
                not re.fullmatch(r"[一-鿿a-zA-Z0-9]{2,12}", word) or word.isdecimal()
                or word in ("标题词", "标题必含词", "关键词", "放弃", "备选条件")
                for word in words
            ):
                return None
            plans.append("+".join(words))
        if len(set(map(str.casefold, plans))) != len(plans):
            return None
        return query, ";".join(plans)
    if (sep and base._query(query) and base.web._keyword_text(query)
            and re.fullmatch(r"[一-鿿a-zA-Z0-9]{2,12}", phrase)
            and not phrase.isdecimal() and not base.web._PRIVATE_NOUN.search(base.check_text(query))):
        return query, phrase
    return None


def _unique_title(leads, phrase, seen=()):
    # A model's explicit predicate is not permission to pick the first hit.
    phrase = phrase.casefold()
    rows = [i for i, r in enumerate(leads, 1) if r["url"] not in seen
            and phrase in unicodedata.normalize("NFKC", r["title"]).casefold()]
    return rows if len(rows) == 1 else []


def _conditional(run, t, leads, *, matches=None):
    seen = _exclude(run, t, "challenge_")
    if run.get("joint", {}).get("seat_flow_version") != 1:
        return _unique_title(leads, t["late_title"], seen)
    # Conditions belong to the seat, not the search ranking. Ambiguous
    # matches can only be disambiguated by a second explicit predicate.
    for clause in t["late_title"].casefold().split(";"):
        words = clause.split("+")
        chosen = [n for n, row in enumerate(leads, 1) if row["url"] not in seen
                  and all(word and word in unicodedata.normalize("NFKC", row["title"]).casefold()
                          for word in words)]
        if matches is not None and leads:
            matches.append(chosen)
        if len(chosen) == 1:
            return chosen
    return []


def _matches_reply(run, t, phase, raw):
    bucket = "read_calls" if phase == "选读" else "calls"
    receipts = [r for r in run["joint"].get(bucket, [])
                if r.get("phase") == phase and r.get("seat") == t["seat"]]
    return (len(receipts) == 1 and receipts[0].get("code") == "ok"
            and receipts[0].get("response_hash") == engine.digest(raw))


def _same_late_plan(run, t):
    raw = t.get("challenge_raw", "")
    if not _matches_reply(run, t, "讨论", raw):
        return False
    reopen = run["joint"].get("seat_loop_version") == 1
    action, arg, weight, _, _ = _decision(
        raw, discussion=True, strict=True, structured=True, recovery=True, bounded=True, flow=True, reopen=reopen,
    )
    return (action == "补查" and weight == t.get("late_rule")
            and _title_request(arg, flow=True, reopen=reopen) == (t["late_plan"], t["late_title"]))


def _same_late_choice(run, t):
    """Do not read a different entry after restoring the saved directory."""
    matches = []
    selected = _conditional(run, t, t["late_leads"], matches=matches)
    return (_same_late_plan(run, t) and t["late_query"] == t["late_plan"]
            and engine.digest([matches, selected]) == engine.digest([t.get("late_matches"), t["late_selected"]]))


def _recovery_plan(raw):
    text = unicodedata.normalize("NFKC", raw).strip()
    plan = _title_request(text)
    if (not plan or not re.fullmatch(r"[一-鿿A-Za-z0-9 ·-]{2,35}", plan[0])
            or not re.fullmatch(r"[一-鿿A-Za-z]{2,12}", plan[1])
            or not base.web.search._text(text, 60) or not base.web._keyword_text(text)
            or base.web._PRIVATE_NOUN.search(base.check_text(text)) or base._BAD.search(base.check_text(text))
            or plan[0] in ("新检索词", "检索词", "关键词", "放弃")
            or plan[1] in ("标题词", "标题必含词", "关键词", "放弃")):
        return "", ""
    return plan


def _replan(run, t):
    query, title = _recovery_plan(t["selector"])
    if run.get("joint", {}).get("seat_flow_version") == 1 and t.get("query"):
        def normalized(text):
            return unicodedata.normalize("NFKC", text).casefold().split()
        if normalized(query) == normalized(t["query"]):
            return "", ""
    return query, title


def _recover(run, session, t):
    # Keep the empty first directory intact for replay. No model call here.
    flow = run.get("joint", {}).get("seat_flow_version") == 1
    if flow and t.get("selector") and not _matches_reply(run, t, "选读", t["selector"]):
        t.update(recover_query="", recover_title="", recover_leads=[], recover_selected=[],
                 recover_read=[], recover_error="无法核对本席改查回执，未继续查阅")
        return
    if "recover_leads" not in t:
        query, title = _replan(run, t)
        t.update(recover_query=query, recover_title=title)
        if not query:
            t.update(recover_leads=[], recover_selected=[], recover_read=[],
                     recover_error="本席放弃" if t["selector"].strip() == "放弃"
                     else "未收到安全且完整的检索式和标题词")
            return
        rows = base._find(session, run, t, "recover_", query)
        if run["metrics"]["tool_calls"] < run["config"]["max_tools"]:
            run["metrics"]["tool_calls"] += 1
        t.update(recover_leads=rows, recover_selected=_unique_title(rows, title))
        if not t["recover_selected"]:
            t["recover_error"] = t.get("recover_error") or "标题未唯一匹配，未代选"
            t["recover_read"] = []
            return
        run["stage"] = "读取符合本席条件的原文 · " + t["seat"]
        return False
    if "recover_read" not in t:
        if flow:
            query, title = _replan(run, t)
            if (not query or (query, title) != (t["recover_query"], t["recover_title"])
                    or _unique_title(t["recover_leads"], title) != t["recover_selected"]):
                t.update(recover_read=[], recover_error="无法核对本席改查决定，未读取原文")
                return
        t["recover_read"] = base._read(session, run, t, "recover_")


def _recovery_link(run, t, i):
    query, title = _replan(run, t)
    leads = t["recover_leads"]
    log = run["joint"]["search_log"][i]
    return (
        (query, title) == (t["recover_query"], t["recover_title"])
        and not t["selected"] and not t["more_plan"]
        and (query or not leads) and len(leads) <= 8
        and all(base.web._safe_lead(row) for row in leads)
        and len({row["url"] for row in leads}) == len(leads)
        and t["recover_selected"] == _unique_title(leads, title)
        and t["read"] == t["recover_read"] and bool(t["read"]) != bool(t["recover_error"])
        and log == dict(seat=t["seat"], query=query, ids=t["read"], error=t["recover_error"])
        and base._link(run, t, "recover_", [])
    )


def _late(run, session, t):
    if "late_read" in t:
        return
    flow = run.get("joint", {}).get("seat_flow_version") == 1
    if "late_leads" not in t:
        t["late_query"] = t["late_plan"]
        if flow and not _same_late_plan(run, t):
            t.update(late_leads=[], late_selected=[], late_matches=[], late_read=[],
                     late_error="无法核对本席讨论回执，未发出新查询")
            return
        rows = base._find(session, run, t, "late_", t["late_query"])
        if run["metrics"]["tool_calls"] < run["config"]["max_tools"]:
            run["metrics"]["tool_calls"] += 1
        t["late_leads"] = rows
        if run.get("joint", {}).get("seat_loop_version") == 1:
            from joint_reopen import directory_hash
            t["late_directory_hash"] = directory_hash(t)
            return
        matches = []
        t["late_selected"] = _conditional(run, t, rows, matches=matches)
        if flow:
            t["late_matches"] = matches
        if not t["late_selected"]:
            t["late_error"] = t.get("late_error") or "按本席条件未唯一匹配新标题，未代选"
            t["late_read"] = []
            return
        if flow:
            run["stage"] = "读取本席为争议选定的原文 · " + t["seat"]
            return False
    if flow and not _same_late_choice(run, t):
        t.update(late_read=[], late_error="保存的选读条件与本席决定不一致，已停止读取")
        return
    t["late_read"] = base._read(session, run, t, "late_")


def advance(run, client, session, phase, i):
    j = run["joint"]
    if phase == "检索":
        return base._step(run, client, session, phase, i)
    traces = j["seat_traces"]
    t = traces[i]
    if phase == "选读":
        if "leads" not in t:
            return base._step(run, client, session, phase, i)
        recover = recovery_slot(j, i)
        if "selector" not in t:
            raw, _ = engine._call(run, client, i, phase)
            t.update(
                selector=raw,
                selected=select(raw, t["leads"], strict=j.get("seat_evidence_version") == 1),
                more_plan="" if recover else _plan(raw, bounded=j.get("seat_output_version") == 1),
            )
            run["stage"] = ("核对本席新检索式 · " if recover else "读取所选原文 · ") + t["seat"]
            return False
        if "read" not in t:
            if recover:
                if _recover(run, session, t) is False:
                    return False
                t["read"] = t["recover_read"]
            else:
                _originals(run, session, t, "")
                if t["query"]:
                    run["metrics"]["tool_calls"] += 1
            j["search_log"].append(
                dict(
                    seat=t["seat"],
                    query=t["recover_query"] if recover else t["query"],
                    ids=t["read"],
                    error=t["recover_error"] if recover else (
                        "" if t["read"] else t.get("error") or "没有已读取的原文"
                    ),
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
        ("more_", "recover_" if recovery_slot(j, i) else "", "opinion", "findings")
        if analysis
        else ("challenge_", "more_", "challenge", "challenges")
    )
    if prefix + "leads" not in t:
        _directory(session, run, t, prefix, previous)
        if t[prefix + "plan"]:
            run["stage"] = ("独立核对" if analysis else "复核争议") + " · " + t["seat"]
            return False
    if key not in t:
        kwargs = {"excerpts": {}} if j.get("seat_flow_version") == 1 else {}
        raw, visible = engine._call(run, client, i, phase, **kwargs)
        info, item = entry(run, t, phase, i, raw, visible, **kwargs)
        t.update(info)
        j[group].append(item)
        if not analysis and t.get("late_plan"):
            run["stage"] = "按本席新查询核查争议 · " + t["seat"]
            return False
        if t[prefix + "selected"]:
            run["stage"] = "补读指定原文 · " + t["seat"]
            return False
    if prefix + "read" not in t:
        _originals(run, session, t, prefix)
    if not analysis and t.get("late_plan"):
        if _late(run, session, t) is False:
            return False
    if i == 5:
        from joint_cross import for_run

        j["checks"] = for_run(run)
        if not any(
            x.get("read") or x.get("more_read") or x.get("challenge_read") or x.get("late_read")
            for x in traces
        ):
            run.update(
                status="failed",
                stage="未取得可核对原文",
                error="尚无可核对原文，已保留各席选择并停止后续请求。",
            )
            return False


def linked(run, t, i=None):
    recover = i is not None and recovery_slot(run["joint"], i)
    if recover:
        if not _recovery_link(run, t, i):
            return False
    elif any(k.startswith("recover_") for k in t):
        return False
    if run["joint"].get("seat_loop_version") != 1 and any(key.startswith("late_") for key in t):
        if run["joint"].get("seat_flow_version") == 1 and (
                not all(base.web._safe_lead(row) for row in t["late_leads"])
                or len({row["url"] for row in t["late_leads"]}) != len(t["late_leads"])
                or not _same_late_choice(run, t)):
            return False
        if (not _structured(run["joint"]) or t.get("challenge_decision") != "补查"
                or not t.get("late_plan") or t["late_query"] != t["late_plan"]
                or len(t["late_leads"]) > 8
                or t["late_selected"] != _conditional(run, t, t["late_leads"])
                or not base._link(run, t, "late_", t["read"] + t["more_read"])):
            return False
    if any(k.startswith("retry_") for k in t) or t["more_plan"] != ("" if recover else _plan(
            t["selector"], bounded=run["joint"].get("seat_output_version") == 1)):
        return False
    for prefix, previous in (("more_", "recover_" if recover else ""), ("challenge_", "more_")):
        plan = t[prefix + "plan"]
        if t[prefix + "query"] != (plan or t[previous + "query"]):
            return False
        if not plan and t[prefix + "leads"] != t[previous + "leads"]:
            return False
        if t[prefix + "read"] and not t[prefix + "selected"]:
            return False
    return True


def _needs(t, *, flow=False):
    for key, weight, prefix in (
        ("", "more_rule", "more_"),
        ("challenge_", "challenge_rule", "challenge_"),
    ):
        action = t.get(key + "decision")
        if action in ("补读", "补查"):
            if action == "补查":
                # A new search after discussion cannot retroactively supply an
                # abandoned analysis lookup, even when both mention one metric.
                prefix = "late_" if key or (not flow and t.get("late_read")) else "challenge_"
            yield key, t.get(weight), prefix


_UNCONFIRMED = re.compile(
    r"(?:尚未|未能|无法|不能|难以|不足以|不可|没有|并未|暂未|有待|仍待|尚待|未)"
    r"(?:据此|直接|独立|充分|明确|有效|可靠|完全|进一步)?"
    r"(?:查证|核实|查明|验证|核验|证实|确认|披露|判断|证明|确定|取得证据|获得证据)"
    r"|(?:证据|依据|资料|信息)不足|(?:缺少|缺乏|暂无|尚无|没有)(?:直接|可靠|充分)?(?:证据|依据)"
)
_GAP_WORDS = re.compile(
    r"进一步|尚需|需要|仍需|有待|需查|核实|核查|验证|相关|重要|关键|资料|用户|企业|公司|"
    r"是否|信息|缺少|佐证|情况|证据|依据|数据|公开|披露|问题|缺口|原文|确认|不足|判断|缺乏|"
    r"以及|[的，,、和与及；;。？！?!：:\s]+"
)
_GENERIC = frozenset(("成本", "风险", "影响", "变化", "趋势", "计划", "业务", "发展", "指标", "水平"))
_PENDING = re.compile(
    r"待核|待查|待证|未决|未明|存疑|有待|未见|不详|不明|尚无|仍缺|缺少|缺失|缺乏|"
    r"仍需核|尚需核|未给出|未提供|无法|不能|不足以|尚未|未知|不确定|未解决|仍有缺口"
)
_FINDING = re.compile(r"显示|表明|已证实|已确认|已核实|已披露|可确认|可证实|原文记载|明确记载")


def _directions(metric, text):
    """Only simple, explicit trends adjacent to this metric, never a forecast."""
    pattern = (re.escape(metric) + r"(?:同比|环比|较上年|有所|出现|持续|明显|小幅|大幅){0,3}"
               r"(?:(增长|上升|提高|增加|上涨|上行)|(下降|降低|下滑|减少|下跌|下行))(?!率)")
    return {1 if m[1] else -1 for m in re.finditer(pattern, text)}


def _addresses(gap, excerpt, judgment, *, strict=False, flow=False):
    """Conservative text alignment for one seat, one quote and one judgment.

    Require a common specific anchor for each part of the question. A matching
    bigram in unrelated compound metrics is not corroboration. This is a
    lexical guard, not a semantic proof or a substitute for the review.
    """
    gap, excerpt, judgment = (
        unicodedata.normalize("NFKC", x).casefold() for x in (gap, excerpt, judgment)
    )
    if strict and flow:
        # A reviewer may explicitly delimit a DIFFERENT unresolved metric.
        # Only split a terminal, unambiguous and independently named limit.
        # Retractions, pronouns and any overlap stay in the original judgment.
        other = re.search(r"(?<=[。;])\s*另一问题:\s*(?:实际)?([一-鿿]{2,12})仍待核[。]?\Z", judgment)
        if other and other[1] in base.web._PUBLIC_TERMS:
            assertion = judgment[:other.start()]
            if not set(other[1]).intersection(gap + assertion + excerpt):
                judgment = assertion
    if _UNCONFIRMED.search(judgment):
        return False
    if strict:
        # A hypothesis, request for more evidence or mere restatement of
        # the topic is not a finding. Check the factual clause separately
        # from any recommendation that follows it.
        if _PENDING.search(judgment):
            return False
        judgment = re.split(r"[。；;!?！？]|[,，](?=若|如|建议|应|需|可|宜|对方)", judgment)[0]
        if not _FINDING.search(judgment) or re.search(r"如果|若|可能|能否|是否|假设|预计|有望", judgment):
            return False
    anchors = []
    for part in _GAP_WORDS.split(gap):
        for term in re.findall(r"[a-z][a-z0-9]+|\d{2,}|[一-鿿]{2,}", part):
            if term in _GENERIC:
                continue
            anchors.append(term)
    if not any(not term.isdigit() for term in anchors):
        return False
    # Never join a negated excerpt to another sentence that mentions a
    # different metric. Preserve statements about other, unrelated limits.
    evidence = [
        line for line in re.split(r"[。！？!?；;\n]", excerpt)
        if line and not _UNCONFIRMED.search(line)
        and not (strict and (_PENDING.search(line) or re.search(r"预计|拟于|计划将|有望|或将", line)))
    ]
    for term in anchors:
        if term.isascii() or len(term) <= 4:
            fragments = [term]
        else:
            width = max(4, (len(term) * 2 + 2) // 3)
            fragments = [term[n:n+width] for n in range(len(term) - width + 1)]
        matched = False
        for piece in fragments:
            if piece not in judgment or not any(piece in line for line in evidence):
                continue
            reported = _directions(piece, "。".join(evidence))
            asserted = _directions(piece, judgment)
            if (reported or strict) and asserted and not asserted.issubset(reported):
                return False
            matched = True
        if not matched:
            return False
    return True


def _responses(t, prefix, sid, docs, reviews):
    """Yield only attributable, validated responses to this particular read."""
    if sid not in docs:
        return
    excerpt = docs[sid][0]["excerpt"]
    if prefix == "more_":
        for line in re.split(r"(?<=[。！？!?])", t.get("challenge", "")):
            if engine._ref_ids(line) == [sid]:
                yield "讨论", excerpt, line
    for row in reviews:
        if ("issue" not in row and row.get("seat") == t["seat"] and row.get("sid") == sid
                and row.get("quote") and row["quote"] in excerpt and row.get("text")):
            yield "终审", row["quote"], row["text"]


def _checked(t, prefix, gap, docs, reviews, *, strict=False, flow=False):
    for sid in t.get(prefix + "read", []):
        if strict:
            replies = list(_responses(t, prefix, sid, docs, reviews))
            if not replies:
                continue
            # A reviewer may retract the earlier assessment. Never combine
            # keywords attached to other sources to manufacture a resolution.
            _, quote, judgment = replies[-1]
            if prefix in ("late_", "challenge_") and "rebuttal_raw" in t:
                # A vote cannot substitute for the renewed discussion. Check
                # that the same author addressed the same gap in both stages.
                renewal = t.get("rebuttal", {}).get("text", "")
                if not any(engine._ref_ids(line) == [sid] and _addresses(
                        gap, docs[sid][0]["excerpt"], line, strict=True, flow=flow)
                        for line in re.split(r"(?<=[。！？!?])", renewal)):
                    continue
            if (set(engine._ref_ids(judgment)) <= {sid}
                    and _addresses(gap, quote, judgment, strict=True, flow=flow)):
                return True
            continue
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


def revision_notes(j, docs, reviews):
    """Link the reviewer's words to their own question, apart from the sealed draft."""
    result = []
    for t in j["seat_traces"]:
        for key, weight, prefix in _needs(t, flow=j.get("seat_flow_version") == 1):
            for sid in t.get(prefix + "read", []):
                replies = _responses(t, prefix, sid, docs, reviews)
                lines = [f"{phase}　{view}" for phase, _, view in replies]
                if lines:
                    result.append(
                        f"{t['seat']} · {weight} · {t[key + 'gap']} [{sid}]\n" + "\n".join(lines)
                    )
    return list(dict.fromkeys(result))


def limitations(j, *, critical, docs=None, reviews=()):
    result = []
    strict = j.get("seat_action_version") == 1
    for t in j["seat_traces"]:
        for key, weight, source in _needs(t, flow=j.get("seat_flow_version") == 1):
            if (weight == "关键") != critical:
                continue
            gap = t[key + "gap"]
            if t.get(source + "read"):
                if (not critical and not strict) or _checked(
                    t, source, gap, docs or {}, reviews, strict=strict, flow=j.get("seat_flow_version") == 1
                ):
                    continue
                reason = "取得原文，但缺少本席针对该缺口的后续有效引文"
                if strict:
                    sid = t[source + "read"][0]
                    reason = ("已引用补读原文，尚不足以核实该问题"
                              if any(_responses(t, source, sid, docs or {}, reviews))
                              else "未取得本席引用补读原文的有效复核")
                    reason = f"[{sid}] {reason}"
            else:
                reason = t.get(source + "error") or "没有选读到新增原文"
            result.append(f"{t['seat']} · {gap}（{reason}）")
    return list(dict.fromkeys(result))
