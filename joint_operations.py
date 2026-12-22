"""Day 35. Recompute operational drivers using only the visible annual disclosures.

Raw pages remain the evidence. Never infer units from an adjacent table, infer
sales from output, or combine monetary sales, physical units and sector totals.
"""

from collections import Counter, defaultdict
from datetime import date
import re
from unicodedata import normalize

from joint_checks import _NUMBER as N, _YOY
from joint_cross import _eligible, _filing, _UNITS, comparisons
from joint_factcheck import _num, _percent, _rounded, _source
from joint_supplement import depth_rows

_U = r"单位 *: *(?:人民币 *)?(百万元|千元|万元|亿元|元)"
_P = r"[+-]?[0-9]{1,5}(?:\.[0-9]{1,4})?%"
_PART = r"[\u3400-\u9fffA-Za-z]{1,24}"
_OMIT = " 〔中间行省略〕 "
_GROUP = {
    "分产品": "product_mix",
    "分销售模式": "channel_mix",
    "分地区": "region_mix",
    "分行业": "business_mix",
}
_MIX = re.compile(rf"({_PART}) ({N}) ({_P}) ({N}) ({_P}) ({_P})")
_MARGIN = re.compile(rf"({_PART}) ({N}) ({N}) ({_P}) {_P} {_P} {_P}")
_VOLUME = r"/?(?:亿|万|千)?(?:台/套|平方米|吨|台|件|套|个|辆|只|部|扇|米|片|箱|支|瓶)"
_VOLUME_ROW = re.compile(
    rf"({_PART}) 销售量 ({_VOLUME}) ({N}) ({N}) ({_P}) 生产量 \2 ({N}) ({N}) ({_P}) 库存量 \2 ({N}) ({N}) ({_P})"
)
_COST = rf"一、营业总收入 ({N}) ({N}) 其中:营业收入 \2 \3 利息收入 已赚保费 手续费及佣金收入 二、营业总成本 {N} {N} 其中:营业成本 ({N}) ({N})"
_CAP = re.compile(
    rf"项目 产能 在建产能 产能利用率 产量 ({_PART})\(({_VOLUME}|(?:k|M|G|T)Wh|(?:k|M|G|T)W)\) ({N}) ({N}) ({_P}) ({N})"
)


def _headers(year):
    return {
        "mix": re.compile(
            _U
            + rf" (?:项目 )?{year} *年 {year - 1} *年 同比增减 金额 占营业收入比重 金额 占营业收入比重 营业收入合计 ({N}) 100(?:\.0+)?% ({N}) 100(?:\.0+)?% ({_P})"
        ),
        "margin": re.compile(
            _U
            + r" (?:项目 )?营业收入 营业成本 毛利率 营业收入比上年同期增减 营业成本比上年同期增减 毛利率比上年同期增减"
        ),
        "quantity": re.compile(rf"行业分类 项目 单位 {year} *年 {year - 1} *年 同比增减"),
        "cost": re.compile(r"合并利润表 " + _U + rf" 项目 {year} *年度 {year - 1} *年度 " + _COST),
    }


def _flat(text):
    return " ".join(normalize("NFKC", text).split())


