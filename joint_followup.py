"""Public follow-up intent and context. No provider calls and no replay privileges."""
from copy import deepcopy
import re
from unicodedata import normalize

import joint_engine as engine


# A question about *why* readers disagreed is different from a request to find
# new evidence. Requests for another investigation must never take the 7-call shortcut.
_RECHECK = re.compile(
    r"(?:重新|从头|重头|再次|另行|重做|单独|分别|各自|独立)(?:进行|做一次|做一轮|联网|上网|深入|独立|全面|交叉|公开|完整|一次|一轮)*"
    r"(?:查证|查找|查阅|调查|查一下|核查|核实|核对|核验|验证|取证|检索|搜索|搜集|搜寻|研究|收集|论证|求证|查新)"
    r"|重新(?:联网|上网|检验|收集)|重查|重做(?:完整)?研究|另做(?:一次)?完整研究"
    r"|(?:重新|再)(?:对|针对|就)?[^，。！？,!?]{0,16}?(?:做|开展|进行)?(?:一轮|一次)研究|再研究一次"
    r"|(?:联网|上网|全网|多源|多渠道|跨来源)(?:再次|重新|交叉)?(?:调查|查证|核实|核查|核验|检索|搜集|搜索|取证|查阅)"
    r"|(?:查找|检索|查阅|搜集|收集|寻找)(?:更多)?(?:最新|全新|不同)(?:的|公开|独立)*(?:材料|资料|证据|来源|报道|公告|数据|原文)"
)
_INDEPENDENT = re.compile(
    r"(?:多(?:个|种)?|不同|各(?:自|个)?|不同的)(?:角度|视角|维度|方向|立场|来源|渠道)"
    r"|(?:六|6|各|每|多|所有)(?:家|个|位|一)?(?:席|大?模型|专家|智能体)|各自独立"
)
_CONFLICT = re.compile(r"争议|分歧|异议|反例|矛盾|冲突|反证|不一致|相反|质疑|存疑|对不上")
_EVIDENCE = re.compile(r"证实|证伪|核[对查实验]|查证|补查|求证|取证|找出|查清|查明|检索|搜索|调查|验证|查阅|澄清|裁决|查找|补充证据|新(?:报道|说法|数据)|再研究")


def intent(question):
    """The reason displayed to the user before asking to spend a full turn."""
    text = re.sub(r"\s+", "", normalize("NFKC", question))
    # A negated request is not consent. An affirmative request in a later
    # clause still gets its own confirmation.
    text = re.sub(r"(?:无需|不需要|不用|不要|不必|不想|别再|请勿|禁止)[^。？！?!,;]*", "", text)
    # Descriptions of what the panel did are not new research instructions.
    if not _RECHECK.search(text) and not re.search(r"(?:请|希望|需要|要求).{0,10}(?:独立|分别|取证|补查|查证|裁决)", text):
        if (re.search(r"(?:上轮|上次|上版|之前|前次|当时|此前|刚才).{0,26}(?:什么|哪些|为何|为什么|有何|如何|怎么)", text)
                or re.match(r"(?:请|仅|只)*(?:解释|回顾|梳理|列出|总结|概括).{0,28}(?:结论|过程|分歧|异议|意见)", text)):
            return ""
    if _CONFLICT.search(text) and (_EVIDENCE.search(text) or re.search(
            r"(?:另[有一]|最新|刚刚|新披露|新公开|看到|发现|找到|出现|新增|取得|拿到).{0,15}(?:报告|材料|证据|数据|公告|信息|说法|消息)", text)):
        return "有争议需要重新取证"
    if _INDEPENDENT.search(text) and re.search(
            r"独立|研究|取证|查[阅证找]|搜[索集]|寻找|检[索验]|核[查实验]|(?:重新|分别|各自)分析|重新讨论", text):
        return "要求多角度独立研究"
    if _RECHECK.search(text):
        return "要求重新查证"
    return ""


def named_subject(text, prior):
    """Do not let '重新查证' conceal an explicit new subject from scope resolution."""
    from subject_scope import resolve_scope
    from research_brief import company_scope

    if re.search(r"对比|比较|换成|改为|切换|\d{6}", text):
        return None
    prefix = re.sub(r"^(?:请|让|帮我|麻烦|继续|\s)+", "", text)
    request = _RECHECK.match(_INDEPENDENT.sub("", prefix, count=1))
    if not request:
        return None
    rest = request.string[request.end():].strip()
    match = re.match(r"([\w·&-]{2,24}?(?:科技|家电|实业|电器|公司|银行|集团|行业|产业|股份))"
                     r"(?=的|在|20\d{2}|近|[，。？；,;?\s]|$)", rest)
    if not match or re.match(r"(?:这|那|该|原有|本次|前面|上次|上版|上轮|上述|目标|另一|一家|多家)", match[1]):
        return None
    name = match[1]
    if prior.get("label", "").split("（")[0] == name:
        return dict(prior, origin="inherited")
    selected = resolve_scope(name)
    return company_scope(name, confirmed=False) if selected["kind"] == "topic" else selected


