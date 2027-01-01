"""Shared projections for the meeting, live research and downloadable report."""

import re
from collections import Counter

from joint_engine import ROLES, parse_vote, _selection, digest, signed
from joint_trace_ui import loop_usage, ordered_calls
from reporting import redact


_RULING_TITLE = "独立证据裁决与反馈"
_VOTE_TITLE = "分项表决一览"
_RECHECK_TITLE = "首轮意见与本机复审"
WORKPAPER = "附录 · 主笔工作底稿"


def _vote_table(decisions):
    lines = [
        "每个命题分开计票。缺票、格式无效或引用不符的意见列为待核。",
        "",
        "| 命题 | 支持 | 反对 | 保留 | 待核 | 结果 |",
        "|---|---|---|---|---|---|",
    ]
    for item in decisions:
        votes = Counter(p["choice"] for p in item["positions"] if p["valid"])
        counts = [votes[v] for v in ("支持", "反对", "保留")]
        pending = 6 - sum(counts)
        outcome = "一致" + item["consensus"] if item["consensus"] else "未决"
        cells = [item["id"], *map(str, counts), str(pending), outcome]
        lines.append("| " + " | ".join(cells) + " |")
    return dict(title=_VOTE_TITLE, text="\n".join(lines))


def status(run, report=None):
    j = run["joint"]
    review = j.get("review")
    manuscript = ("修订稿 · " if review.get("revised") else "首稿 · ") if review else ""
    if j.get("refresh"):
        manuscript = "补充修订稿 · " if j.get("private") else "追问修订稿 · "
    if j.get("publication_version") == 1:
        report = report or delivery(run)
        if report and report.get("synthesis"):
            return f"第 {j['version']} 版 · {manuscript}{report['status']}"
        label = "尚未签发"
        if report:
            valid, yes = report["valid_count"], report["yes_count"]
            if valid == yes == 6 and report["approved"] and signed(run):
                label = "六席已会签 · 6/6 同意"
            elif valid == 6 and yes < 6:
                label = f"六席审议完成 · {yes}/6 同意 · 存在分歧，尚未签发"
            elif valid == 6:
                label = "六席审议完成 · 签发条件待复核，尚未签发"
            else:
                label = f"有效票 {valid}/6 · 审议未齐，尚未签发"
    else:
        label = "六席已会签" if signed(run) else "尚未签发"
    return f"第 {j['version']} 版 · {manuscript}{label}"


def delivery(run):
    """Project finished work only. An interrupted ballot is an audit record."""
    if (
        run.get("status") not in ("completed", "complete", "partial")
        or not run.get("report")
        or not run.get("joint")
        or run.get("data_stale")
    ):
        return None
    if "publication_version" in run["joint"]:
        from joint_publication import delivery as publication

        return publication(run)
    from joint_delivery import build

    report = build(run)
    if not report or not report.get("decisions"):
        return report
    # Keep derived layout out of the sealed inputs and the shared decision objects.
    sections = list(report["sections"])
    from joint_continuation import reading_notes

    if notes := reading_notes(run, report):
        sections.insert(0, dict(title="阅读提示与口径核对", text="\n\n".join(notes)))
    # Include a correction on re-export of a historical report without
    # changing the underlying ballot, its seal, or its original vote count.
    from joint_ballot_quality import amount_warnings

    alerts = []
    for decision in report["decisions"]:
        for pos in decision["positions"]:
            for note in amount_warnings(run["joint"], pos["seat"], pos.get("reason", ""), pos.get("refs", [])):
                alerts.append(decision["id"] + "　" + note)
    if alerts:
        sections.insert(0, dict(title="金额复核提示", text="\n\n".join([
            "下文保留各席原话。以下更正来自对照原文的复算，未改动原票。", *dict.fromkeys(alerts),
        ])))
    before = next((i for i, s in enumerate(sections) if s["title"] == "六席共同结论"), len(sections))
    sections.insert(before, _vote_table(report["decisions"]))
    from joint_ratios import sensitivities

    if report.get("comparisons") and (examples := sensitivities(run)):
        lines = ["以原表收入为基准，每次只改变一项比率。下列结果是单因素测算，不能相加，不代表预测或会签意见。"]
        for x in examples:
            lines.append(x["text"] + " [" + x["ids"][0] + "]\n" + x["method"])
        idx = next((i for i, sec in enumerate(sections) if sec["title"] == "下一步核查"), len(sections))
        sections.insert(idx, dict(title="经营与投资压力测试", text="\n\n".join(lines)))
    return dict(report, sections=sections)


def delivery_label(run, report):
    if run["joint"].get("publication_version") == 1:
        return status(run, report)
    return redact(report["status"]) + "　｜　整稿审议 · " + status(run)


