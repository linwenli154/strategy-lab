"""Recalculate ratios from consolidated, same-edition annual disclosures.

Only original, cited rows supply values. No projected cash flow, inferred
industry benchmark, or generated prose is accepted as a line item.
"""

from collections import Counter
from datetime import date
import re
from unicodedata import normalize

from joint_checks import _NUMBER, _REPORT, _UNIT
from joint_cross import _compact, _eligible, _filing
from joint_factcheck import _MEASURES, _cash_rows, _num, _percent, _rounded
from joint_supplement import _OMIT, _balance_header
from official_transport import original_url

_TOTALS = (
    "流动资产合计",
    "资产总计",
    "流动负债合计",
    "负债合计",
    "归属于母公司所有者权益合计",
    "所有者权益合计",
    "负债和所有者权益总计",
)
_SPAN = re.compile(r"第 ([1-9]\d{0,3})(?:–([1-9]\d{0,3}))? 页（节选）")
_PAIR = rf" ({_NUMBER}) ({_NUMBER})"


def _sheet(text, year):
    heading, *rows = text.split(_OMIT)
    m = re.fullmatch(_balance_header(year), heading)
    if not m or len(rows) != len(_TOTALS):
        return
    cells = []
    for label, raw in zip(_TOTALS, rows):
        if not (matched := re.fullmatch(label + _PAIR, raw)):
            return
        cells.append(tuple(map(_num, matched.groups())))
    for current, assets, due, debt, parent, equity, total in zip(*cells):
        if not assets or current > assets or due > debt or assets != total or debt + equity != assets:
            return
    return dict(unit=m[2], current=cells[0], assets=cells[1], due=cells[2], debt=cells[3], equity=cells[4])


def passage(pages, year):
    """One issuer, contiguous pages, exact period order and both balance identities."""
    if type(year) is not int or not pages:
        return
    match = []
    for i, page in enumerate(pages):
        for anchor in re.finditer(r"(?m)^[ \t]*(?:1[、.．]\s*)?(合并资产负债表)[ \t]*$", page["text"]):
            match.append((i, anchor))
    if len(match) != 1:
        return
    i, anchor = match[0]
    n = pages[i]["page"]
    if type(n) is not int or n < 1:
        return
    title = pages[i]["text"].splitlines()[0].strip()
    body = pages[i]["text"][anchor.start(1) :]
    for j, p in enumerate(pages[i : i + 5]):
        if p["page"] != n + j:
            return
        if j:
            pt = p["text"].splitlines()
            if len(pt) < 3 or pt[0].strip() != title or pt[1].strip() != str(n + j):
                return
            body += "\n" + "\n".join(pt[2:])
        if re.search(r"(?m)^\s*负债和所有者权益总计\s", body):
            break
    else:
        return
    header = re.match(_balance_header(year), body)
    if (
        not header
        or header["issuer"] not in pages[0]["text"][:1200]
        or not re.fullmatch(rf"{re.escape(header['issuer'])} *{year} *年年度报告全文", title)
    ):
        return
    statement = re.split(
        r"单位\s*[：:]|调整后|调整前|追溯|重述|(?:母公司|合并)(?:资产负债表|利润表|现金流量表)",
        body[header.end() :],
        maxsplit=1,
    )[0]
    rows = [header[0]]
    previous = -1
    for label in _TOTALS:
        matches = list(re.finditer(rf"(?m)^[ \t]*{label}[ \t]+{_NUMBER}[ \t]+{_NUMBER}[ \t]*$", statement))
        if len(matches) != 1 or matches[0].start() <= previous:
            return
        rows.append(matches[0][0])
        previous = matches[0].start()
    text = _OMIT.join(" ".join(r.split()) for r in rows)
    if len(text) <= 550 and _sheet(normalize("NFKC", text), year):
        loc = f"{n}–{n + j}" if j else str(n)
        return n, f"第 {loc} 页（节选）", text