def _table(raw, year):
    """Full-match two explicit periods, headings, metric names and all supplied rows."""
    text = _flat(raw)
    if re.search(r"调整前|调整后|重述|季度|半年|母公司利润表", text):
        return
    if cap := _CAP.fullmatch(text):
        product, unit, maximum, work, rate, output = cap.groups()
        maximum, work, output = map(_num, (maximum, work, output))
        if maximum > 0 and _percent(output / maximum, rate)[1]:
            return "capacity", (product, unit, maximum, work, rate, output)
        return
    for kind, header in _headers(year).items():
        if not (head := header.match(text)):
            continue
        if kind == "cost":
            if head.end() != len(text):
                return
            _, new, old, cost, base = head.groups()
            scale = _UNITS[head[1]]
            if min(_num(new), _num(old)) > 0:
                return kind, tuple(_num(v) * scale for v in (new, old, cost, base))
            return
        rest = text[head.end() :]
        if kind == "quantity":
            group = "quantity"
            pattern = _VOLUME_ROW
        else:
            if not rest.startswith(_OMIT):
                return
            group, _, rest = rest[len(_OMIT) :].partition(" ")
            if group not in _GROUP or kind == "margin" and group != "分销售模式":
                return
            rest = " " + rest
            pattern = _MIX if kind == "mix" else _MARGIN
        values = {}
        while rest.startswith(" ") and (m := pattern.match(rest, 1)):
            label = m[1]
            if label in values or label.startswith(("其中", "小计")) or len(values) >= 12:
                return
            if kind == "quantity":
                _, unit, sales, base, growth, production, prior, prod_rate, stock, last, inv_rate = m.groups()
                for a, b, r in (
                    (sales, base, growth),
                    (production, prior, prod_rate),
                    (stock, last, inv_rate),
                ):
                    if _num(b) <= 0 or not _percent(_num(a) / _num(b) - 1, r)[1]:
                        return
                if _num(sales) <= 0:
                    return
                values[label] = (unit, _num(sales), _num(base), _num(stock), _num(last))
            elif kind == "margin":
                _, revenue, cost, printed = m.groups()
                if not _num(revenue) > 0 or not _percent(1 - _num(cost) / _num(revenue), printed)[1]:
                    return
                values[label] = (_num(revenue) * _UNITS[head[1]], _num(cost) * _UNITS[head[1]])
            else:
                _, sales, share, base, old, rate = m.groups()
                if min(_num(head[2]), _num(head[3]), _num(base)) <= 0 or not all(
                    (
                        _percent(_num(sales) / _num(head[2]), share)[1],
                        _percent(_num(base) / _num(head[3]), old)[1],
                        _percent(_num(sales) / _num(base) - 1, rate)[1],
                    )
                ):
                    return
                values[label] = (_num(sales) * _UNITS[head[1]], _num(base) * _UNITS[head[1]])
            rest = rest[m.end() :]
        if rest or not values:
            return
        if kind == "mix":
            if not _percent(_num(head[2]) / _num(head[3]) - 1, head[4])[1] or any(
                sum(v[i] for v in values.values()) != _num(head[2 + i]) * _UNITS[head[1]] for i in (0, 1)
            ):
                return
            return _GROUP[group], values
        return kind, values


def passage(pages, year, focus=""):
    """Select one complete, typed extract. Never guess a missing amount, page or label."""
    if type(year) is not int or not 2000 <= year <= date.today().year:
        return
    kind, group = "mix", "分产品"
    if re.search("渠道毛利|销售模式毛利", focus):
        kind, group = "margin", "分销售模式"
    elif re.search("渠道|销售模式|经销|直销", focus):
        group = "分销售模式"
    elif re.search("销量|量价|产销|库销|实物", focus):
        kind = "quantity"
    elif re.search("营业成本|成本|毛利", focus):
        kind = "cost"
    elif re.search("地区|区域|内销|外销", focus):
        group = "分地区"
    elif "分行业" in focus:
        group = "分行业"
    header = _headers(year)[kind]
    pattern = {"mix": _MIX, "quantity": _VOLUME_ROW, "margin": _MARGIN}.get(kind)
    found = []
    for i, page in enumerate(pages):
        key = {"mix": "营业收入合计", "margin": "毛利率", "quantity": "行业分类", "cost": "合并利润表"}[kind]
        if key not in page["text"]:
            continue
        n = page["page"]
        text = _flat(page["text"])
        boundary = len(text)
        if i + 1 < len(pages) and pages[i + 1]["page"] == n + 1:
            next_text = _flat(pages[i + 1]["text"])
            heading = re.match(rf"(.{{2,60}}股份有限公司 {year} *年年度报告全文) {n + 1} ", next_text)
            if heading and text.startswith(heading[1] + " " + str(n) + " "):
                text += " " + next_text[heading.end() :]
        for h in header.finditer(text):
            if h.start() >= boundary:
                continue
            if kind == "cost":
                pos = h.end()
                if pos < len(text) and text[pos] != " ":
                    continue
                candidate = h[0]
            else:
                start = h.end()
                if kind != "quantity":
                    start = text.find(" " + group + " ", h.end(), h.end() + 1550)
                    if start < 0 or re.search(
                        "单位 *:|调整|重述|季度|营业收入合计|毛利率|同比增减|年度报告", text[h.end() : start]
                    ):
                        continue
                    start += len(group) + 1
                pos = start
                while text[pos : pos + 1] == " " and (m := pattern.match(text, pos + 1)):
                    pos = m.end()
                if pos == start or pos < len(text) and text[pos] != " ":
                    continue
                if (
                    kind == "quantity"
                    and text[pos:]
                    and not re.match(r" (?:相关数据|\(\d+\)|注[: ]|说明[: ])", text[pos:])
                ):
                    continue
                candidate = h[0] + (_OMIT + group if kind != "quantity" else "") + text[start:pos]
            if len(candidate) <= 550 and _table(candidate, year):
                place = f"{n}–{n + 1}" if pos > boundary else str(n)
                found.append((n, f"第 {place} 页（节选）", candidate))
    return found[0] if len(found) == 1 else None


