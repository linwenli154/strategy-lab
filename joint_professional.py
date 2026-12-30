"""Evidence-bound calculations and method selection for new joint workspaces.

No client or credentials here. Retrieval directions select local passages inside
an approved filing. Forecasts, votes and archived excerpts never supply cells.
"""

import re

from joint_decision import DECISION, INVESTMENT

VERSION = 1
_LABELS = {
    "decision": DECISION,
    "investment": INVESTMENT,
    "finance": "财务分析与复算",
    "operations": "经营指标拆解",
    "strategy": "战略方法与行动条件",
}
_PLANS = {
    "量价": ("销量", "分行业"),
    "渠道": ("渠道", "渠道毛利"),
    "组合": ("产品", "地区"),
    "经营": ("成本", "余额"),
    "周转": ("余额", "现金桥"),
    "资金": ("偿债", "余额"),
    "回款": ("现金桥", "调节"),
    "产能": ("产能利用", "成本"),
}
_CONTROL = re.compile(r"^年报全文 专项(量价|渠道|组合|经营|周转|资金|回款|产能)(?= |$)")


def basis(study):
    """Bind the method inputs to one round. Never copy a file, chat or provider configuration."""
    from copy import deepcopy

    scope = study.get("scope") or {}
    brief = study.get("brief") or {}
    advice = study.get("advice") or {}
    return deepcopy(
        dict(
            scope={
                k: scope[k]
                for k in ("kind", "label", "subjects", "options", "requires_pair", "origin")
                if k in scope
            },
            brief={k: brief[k] for k in ("region", "business") if k in brief},
            advice=dict(
                methods=advice.get("methods"),
                profile=dict(code=(advice.get("profile") or {}).get("code", "generic")),
            ),
        )
    )


def active(run):
    value = run.get("joint", {}).get("professional_version")
    return type(value) is int and value == VERSION


def panel_titles():
    return tuple(_LABELS[key] for key in ("decision", "finance", "operations", "strategy", "investment"))


def directions(query):
    match = _CONTROL.match(query)
    return _PLANS[match[1]] if match else ()


def passage(pages, year, topic):
    """Use the underlying typed readers. Missing rows remain missing."""
    import joint_supplement as supp

    existing = {
        "余额": supp._BALANCE,
        "调节": supp._WORKING,
        "现金桥": supp._BRIDGE,
        "产能利用": supp._CAPACITY,
    }
    if topic in existing:
        return supp.passage(pages, existing[topic], year)
    if topic == "偿债":
        import joint_finance

        return joint_finance.passage(pages, year)
    import joint_operations

    return joint_operations.passage(pages, year, topic)


def direct(run, index, query):
    """Reserve the finance seat for both filings. Keep other seats' own text."""
    if not active(run) or index == 3:
        return query
    from joint_engine import _mode

    j = run["joint"]
    if (
        _mode(run) != "企业"
        or j.get("continuation", {}).get("action") == "overseas_investment"
        or query.startswith("分地区 ")
    ):
        return query
    question = run["question"]
    # Never forward an attachment, arbitrary address or a new company label.
    plans = {}
    if re.search(
        "销售|渠道|经销|直销|产品|业务结构|产品组合|经营|成本|量价|扩产|产能|销量|竞争|战略|毛利|市占|定价|收入拆解|库存",
        question,
    ):
        plans.update({1: "渠道", 2: "量价", 4: "组合", 5: "经营"})
    if re.search("扩产|产能|库存|存货|周转|营运资金", question):
        plans.update({4: "产能", 5: "周转"})
    if re.search(
        "财务|偿债|负债|杜邦|盈利|经营质量|回款|现金|杠杆|流动比率|资金|净资产收益率|ROE", question, re.I
    ):
        plans.update({4: "资金", 5: "回款"})
        plans.setdefault(2, "经营")
    if re.search("产品|品类|组合|业务结构|分地区", question):
        plans[0] = "组合"
    if re.search("扩产|产能", question) and "产能" not in plans.values():
        plans[0] = "产能"
    if index not in plans:
        return query
    return ("年报全文 专项" + plans[index] + " " + query)[:180]


