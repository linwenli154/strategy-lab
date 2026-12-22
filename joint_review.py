"""Recheck a joint draft and flag conflicts. Never author or repair a vote."""

from decimal import Decimal
from unicodedata import normalize
import re

from joint_decision import active, scenario

_NUM = r"\s*(?:(?:为|约为|是|等于|=|约)\s*)?:?\s*([+−-]?\d+(?:\.\d+)?)\s*"
_NPV = re.compile(r"(?:净现值(?:\(NPV\))?|NPV)" + _NUM + "(亿元|万元|元)", re.I)
_IRR = re.compile(r"(?:内部收益率(?:\(IRR\))?|IRR)" + _NUM + "%", re.I)
_DENIAL = re.compile(
    r"(?:不能认定|不能确认|无法确认|不代表|不应断言|未能证实|并非|并不是)(?:该)?(?:项目)?(?:的)?$"
)
_UNIT = {"元": 1, "万元": 10_000, "亿元": 100_000_000}


def _quoted_returns(run, visible, cited):
    from joint_factcheck import _source

    for source in run.get("sources", []):
        excerpt = source.get("excerpt", "")
        if (
            source.get("id") in cited
            and source.get("id") in visible
            and source.get("original_read") is True
            and not source.get("joint_upload")
            and source.get("original_hash")
            and excerpt
            and source.get("text", excerpt) == excerpt
            and source.get("content_hash")
            and _source(source, normalize("NFKC", run["joint"].get("target", "")))
        ):
            for pattern in (_NPV, _IRR):
                for match in pattern.finditer(normalize("NFKC", excerpt)):
                    yield match.groups()


def _forecast(run, text, visible):
    from joint_engine import _ref_ids

    if not re.search(r"净现值|NPV|内部收益率|IRR", normalize("NFKC", text), re.I):
        return []
    case = scenario(run, visible)
    flags = []
    for raw in re.split(r"[。\n；！？]", text):
        sentence = normalize("NFKC", raw)
        matches, rates = [
            [m for m in pattern.finditer(sentence) if not _DENIAL.search(sentence[: m.start()].rstrip())]
            for pattern in (_NPV, _IRR)
        ]
        if not (matches or rates):
            continue
        if not case:
            # The same number in a different metric cannot support an investment return.
            quoted = set(_quoted_returns(run, visible, _ref_ids(raw)))
            if any(m.groups() not in quoted for m in matches + rates) or re.search(
                r"由此|程序复算|按用户|根据(?:营业收入|归母|合并经营现金流)|可得项目", sentence
            ):
                flags.append(
                    dict(
                        kind="forecast",
                        ids=[],
                        issue="本轮缺少可复算的项目输入或同指标的原文依据",
                        text="先核对期初投入和逐年增量净现金流。",
                    )
                )
            continue
        sid, a = case

        def flag(issue):
            return dict(kind="forecast", ids=[sid], issue=issue, text="仅按授权假设复算。" + a["summary"])

        if sid not in _ref_ids(sentence) or not re.search("试算|假设|情景|情形|基准|方案|测算", sentence):
            flags.append(flag("项目回报须在同句标明假设与资料编号"))
        if re.search("年报披露|实际实现|实际业绩|已实现|保证回报|确定收益", sentence):
            flags.append(flag("不能把试算当成年报实绩或保证收益"))
        stress = next((row for row in a["sensitivity"] if row["label"] in sentence), None)
        if re.search("压力|悲观|乐观|上调|下调|改善情形", sentence) and not stress:
            flags.append(flag("说明具体敏感性条件后再核对净现值"))
            continue
        amount = Decimal((stress or a)["npv"]) * _UNIT[a["unit"]]
        if any(Decimal(m[1].replace("−", "-")) * _UNIT[m[2]] != amount for m in matches):
            flags.append(flag("项目净现值与对应方案不符"))
        if any(
            not a["irr"] or stress or Decimal(irr[1].replace("−", "-")) != Decimal(a["irr"].rstrip("%"))
            for irr in rates
        ):
            flags.append(flag("该方案无法复核稿件所列的内部收益率"))
    return flags