def _value(n):
    for scale, unit in [(10**8, "亿元"), (10**4, "万元"), (1, "元")]:
        if abs(n) >= scale or scale == 1:
            return _rounded(n / scale) + unit


def _signed(n):
    return ("+" if n > 0 else "") + _rounded(n)


def _output(kind, title, text, method, boundary, *ids):
    return dict(
        kind=kind, title=title, text=text, method=method, boundary=boundary, ids=list(dict.fromkeys(ids))
    )


def _totals(values):
    return tuple(sum(row[i] for row in values.values()) for i in (0, 1))


def _mix(year, kind, values, sid):
    now, prior = _totals(values)
    title = {"product_mix": "产品", "channel_mix": "渠道", "business_mix": "业务", "region_mix": "地区"}[kind]
    drivers = sorted(values, key=lambda name: abs(values[name][0] - values[name][1]), reverse=True)
    headline = drivers[0]
    n, b = values[headline]
    changes = "、".join(f"{k} {_signed((values[k][0] - values[k][1]) * 100 / prior)}" for k in drivers[:4])
    return _output(
        kind,
        title + "收入贡献",
        f"{year} 年营收同比{_signed((now - prior) * 100 / prior)}%。按影响绝对值排序，{title}贡献（百分点）为{changes}。"
        f"{headline}收入占比从{_rounded(b * 100 / prior)}%变至{_rounded(n * 100 / now)}%。",
        "各项贡献＝（本期收入－上期收入）÷上期公司总营收×100。"
        + f"{headline}收入变化{_value(n - b)}，上期总营收{_value(prior)}。",
        "两期分项已分别核对至营收合计。分项四舍五入后可能有尾差，各拆分维度不可相加。"
        + ("只列影响最大的四项。" if len(values) > 4 else ""),
        sid,
    )


def _stock(year, balance, revenue, costs):
    data, sid = balance
    for key, kind in [("应收账款", "receivables"), ("存货", "inventory")]:
        curr, prev = data[key]
        message = f"{year} 年{key}期末{_value(curr)}，较期初变动{_value(curr - prev)}。"
        method = "期末余额减期初余额。"
        boundary = "时点余额变化不能直接证明周转加快或放慢。"
        ids = [sid]
        base = revenue if key == "应收账款" else costs
        if base and base[0][0] > 0:
            label = "营业收入" if key == "应收账款" else "营业成本"
            duration = (curr + prev) * 365 / (2 * base[0][0])
            message += f"按两期均值估算占用{_rounded(duration)}天。"
            method += f"（期初{_value(prev)}＋期末{_value(curr)}）÷2÷全年{label}{_value(base[0][0])}×365。依原值计算。"
            if key == "应收账款":
                boundary += "以营收近似赊销额，非实际账期。"
            ids.append(base[1])
        if revenue:
            (n, p), rid = revenue
            message += f"期末余额占全年收入{_rounded(curr * 100 / n)}%。"
            ids.append(rid)
        yield _output(kind, key + "占用", message, method, boundary, *ids)