def _sources(run):
    from collections import Counter
    from joint_engine import digest
    from general_sources import verified as web_original
    from official_transport import research_original

    sources = run.get("sources", [])
    counts = Counter(s["id"] for s in sources if isinstance(s, dict) and isinstance(s.get("id"), str))
    for s in sources:
        if not isinstance(s, dict):
            continue
        sid = s.get("id")
        excerpt = s.get("excerpt")
        if (
            not isinstance(sid, str)
            or counts[sid] != 1
            or not re.fullmatch(r"S[1-9]\d{0,3}", sid)
            or s.get("original_read") is not True
            or s.get("joint_archive")
            or s.get("joint_upload")
            or s.get("kind") != "原文摘录"
            or not isinstance(excerpt, str)
            or not 1 <= len(excerpt) <= 550
            or s.get("text", excerpt) != excerpt
            or not isinstance(s.get("url"), str)
            or s.get("content_hash") != digest([s["url"], excerpt])
            or not re.fullmatch("[a-f0-9]{64}", str(s.get("original_hash")))
            or not (research_original(s["url"]) or web_original(s, run.get("joint", {}).get("target", "")))
        ):
            continue
        yield dict(s, text=excerpt)


def _panels(run, visible=None):
    from joint_cross import conflicts
    import joint_finance
    import joint_operations
    import joint_strategy

    clean = dict(run, sources=list(_sources(run)))
    if "professional_basis" in run["joint"]:
        clean["study"] = run["joint"]["professional_basis"]
    eligible = {s["id"] for s in clean["sources"]}
    if visible is not None:
        eligible.intersection_update(visible)
    # A conflicting document does not become reliable just because a given
    # reader did not see it. Fail closed before filtering the evidence packet.
    if conflicts(clean):
        return {"finance": dict(rows=[], gaps=["原文数据冲突，暂缓相关计算。请核对更正公告和统计口径。"])}
    sector = clean.get("study", {}).get("scope", {}).get("kind") == "industry"
    finance = (
        {"rows": [], "gaps": ["行业产量和价格不能直接推定企业盈利。财务对标需同口径样本企业财报。"]}
        if sector
        else joint_finance.analyze(clean, eligible)
    )
    operations = joint_operations.analyze(clean, eligible)
    strategy = joint_strategy.analyze(clean, eligible, finance=finance, operations=operations)
    panels = {"finance": finance, "operations": operations, "strategy": strategy}
    for key, panel in panels.items():
        panel["rows"] = [
            r
            for r in panel.get("rows", [])
            if (r.get("ids") or key == "strategy") and set(r.get("ids", [])) <= eligible
        ]
    return panels


def panels(run, visible=None):
    if not active(run):
        return {}
    from joint_decision import extend

    return extend(run, _panels(run, visible), visible)


def numeric_rows(run, visible):
    data = panels(run, visible)
    return [
        r
        for section in ("finance", "operations")
        for r in data.get(section, {}).get("rows", [])
        if r.get("ids")
    ]


def refs(row):
    return "".join(f"[{sid}]" for sid in row["ids"])


def _short(row):
    return f"{refs(row)} {row['title']}　{row['text']}".strip()


def sections(run):
    """Same content in the meeting, exports and opened historical versions."""
    if not active(run) or not run.get("sources"):
        return []
    from reporting import redact

    result = []
    for key, panel in panels(run).items():
        lines = []
        if key == "strategy" and panel.get("method"):
            lines.append("选用" + panel["method"] + "。" + panel.get("reason", ""))
        for row in panel.get("rows", []):
            parts = [_short(row), row.get("method", ""), row.get("boundary", "")]
            lines.append("\n".join(dict.fromkeys(x.strip() for x in parts if x and x.strip())))
        gaps = list(dict.fromkeys(x for x in panel.get("gaps", []) if x))
        if gaps:
            lines.append("待补资料\n" + "\n".join("· " + gap for gap in gaps))
        if lines:
            note = (
                "以下为框架建议与验证条件，须结合原始资料判断，未经模型表决。"
                if key == "strategy"
                else "程序依据列出的原文计算，单独列示口径与缺口。"
            )
            if key == "investment":
                note = "程序只使用本轮明确授权的用户假设。测算不代表企业实际业绩。"
            elif key == "decision":
                note = "程序对照来源、项目试算及行动条件。联动判断独立于模型表决，不能当作已通过的决议。"
            result.append(dict(title=_LABELS[key], text=redact(note + "\n\n" + "\n\n".join(lines))))
    return result


def _ranked(rows, question):
    # Prefer the requested decision over a table's insertion order.
    order = []
    for words, kinds in (
        ("杜邦|ROE|净资产收益率", ("dupont",)),
        ("偿债|流动比率|杠杆", ("liquidity", "debt_ratio")),
        ("回款|经营现金|收现", ("cash_conversion", "cash_growth", "receivables")),
        ("扩产|排产|销量|量价|售价", ("sales_volume", "price_volume", "inventory")),
        ("渠道|直销|分销", ("channel_margin", "channel_mix")),
        ("库存|周转", ("inventory", "receivables")),
        ("产品组合|产品结构", ("product_mix", "business_mix")),
        ("不同地区|地区结构", ("region_mix",)),
        ("对比|比较", ("peer_margin",)),
    ):
        if re.search(words, question, re.I):
            order.extend(kinds)
    return sorted(rows, key=lambda x: order.index(x["kind"]) if x["kind"] in order else len(order))