def _note(text, size):
    from joint_quality import MALFORMED_SOURCE_REF
    from reporting import public_text
    raw = MALFORMED_SOURCE_REF.sub("", public_text(text))
    raw = re.sub(r"(?<![A-Za-z])(?:S|W|Q)\d+(?![A-Za-z0-9])|〔上轮来源\d+〕", "", raw)
    return engine.clean(raw, size)


def requested_evidence(j, trace):
    """Protocol 2 searches the analyst's new terms at discussion time."""
    for key, query in (("", "more_query"), ("challenge_", "challenge_query")):
        action = trace.get(key + "decision")
        if action == "补查":
            if j.get("seat_protocol") == 2:
                query = "challenge_query"
            yield trace.get(query, "") + " " + trace.get(key + "gap", "")
        elif action == "补读":
            yield trace.get(key + "gap", "")


def public_context(base):
    """Carry a small account of the last edition, never its ballots or source IDs."""
    from joint_publication import delivery

    j = base["joint"]
    report = delivery(base)
    if not report or j.get("private") or any(s.get("joint_upload") for s in base.get("sources", [])):
        raise ValueError("上版公开报告无法核对，未发送请求。")
    result = report.get("synthesis") or {}
    views, concerns = [], []
    flexible = j.get("seat_output_version") == 1

    def add(items, value, name=""):
        text = _note(value, len(value or "") if flexible else 38)
        if flexible:
            if text and (name, text) not in items:
                items.append((name, text))
            return
        if text and not any(item.endswith(text) for item in items):
            items.append((name + " " + text).strip())

    for gap in result.get("gaps", []):
        add(concerns, gap)
    for row in result.get("rows", []):
        if row.get("text"):
            add(views, row["text"], row["seat"])
    for t in j.get("seat_traces", []):
        for request in requested_evidence(j, t):
            add(concerns, request, t["seat"])
        add(views, t.get("opinion"), t["seat"])
        add(concerns, t.get("challenge"), t["seat"])
    prev = j.get("refresh") or {}
    if prev.get("seat_followup") == 1:
        for entry in prev["seat_views"].split(" / "):
            add(views, entry)
        for entry in prev["seat_gaps"].split(" / "):
            add(concerns, entry)
        for entry in prev.get("seat_issues", "").split(" / "):
            add(concerns, entry)
    if flexible:
        # Retain the public-context allowance. A final qualification beats a
        # dangling prefix. Never convey a partial ID, private file or raw vote.
        from joint_seat_rounds import _summary
        parts = ["上轮节选，未列出全部意见"]
        candidates = [("前问", base["question"]), ("上轮摘要", report["summary"])]
        # Alternate views and unresolved issues. Attribution belongs to the
        # label, so selecting a later complete sentence never drops a seat.
        from itertools import zip_longest
        for view, concern in zip_longest(views, concerns):
            if view:
                candidates.append((("关键意见 " + view[0]).strip(), view[1]))
            if concern:
                candidates.append((("请重核上轮质疑和缺口 " + concern[0]).strip(), concern[1]))
        for label, value in candidates:
            remaining = 330 - len("　".join(parts)) - len(label) - 2
            text = _note(value, len(value or ""))
            if not text or remaining <= 0:
                continue
            piece = _summary(text, min(remaining, max(1, 330 // min(4, len(candidates)))))
            if piece != "（整句过长未转述）":
                parts.append(label + " " + piece)
        return "　".join(parts)
    parts = ["前问 " + _note(base["question"], 33), "上轮摘要 " + _note(report["summary"], 71)]
    if views:
        parts.append("关键意见 " + engine.clean(" / ".join(views), 95))
    if concerns:
        parts.append("请重核上轮质疑和缺口 " + engine.clean(" / ".join(concerns), 95))
    return engine.clean("　".join(parts), 330)


def _same_topic(base, text):
    from joint_refresh import _same_topic as ordinary
    if ordinary(base, text):
        return True
    if re.search(r"切换|改为|改看|另一个|换成|换到|转向|新话题", text):
        return False
    # Strip research instructions before matching an open question. A shared
    # placeholder like 主题研究 alone must not link two unrelated topics.
    rest = _INDEPENDENT.sub("", text)
    rest = _RECHECK.sub("", rest)
    rest = re.sub(r"^(?:请|让|对|关于|针对|再|从|独立|分别|研究|查证|分析|重新|并|后|[，、。,.？?\s])+", "", rest)
    if re.fullmatch(r"(?:(?:最新|新|公开|不同)的?)?(?:证据|资料|原文|报道|材料)?"
                    r"(?:[，,]?(?:然后|并|再)?(?:讨论|研究|分析|核对|查证|会签|给出意见))?[。！？?!]*", rest):
        return True
    return not rest or ordinary(base, rest) or bool(re.match(
        r"(?:上版|上次|上轮|原报告|前文|前面|此前|上述|原有|这个|该结论|这项|本次)", rest))


def _base(p, text, study):
    from joint_refresh import followup_base
    old = followup_base(p)
    if not old:
        return None
    before, after = old["study"]["scope"], study["scope"]
    if any(before.get(k) != after.get(k) for k in ("subjects", "kind", "label")):
        return None
    if before["kind"] == "topic" and not _same_topic(old, text):
        return None
    return old


def plan(p, question):
    """Preview without modifying the project. Recomputed on the confirmation click."""
    from research_workspace import _service_config, joint_study
    from research_brief import pending

    text = question.strip()
    engine.validate_input(text, ())
    current = p.get("run") or {}
    if (not text or p.get("workspace_kind") != "ai" or p.get("research_case")
            or p.get("study_example") or current.get("joint", {}).get("route") != "cloud"
            or current.get("status") not in ("complete", "completed", "partial", "failed", "cancelled")):
        raise ValueError("当前项目不可发起这次追问，未发出请求。")
    cfg = _service_config(dict(p))
    if not cfg or cfg.get("joint_route") != "cloud" or not cfg.get("auto_review"):
        raise ValueError("云端研究服务已变更，未发出请求。")
    study = joint_study(p, text)
    if pending(study["scope"]):
        raise ValueError("请在问题中明确研究对象，或新建项目确认范围。未发送请求。")
    base = _base(p, text, study)
    period = study["brief"]["period"]
    same_period = bool(base and period == base["study"]["brief"]["period"])
    target = study["scope"]["label"] if study["scope"].get("subjects") else text
    if study["scope"].get("subjects") and period != "未指定":
        target += " " + period
    if same_period:
        target = base["joint"]["target"]
    return dict(
        project=p["id"], run=current["id"], seal=current["joint"].get("seal"), data=p["data_version"],
        question=text, target=engine.clean(target, 160), parent=base["id"] if base else "",
        parent_seal=base["joint"]["seal"] if base else "", version=base["joint"]["version"] if base else 0,
        reason=intent(text) or "研究范围已变化或上版无法直接复审",
        autonomous=cfg.get("public_joint_study") == 1,
        price=cfg["max_cost_usd"], calls=cfg["max_model_calls"],
    )


def begin(p, preview):
    """Start one fresh run. Only checked public context can cross the edition boundary."""
    from research_workspace import _service_config, _start_configured
    from joint_refresh import followup_base

    text = preview["question"]
    if plan(p, text) != preview:
        raise ValueError("问题、报告或费用设置已变更，请重新提交。未发送请求。")
    work = deepcopy(p)
    base = followup_base(work) if preview["parent"] else None
    cfg = _service_config(work)
    if (not cfg or cfg.get("joint_route") != "cloud" or not cfg.get("auto_review")
            or cfg.get("max_cost_usd") != preview["price"] or cfg.get("max_model_calls") != preview["calls"]
            or (cfg.get("public_joint_study") == 1) != preview["autonomous"]):
        raise ValueError("费用或服务设置已变更，未发送请求。")
    if not _start_configured(work, text, cfg, fresh_public=True):
        raise ValueError(work.get("workspace_error") or "未开始研究。")
    run = work["run"]
    j = run["joint"]
    if run["status"] != "running" or j["private"] or run["sources"] or j["calls"]:
        raise ValueError("无法建立独立的公开研究，未发送请求。")
    j["target"] = preview["target"]
    if base:
        j.update(parent=base["id"], context=public_context(base),
                 version=1 + max(r["joint"]["version"] for r in work["run_history"]
                               if (r.get("joint") or {}).get("target") == j["target"] or r["id"] == base["id"]))
    # Anchor a *new*, explicit question to the correct earlier edition after
    # failure. The pointer alone never authorizes resuming or repeating a call.
    run["full_followup"] = dict(parent_seal=preview["parent_seal"], autonomous=preview["autonomous"])
    run["stage"] = "完整追问研究 · 待独立取证"
    p.update(work)
    p.pop("workspace_export", None)