def audit(run, text, visible):
    if not active(run) or not text:
        return []
    from joint_consistency import audit as check

    findings = check(run, text, visible) + _forecast(run, text, visible)
    return list({item["issue"]: item for item in findings}.values())


def line(item):
    return "".join("[" + sid + "]" for sid in item["ids"]) + " " + item["issue"] + "。" + item["text"]


def author_note(run, visible):
    """Remap references after a follow-up changes the order of the evidence packet."""
    from joint_consistency import _verified

    notes = [f"[{m.sid}] {m.text}" for m, _ in _verified(run, visible)][:4]
    if case := scenario(run, visible):
        sid, a = case
        notes.insert(0, f"[{sid}] 仅为用户假设。{a['summary']}")
        notes.append("开篇标明试算依据和净现值，写明何时应停止投资。企业历史另引年报。")
    if run.get("joint", {}).get("vote_guard_version") == 2:
        from joint_professional import panels, refs

        operations = panels(run, visible).get("operations", {}).get("rows", [])
        row = next((r for r in operations if r["ids"] and set(r["ids"]) <= set(visible)), None)
        if row:
            notes.append(refs(row) + " " + row["text"])
        if notes:
            notes.append("只引用已列明依据的数字。每句先标注本轮来源再引用数字，勿推测利润变动的具体成因。")
    if not notes:
        return ""
    return "\n本轮可复核的引用。勿沿用旧编号或照抄指令。\n" + "\n".join(notes)


def draft_coverage(run, text, visible):
    """A scenario must not act as a substitute for annual evidence."""
    from joint_engine import _ref_ids

    if not active(run) or not (case := scenario(run)):
        return []
    sid, _ = case
    issues = []
    if re.search("投资|试算|回报|扩产|净现值|NPV|IRR", run.get("question", ""), re.I):
        if sid not in visible or not any(
            sid in _ref_ids(s)
            and re.search("试算|假设|情景|方案|测算", s)
            and re.search("净现值|NPV|内部收益率|IRR|回收期", s, re.I)
            for s in re.split(r"[。；！？\n]", text)
        ):
            issues.append(f"[{sid}] 主笔未结合本轮项目假设说明投资回报，试算另见投资板块。")
    for s in re.split(r"[。；！？\n]", text):
        if (
            set(_ref_ids(s)) == {sid}
            and re.search(
                r"(?:营业收入|归母净利|扣非净利|销量|毛利率|经营现金流净额|产量).{0,10}(?:同比|实现|增长|下降|为\s*\d)",
                s,
            )
            and not re.search("假设|模拟|预计|暂未|不能|不可|不足以", s)
        ):
            issues.append(f"[{sid}] 用户项目假设不能证明历史财务或经营数据，请改引当期原文。")
            break
    return issues


def feedback(run, visible, phase):
    """For the voter, use the shared draft and packet, never other ballot choices."""
    if not active(run) or phase not in ("主笔", "修订", "表决", "复审"):
        return []
    j = run["joint"]
    if phase == "主笔":
        records = j["findings"] + j["challenges"]
        texts = [r["text"] for r in records if r.get("text")]
    else:
        texts = [j["review"]["first"]["draft"] if phase == "修订" else j["draft"]]
    alerts = [line(x) for x in audit(run, "。".join(texts), visible)]
    return ["独立复核提示　" + x for x in alerts[:2]]


def objection(reason):
    """A literal yes paired with a direct negation is not a reliable vote."""
    text = re.sub(r"\s+", "", reason)
    text = re.sub(
        r"(?:未发现|没有|不存在|并无|未见)(?:存在)?(?:重大|明显|关键|核心)?(?:数据|事实|数字|证据)(?:存在)?(?:不一致|矛盾|冲突)",
        "",
        text,
    )
    return bool(
        re.search(
            r"(?:数据|事实|数字|证据)(?:存在|明显|有|严重|相互|彼此)?(?:不一致|矛盾|冲突)|"
            r"(?:核心判断|关键结论|现金流预测|投资结论|主要结论)(?:仍|完全)?(?:无法|不能|不足以)(?:支撑|成立|验证|证实)|"
            r"(?:无法|不能|不足以)支撑(?:本稿|该|其)?(?:关键|核心|主要)?(?:判断|结论|预测)",
            text,
        )
    )


