"""Conservative, deterministic scope checks. No invented estimates or votes."""

import re

# Accept horizontal padding only. A source ID is S and one positive ASCII
# integer. Never normalize the underlying text, which is also used for receipts.
_PAD = r"[ \t\u00a0\u3000]*"
SOURCE_REF = re.compile(rf"(?<!\[)\[{_PAD}S{_PAD}([1-9][0-9]*){_PAD}\](?!\])")
# Check what remains after valid references are consumed. A malformed pair
# must not disappear merely because the same answer cites another valid ID.
MALFORMED_SOURCE_REF = re.compile(r"\[\s*[Ss][^\]]*\]")

# A positive claim in one scope requires direct evidence for that scope. Never
# treat a general corporate description or an external snippet as a segment KPI.
_SCOPE = (
    (
        r"海外|境外|国外|国际市场|出口",
        r"海外|境外|国外|国际市场|出口",
        "海外业务",
        "海外分部收入、海外毛利率或当地市场份额及可比期间",
    ),
    (
        r"份额|市占率",
        r"市场份额|市占率|市场占有率",
        "市场份额",
        "同一市场的企业销量、行业总量和统计口径",
    ),
    (
        r"盈利能力|利润率|毛利率",
        r"净利率|利润率|毛利率|净利润|营业利润",
        "盈利能力",
        "同口径收入与利润、成本或利润率",
    ),
    (
        r"现金流|回款",
        r"现金流|应收账款|销售商品.*收到的现金|回款",
        "现金回收",
        "经营现金流、应收账款和收款时间",
    ),
)
_NUM = re.compile(r"\d[\d,.]*\s*(?:%|％|(?:万|千|亿)?(?:元|辆|吨|套|台))")


def boundaries(run):
    import joint_scope

    j = run["joint"]
    focus = run["question"] + " " + j.get("context", "")[:170]
    sources = [s.get("excerpt", "") for s in run["sources"] if s.get("original_read")]
    claims = []
    for trigger, metric, topic, need in _SCOPE:
        if joint_scope.active(run) and joint_scope.is_cash_trigger(trigger):
            claims.extend(joint_scope.cash_boundaries(run))
            continue
        if not re.search(trigger, focus):
            continue
        if not any(
            _NUM.search(s[max(m.start() - 18, 0) : m.end() + 42])
            for s in sources
            for m in re.finditer(metric, s)
        ):
            claims.append(
                (trigger, f"当前公开原文摘录未找到可直接核对{topic}变化的分项数值，需补查{need}。")
            )
    return claims


def unsupported(run, body, visible=None):
    """Only flag affirmative extrapolations. Preserve the text for inspection."""
    import joint_scope

    issues = joint_scope.cash_unsupported(run, body, visible)
    for trigger, notice in boundaries(run):
        if joint_scope.active(run) and joint_scope.is_cash_trigger(trigger):
            continue
        for sentence in re.split("[。？！!?\n；，,]", body):
            if not re.search(trigger, sentence) or re.search(
                "不足|不能|无法|不能证明|未能|难以|尚|或|假设|待|需|缺|不代表|并不|应|如何|能否|若|可能|建议|预计",
                sentence,
            ):
                continue
            if re.search(
                "提升|增强|提高|上升|增长|下降|已|改善|超越|扩大|下滑|领先|明显|大幅|证明|表明|说明|显示|\\d+%",
                sentence,
            ):
                issues.append(notice)
                break
    return issues


def paired_issues(checks, text):
    """Compare claims with the same reference period, not an earlier year's YoY."""
    issues = []
    for check in checks:
        if "两期公报原值对照" not in check["label"]:
            continue
        match = re.search(r"20\d{2}", check["label"])
        year = match[0] if match else ""
        pair = re.search(
            r"≈\s*([+−-]?[\d.]+%)。本期公报披露同比(增长|下降)?\s*([+−-]?[\d.]+%)",
            check["detail"],
        )
        for sentence in re.split(r"[。！？\n；]", text):
            years = re.findall(r"20\d{2}(?=\s*年)", sentence)
            if year and years and year not in years:
                continue
            if re.search(
                r"(未列|未获|缺少|未提供|缺失|没有)(?:得|出|提供)?上年(?:度)?(?:原值|基数)", sentence
            ):
                issues.append("已取得两期公报原值，需区分原值对照与官方可比基数。")
            if not pair:
                continue
            raw, direction, official = pair.groups()
            if raw == ("-" if direction == "下降" else "") + official:
                continue
            if (
                re.search(r"(?<![\d.])" + re.escape(raw), sentence)
                and "同比" in sentence
                and not re.search("原值|复算|推算|推导|直接算|按两年|自行计算", sentence)
            ) or (official in sentence and re.search("不可确认|无法确认|未经披露|未披露", sentence)):
                issues.append(
                    f"[{check['id']}] {year} 年披露同比{direction or '为'} {official}，{raw} 仅是按两期原值推算的结果。"
                    "稿件对两个口径的表述需要修订。"
                )
    return list(dict.fromkeys(issues))


def overview(run):
    """Prioritize measured results over unratified model inferences."""
    from joint_engine import _draft_issues, signed

    j = run["joint"]
    if signed(run):
        return run["report"]
    lines = ["本轮尚未签发。下列核对独立于各席判断。"]
    lines.extend(n for _, n in boundaries(run))
    checks = j.get("checks", [])
    for row in checks[:2]:
        lines.append(f"[{row['id']}] {row['label']}　{row['detail']}")
    if j.get("draft") and len(j.get("calls", [])) >= 19:
        author = 25 if j.get("review", {}).get("revised") else 18
        notes = _draft_issues(run, j["draft"], j["calls"][author]["available"])
        lines.extend("审稿提示　" + x for x in notes if x not in lines)
    if len(lines) == 1:
        lines.append("本轮没有可独立复算的指标，详见审议稿和逐席意见。")
    return "\n".join(lines)