def _highlights(text, year):
    """Only a matched flow statement paired with these exact year-end balances qualifies."""
    h = re.match(
        rf"单位 *: *(?:人民币 *)?(?:百万元|千元|万元|亿元|元) *(?:项目 )?"
        rf"{year} *年末 {year - 1} *年末 *本年末比上年末增减(?: {year - 2} *年末)? *"
        rf"总资产{_PAIR} ([+-]?\d+(?:\.\d+)?%)(?: {_NUMBER})? "
        rf"归属于上市公司股东的净资产{_PAIR} ([+-]?\d+(?:\.\d+)?%)(?: {_NUMBER})? "
        rf"(?:项目 )?{year} *年 {year - 1} *年 *本年比上年增减",
        _compact(text),
    )
    if not h:
        return {}
    result = {}
    for label, offset in (("assets", 1), ("equity", 4)):
        end, start = map(_num, (h[offset], h[offset + 1]))
        if min(start, end) <= 0 or not _percent(end / start - 1, h[offset + 2])[1]:
            return {}
        result[label] = end, start
    return result


def _cash(text, year):
    rows = list(_cash_rows("S1", year, text))
    if len(rows) != 3 or not all(x["verified"] for x in rows):
        return
    values = re.search(
        rf"经营活动现金流入小计{_PAIR} 〔中间行省略〕 经营活动现金流出小计{_PAIR} "
        rf"经营活动产生的现金流量净额 (-?{_NUMBER}) (-?{_NUMBER})$",
        text,
    )
    if values:
        a, b, c, d, e, f = map(_num, values.groups())
        return dict(unit=_UNIT.search(text)[1], incoming=(a, b), outgoing=(c, d), cash=(e, f))


def _read(source, allowed, years):
    try:
        pub = date.fromisoformat(source["published_at"])
    except (TypeError, ValueError):
        return
    year = pub.year - 1
    title = normalize("NFKC", source["title"])
    issuer = title.split(" ")[0]
    period = _REPORT.fullmatch(title)
    if (
        issuer not in allowed
        or years
        and year not in years
        or not period
        or int(period[1]) != year
        or "(" in title
        or source["publisher"] != "巨潮资讯网"
        or pub > date.today()
        or not original_url(source["url"])
        or not source["url"].startswith(f"https://static.cninfo.com.cn/finalpage/{pub}/")
    ):
        return
    text = normalize("NFKC", source["text"])
    if re.search("季度|半年|调整前|调整后|追溯|重述|美元|港元|母公司报表|分部", text):
        return
    annual = list(_filing(source, pub))
    if annual:
        if any(not r["consistent"] for r in annual):
            return issuer, year, pub, None
        data = {"unit": annual[0]["unit"], **_highlights(text, year)}
        for r in annual:
            if r["metric"] == "营业总收入":
                continue
            data[_MEASURES[r["metric"]][0]] = _num(r["amount"]), _num(r["prior"])
        return issuer, year, pub, data
    span = _SPAN.fullmatch(source["location"])
    if not span or title.endswith("摘要"):
        return
    pages = int(span[2] or span[1]) - int(span[1])
    if 0 <= pages <= 4 and text.startswith("合并资产负债表") and "流动负债合计" in text:
        header = re.match(_balance_header(year), text)
        if not header or issuer not in header["issuer"]:
            return
        return issuer, year, pub, _sheet(text, year)
    if 0 <= pages <= 1 and text.startswith("合并现金流量表") and "经营活动现金流出小计" in text:
        return issuer, year, pub, _cash(text, year)


def _amount(x):
    return _rounded(x, 6).rstrip("0").rstrip(".")


