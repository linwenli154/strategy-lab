"""Context for a new decision on a previously sealed, named research subject."""

from collections import Counter
import re

from method_advisor import CARDS

SEARCH = (
    "海外客户定点与订单",
    "分地区收入与毛利率",
    "产能利用率与在建产能",
    "经营现金流与营业收入",
    "海外在建项目投入进度",
    "竞争与政策风险",
)
FLAGS = ("支持", "反对", "保留", "待核")
ACCELERATE = "根据现有境外业务表现，宜加快海外产能投资。"
MARGIN_TEST = "境外业务毛利率本身不足以证明新建海外工厂能够盈利。"


def counts(item):
    votes = Counter(p["choice"] if p["valid"] else "待核" for p in item["positions"])
    return {k: votes[k] for k in FLAGS if votes[k]}


def tally(values):
    return "、".join(k + str(values[k]) + "席" for k in FLAGS if values.get(k))


def _profile(run, items):
    q = run["question"]
    advice = run["study"].get("advice") or {}
    keys = advice.get("methods", [])
    action = "reassess"
    refers = any(
        p["text"] == ACCELERATE and re.search(r"\b" + p["id"] + r"(?!\d)", q)
        for p in items
    )
    if run["study"]["scope"]["kind"] != "industry" and (
        refers
        or (re.search("海外|境外|出海", q) and re.search("扩产|扩张|投资|产能|建厂", q))
    ):
        action = "overseas_investment"
        keys = ["allocation", "investment"]
        if re.search("竞争|议价|客户|订单", q):
            keys.append("forces")
        if re.search("政策|关税|合规|本地化", q):
            keys.append("pestel")
    return action, [CARDS[k]["name"] for k in keys[:4] if k in CARDS]


def prepare(run, previous, reuse_private):
    from joint_delivery import build
    from joint_engine import clean, _REF

    j = run["joint"]
    old = previous.get("joint") or {}
    scope = run["study"]["scope"]
    before = previous.get("study", {}).get("scope") or {}
    if (
        not old.get("seal")
        or old.get("route") != "cloud"
        or not scope.get("subjects")
        or j["target"] != old["target"]
        or any(scope.get(k) != before.get(k) for k in ("subjects", "label", "kind"))
        or old.get("private")
        and not reuse_private
    ):
        return
    published = old.get("publication_version") == 1
    if published:
        # Follow the report the visitor actually received, including the
        # delivered first edition if a later revision did not finish.
        from joint_publication import delivery

        report = delivery(previous)
    else:
        report = build(previous)
    if not report or not report.get("decisions"):
        return
    items = report["decisions"]
    action, methods = _profile(run, items)
    decisions = [
        dict(id=p["id"], text=p["text"], consensus=p["consensus"], tally=counts(p))
        for p in items
    ]
    j["continuation"] = dict(
        version=1,
        parent_seal=old["seal"],
        action=action,
        previous=decisions,
        methods=methods,
        three_years=bool(re.search("三年|3年|三阶段", run["question"])),
    )
    if published and j.get("context"):
        # Keep the delivered summary and dissent ahead of the old section
        # excerpts. Reserve space for the disposition of *each* proposition.
        lines = ["上版结论仅供比较，旧票不沿用。", clean(j["context"], 630)]
    else:
        lines = [
            "上版结论仅供比较，旧票不沿用。前问 " + clean(previous["question"], 95),
            _REF.sub("", clean(report["summary"], 145)),
        ]
    for p in decisions:
        lines.append(
            f"上轮{p['id']} {p['text']} {tally(p['tally'])}"
            + ("（一致" + p["consensus"] + "）" if p["consensus"] else "（未决）")
        )
    for item in items:
        if action == "overseas_investment" and item["text"] == ACCELERATE:
            lines.append(
                "上轮该项意见 "
                + "；".join(
                    x["seat"] + clean(_REF.sub("", x["reason"]), 35)
                    for x in item["positions"]
                    if x["valid"]
                )
            )
    j["context"] = _REF.sub(r"〔上轮来源\1〕", clean("　".join(lines), 1150))


def investment(j):
    return j.get("continuation", {}).get("action") == "overseas_investment"