def _volume(year, quantity, mixes):
    items, sid = quantity
    key = max(items, key=lambda k: items[k][3] / items[k][1])
    unit, q, b, stock, last = items[key]
    yield _output(
        "sales_volume",
        "实物销量与库存",
        f"{year} 年{key}销量同比{_signed((q / b - 1) * 100)}%，期末库存与全年销量之比由{_rounded(last * 100 / b)}%变至{_rounded(stock * 100 / q)}%。",
        f"按表内同单位（{unit}）计算，期末库存÷当年销量×100。列示当期比值最高的一项。",
        "核对渠道库存、退货和在途订单后再定排产。期末库存与全年销量之比不能替代平均库存周转率。",
        sid,
    )
    for label, (unit, q, b, _, _) in items.items():
        if label in ("合计", "其他", "其他业务"):
            continue
        options = [
            (tbl[k], rid)
            for tbl, rid in mixes
            for k in dict.fromkeys((label, label.removesuffix("产品")))
            if k in tbl
        ]
        if not options or len({pair for pair, _ in options}) != 1:
            continue
        (r, old), rid = options[0]
        delta_volume = (q - b) * old / b
        delta_mix = q * (r / q - old / b)
        yield _output(
            "price_volume",
            "量价与结构影响",
            f"{year} 年{label}收入变动{_value(r - old)}，按上年均价计的销量影响{_value(delta_volume)}，隐含均价与结构影响{_value(delta_mix)}。",
            f"销量影响＝（{_rounded(q)}－{_rounded(b)}）×上年收入{_value(old)}÷上年销量。销量单位为{unit}。余额归入均价与结构。金额用未舍入值计算，展示可能有尾差。",
            "仅按同名品类估算，产品组合、合并范围和配套服务也会改变单位收入，不能直接解释为提价或降价。",
            rid,
            sid,
        )


def _sector(entries, target):
    series = defaultdict(dict)
    scope = re.sub(r"^(?:全国|中国|国内)", "", target)
    for yr, sid, text in entries:
        for name, amt, unit, direction, rate in _YOY.findall(text):
            topic = name.removeprefix("全国").removeprefix("规模以上工业")
            base = re.sub(r"(产量|销量|业务量|业务收入)$", "", topic)
            if not base or not re.match(
                re.escape(base) + r"(?:行业|产业|市场|产量|销量|业务量|业务收入|\s|20\d\d年|$)", scope
            ):
                continue
            change = _num(rate) * (-1 if direction == "下降" else 1)
            series[name, unit][yr, amt, change] = sid
    years = re.findall(r"(?<!\d)(20\d\d)\s*年", target)
    for (name, unit), group in series.items():
        latest = max(map(int, years)) if years else max(y for y, _, _ in group)
        observations = [
            (y, _num(v), change, sid) for (y, v, change), sid in group.items() if latest - 1 <= y <= latest
        ]
        if len(observations) != 2 or len({x[0] for x in observations}) != 2:
            continue
        (_, base, b, old), (_, amount, a, new) = sorted(observations)
        if base <= 0:
            continue
        yield _output(
            "industry_trend",
            "行业增速与排产",
            f"{latest} 年{name}{_rounded(amount)}{unit}，官方同比{_signed(a)}%，上年同比{_signed(b)}%，增速变化{_signed(a - b)}个百分点。",
            f"增速变化＝本年官方同比减上年官方同比。两期公布原值之比减一为{_signed((amount / base - 1) * 100)}%，基数可能不同。",
            "产量和行业业务量均不能替代企业订单。应按在手订单、渠道库存和利用率调整排产，避免直接外推市场需求。",
            new,
            old,
        )