def _calculate(name, year, records, visible, gaps):
    rows = []
    if any(r[2] is None for r in records) or len({(pub, part["unit"]) for _, pub, part in records}) != 1:
        gaps.append(f"{name} {year} 年的报表单位、版本或勾稽未通过核对，暂缓联算。")
        return rows, {}
    unit = records[0][2]["unit"]
    all_cells = {}
    cells = {}
    sources = {}
    for sid, _, part in records:
        for label, values in part.items():
            if label == "unit":
                continue
            if label in all_cells and values != all_cells[label]:
                gaps.append(f"{name} {year} 年同一科目出现不同金额，需核实更正说明。")
                return rows, {}
            all_cells[label] = values
            if visible is None or sid in visible:
                cells[label] = values
                sources.setdefault(label, sid)

    def add(kind, title, text, method, boundary, keys):
        # Cite a single original when it contains all required inputs.
        ids = list(dict.fromkeys(sources[x] for x in keys))
        for sid, _, part in records:
            if (visible is None or sid in visible) and all(key in part for key in keys):
                ids = [sid]
                break
        rows.append(
            dict(
                kind=kind,
                title=title,
                text=f"{name} {year} 年{text}",
                method=method,
                boundary=boundary,
                ids=ids,
            )
        )

    def pair(key):
        return "/".join(_amount(x) for x in cells[key])

    def ratio(kind, title, top, bottom, label, boundary, percent=True):
        if not {top, bottom} <= cells.keys() or min(cells[bottom]) <= 0:
            return
        a, b = [x / y * (100 if percent else 1) for x, y in zip(cells[top], cells[bottom])]
        suffix = "%" if percent else "倍"
        add(
            kind,
            title,
            f"{title} {_rounded(a)}{suffix}，上年 {_rounded(b)}{suffix}。",
            f"{label}。本期/上期（{unit}）分子 {pair(top)}，分母 {pair(bottom)}。",
            boundary,
            [top, bottom],
        )

    ratio(
        "margin",
        "归母净利率",
        "profit",
        "revenue",
        "归母净利润÷营业收入×100%",
        "净利率变化不能单独归因于定价或成本。",
    )
    ratio(
        "profit_quality",
        "扣非归母净利润占比",
        "other",
        "profit",
        "扣非归母净利润÷归母净利润×100%",
        "两种利润的差额需结合非经常性损益明细解释。",
    )
    ratio(
        "cash_conversion",
        "经营现金净额与归母净利润之比",
        "cash",
        "profit",
        "经营活动现金流量净额÷归母净利润",
        "合并现金流与归母净利润的归属范围不同。应结合收付款时点判断。",
        False,
    )
    if "cash" in cells and cells["cash"][1] > 0:
        x, y = cells["cash"]
        delta = x / y - 1
        rate = ("增长 " if delta > 0 else "下降 ") + _rounded(abs(delta) * 100) + "%" if delta else "持平"
        add(
            "cash_growth",
            "经营现金流变化",
            f"经营现金流净额较上年{rate}。",
            f"（{_amount(x)}÷{_amount(y)}−1）×100%，原值单位为{unit}。",
            "需要区分流入改善和流出减少。",
            ["cash"],
        )
    if {"incoming", "outgoing", "cash"} <= cells.keys():
        inc, out, net = [cells[k][0] - cells[k][1] for k in ("incoming", "outgoing", "cash")]
        add(
            "cash_bridge",
            "经营现金流拆解",
            f"经营流入变动 {_amount(inc)}{unit}，流出变动 {_amount(out)}{unit}，净额变动 {_amount(net)}{unit}。",
            f"逐年核对流入减流出。流入变动（{_amount(inc)}）减流出变动（{_amount(out)}）等于净额变动。",
            "流出下降可抬高现金净额，仍需核查应付款及采购节奏。",
            ["incoming", "outgoing", "cash"],
        )
    elif cells:
        gaps.append(f"{name} {year} 年需补两期合并经营现金流入及流出小计，才能拆解净额变动。")
    ratio(
        "liquidity",
        "期末流动比率",
        "current",
        "due",
        "流动资产÷流动负债",
        "需核查存货变现、应收回款及短债到期结构。",
        False,
    )
    ratio(
        "debt_ratio",
        "期末资产负债率",
        "debt",
        "assets",
        "负债合计÷资产总计×100%",
        "负债合计包括经营性负债，利息负担需另查有息负债。",
    )
    if cells and ("due" not in cells or min(cells["due"]) <= 0):
        gaps.append(f"{name} {year} 年需核实合并流动资产、正的流动负债和负债合计，才能完整判断偿债压力。")
    if {"assets", "equity", "profit", "revenue"} <= cells.keys() and min(
        *cells["assets"], *cells["equity"], cells["revenue"][0]
    ) > 0:
        rev, net = cells["revenue"][0], cells["profit"][0]
        assets, equity = sum(cells["assets"]) / 2, sum(cells["equity"]) / 2
        add(
            "dupont",
            "杜邦分解（归母口径）",
            f"归母净利率 {_rounded(net / rev * 100)}% × 总资产周转率 {_rounded(rev / assets, 4)} 次 × 权益乘数 {_rounded(assets / equity, 4)} 倍，归母口径 ROE 约 {_rounded(net / equity * 100)}%。",
            f"原值单位为{unit}。归母净利润 {_amount(net)}，营业收入 {_amount(rev)}。按期末/期初取均值，总资产 {pair('assets')}，归母净资产 {pair('equity')}。按未舍入值相乘，再核对归母净利润÷平均归母净资产。",
            "两点均值未考虑年内增资及分红时点，不能替代披露的加权平均净资产收益率。",
            ["profit", "revenue", "assets", "equity"],
        )
    elif cells:
        gaps.append(f"{name} {year} 年杜邦分解需核实营业收入、归母净利润、期初及期末总资产和归母净资产。")
    if cells and ("profit" not in cells or min(cells["profit"]) <= 0):
        gaps.append(f"{name} {year} 年缺少两期正的归母净利润，暂不计算利润覆盖比率。")
    return rows, cells