def reading_notes(run, report):
    """Explain what the ballots and arithmetic establish. Never reinterpret a vote."""
    from joint_project_bridge import period_note

    j = run["joint"]
    if not investment(j):
        return []
    out = []
    previous = j["continuation"].get("previous", [])
    for entry in previous:
        if entry.get("text") == ACCELERATE and not entry.get("consensus"):
            out.append(
                f"上版{entry['id']}提议加快海外扩产，{tally(entry['tally'])}。"
                "该提议未获通过，不能作为上轮已采纳的投资建议。"
            )
    if j.get("votes"):
        ct = Counter(v["choice"] for v in j["votes"])
        label = "修订稿" if j.get("review", {}).get("revised") else "首稿"
        out.append(f"{label}整稿票为{ct['同意']}席同意、{ct['保留']}席保留、{ct['退回']}席退回。"
                   "各项命题单独计票。")
    phase = "修订" if j.get("review", {}).get("revised") else "主笔"
    author = next((c for c in j.get("calls", []) if c.get("phase") == phase), None)
    if author and (note := period_note(run, author.get("available", []))):
        out.append(note)
    for item in report.get("decisions", []):
        if item.get("text") != MARGIN_TEST:
            continue
        for pos in item["positions"]:
            if (pos["valid"] and pos["choice"] == "反对" and re.search(
                    r"毛利率?\s*(?:≠|不等于|不能代表|不代表|不能证明).{0,10}(?:新厂|项目).{0,8}(?:回报|盈利)",
                    pos["reason"])):
                reason = pos["reason"].rstrip("。")
                out.append(
                    f"{item['id']}为否定命题。{pos['seat']}投了反对票，理由却写道“{reason}”。"
                    "票面与理由可能相反，按原票计数，需该席澄清。"
                )
    out.append("地区毛利率与公司利润增速不能单独证明海外业务对利润增长的贡献。"
               "评估新厂回报还需核对项目订单、投产进度、应收款和现金流。")
    return out


def guide(j):
    if not j.get("continuation"):
        return ""
    lines = ["本轮按新证据独立判断，点明影响了哪项旧结论及原因。"]
    methods = j["continuation"]["methods"]
    if methods:
        lines.append("适用方法 " + "、".join(methods) + "。")
    if investment(j):
        lines.append(
            "地区毛利率不等于新厂回报，客户定点不等于保底合同，公司产能不代表单厂。"
            "结合订单议价、政策与回款压力，说明投或停的条件。半年与全年不可直接同比。"
        )
    return "".join(lines) + "\n"


def instructions(j, phase, run=None, visible=()):
    if not investment(j):
        return ""
    extra = ""
    if run and phase in ("主笔", "修订", "表决", "复审"):
        from joint_project_bridge import project_totals

        extra = "\n" + "".join(project_totals(run, visible))
        extra += "讨论中的换算应以复算为准。上轮未决的命题不可写成上轮结论。禁止把年报与半年报直接作同比。"
    if phase in ("主笔", "修订") and j["continuation"].get("three_years"):
        return extra + (
            "\n直接回答能否提速，解释补充选段如何改变或未改变原判断，同时引用相关原文与本轮授权选段。"
            "不把选段当已独立核验的原文。另起三行分别以“首年”“次年”“第三年”开头，"
            "每行写一个可执行的行动和放行或暂停条件，句末引对应[S编号]。不要编造阈值或收益。"
        )
    return extra


def packet(run, review=False):
    """Whole excerpts only. Keep all authorized material, including in re-review."""
    from joint_engine import _evidence, clean, _ref_ids
    from joint_quality import MALFORMED_SOURCE_REF
    from joint_project_bridge import bridge

    j = run["joint"]
    fresh = {
        sid for log in j.get("review", {}).get("log", []) for sid in log["new_ids"]
    }
    rows = sorted(
        _evidence(run),
        key=lambda s: (not s["upload"], bool(s.get("archive")), s["id"] not in fresh),
    )
    lines, visible = [], []
    for s in rows:
        if not (s["original"] or s["upload"]):
            continue
        tag = (
            "授权选段，待核"
            if s["upload"]
            else ("补查原文" if s["id"] in fresh else "原文")
        )
        if s.get("archive"):
            tag = "前版留存原文 " + s["archive"]
        title = clean(s["title"], 32)
        body = MALFORMED_SOURCE_REF.sub("〔材料内编号〕", title + " " + s["excerpt"])
        line = f"[{s['id']}] {tag} {body}"
        if sum(map(len, lines)) + len(line) <= 2980:
            lines.append(line)
            visible.append(s["id"])
    if review:
        checks = []
        for x in j["checks"]:
            line = f"[{x['id']}] {x['label']} {x['detail']}"
            if (
                set(_ref_ids(line)) <= set(visible)
                and sum(map(len, checks)) + len(line) <= 385
            ):
                checks.append(line)
        lines.extend(["程序复算", *checks])
    if investment(j):
        lines.extend(bridge(run, visible))
    return "\n".join(lines), visible


