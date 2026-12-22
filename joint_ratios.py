"""Cross-metric comparisons from the original cells of a single verified table."""

from collections import Counter, defaultdict
import re
from unicodedata import normalize

from joint_checks import _ROW, _UNIT
from joint_factcheck import _MEASURES, _num, _percent, _rounded, _source, facts


def _compare(kind, title, sid, left, right, method, boundary):
    """Compare exact fractions before rounding either displayed percentage."""
    a, x = left
    b, y = right
    diff = (x - y) * 100
    direction = "高" if diff > 0 else "低"
    gap = _rounded(abs(diff))
    if not diff:
        comparison = "两者相同"
    elif gap == "0.00":
        comparison = f"前者略{direction}，相差不足0.01个百分点"
    else:
        comparison = f"前者{direction}{gap}个百分点"
    return dict(
        kind=kind,
        title=title,
        text=f"{a}为{_rounded(x * 100)}%，{b}为{_rounded(y * 100)}%，{comparison}。",
        method=method,
        ids=[sid],
        boundary=boundary,
    )


def _annual_table(year, text):
    # Only take raw cells under the exact year pair validated by the fact checker.
    compact = re.sub(r"(?<=[\u3400-\u9fff]) +(?=[\u3400-\u9fff])", "", text)
    header = re.search(rf"(?<!\d){year} *年 *{year - 1} *年 *本年比上年增减(?: *{year - 2} *年)?", compact)
    return _UNIT.search(compact)[1], compact[header.end():]


def _annual(sid, year, text, verified):
    unit, table = _annual_table(year, text)
    if re.search(r"(?<!\d)20\d\d *年", table):
        return
    cells = {}
    for label, now, old, _ in _ROW.findall(table):
        metric = _MEASURES[label][0]
        if metric in verified and table.count(label) == 1 and label != "营业总收入":
            cells[metric] = now, old
    if "revenue" not in cells:
        return
    sales, prior = cells["revenue"]
    if _num(sales) <= 0 or _num(prior) <= 0:
        return
    for key, kind, name, boundary in (
        (
            "profit",
            "profit_share",
            "归母净利润",
            "分子只含归属于上市公司股东的净利润，与合并净利率口径有别。",
        ),
        (
            "cash",
            "cash_share",
            "经营活动现金流量净额",
            "经营现金流受回款、采购付款等时点影响，不能直接视为利润或自由现金流。",
        ),
    ):
        if key not in cells:
            continue
        now, old = cells[key]
        title = f"{name}占营业收入比重"
        yield _compare(
            kind,
            title,
            sid,
            (f"{year}年{title}", _num(now) / _num(sales)),
            (f"{year - 1}年", _num(old) / _num(prior)),
            f"金额单位为{unit}，{year}年 {now}÷{sales}×100%，{year - 1}年 {old}÷{prior}×100%。",
            boundary,
        )
    if "profit" in cells:
        now, old = cells["profit"]
        yield _compare(
            "growth_gap",
            "归母净利润与营业收入增速差",
            sid,
            (f"{year}年归母净利润同比增速", _num(now) / _num(old) - 1),
            ("营业收入同比增速", _num(sales) / _num(prior) - 1),
            f"以{year - 1}年为基期，金额单位为{unit}，归母（{now}÷{old}−1）×100%，营收（{sales}÷{prior}−1）×100%。",
            "用未舍入的归母净利润增速减去营收增速。差值无法单独说明利润增长的原因。",
        )


def _regional(sid, year, text):
    # The verified overseas margin alone does not validate the domestic row.
    rows = re.split(" 分(?:地区|地域|区域) ", text)[1].split()
    if len(rows) != 14 or any(int(y) != year for y in re.findall(r"(?<!\d)(20\d\d) *年", text)):
        return
    inside, outside = rows[:7], rows[7:]
    margins = []
    for _, sales, cost, printed, *_ in (inside, outside):
        if _num(sales) <= 0:
            return
        rate = 1 - _num(cost) / _num(sales)
        if not _percent(rate, printed)[1]:
            return
        margins.append(rate)
    yield _compare(
        "regional_margin_gap",
        "境外与境内毛利率差",
        sid,
        (f"{year}年{outside[0]}毛利率", margins[1]),
        (f"{inside[0]}毛利率", margins[0]),
        f"金额单位为{_UNIT.match(text)[1]}，{outside[0]}（1−{outside[2]}÷{outside[1]}）×100%，"
        f"{inside[0]}（1−{inside[2]}÷{inside[1]}）×100%。",
        "同年分地区毛利率比较，未剔除产品组合差异，不能直接推断区域净利润或定价能力。",
    )