def _power(target, eligible, allowed):
    """Use only an NBS denominator from the exact same annual capacity paragraph."""
    from industry_sources import capacity_rows

    scope = re.fullmatch(
        r"(?:全国|国内|中国)?(风电|风力发电|太阳能发电|太阳能|光伏发电|光伏)(?:行业|产业|市场)?"
        r"(?:装机(?:容量|规模)?)?(?: *(20\d\d) *年)?",
        target,
    )
    if not scope:
        return
    metric = ("风电" if scope[1] in ("风电", "风力发电") else "太阳能发电") + "装机容量"
    by_year = defaultdict(list)
    for s in eligible:
        if s["publisher"] != "国家统计局":
            continue
        table = {r["metric"]: r for r in capacity_rows(s)}
        if metric not in table or "全国发电装机容量" not in table:
            continue
        row = table[metric]
        base = table["全国发电装机容量"]["amount"]
        if not 0 < _num(row["amount"]) <= _num(base):
            continue
        by_year[row["year"]].append((row["amount"], base, s["id"]))
    if not by_year:
        return
    year = int(scope[2]) if scope[2] else max(by_year)
    if len(by_year[year]) != 1 or by_year[year][0][2] not in allowed:
        return
    n, total, sid = by_year[year][0]
    share = _num(n) / _num(total)
    text = f"{year} 年末全国{metric}{n}万千瓦，占全国发电装机容量的{_rounded(share * 100)}%。"
    method = f"按同一统计公报的年末存量计算，{n}÷{total}×100%。"
    ids = [sid]
    if len(by_year[year - 1]) == 1 and by_year[year - 1][0][2] in allowed:
        old, prior, prev = by_year[year - 1][0]
        change = (share - _num(old) / _num(prior)) * 100
        text += f"占比较上年末变化{_signed(change)}个百分点。"
        method += f"上年末占比为{old}÷{prior}×100%，按未舍入值作差。"
        ids.append(prev)
    return _output(
        "capacity_share",
        "全国年末装机结构",
        text,
        method,
        "年末装机是存量，不能代替新增装机、发电量或企业订单。注明并网的分项不与未注明的分项混算。",
        *ids,
    )