def docket(rows):
    """Retain each objection ID and its ruling, merging only identical findings."""
    from joint_engine import clean

    groups = {}
    for x in rows:
        key = (x["category"], x["verdict"], tuple(x["ids"]), x["finding"], x["action"])
        groups.setdefault(key, []).append(x)
    lines = ["独立核验反馈（D为异议编号，非证据）"]
    for (category, verdict, ids, finding, action), entries in groups.items():
        who = " ".join(x["id"] + x["seat"] for x in entries)
        refs = "".join(f"[{sid}]" for sid in ids)
        lines.append(f"{who} {category} {verdict} {refs}{finding} {action}")
    seen = set()
    for x in rows:
        if x["concern"] not in seen and sum(map(len, lines)) < 980:
            lines.append(x["id"] + " 原意见 " + clean(x["concern"], 46))
            seen.add(x["concern"])
    return "\n".join(lines)


def _plan(draft, visible):
    """Quote a complete, sourced plan as the author's proposal, never as a vote."""
    from joint_engine import _ref_ids, clean
    from joint_quality import MALFORMED_SOURCE_REF

    stages = ("首年", "次年", "第三年")
    lines = []
    for raw in draft.splitlines():
        line = raw.strip("　 -*#•\t")
        if not line.startswith(stages):
            continue
        refs = set(_ref_ids(line))
        if (
            not refs
            or refs - set(visible)
            or len(line) > 250
            or MALFORMED_SOURCE_REF.search(re.sub(r"\[S[1-9]\d*\]", "", line))
        ):
            return []
        lines.append(clean(line, 250))
    if len(lines) == 3 and all(s.startswith(k) for s, k in zip(lines, stages)):
        return lines
    return []


def enrich(run, report, visible):
    """Compare exact proposition text across versions, never the reused P numbers."""
    from joint_project_bridge import bridge

    j = run["joint"]
    info = j["continuation"]
    items = report["decisions"]
    changes = []
    for old in info["previous"]:
        matches = [item for item in items if item["text"] == old["text"]]
        outcome = "本轮未重投，保留历史记录"
        if len(matches) == 1:
            outcome = "本轮 " + matches[0]["id"] + " " + tally(counts(matches[0]))
        changes.append(
            "上版 "
            + old["id"]
            + "　"
            + old["text"]
            + "\n上版 "
            + tally(old["tally"])
            + " → "
            + outcome
        )
    for item in items:
        if all(old["text"] != item["text"] for old in info["previous"]):
            changes.append(
                "本轮新增 "
                + item["id"]
                + "　"
                + item["text"]
                + " "
                + tally(counts(item))
            )
    head = []

    def add(title, lines):
        if lines:
            head.append(dict(title=title, text="\n\n".join(lines)))

    if investment(j):
        report["title"] = j["target"] + " · 海外扩产再评估"
        item = next((p for p in items if p["text"] == ACCELERATE), None)
        if item:
            result = {"支持": "六席均支持提速。", "反对": "六席均反对据此提速。"}
            report["summary"] = (
                "是否加快海外扩产？"
                + result.get(item["consensus"], "本轮未形成一致的提速意见。")
                + tally(counts(item))
                + "。地区毛利率无法单独给出新厂的现金回报。 "
                + report["summary"]
            )
        from joint_project_bridge import project_totals

        add("补充材料与投入复算", bridge(run, visible) + project_totals(run, visible))
        plan = _plan(j["draft"], visible) if info.get("three_years") else []
        if plan:
            add(
                "三年投资安排 · 主笔建议",
                ["以下摘自本轮稿件，逐年安排未单独投票。", *plan],
            )
    add(
        "本轮追问与上版变化",
        [
            f"第 {j['version']} 版。沿用上版问题背景，重新取证和投票。只有命题全文相同才比较票数。",
            *changes,
        ],
    )
    report["sections"] = head + report["sections"]


def investment_records(run, visible):
    """Additional primary references eligible for judgement, never new verified values."""
    from joint_factcheck import _source
    from unicodedata import normalize

    target = normalize("NFKC", run["joint"]["target"])
    for row in run["sources"]:
        if row["id"] not in visible or row.get("joint_archive"):
            continue
        filing = _source(row, target)
        if (
            filing
            and filing[0] in ("composition", "filing")
            and re.search(
                r"海外客户.{0,110}定点|截至报告期末累计实际投入金额|产能利用率.{0,28}GWh|"
                r"市场竞争加剧风险|海外产能的规模化建设",
                filing[2],
            )
        ):
            yield row["id"]