def followup_context(previous):
    """Short reader-facing context only, never the raw manuscript or the audit appendix."""
    from joint_engine import clean
    from joint_quality import SOURCE_REF
    from reporting import public_text

    report = delivery(previous)
    if not report:
        return ""

    def excerpt(text, size):
        value = public_text(text)
        if previous["joint"].get("publication_version") == 1:
            # Replace historical references before clipping a section. Otherwise
            # a source at the cutoff can look like a current, incomplete [S1.
            value = SOURCE_REF.sub(r"〔上轮来源\1〕", value)
        value = clean(value, size + 1)
        return value if len(value) <= size else value[:size - 1] + "…"

    parts = [
        "前问 " + excerpt(previous["question"], 100),
        delivery_label(previous, report),
        "上轮摘要 " + excerpt(report["summary"], 145),
    ]
    sections = [s for s in report["sections"] if s["title"] != _VOTE_TITLE]
    if previous["joint"].get("publication_version") == 1:
        j = previous["joint"]
        # The old assumptions and objections can inform the new question, but
        # the same source number may identify a different document this time.
        if result := report.get("synthesis"):
            # Keep all six named positions inside the 440-character refresh window.
            parts = ["前问 " + excerpt(previous["question"], 40), "上轮摘要 " + excerpt(report["summary"], 103)]
            for row in result["rows"]:
                parts.append(row["seat"] + " " + excerpt(row.get("text") or row["issue"], 36))
            return "　".join(parts)
        for seat in j["roster"]:
            name = seat["name"]
            choice, reason = _ballot(j, name)
            if choice in ("保留", "退回"):
                parts.append(f"上轮{name}{choice} " + excerpt(reason, 55))
        for item in j.get("publication", {}).get("sections", [])[:3]:
            if item["text"] != report["summary"]:
                parts.append(excerpt(item["title"] + " " + item["text"], 100))
        return SOURCE_REF.sub(r"〔上轮来源\1〕", "　".join(parts))
    if decisions := report.get("decisions"):
        # Carry the direction of each vote, including consensus against a
        # proposition. Missing seats must never become votes for or against.
        if verified := report.get("verified"):
            for item in verified[:3]:
                parts.append(excerpt(item["text"], 50))
        else:
            for item in sections[:2]:
                parts.append(excerpt(item["text"], 75))
        for decision in decisions[:4]:
            if decision["consensus"]:
                label = "六席" + decision["consensus"]
            else:
                counts = Counter(vote["choice"] for vote in decision["positions"] if vote["valid"])
                tally = "、".join(k + str(v) for k, v in counts.items())
                label = "未决" + ("（" + tally + "）" if tally else "")
            parts.append(decision["id"] + " " + label + " " + excerpt(decision["text"], 52))
    else:
        # A long first table must not displace later evidence boundaries.
        size = max(1, 400 // max(len(sections), 1))
        for item in sections:
            parts.append(excerpt(item["title"] + " " + item["text"], size))
    return "　".join(parts)


def _receipt_matches(j, seat, phase, raw, seal=None):
    """A request alone does not prove the named reviewer got the evidence and replied."""
    from joint_provider import matches_model

    records = [c for c in j["calls"] if c.get("phase") == phase and c.get("seat") == seat]
    if len(records) != 1:
        return False
    call = records[0]
    if (
        call.get("code") != "ok"
        or call.get("response_hash") != digest(raw)
        or call.get("seal") != seal
        or not matches_model(seat, call.get("actual"))
        or not matches_model(seat, call.get("requested"))
        or not call.get("response_id_hash")
        or sum(c.get("response_id_hash") == call["response_id_hash"] for c in j["calls"]) != 1
    ):
        return False
    if phase == "复审" and j.get("refresh"):
        return bool(call.get("prompt_hash")) and len(j["calls"]) == 7 and all(
            c.get("prompt_hash") == call["prompt_hash"] for c in j["calls"][1:]
        )
    if phase == "复审":
        review = j["review"]
        prompt = review.get("dispatch", {}).get(seat, review.get("ballot_prompt"))
        return bool(prompt) and call.get("prompt_hash") == prompt
    return True


def _ballot(manuscript, seat, *, panel=None):
    """The view, vote count and download all use the same manuscript-bound vote."""
    from joint_delivery import receipt_panel

    votes = [v for v in manuscript["votes"] if v["seat"] == seat]
    if not votes:
        return "待表决", ""
    if len(votes) != 1 or not manuscript["seal"] or votes[0].get("seal") != manuscript["seal"]:
        return "无效", "投票重复或与本稿不符。"
    raw = votes[0]["raw"]
    j = panel or manuscript
    choice, reason = parse_vote(raw, receipt_panel(j, seat), review=manuscript.get("review"))
    review = j.get("review", {})
    if raw and review.get("rulings"):
        phase = "复审" if manuscript is j and review["revised"] else "表决"
        if not _receipt_matches(j, seat, phase, raw, manuscript["seal"]):
            return "无效", "无法核对该席位的稿件、请求或回执。"
    if choice == "无效":
        reason = "表决与理由不一致或格式不符，未计为同意。原回复　" + raw
    return choice, reason or raw or "未收到完整投票"


def _tally(j, manuscript, *, valid=False):
    accepted = ("同意", "保留", "退回") if valid else ("同意",)
    return sum(_ballot(manuscript, seat["name"], panel=j)[0] in accepted for seat in j["roster"])


def _check_text(x):
    return f"[{x['id']}] {x['label']}　{x['detail']}"


def _comparisons(j):
    review = j["review"]
    for i, seat in enumerate(j["roster"]):
        before, prior = _ballot(review["first"], seat["name"], panel=j)
        choice, reason = _ballot(j, seat["name"])
        if choice == "待表决" and review["stage"] in ("stopped", "done"):
            choice = "缺票"
        yield (
            seat["name"] + " · " + ROLES[i][0],
            f"首稿　{before}　{prior}",
            f"修订稿　{choice}　{reason}",
        )


def _feedback(j, item, reread=None):
    review, seat = j["review"], item["seat"]
    origin = item.get("origin", "校验" if seat == "证据检查" else "首审")
    if origin == "校验" or seat == "证据检查":
        return "系统核验事项，无单独提问席位。"
    if origin == "质询":
        rows = [rec for rec in j["challenges"] if rec["seat"] == seat]
        if len(rows) != 1 or not _receipt_matches(j, seat, "讨论", rows[0]["text"]):
            return "原始质询回执无法核对。"
        label = seat + " 提出质询"
    else:
        first, _ = _ballot(review["first"], seat, panel=j)
        if first not in ("保留", "退回"):
            return "未找到该席位有效的首审异议票。"
        label = seat + " 首审" + first
    if not review["revised"]:
        return label + "，尚无修订稿回票。"
    choice, reason = _ballot(j, seat)
    if choice in ("缺票", "待表决"):
        return label + "，尚无复审回票。"
    if (reread and seat in reread):
        rec = reread[seat]
        detail = rec["reason"]
        issue_id = item.get("id")
        cited = re.findall(r"(?<![A-Za-z0-9])D[1-9]\d*(?![A-Za-z0-9])", detail)
        marker = ("逐字列出该编号，具体意见见复审回票原文。" if issue_id in cited
                  else "未逐字列出该编号，是否解决仍待确认。")
        return label + "，整稿原计票为" + rec["original"] + "，回票原文复读为" + rec["choice"] + "。" + marker
    if choice == "无效":
        return label + "，复审无有效票。" + reason
    verdict = label + "，复审回票为" + choice + "。" + reason
    if issue_id := item.get("id"):
        cited = re.findall(r"(?<![A-Za-z0-9])D[1-9]\d*(?![A-Za-z0-9])", reason)
        if issue_id in cited:
            return verdict + f"\n票面提及 {issue_id}，请按原话判断此项态度。"
        return verdict + f"\n票面未点明 {issue_id}，无法据整稿回票推断此项态度。"
    return verdict


def _ruling_text(run):
    """This projection never promotes a whole-draft ballot into a resolved objection."""
    from joint_revision import _dispatch, _original_ok, _packet_hash
    from providers import ServiceError

    j = run["joint"]
    review = j["review"]
    if not _original_ok(run) or review.get("packet_hash") != _packet_hash(run):
        return "首稿或核验材料与留档不一致，无法确认裁决及反馈。"
    if review["revised"]:
        if j["seal"] == review["first"]["seal"] or j["seal"] != digest(_selection(run)):
            return "修订稿与核验材料不匹配，无法确认反馈。"
        try:
            if review.get("dispatch") != _dispatch(run):
                return "无法核对本版材料与各席复审请求，反馈状态待核实。"
        except (KeyError, ValueError, TypeError, ServiceError):
            return "复审材料不完整，反馈状态待核实。"
        count = _tally(j, j, valid=True)
        lead = (
            "六席复审使用同一份修订稿、核验结果与修订要求。"
            f"已核对有效回票 {count}/6。回票只代表对整份稿件的意见，个别争议仍可能存在。"
        )
    elif review["stage"] == "stopped":
        lead = "本轮已停止，未向六席发送修订稿。"
    else:
        lead = "核验材料已整理，尚未进入修订稿表决。"
    from joint_delivery import readback
    reread = {row["seat"]:row for row in readback(run)} if j.get("delivery_version") == 1 and review["revised"] else {}
    if reread:
        lead += " 原计票未识别部分回复格式。以下另列同批回执的原文复读结果，仅按逐字列出的争议编号标注，不将提及视作解决。"
    blocks = [lead]
    for n, item in enumerate(review["rulings"], 1):
        ids = " ".join(f"[{sid}]" for sid in item["ids"]) or "暂无对应原文"
        lines = [
            f"{item.get('id', n)}　{item['category']}　·　{item['verdict']}",
            f"待核问题　{item['concern']}",
            f"核验依据　{ids}　{item['method']}",
            f"核验结果　{item['finding']}",
            f"修订要求　{item['action']}",
            "反馈记录　" + _feedback(j, item, reread),
        ]
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def _review_sections(run):
    j = run["joint"]
    review = j["review"]
    first = review["first"]
    local = review.get("local_recheck") == 1
    summary = [f"首稿 {_tally(j, first)}/6 同意。每份稿件独立表决，首稿票数不会转入修订稿。"]
    if local:
        summary.append("本轮沿用首稿资料，依据首轮意见修订，未另行检索。")
    if review["stage"] == "stopped":
        summary.append("本次自动修订已停止，请核对未完成事项。")
    elif not review["revised"]:
        summary.append("修订稿尚未生成。")
    elif review["stage"] != "done":
        summary.append("修订稿尚未完成表决。")
    summary.extend("首稿待核　" + gap for gap in first["gaps"])
    for i, task in enumerate(review["tasks"]):
        title = f"{i + 1}. {task['topic']}"
        if i >= len(review["log"]):
            summary.append(title + "　未完成")
            continue
        row = review["log"][i]
        if row.get("error"):
            result = "未完成补查"
        elif not row["ids"]:
            result = "未取得可核对的原文"
        elif row["new_ids"]:
            result = "新增摘录 " + "、".join(row["new_ids"])
        else:
            result = "复核已有摘录 " + "、".join(row["ids"]) + "，未增加新摘录"
        summary.append(title + "　" + result)
    if review["new_checks"]:
        summary.append("新增复算依据")
        summary.extend(_check_text(x) for x in review["new_checks"])
    elif not local and review["stage"] != "collect" and review.get("supplement_protocol") == 1:
        extra = [sid for item in review["log"] for sid in item["new_ids"]]
        if not extra:
            summary.append("本次未取得新公开原文，已有资料和待核选段不计作新原文。")
        elif review.get("revised"):
            from joint_engine import _ref_ids
            used = set(_ref_ids(j["draft"])).intersection(extra)
            summary.append(f"修订稿正文引用新增摘录 {len(used)}/{len(extra)}。本次未增加独立同比核对记录。")
    elif not local and review["stage"] != "collect":
        summary.append("本次补查未新增可复算指标。")
    sections = [dict(title=_RECHECK_TITLE if local else "异议与补查结果", text="\n".join(summary))]
    if review.get("rulings"):
        sections.append(dict(title=_RULING_TITLE, text=_ruling_text(run)))
    if review["revised"]:
        original = ["首稿仅供对照，未经签发。", "首稿审议指纹 " + first["seal"], first["draft"]]
        # Checks still present are printed below with the current source references.
        old = [x for x in first["checks"] if x not in j["checks"]]
        if old:
            original.extend(["仅首稿使用的核对记录", *map(_check_text, old)])
        sections.append(dict(title="首稿留档", text="\n\n".join(original)))
    return sections


def _supplement_receipts(run):
    """Separate inclusion in a request from citation in a submitted manuscript."""
    from joint_engine import _ref_ids

    j = run["joint"]
    items = [s for s in run.get("sources", []) if s.get("joint_upload")]
    if not items:
        return None
    roster = {s["name"]: s["model"] for s in j["roster"]}
    calls = j["calls"]
    replies = Counter(c.get("response_id_hash") for c in calls)

    def complete(c):
        if (c.get("code") != "ok" or not c.get("response_hash") or not c.get("prompt_hash")
                or c.get("seat") not in roster or c.get("requested") != roster[c["seat"]]):
            return False
        if j["route"] == "local":
            return c.get("actual") == c["requested"]
        from joint_provider import matches_model

        return (c.get("response_id_hash") and replies[c["response_id_hash"]] == 1
                and matches_model(c["seat"], c.get("actual")))

    receipts = [c for c in calls if complete(c)]
    phases = [("分析", 6), ("讨论", 6), ("主笔", 1), ("表决", 6)]
    if j.get("refresh"):
        phases = [("修订", 1), ("复审", 6)]
    if j.get("review"):
        phases.extend([("修订", 1), ("复审", 6)])
    lines = ["按请求记录统计收到选段且返回完整答复的席位。引用仅表示正文列出该编号，选段仍需独立核实。"]
    for s in items:
        sid = s["id"]
        if s.get("content_hash") != digest(s.get("excerpt")):
            lines.append(f"[{sid}] 选段内容有变化，无法核对。")
            continue
        stages = []
        for phase, total in phases:
            names = {c["seat"] for c in receipts if c["phase"] == phase and sid in c.get("available", [])}
            stages.append(f"{phase} {len(names)}/{total}")
        lines.append(f"[{sid}] " + " · ".join(stages))
        if j.get("draft"):
            versions = [("送审正文", j["draft"])]
            if j.get("review", {}).get("revised"):
                versions = [("首稿", j["review"]["first"]["draft"]), ("修订稿", j["draft"])]
            lines.append(" · ".join(
                label + ("已引用" if sid in _ref_ids(body) else "未直接引用") for label, body in versions
            ))
    return dict(title="补充资料的使用记录", text="\n".join(lines))


def appendix(run):
    j = run["joint"]
    review = j.get("review")
    revised = bool(review and review["revised"])
    publication = j.get("publication_version") == 1
    report = delivery(run) if publication else None
    count = report["yes_count"] if report else _tally(j, j)
    route = loop_usage(j) or ("六个本机模型" if j["route"] == "local" else "六家云端模型")
    requests = len(ordered_calls(j))
    rows = [
        status(run, report),
        (f"{route} · 有效票 {report['valid_count']}/6 · {requests} 次模型请求"
         if report else f"{route} · {count}/6 同意 · {requests} 次模型请求"),
        "审议指纹 " + j["seal"],
        ("会签范围仅限送审正文。专业测算、逐席意见与主笔工作底稿单独列出。"
         if publication else "会签仅表示六席对同一版正文的意见。事实仍须核对原文。"),
    ]
    if j["parent"]:
        rows.append(
            "承接上轮 "
            + j["parent"]
            + ("，已提供上轮回答摘要。" if j["context"] else "，未转发上轮回答。")
        )
    if j["private"]:
        rows.append("含本轮授权资料及其推断，请谨慎转发。")
    from joint_quality import boundaries

    if report and report.get("synthesis"):
        result = report["synthesis"]
        rows.extend(result["gaps"])
        if "limits" in result:
            rows.extend(item for item in result["incomplete"] if item not in rows)
            if result["limits"]:
                rows.append(f"另有 {len(result['limits'])} 项补查局限，详见报告中的「补查局限」。")
        rows.extend(r["seat"] + " " + r["issue"] for r in result["rows"] if "issue" in r)
        if result["ready"] and run.get("status") == "partial":
            rows.append("保留首次运行记录。本次按原文重新核对各席意见，原始回执及整稿票未变。")
    else:
        rows.extend(run.get("gaps", []))
    rows.extend(n for _, n in boundaries(run) if n not in rows)
    sections = [dict(title="联合会签与版本", text="\n".join(rows))]
    if receipts := _supplement_receipts(run):
        sections.append(receipts)
    if j.get("decision_version") == 1:
        from joint_review import records
        if records_view := records(run):
            sections.append(dict(title="审议质量复核", text="\n\n".join(records_view)))
    if review:
        sections.extend(_review_sections(run))
    if j.get("checks"):
        sections.append(
            dict(
                title="原文数字核对",
                text="\n".join(map(_check_text, j["checks"])),
            )
        )
    votes = ["\n".join(lines) for lines in _comparisons(j)] if revised else []
    discussion = []
    for i, seat in enumerate(j["roster"]):
        label = seat["name"] + " · " + ROLES[i][0]
        text = [label + "　" + seat["model"]]
        if i < len(j["search_log"]):
            log = j["search_log"][i]
            text.append("检索　" + log["query"] + "　" + ("、".join(log["ids"]) or "未取到资料"))
        for field in ("findings", "challenges"):
            if i < len(j[field]):
                item = j[field][i]
                intervention = "独立意见" if field == "findings" else "回应 " + (item.get("target") or "")
                if (field == "challenges" and j.get("autonomous") == 1
                        and j.get("seat_protocol") == 2 and not item.get("target")):
                    intervention = "讨论"
                text.append(
                    intervention
                    + "　"
                    + (item["text"] or "没有完整答复")
                    + ("（" + item["issue"] + "）" if item["issue"] else "")
                )
        discussion.append("\n".join(text))
        if not revised:
            choice, reason = _ballot(j, seat["name"])
            if choice != "待表决":
                votes.append(label + "　" + choice + "　" + reason)
    sections.append(dict(title="逐席表决", text="\n\n".join(votes) or "尚无投票"))
    if a := j.get("refresh"):
        lines = [f"基于第 {a['base_version']} 版公开底稿。上版审议指纹 {a['parent_seal']}",
                 "本轮重新读取公开资料，结合本次选段修订。未重复上版的独立分析和讨论，不沿用旧票。",
                 "上版背景（不作本轮证据）　" + j["context"]]
        if a.get("protocol") == 2:
            parts = "并纳入本次授权选段" if j.get("private") else ""
            lines[1] = (f"沿用上版公开原文 {len(a['reused'])} 段，按本次问题补查{parts}。"
                        "本轮由主笔修订，提交六席复审，未重复独立分析和讨论，不沿用旧票。")
            if not any(row["ids"] for row in a["log"]):
                lines[1] += "本次补查没有新增可核对原文，无法据此确认最新进展。"
        if a.get("archive_sha256"):
            lines[0] = (f"导入第 {a['base_version']} 版。原稿所列审议指纹 {a['parent_seal']}。"
                        "仅作追溯，未核验历史回执。上版文件 SHA256 " + a["archive_sha256"])
        lines.extend(row["topic"] + "　" + ("、".join(row["ids"]) or "没有新增摘录") for row in a["log"])
        lines.extend(seat["name"] + "　" + seat["model"] for seat in j["roster"])
        sections.append(dict(title="上版依据与本轮补查", text="\n\n".join(lines)))
    else:
        sections.append(dict(title="取证与交叉讨论", text="\n\n".join(discussion)))
    if publication and j.get("author_raw") and j["author_raw"] not in j["draft"]:
        raw = j["author_raw"]
        author = next((c for c in reversed(j["calls"]) if c["phase"] in ("修订", "主笔")), {})
        if author.get("code") == "ok" and author.get("response_hash") == digest(raw):
            sections.append(dict(
                title=WORKPAPER,
                text="以下是主笔提交的中间意见，仅供核对。会签范围以送审正文为准。\n\n" + raw,
            ))
    if j.get("delivery_version") == 1 and j["votes"]:
        from joint_delivery import readback

        normalized = readback(run)
        if any(x["original"] != x["choice"] for x in normalized):
            sections.append(dict(
                title="整稿回票格式复核",
                text="以下按回票原文复读，仅解释格式差异，保留原计票和签发状态。\n\n" +
                "\n\n".join(x["seat"]+"　原计票 "+x["original"]+"　原文复读 "+x["choice"]+"　"+x["reason"] for x in normalized),
            ))
    if j.get("delivery_version") in (1, 2) and j["votes"]:
        phase = "复审" if revised or j.get("refresh") else "表决"
        ballots = []
        for seat in j["roster"]:
            name = seat["name"]
            raw = [v["raw"] for v in j["votes"] if v["seat"] == name and v.get("seal") == j["seal"]]
            if len(raw) == 1 and raw[0] and _receipt_matches(j, name, phase, raw[0], j["seal"]):
                ballots.append(name + "\n" + raw[0])
            else:
                ballots.append(name + "　无可核对的回票")
        sections.append(dict(title=phase+"回票原文", text="\n\n".join(ballots)))
    excerpts = []
    for s in run.get("sources", []):
        source = (
            "用户选段"
            if s.get("joint_upload")
            else ("公开原文" if s.get("original_read") else "仅供背景")
        )
        if s.get("joint_archive"):
            source = "前版留存原文 · 原读取时间 " + s["retrieved_at"]
        elif s["id"] in (j.get("refresh") or {}).get("reused", {}):
            source = "沿用上版原文 · 原读取时间 " + s["retrieved_at"]
        excerpts.append(
            "["
            + s["id"]
            + "] "
            + source
            + " · "
            + s["title"]
            + "　"
            + s.get("location", "")
            + "\n"
            + s.get("excerpt", "")
        )
    sections.append(dict(title="本轮证据摘录", text="\n\n".join(excerpts)))
    return [
        dict(title=x["title"], text=redact(x["text"]), **({"literal": True} if x["title"] == WORKPAPER else {}))
        for x in sections
    ]


def progress(run):
    import streamlit as st

    j = run["joint"]
    if a := j.get("refresh"):
        n = len(a["log"]) + len(j["calls"])
        total = len(a["tasks"]) + 7
        st.progress(min(1, n / total), text=f"第 {j['version']} 版　{run['stage']}　·　{n}/{total}")
        if a.get("protocol") == 2:
            st.caption(f"沿用第 {a['base_version']} 版 · 补查 {len(a['log'])}/{len(a['tasks'])} · "
                       f"复审收到完整回复 {sum(c['phase']=='复审' and c['code']=='ok' for c in j['calls'])}/6 · 不沿用旧票")
            return
        st.caption(f"补查 {len(a['log'])}/{len(a['tasks'])}　复审有效票 {_tally(j,j,valid=True)}/6　不沿用旧票")
        return
    calls = ordered_calls(j)
    autonomous = j.get("autonomous") == 1
    n = len(calls) if autonomous else len(calls) + len(j["search_log"])
    total = 31
    review = j.get("review")
    if review:
        n += len(review["log"])
        total += len(review["tasks"]) + 7
    unit = "模型请求 " if autonomous else ""
    if simulation := loop_usage(j):
        base = n - len(j.get("loop_calls") or [])
        st.progress(min(1, base / total), text=f"第 {j['version']} 版　{run['stage']}　·　共 {n} 次　·　{simulation}")
    else:
        st.progress(min(1, n / total), text=f"第 {j['version']} 版　{run['stage']}　·　{unit}{n}/{total}")
    opinions = sum(bool(x["text"]) for x in j["findings"])
    reviews = sum(bool(x["text"]) for x in j["challenges"])
    ballots = _tally(j, j, valid=True)
    if review:
        first = _tally(j, review["first"], valid=True)
        received = ballots if review["revised"] else 0
        rulings = f"独立核验 {len(review['rulings'])} 项　" if review.get("rulings") else ""
        if review.get("local_recheck") == 1:
            updates = "本机复审沿用首稿资料"
        else:
            updates = f"补查 {len(review['log'])}/{len(review['tasks'])}　新增复算 {len(review['new_checks'])} 项"
        st.caption(f"首稿有效票 {first}/6　{updates}　{rulings}复审有效票 {received}/6")
    elif autonomous:
        selected = sum(c.get("code") == "ok" for c in j.get("read_calls", []))
        st.caption(f"选读回复 {selected}/6　独立回复 {opinions}/6　讨论回复 {reviews}/6　有效表决 {ballots}/6")
    else:
        st.caption(f"独立回复 {opinions}/6　讨论回复 {reviews}/6　有效表决 {ballots}/6")
    if calls:
        last = calls[-1]
        st.text(
            "最近一次　"
            + last["seat"]
            + " · "
            + last["phase"]
            + " · "
            + last.get("actual", last["code"])
        )


def _reuse_choice(p, part=None):
    """A fresh, scoped grant for this exact project, turn, and set of excerpts."""
    import streamlit as st
    from joint_engine import merged_supplements

    run = p["run"]
    j = run["joint"]
    if not j["private"]:
        return False
    try:
        parts = merged_supplements(run, (part,) if part is not None else ())
    except ValueError as exc:
        st.caption(f"{exc} 本轮不会沿用上一轮资料或回答。")
        return False
    recipients = "六家外部云端模型" if j["route"] == "cloud" else "六个本机模型"
    scope = [p["id"], run["id"], j["route"], j.get("seal"), part, parts]
    return st.checkbox(
        "允许" + recipients + "本轮再次使用上一轮的授权选段和回答",
        key="joint_reuse_" + digest(scope),
        help="未勾选时仍可继续研究同一对象，但不会发送上一轮私有选段或回答。",
    )


def _attachment(p):
    import streamlit as st

    import meeting_files as mf
    from meeting_files_ui import _change, _show_file, _upload
    from research_workspace import start_research
    from visitor_session import checkpoint

    run = p["run"]
    j = run["joint"]
    files = mf._entries(p)
    st.subheader("补充资料")
    st.caption(
        "可以随时上传。先在服务器解析，只有下方确认的内容才会交给六席。新版本会重新审议，上一版的票不会沿用。"
    )
    if len(files) < mf.parser.MAX_FILES:
        _upload(p, checkpoint, files)
    if not files:
        return
    key = "joint_file_" + p["id"] + "_" + run["id"]
    file_id = st.selectbox(
        "用于下一版的资料",
        [x["id"] for x in files],
        key=key,
        format_func=lambda fid: mf._get(p, fid)["name"],
    )
    item = mf._get(p, file_id)
    if not mf._matches(p, item):
        st.error("资料版本不一致，请重新上传。")
        return
    key += "_" + item["id"]
    _show_file(item)
    if st.checkbox("从项目移除源文件，已生成的历史稿件与摘录仍保留", key=key + "remove"):
        if st.button("确认移除文件", key=key + "drop"):
            _change(checkpoint, mf.remove, p, item["id"])
        return
    mode = st.radio("只分享以下内容", ["指定内容", "脱敏汇总"], horizontal=True, key=key + "mode")
    try:
        if mode == "脱敏汇总":
            part = mf.preview(item, "summary")
        elif item["rows"]:
            cols = st.multiselect("选择要分享的列", item["columns"], key=key + "cols")
            n = len(item["rows"])
            a, b = st.columns(2)
            first = a.number_input("起始行", 1, n, 1, key=key + "first")
            last = b.number_input("结束行", first, n, min(n, first + 3), key=key + "last")
            if not cols:
                return
            part = mf.preview(item, "selected", columns=cols, row_range=(first, last))
        else:
            excerpt = st.text_area(
                "从上方原文复制需要分享的连续选段", max_chars=540, key=key + "excerpt"
            )
            if not excerpt:
                return
            part = mf.preview(item, "selected", selection=excerpt)
        from joint_engine import validate_input

        validate_input("", [part])
    except ValueError as exc:
        st.warning(str(exc))
        return
    st.code(part, language=None)
    q = st.text_input(
        "补充后重点研究什么？",
        "结合补充资料修订前文，列出新证据和仍未解决的分歧。",
        key=key + "question",
    )
    recipients = "六家外部云端模型" if j["route"] == "cloud" else "六个本机模型"
    st.caption("本轮选段与报告会保留在项目历史及下载文件中。请勿分享敏感信息。")
    grant = st.checkbox("允许" + recipients + "仅在本轮使用上述选段", key=key + digest([part, j["route"]]))
    reuse = _reuse_choice(p, part)
    busy = run["status"] in ("running", "paused", "needs_clarification")
    from joint_runtime import capacity_message
    blocked = capacity_message() if not busy and j.get("route") == "cloud" else ""
    short = None
    if not busy and not reuse and j.get("auto_review") and j.get("route") == "cloud":
        from joint_refresh import candidate, start
        base = candidate(p, q)
        if base:
            old = base["joint"]
            st.caption(f"可直接修订 {old['target']} 第 {old['version']} 版（{old['seal'][:10]}）。"
                       "系统补查原文，结合本次选段和上版公开报告修订，交六席复审。"
                       "不重复讨论，不发送此前上传的资料。最多 7 次模型调用，按实际用量扣平台额度。")
            short = capacity_message(refresh=True)
            if short:
                st.info(short)
            if st.button("补查并复审上版报告", key=key+"refresh"+old["seal"], disabled=not grant or bool(short)):
                if start(p, base, q, part):
                    st.rerun()
                st.error(p["workspace_error"])
                return
    if j.get("route") == "cloud":
        st.caption("「带上资料重新研究」会从头研究并重新讨论，首次发送模型请求占 1 次完整研究名额，按实际用量扣平台额度。")
    if busy:
        st.caption("已保存上传资料。等当前轮结束或点击停止研究后，即可携带选段发起新一轮。")
    if blocked and blocked != short:
        st.caption("从头研究暂不可用。" + blocked)
    if st.button(
        "带上资料重新研究",
        key=key + "submit",
        disabled=busy or bool(blocked) or not grant or not q.strip(),
        type="primary",
    ):
        if start_research(p, q, consent=True, joint_parts=(part,), reuse_private=reuse):
            st.rerun()
        st.error(p["workspace_error"])


def meeting(p):
    import streamlit as st

    run = p["run"]
    history = [x for x in p.get("run_history", []) if x.get("joint")]
    st.subheader("六席研究会议")
    if run["joint"].get("opinion_protocol") == 1:
        st.caption("各席独立研究、交叉质询。综合报告保留有依据的不同意见，缺少依据的判断单独列出。")
    else:
        st.caption("各席独立取证，阅读彼此的意见后交叉质询。最终对同一份稿件分别表决。")
    with st.expander("上传与补充资料", expanded=not bool(run["joint"]["findings"])):
        _attachment(p)
    from joint_publication import review_view
    choices = [review_view(x) for x in [run, *reversed(history)]]
    index = st.selectbox(
        "查看轮次",
        list(range(len(choices))),
        key="joint_version_" + p["id"] + "_" + run["id"],
        format_func=lambda i: status(choices[i]) + " · " + choices[i]["question"][:46],
    )
    shown = choices[index]
    if shown["joint"].get("cross_version") == 1:
        from joint_cross import section
        if cross := section(shown["joint"]):
            with st.expander(cross["title"], expanded=any("数据冲突" in x["label"] for x in shown["joint"]["checks"])):
                st.text(cross["text"])
    if index and shown.get("report") and shown.get("report_supported"):
        import deliver_document
        from deliver_ui import _toolbar
        from research_workspace import current_or_retained_report, workspace_report

        # Render from this exact saved version, never include the current
        # question, later materials or the current report's download cache.
        historical = dict(
            p,
            run=shown,
            submitted_question=shown["question"],
            data_version=shown["input_version"] + 1,
            materials=[],
        )
        doc = deliver_document.analysis(
            historical, workspace_report(historical), current_or_retained_report(historical)
        )
        st.caption("以下为所选历史版本。下载包含当时的审议意见和授权摘录。")
        _toolbar(p, doc, slot="joint_history", stamp=("joint_history", shown["id"], shown["joint"].get("receipt_reread", 0)))
    j = shown["joint"]
    review = j.get("review")
    revised = bool(review and review["revised"])
    report = delivery(shown)
    if not report and j.get("professional_version") == 1 and shown.get("sources"):
        from joint_professional import sections
        for part in sections(shown):
            with st.expander(part["title"]):
                st.text(part["text"])
    if report:
        from reporting import public_text

        st.subheader(public_text(report["title"]))
        st.caption(delivery_label(shown, report))
        first_is_summary = bool(
            report["sections"]
            and public_text(report["sections"][0]["text"]).strip() == public_text(report["summary"]).strip()
        )
        if not first_is_summary:
            st.text(public_text(report["summary"]))
        for pos, part in enumerate(report["sections"]):
            highlight = "六席意见综合与分歧" if report.get("synthesis") else _VOTE_TITLE
            expanded = part["title"] in (highlight, "影响交付的关键缺口", "补查局限") or (pos == 0 and first_is_summary)
            with st.expander(public_text(part["title"]), expanded=expanded):
                if part["title"] == _VOTE_TITLE:
                    st.markdown(public_text(part["text"]))
                else:
                    st.text(public_text(part["text"]))
    if j["draft"]:
        if revised and report and report.get("synthesis"):
            st.caption("下方保留两版原始回执，整稿投票与独立意见分开核对。")
        elif revised:
            st.caption(
                f"{status(shown)}　·　首稿 {_tally(j, review['first'])}/6 同意　"
                f"修订稿 {_tally(j, j)}/6 同意"
            )
        elif not report:
            st.caption(status(shown))
        if report and not j.get("publication_version"):
            with st.expander("附录 · 主笔审议稿"):
                st.text(redact(j["draft"]))
        elif not report:
            st.text(redact(j["draft"]))
    for section in appendix(shown):
        with st.expander(
            section["title"],
            expanded=not report and section["title"] in (
                "逐席表决", "异议与补查结果", _RECHECK_TITLE, _RULING_TITLE, "取证与交叉讨论"
            ),
        ):
            if section["title"] == _RULING_TITLE:
                lead, *items = section["text"].split("\n\n")
                st.caption(lead)
                for item in items:
                    with st.container(border=True):
                        st.text(item)
            elif revised and section["title"] == "逐席表决":
                for seat, first, current in _comparisons(j):
                    st.text(redact(seat))
                    left, right = st.columns(2)
                    left.text(redact(first))
                    right.text(redact(current))
            else:
                st.text(section["text"])
    if not index:
        from workspace_ui import _followup

        _followup(p, run.get("status") in ("running", "paused"))
