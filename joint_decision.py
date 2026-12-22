"""Join verified observations and an optional, separately authorized cash-flow scenario.

An approved input is transported like any other user excerpt, never as a search
term or a public financial statement. Only the project cash flows enter DCF.
"""

import re
from collections import Counter

from investment_check import analyze

VERSION = 1
DECISION = "四板块联动判断"
INVESTMENT = "投资分析与敏感性"
PREFIX = "项目试算（用户假设）"
_PATTERN = re.compile(
    re.escape(PREFIX) + r" 金额单位=(元|万元|亿元) 期初投入=([0-9.]+) 期限=(\d{1,3})年 "
    r"年折现率=([+-]?[0-9.]+)% 年末增量净现金流=([0-9.,+-]+)"
)


def active(run):
    version = run.get("joint", {}).get("decision_version")
    return type(version) is int and version == VERSION


def encode(initial, cashflows, years, rate, unit="万元"):
    """Generate a shareable, canonical excerpt. No implicit send or storage."""
    a = analyze(initial, cashflows, years, rate, unit)
    if a["status"] != "complete":
        raise ValueError("还需填写" + "、".join(a["gaps"]) + "。")
    from unicodedata import normalize

    rate = normalize("NFKC", rate).strip().removesuffix("%").strip().replace("−", "-")
    amount = a["rows"][0][1].removeprefix("-")
    seq = ",".join(x[1] for x in a["rows"][1:])
    text = f"{PREFIX} 金额单位={unit} 期初投入={amount} 期限={len(a['rows']) - 1}年 年折现率={rate}% 年末增量净现金流={seq}"
    if not _PATTERN.fullmatch(text) or len(text) > 550 or not _shareable(a):
        raise ValueError("项目假设超过可分享长度或无法识别，仍可在本页试算。")
    return text


def _shareable(a):
    return all(len(x) <= 38 for row in a["schedule"] for x in row) and all(
        len(r["npv"]) <= 38 and len(r["delta"]) <= 38 for r in a["sensitivity"]
    )


def scenario(run, visible=None):
    """Only one complete authorized excerpt in a round. Do not cherry-pick amongst conflicting inputs."""
    from joint_engine import digest

    if not active(run) or run["joint"].get("private") is not True:
        return None
    sources = run.get("sources", [])
    candidates = [
        s
        for s in sources
        if s.get("joint_upload") and str(s.get("excerpt", "")).removeprefix("指定原文\n").startswith(PREFIX)
    ]
    if len(candidates) != 1:
        return None
    s = candidates[0]
    sid, raw = s.get("id"), s.get("excerpt")
    if (
        not isinstance(sid, str)
        or not re.fullmatch(r"S[1-9]\d{0,3}", sid)
        or Counter(x.get("id") for x in sources)[sid] != 1
        or (visible is not None and sid not in visible)
        or s.get("joint_upload") is not True
        or s.get("kind") != "用户资料"
        or s.get("original_read") is not False
        or s.get("url")
        or s.get("joint_archive")
        or not isinstance(raw, str)
        or len(raw) > 550
        or s.get("text", raw) != raw
        or s.get("content_hash") != digest(raw)
    ):
        return None
    m = _PATTERN.fullmatch(raw.removeprefix("指定原文\n"))
    if not m:
        return None
    unit, initial, years, rate, flows = m.groups()
    try:
        result = analyze(initial, flows, years, rate, unit)
    except ValueError:
        return None
    if result["status"] != "complete" or not _shareable(result):
        return None
    return sid, result


def _row(kind, title, text, ids=(), method="", boundary=""):
    return dict(kind=kind, title=title, text=text, ids=list(ids), method=method, boundary=boundary)


def _investment(case):
    if not case:
        return dict(
            rows=[],
            gaps=[
                "尚无唯一、完整且经本轮授权的项目方案。需要期初投入、统一单位、项目期限、各年末增量净现金流和年折现率。",
                "公司历史经营现金流、行业增速和已投入金额均不能替代项目未来现金流。暂不计算项目回报。",
            ],
        )
    sid, a = case
    u = a["unit"]
    lines = [
        _row(
            "dcf",
            "项目现金流折现",
            a["summary"],
            [sid],
            a["assumption"] + "净现值等于各年末净现金流按年折现后之和减期初投入。",
            a["irr_detail"],
        ),
        _row(
            "cash_schedule",
            "逐年复算",
            f"金额单位为{u}，第 0 年为期初。",
            [sid],
            "\n".join(
                "第 "
                + y
                + " 年　净额 "
                + flow
                + "　现值 "
                + pv
                + "　累计净额 "
                + cum
                + "　累计折现净额 "
                + dcum
                for y, flow, pv, cum, dcum in a["schedule"]
            ),
            "先汇总未舍入值，再保留两位小数。期末残值和营运资金回收须由填报者在现金流中明确计入。",
        ),
        _row(
            "stress",
            "单因素敏感性",
            a["sensitivity_note"],
            [sid],
            "\n".join(
                f"{r['label']}　净现值 {r['npv']} {u}，较基准变化 {r['delta']} {u}。"
                for r in a["sensitivity"]
            ),
            "不同情形不相加。压力情形不是发生概率。",
        ),
    ]
    return dict(rows=lines, gaps=[])


def _pick(p, *kinds):
    return next(
        (row for kind in kinds for row in p.get("rows", ()) if row["kind"] == kind and row.get("ids")), None
    )