def guide(run, visible, phase, index, budget):
    """Pack complete, cited lines. Do not truncate the manuscript or ballots."""
    if not active(run) or budget < 130:
        return ""
    data = panels(run, visible)
    strategy = data.get("strategy", {})
    lines = ["程序核算及方法建议。核对原文后再引用，保留编号。不要把建议写成已发生的事实。"]
    from general_sources import verified as web_original
    if any(s["id"] in visible and web_original(s, run["joint"]["target"]) for s in _sources(run)):
        lines.append("公开报道仅证明来源所述，区分实际交付、计划、预测与公司自述。个案不能证明行业总量，"
                     "新闻不能代替财报。使用可见原文编号，无数字时作有条件的定性分析。")
        if phase in ("分析", "讨论", "主笔", "修订"):
            lines.append("先写与本题相关的可核实事实并标注[S编号]，说明经营影响、限制及下一步行动。"
                         "不猜测市场份额、财务表现与投资收益。正文引用本轮公开原文，追问要直接答复新问题。")
    from company_originals import accepts_url
    if any(s.get("id") in visible and "半年度报告" in s.get("title", "") and
           s.get("publisher") == "巨潮资讯网" for s in run.get("sources", [])):
        lines.append("本轮半年报只覆盖上半年。仅就原文明确披露的事项作定性分析，区分拟议与成交、"
                     "本期交易与累计投入、财务投资与取得控制。不能推算全年或把估值变动当现金回款。"
                     "正文至少 45 字并引用可见编号。观点逐字引用参股、受让、增持等具体行动，说明风险和行动条件。")
    if any(s.get("id") in visible and accepts_url(s.get("url")) for s in run.get("sources", [])):
        lines.append("企业报道只支持定性判断。按日期核对经营与交易，区分品牌、资产和公司股权。"
                     "卖方披露的交易对价不等于买方总投资。官网自述和访谈不能代替买方财报。"
                     "缺少的年度、现金流和回报率列为待核，不推算。")
        if phase in ("主笔", "修订"):
            lines.append("正文至少 45 字，至少引用一项本轮可见的带日期原文，按实际编号写成[S编号]。")
        if phase in ("表决", "复审"):
            lines.append("观点引用一条带日期报道中的连续中文经营事实，优先选择设立公司、收购或渠道的原话。"
                         "判断紧扣该事实，写出风险、行动和改变建议的条件，不断言财务表现。")
    from joint_decision import active as decision_enabled, prompt_note

    if decision_enabled(run):
        from joint_review import feedback

        lines.extend(feedback(run, visible, phase))
        if part := prompt_note(run, visible, phase):
            lines.append(part)
    if strategy.get("method"):
        lines.append("方法建议　" + strategy["method"] + "。" + strategy.get("reason", ""))
    order = ["finance", "operations", "strategy"]
    if phase in ("分析", "讨论"):
        first = ("strategy", "strategy", "operations", "finance", "finance", "operations")[index]
        order.remove(first)
        order.insert(0, first)
    elif phase in ("修订", "主笔"):
        lines.append("写出判断成立的条件和反例。证据不足要说明下一步核实什么。")
    for key in order:
        rows = data.get(key, {}).get("rows", [])
        measured = _ranked([x for x in rows if x.get("ids")], run.get("question", ""))
        if measured:
            first_row = measured[0]
            line = _short(first_row)
            if first_row["kind"] in ("dupont", "industry_trend", "price_volume", "sales_volume"):
                line += first_row.get("boundary", "")
            lines.append(line)
        if key == "strategy" and (action := next((x for x in rows if not x.get("ids")), None)):
            lines.append("待验证　" + _short(action))
    for key in order:
        gaps = data.get(key, {}).get("gaps", [])
        if gaps:
            lines.append("尚缺　" + gaps[0])
            break
    if decision_enabled(run) and phase in ("主笔", "修订"):
        lines.append(
            "从经营驱动解释回款与资金风险，用所选方法提出行动和暂停条件。没有项目现金流时不得推算项目回报。"
        )
    if len(lines) == 1:
        return ""
    import json

    result = ""
    for line in lines:
        if len(json.dumps(result + line + "\n", ensure_ascii=False).encode()) <= min(1280, budget):
            result += line + "\n"
    return result if result.count("\n") > 1 else ""