def analyze(run, visible=None):
    target = normalize("NFKC", run.get("joint", {}).get("target", "")).strip()
    scope = run.get("study", {}).get("scope", {})
    out = dict(rows=[], gaps=[])
    if not target or scope.get("kind") in ("industry", "materials"):
        return out
    years = {int(y) for y in re.findall(r"(?<!\d)(20\d\d)(?!\d)", target)}
    subjects = target.split(" vs ")
    names = [re.split(r"\s|\(|(?=20\d\d年)", s.strip())[0] for s in subjects]
    counts = Counter(
        s["id"] for s in run.get("sources", []) if isinstance(s, dict) and isinstance(s.get("id"), str)
    )
    groups = {}
    for s in run.get("sources", []):
        if not isinstance(s, dict):
            continue
        source = dict(s, text=s.get("text", s.get("excerpt")))
        if not _eligible(source, counts):
            continue
        allowed = names
        if "issuer_identity" in source:
            from joint_seat_sources import verified
            if not verified(source, target):
                continue
            # The alias belongs only to this checked document, never to a
            # second filing or to the entire study.
            allowed = [source["issuer_identity"]["issuer"]]
        if part := _read(source, allowed, years):
            name, year, pub, data = part
            groups.setdefault((name, year), []).append((s["id"], pub, data))
    by_year = {}
    for (issuer, year), records in sorted(groups.items(), reverse=True):
        rows, cells = _calculate(issuer, year, records, visible, out["gaps"])
        out["rows"].extend(rows)
        if row := next((r for r in rows if r["kind"] == "margin"), None):
            by_year.setdefault(year, {})[issuer] = (
                100 * cells["profit"][0] / cells["revenue"][0],
                row["ids"],
            )
    if len(names) == 2 and names[0] != names[1]:
        for year, table in by_year.items():
            if all(n in table for n in names):
                (a, ids), (b, others) = (table[n] for n in names)
                out["rows"].append(
                    dict(
                        kind="peer_margin",
                        title="两家企业盈利对照",
                        text=f"{year} 年归母净利率，{names[0]} {_rounded(a)}%，{names[1]} {_rounded(b)}%，前者减后者 {_rounded(a - b)} 个百分点。",
                        method="各自的归母净利润÷营业收入，先按原值计算再相减。",
                        boundary="业务结构可能不同，不能当作行业均值。",
                        ids=ids + others,
                    )
                )
        if not any(r["kind"] == "peer_margin" for r in out["rows"]):
            out["gaps"].append("需两家企业同年度的归母净利润和正的营业收入，暂缓同口径对标。")
    if not groups and re.search("财务|利润|现金流|负债|杜邦|ROE|偿债", run.get("question", ""), re.I):
        out["gaps"].append("尚缺目标企业同一报告期的年报主要会计数据和合并报表，暂不以摘要线索代算。")
    return out