def _links(run, panels, case, conflict):
    j = run["joint"]
    scope = j.get("professional_basis", {}).get("scope", {})
    sector = scope.get("kind") == "industry"
    q = run.get("question", "")
    growth = bool(re.search("扩产|产线|排产|增产|产能|库存|新厂", q))
    financial = panels.get("finance", {})
    operations = panels.get("operations", {})
    strategy = panels.get("strategy", {})
    # Carry the evidence IDs with each observation. Never combine a comparison
    # of two firms into a single-company financing decision.
    finance = _pick(financial, "peer_margin", "cash_conversion", "margin", "liquidity")
    op = _pick(
        operations,
        "industry_trend",
        "capacity_share",
        *(
            ("sales_volume", "inventory", "price_volume")
            if growth
            else (
                "price_volume",
                "channel_mix",
                "channel_margin",
                "business_mix",
                "product_mix",
                "receivables",
                "inventory",
                "cost",
            )
        ),
    )
    bounds = []
    if conflict:
        bounds.append("原文有冲突。先核实更正公告和期间，不将以下项目试算归入企业实际经营结果。")
    if not op:
        bounds.append("缺少同口径的经营指标，需核实销量、库存和订单或行业供需。")
    if not finance and not sector:
        bounds.append("缺少可匹配的盈利或回款数据，暂不能判断实际资金承受能力。")
    if sector:
        bounds.append("行业总量不能替代拟投资地区的订单和企业回款。先补同口径样本企业和地区价格。")
    if scope.get("kind") in ("comparison", "benchmark"):
        bounds.append("两家企业的项目现金流不可合并。需要逐个明确项目归属与增量投入。")
    rows = []
    if case:
        sid, a = case
        stress = [x for x in a["sensitivity"] if x["sign"] <= 0]
        if a["npv_sign"] < 0:
            outcome = "基准方案未覆盖资金成本，先调整投入或回款安排，再评估。"
        elif not a["npv_sign"]:
            outcome = "基准方案处于盈亏平衡点，先验证追加成本及回款延迟。"
        elif stress:
            outcome = "基准方案有余量，但在部分压力情形下不再为正。先小规模验证，暂缓一次性投入。"
        else:
            outcome = "基准和已计算的单项压力情形均为正。仍需检查联合冲击和经营约束。"
        if a["npv_sign"] > 0 and stress:
            outcome += "需优先核实" + "、".join(x["label"] for x in stress) + "。"
        decision = f"按用户假设，项目净现值 {a['npv']} {a['unit']}。" + outcome
        ids = [sid]
    else:
        ids = []
        decision = (
            "先验证产能瓶颈和真实需求，再讨论新增投入。"
            if growth
            else "先核对经营驱动因素，再判断资金投入是否合适。"
        )
        decision += "缺少项目现金流，不能判断投资能否回本。"
    rows.append(
        _row(
            "decision", "决策条件", decision, ids, boundary="只核对已列的假设，未估计项目实现概率或证券价值。"
        )
    )
    if finance:
        rows.append(
            _row(
                "finance_link",
                "财务约束",
                finance["text"],
                finance["ids"],
                finance["boundary"],
                "将付款高峰与回款计划按月对齐，单年利润不能证明资金充足。",
            )
        )
    if op:
        rows.append(
            _row(
                "operating_link",
                "经营验证",
                op["text"],
                op["ids"],
                op["boundary"],
                "把目标销量、单价及库存占用逐项还原到增量现金流，避免把收入增长当成回款增长。",
            )
        )
    trial = next((x for x in strategy.get("rows", ()) if x["kind"] == "implementation"), None)
    if trial:
        rows.append(
            _row(
                "test",
                "战略检验",
                strategy["method"] + "。" + trial["text"],
                trial["ids"],
                trial["method"],
                trial["boundary"],
            )
        )
    if case and (op or finance):
        sids = list(dict.fromkeys([case[0]] + [sid for row in (op, finance) if row for sid in row["ids"]]))
        r = next((x for x in a["sensitivity"] if x["label"] == "现金流压力情形"), None)
        if r:
            driver = (
                "区域实际出货和成交价"
                if sector
                else "在手订单、库存消化和瓶颈工序"
                if growth
                else "实际销量、单位毛利和回款周期"
            )
            rows.append(
                _row(
                    "check_path",
                    "经营变化如何影响投资",
                    f"若{driver}不及预期，先重估净流入。按用户方案的现金流压力情形，净现值为 {r['npv']} {a['unit']}。",
                    sids,
                    "项目负责人按合同核对量价，财务扣除追加成本、税费及营运资金占用后重新折现。",
                    "压力幅度是敏感性假设，不从历史指标外推。未验证的经营假设不可写入预算承诺。",
                )
            )
    return dict(rows=rows, gaps=bounds)


def extend(run, panels, visible=None):
    if not active(run):
        return panels
    case = scenario(run, visible)
    conflict = "operations" not in panels
    return {"decision": _links(run, panels, case, conflict), **panels, "investment": _investment(case)}


def scenario_numbers(run, visible):
    case = scenario(run, visible)
    if not case:
        return []
    sid, a = case
    return [dict(ids=[sid], text=a["summary"])]


def prompt_note(run, visible, phase):
    case = scenario(run, visible)
    if not case:
        return ""
    sid, a = case
    note = f"[{sid}] 用户项目假设，非公开事实。" + a["summary"]
    if phase in ("主笔", "修订", "表决", "复审"):
        note += "将经营驱动、财务约束和战略行动联系到该假设。不得把项目回报称为年报业绩。"
    return note