def requests_return(reason):
    """A direct demand to reject disqualifies a yes. Never convert it to a no."""
    compact = re.sub(r"\s+", "", reason)
    compact = re.sub(
        r"(?:无需|不需要|不必|无须|不应|未要求|没有必要|不建议|不需|不要求)(?:再|另行)?(?:退回|驳回|重写|返工)",
        "",
        compact,
    )
    return bool(
        re.search(
            r"(?:需(?:要)?|必须|要求|宜|应当|请|建议|决定|主张|予以|应予)(?:予以|立即|将(?:本稿|报告|稿件))?(?:退回|驳回|重写|返工)|"
            r"(?:^|[，,。；;])退回(?:修改|修订|重写|重做|本稿|补充|[。！]|$)|"
            r"(?:不得|不应|不宜|暂缓|拒绝|暂不)(?:直接)?(?:签发|通过|批准|同意|会签)|"
            r"(?:需|须|必须)补充[^。，；]{1,20}(?:方能|才能|方可|以)(?:支持|支撑|得出)(?:本稿|当前|核心)?结论",
            compact,
        )
    )


def ballot_problem(reason):
    compact = re.sub(r"\s+", "", reason)
    if re.search(
        r"请(?:你|根据|依据|对|撰写|按要求|用中文)|回复必须|稿件指纹|只写理由|以下为示例|作为(?:AI|语言模型)",
        compact,
    ):
        return "回复重复指令，未形成可核实的审议理由"
    if (
        len(re.findall(r"[\u3400-\u9fffa-zA-Z]", compact)) < 5
        or re.search(r"(.{2,12})\1{3}", compact)
        or re.fullmatch(
            r"(?:同意|保留|退回|理由|没有问题|通过|无异议|完全赞同|支持|OK|非常好|符合要求|[。！!，,:：])+",
            compact,
            re.I,
        )
    ):
        return "缺少具体的审议理由"
    return ""


def records(run):
    """Explain unverified or conflicting observations without editing the source transcript."""
    if not active(run):
        return []
    j = run["joint"]
    result = []
    for group, title in (("findings", "研究"), ("challenges", "质询")):
        for rec in j.get(group, []):
            if rec.get("issue"):
                result.append(rec["seat"] + " · " + title + "　" + rec["issue"])
    author = next(
        (c for c in reversed(j["calls"]) if c["phase"] in ("修订", "主笔") and c.get("code") == "ok"), {}
    )
    for x in audit(run, j.get("draft", ""), author.get("available", [])):
        result.append("主笔核对　" + line(x))
    if j.get("draft"):
        result.extend("主笔核对　" + x for x in draft_coverage(run, j["draft"], author.get("available", [])))
    for v in j["votes"]:
        if v["choice"] == "同意" and requests_return(v.get("reason", "")):
            result.append(v["seat"] + " · 历史票复核　原票为同意，理由要求退回。请单独复核，原记录保留。")
        if (
            v["choice"] == "无效"
            and v.get("raw", "").lstrip().startswith("同意")
            and (objection(v["raw"]) or requests_return(v["raw"]))
        ):
            result.append(v["seat"] + " · 无效　票型写同意，理由却要求退回或否定关键依据。未计入同意。")
            continue
        if v["choice"] in ("缺票", "无效"):
            result.append(
                v["seat"]
                + " · "
                + v["choice"]
                + "　"
                + (
                    "没有收到完整回复。"
                    if not v["raw"]
                    else "未取得符合要求的单一票型与理由，原文见逐席表决。"
                )
            )
    return result