def ratios(run):
    """Never join across sources, accept model-supplied calculations or select a conflicting table."""
    target = normalize("NFKC", str(run.get("joint", {}).get("target", ""))).strip()
    if not target:
        return []
    sources = {
        s["id"]: s for s in run.get("sources", ()) if isinstance(s, dict) and isinstance(s.get("id"), str)
    }
    entries = defaultdict(list)
    by_year = Counter()
    paired = {}
    if run.get("joint", {}).get("professional_version") == 1:
        from joint_cross import comparisons

        for pair in comparisons(run["sources"]):
            if not pair["label"].endswith("披露精度相符"):
                continue
            ids = [pair["id"], *re.findall(r"\[(S\d+)\]",pair["detail"])]
            for name, (kind, _) in _MEASURES.items():
                if pair["label"].endswith(name+" · 披露精度相符"):
                    for sid in ids:
                        if not re.search("度报告_?摘要",normalize("NFKC",sources[sid]["title"])):
                            paired[sid,kind] = True
    for fact in facts(run):
        key = fact["kind"]
        if key not in {"profit", "revenue", "cash", "overseas_margin"}:
            continue
        sid = fact["ids"][0]
        if (sid,key) in paired:
            continue
        _, year, text = _source(sources[sid], target)
        if run["joint"].get("cross_version") == 1:
            from joint_cross import inline_table
            text = inline_table(text, year) or text
        by_year[year, key] += 1
        if fact["verified"]:
            entries[sid, year, text].append(key)
    result = []
    for (sid, year, text), keys in entries.items():
        verified = {key for key in keys if by_year[year, key] == 1}
        if "revenue" in verified and re.search("度报告_?摘要", normalize("NFKC", sources[sid]["title"])):
            result.extend(_annual(sid, year, text, verified))
        if "overseas_margin" in verified:
            result.extend(_regional(sid, year, text))
    order = ("profit_share", "cash_share", "growth_gap", "regional_margin_gap")
    return sorted(result, key=lambda item: order.index(item["kind"]))


def sensitivities(run):
    """One-percentage-point mechanical shocks at constant revenue, using the same raw cells."""
    from joint_factcheck import _SCALES

    sources = {x["id"]: x for x in run["sources"]}
    target = normalize("NFKC", run["joint"]["target"])
    results = []
    for comparison in ratios(run):
        if comparison["kind"] not in ("cash_share", "regional_margin_gap"):
            continue
        sid, = comparison["ids"]
        _, year, text = _source(sources[sid], target)
        if run["joint"].get("cross_version") == 1:
            from joint_cross import inline_table
            text = inline_table(text, year) or text
        unit = _UNIT.search(text)[1]
        if comparison["kind"] == "cash_share":
            unit, table = _annual_table(year, text)
            cells = {_MEASURES[k][0]: value for k, value, *_ in _ROW.findall(table)}
            raw = cells["revenue"]
            value = _num(cells["cash"])
            ratio, base, impact = "经营现金流净额占营收比重", "营业收入", "经营现金流净额"
        else:
            region = re.split(" 分(?:地区|地域|区域) ", text)[1].split()
            raw = region[8]
            value = _num(raw) - _num(region[9])
            ratio, base, impact = "境外毛利率", "境外收入", "境外毛利额"
        revenue = _num(raw)
        rate = 100 * value / revenue
        change = revenue / 100
        scale = _SCALES[unit]
        label = (_rounded(change / scale)+"亿元" if change >= scale else _rounded(change)+unit)
        results.append(dict(
            title=ratio+"下降 1 个百分点",
            text=f"固定{year}年{base}，{ratio}由{_rounded(rate,4)}%降至{_rounded(rate-1,4)}%，{impact}减少约{label}。",
            method=f"按原表计算，{raw} × 1% = {_rounded(change, 4)} {unit}。",
            ids=[sid],
        ))
    return results