def analyze(run, visible=None):
    """Calculate fresh rows, never from model opinions or previous-session totals."""
    out = {"rows": [], "gaps": []}
    rows, gaps = out["rows"], out["gaps"]
    target = normalize("NFKC", run.get("joint", {}).get("target", "")).strip()
    if not target or len(target) > 200:
        return out
    sources = run.get("sources", [])
    counts = Counter(s["id"] for s in sources if isinstance(s, dict) and isinstance(s.get("id"), str))
    allowed = set(visible) if visible is not None else set(counts)
    tables = defaultdict(list)
    entries = []
    usable = []
    for source in sources:
        if not isinstance(source, dict):
            continue
        s = dict(source, text=source.get("text", source.get("excerpt")))
        if not _eligible(s, counts):
            continue
        # Hidden rows may veto conflicting totals but can never supply an operand.
        usable.append(s)
        if s["id"] not in allowed:
            continue
        data = _source(s, target)
        if not data:
            continue
        kind, year, text = data
        pub = date.fromisoformat(s["published_at"])
        if pub > date.today() or pub.isoformat() != s["published_at"]:
            continue
        sid = s["id"]
        if kind == "industry":
            entries.append((year, sid, text))
            continue
        if "(" in normalize("NFKC", s["title"]):
            continue
        key = (year, s["title"].split()[0], pub)
        if item := _table(text, year):
            tables[key].append((*item, sid))
        for r in _filing(s, pub):
            if r["metric"] == "营业收入" and r["consistent"]:
                tables[key].append(
                    ("revenue", tuple(_num(r[k]) * _UNITS[r["unit"]] for k in ("amount", "prior")), sid)
                )
        if kind == "composition" and (sheets := depth_rows(text, year)) and "存货" in sheets:
            balance = {k: (_num(n) * _UNITS[u], _num(p) * _UNITS[u]) for k, (n, p, u) in sheets.items()}
            tables[key].append(("balance", balance, sid))
    if any(p["label"].endswith("数据冲突") for p in comparisons(usable)):
        gaps.append("原文间数据冲突，先复核披露版本和统计范围。")
        return out
    if not tables and (power := _power(target, usable, allowed)):
        rows.append(power)
        gaps.append("排产还需要项目开工进度、实际利用小时和企业在手订单。")
        return out
    if entries and not tables:
        rows.extend(_sector(entries, target))
        gaps.append("需结合企业在手订单、渠道库存、实际销量与在产产能核对行业影响。")
        return out
    if not tables:
        gaps.append("经营拆解需要两期同口径的分项营收与销量、成本或库存原表。")
        return out
    if len(tables) > 1:
        gaps.append("存在多个主体、期间、披露版本或原值冲突，暂停经营拆解。")
        return out
    (year, _, _), items = next(iter(tables.items()))
    selected = {}
    contested = set()
    for kind, value, sid in items:
        if kind in selected and value != selected[kind][0]:
            contested.add(kind)
        else:
            selected.setdefault(kind, (value, sid))
    if contested:
        gaps.append("同一指标存在不同原值，需核对后再拆解。")
        return out
    mixes = [(k, selected[k]) for k in _GROUP.values() if k in selected]
    totals = [(_totals(v), sid) for _, (v, sid) in mixes]
    if cost := selected.get("cost"):
        totals.append((cost[0][:2], cost[1]))
    if "revenue" in selected:
        totals.append(selected["revenue"])
    if len({v for v, _ in totals}) > 1 or any(min(v) <= 0 for v, _ in totals):
        gaps.append("分项加总与年度营收不符或分母不为正，暂停经营拆解。")
        return out
    for key, (values, sid) in mixes:
        rows.append(_mix(year, key, values, sid))
    if not mixes:
        gaps.append("缺少可与两期营收合计核对的产品、渠道或地区分项。")
    elif re.search("产品|品类", run.get("question", "")) and "product_mix" not in selected:
        gaps.append("产品贡献尚缺可核对的两期分产品原表，请逐项复核金额、占比及变动率。")
    if cost:
        (n, p, c, b), sid = cost
        rows.append(
            _output(
                "cost",
                "营业成本率",
                f"{year} 年营业成本率由{_rounded(b * 100 / p)}%变至{_rounded(c * 100 / n)}%，按未舍入值计算变化{_signed((c / n - b / p) * 100)}个百分点。",
                "各期营业成本÷营业收入×100，再计算两期差额。",
                "尚需材料采购价、产品组合与固定成本分摊，不能直接归因于生产效率。",
                sid,
            )
        )
    if "balance" in selected:
        rows.extend(
            _stock(
                year,
                selected["balance"],
                totals[-1] if totals else None,
                (cost[0][2:], cost[1]) if cost else None,
            )
        )
        if not cost or cost[0][2] <= 0:
            gaps.append("缺少正值营业成本，不能用收入替代成本计算存货周转天数。")
    if "margin" in selected:
        margin, sid = selected["margin"]
        if "channel_mix" in selected and any(
            value[0] != selected["channel_mix"][0].get(k, (None,))[0] for k, value in margin.items()
        ):
            gaps.append("销售模式分项收入口径不一致，暂停渠道毛利比较。")
        else:
            rates = {k: (1 - c / n) * 100 for k, (n, c) in margin.items()}
            rows.append(
                _output(
                    "channel_margin",
                    "渠道毛利效率",
                    f"{year} 年已列渠道毛利率为"
                    + "、".join(f"{k} {_rounded(v)}%" for k, v in rates.items())
                    + "。",
                    "各渠道（营业收入－营业成本）÷营业收入×100，分别核对原表毛利率。",
                    "另核履约、渠道费用与获客成本，不能据此认定单店效率和净利润。",
                    sid,
                )
            )
    if "quantity" in selected:
        rows.extend(
            _volume(year, selected["quantity"], [v for k, v in mixes if k in ("product_mix", "business_mix")])
        )
    if not any(row["kind"] == "price_volume" for row in rows):
        gaps.append("量价分析还需同口径品类收入和两期实物销量，不能使用销售金额代替销量。")
    if "capacity" in selected:
        (product, unit, maximum, work, rate, output), sid = selected["capacity"]
        rows.append(
            _output(
                "capacity",
                "产能利用",
                f"{year} 年{product}利用率{rate}，在建规模相当于现有产能的{_rounded(work * 100 / maximum)}%。",
                f"产量÷产能核对利用率，在建产能÷现有产能×100。原表单位为{unit}。",
                "在建产能不计入已投产产能，投产前还须核对订单覆盖和达产时间。",
                sid,
            )
        )
    elif re.search("产能|扩产|扩张|排产", run.get("question", "")):
        gaps.append("缺少同一产品的产能和产量，扩产前须核对产能利用率及在手订单。")
    return out
