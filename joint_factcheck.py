"""Re-read attributed primary excerpts for the panel, without model or prior check output.

The table calculations use integer ratios rounded at the precision of the
printed value. A verified quotation confirms what the filing says, not the
truth of a causal explanation or of third-party figures quoted by the issuer.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date
from fractions import Fraction
import re
from unicodedata import normalize

from joint_checks import _BASE, _NUMBER, _PARTIAL, _REPORT, _ROW, _UNIT, _YOY, dated_industrial_row
from official_transport import original_url


_PCT = r"[+-]?[0-9]{1,5}(?:\.[0-9]{1,3})?%"
_GEO = r"(?:境外|海外|国外)"
_SCALES = {"元": 100_000_000, "千元": 100_000, "万元": 10_000, "百万元": 100, "亿元": 1}
_MEASURES = {
    "营业收入": ("revenue", "营业收入"),
    "营业总收入": ("revenue", "营业总收入"),
    "归属于上市公司股东的净利润": ("profit", "归母净利润"),
    "归属于上市公司股东的扣除非经常性损益的净利润": ("other", "扣非归母净利润"),
    "经营活动产生的现金流量净额": ("cash", "经营活动现金流量净额"),
}


def _num(value):
    return Fraction(value.replace(",", ""))


def _rounded(value, places=2):
    """Round half away from zero; avoid the current thread's decimal context."""
    scale = 10**places
    integer, remainder = divmod(abs(value.numerator) * scale, value.denominator)
    integer += 2 * remainder >= value.denominator
    whole, fraction = divmod(integer, scale)
    sign = "-" if value < 0 and integer else ""
    suffix = f".{fraction:0{places}d}" if places else ""
    return f"{sign}{whole}{suffix}"


def _percent(ratio, printed):
    printed = printed.removesuffix("%")
    value = _rounded(ratio * 100, len(printed.partition(".")[2]))
    return value + "%", _num(value) == _num(printed)


def _amount(value, unit):
    scale = _SCALES[unit]
    if abs(_num(value)) >= scale:
        return _rounded(_num(value) / scale) + "亿元"
    return value + unit


def _row(kind, sid, text, method, verified=True, percent=None):
    fact = dict(kind=kind, ids=[sid], text=text, method=method, verified=verified)
    if percent is not None:
        fact["percent"] = percent.removesuffix("%")
    return fact


def _source(record, target):
    """An excerpt under a unique citation and a year-matched document, never a search hit."""
    if (
        record.get("original_read") is not True
        or record.get("joint_upload")
        or record.get("kind") not in ("原文摘录", "PDF", "网页")
        or not original_url(record.get("url"))
    ):
        return
    title, url, page = record.get("title"), record["url"], record.get("location")
    body = record.get("excerpt", record.get("text"))
    if (
        not all(isinstance(s, str) and 0 < len(s) <= 550 for s in (body, title, page))
        or record.get("text", body) != body
    ):
        return
    if "content_hash" in record:
        from joint_engine import digest

        if digest([url, body]) != record["content_hash"]:
            return
    try:
        pub = date.fromisoformat(record.get("published_at") or record.get("published"))
    except (TypeError, ValueError):
        return
    year = pub.year - 1
    text = " ".join(normalize("NFKC", body).split())
    name = normalize("NFKC", title)
    if record.get("publisher") == "巨潮资讯网" and url.startswith(
        f"https://static.cninfo.com.cn/finalpage/{pub.isoformat()}/"
    ):
        period = _REPORT.fullmatch(name)
        if not period or int(period[1]) != year:
            return
        years = re.findall(r"(?<!\d)(20\d\d)\s*年", target)
        issuer = name.split()[0]
        if years and str(year) not in years:
            return
        if 'issuer_identity' in record or 'directory_binding' in record:
            # Use the same directory and document binding as the seat that
            # selected this filing. Equal issuer text alone cannot verify a ticker.
            from joint_seat_sources import verified
            if not verified(record, target):
                return
        elif target and not re.match(re.escape(issuer) + r"(?=\s|\(|20\d\d年|$)", target):
            return
        span = re.fullmatch(r"第 *([1-9]\d{0,3})(?:–([1-9]\d{0,3}))? *页(（节选）)?", page)
        if not span or (span[2] and (not span[3] or int(span[2]) != int(span[1]) + 1)):
            return
        return ("composition" if span[3] else "filing", year, text)
    if (
        record.get("publisher") == "国家统计局"
        and page.startswith("网页")
        and url.startswith("https://www.stats.gov.cn/")
        and title.replace(" ", "") == f"中华人民共和国{year}年国民经济和社会发展统计公报"
    ):
        if table := dated_industrial_row(text, title, page, url, pub):
            return "industry", year, table
        if f"/t{pub:%Y%m%d}_" in url and not _PARTIAL.search(text + page):
            return "industry", year, text.replace(" ", "")


def _financials(sid, year, text):
    compact = re.sub(r"(?<=[\u3400-\u9fff]) +(?=[\u3400-\u9fff])", "", text)
    headers = list(
        re.finditer(rf"(?<!\d){year} *年 *{year - 1} *年 *本年比上年增减(?: *{year - 2} *年)?", compact)
    )
    unit = _UNIT.search(compact)
    if not unit or len(headers) != 1 or headers[0].start() < unit.end():
        return
    table = compact[headers[0].end() :]
    if re.match(r" *\d{4} *年", table):
        return
    rows = _ROW.findall(table)
    seen = Counter(name for name, *_ in rows)
    for name, now, old, printed in rows:
        if seen[name] != 1 or _num(old) <= 0:
            continue
        kind, label = _MEASURES[name]
        value, ok = _percent(_num(now) / _num(old) - 1, printed)
        yield _row(
            kind,
            sid,
            f"{year}年{label}{_amount(now, unit[1])}，同比复算{value}，披露{printed}%",
            f"{unit[1]}口径，({now}÷{old}−1)×100%",
            ok,
            value,
        )


def _regional(sid, year, text, mix):
    units = _UNIT.match(text)
    parts = re.split(" 分(?:地区|地域|区域) ", text)
    if not units or len(parts) != 2 or len(re.findall(_GEO, parts[1])) != 1:
        return
    header, rows = parts
    if mix:
        total = re.fullmatch(
            rf" (?:项目 )?{year} *年 {year - 1} *年 同比增减 金额 占营业收入比重 金额 占营业收入比重 "
            rf"营业收入合计 ({_NUMBER}) 100(?:\.0+)?% ({_NUMBER}) 100(?:\.0+)?% {_PCT} 〔中间行省略〕",
            header[units.end() :],
        )
        row = re.fullmatch(
            rf"(?:(?:境内|国内) {_NUMBER} {_PCT} {_NUMBER} {_PCT} {_PCT} )?"
            rf"({_GEO}) ({_NUMBER}) ({_PCT}) ({_NUMBER}) ({_PCT}) ({_PCT})",
            rows,
        )
        if not total or not row:
            return
        region, amount, printed, prior, previous, growth = row.groups()
        if not (0 < _num(amount) <= _num(total[1]) and 0 < _num(prior) <= _num(total[2])):
            return
        share, good = _percent(_num(amount) / _num(total[1]), printed)
        old, ok = _percent(_num(prior) / _num(total[2]), previous)
        change, match = _percent(_num(amount) / _num(prior) - 1, growth)
        yield _row(
            "overseas_share",
            sid,
            f"{year}年{region}收入{_amount(amount, units[1])}，占总营收{share}，上年{old}，收入同比{change}",
            f"{units[1]}口径，{amount}÷{total[1]}×100%，上年{prior}÷{total[2]}×100%。原表{printed}、{previous}、{growth}",
            good and ok and match,
            share,
        )
    else:
        if not re.match(
            r" (?:项目 )?营业收入 营业成本 毛利率 营业收入比上年同期增减 "
            r"营业成本比上年同期增减 毛利率比上年同期增减(?: |$)",
            header[units.end() :],
        ):
            return
        row = re.fullmatch(
            rf"(?:(?:境内|国内) {_NUMBER} {_NUMBER}"
            + (" " + _PCT) * 4
            + " )?"
            + rf"({_GEO}) ({_NUMBER}) ({_NUMBER}) ({_PCT})"
            + (" " + _PCT) * 3,
            rows,
        )
        if not row or _num(row[2]) <= 0:
            return
        rate, ok = _percent(1 - _num(row[3]) / _num(row[2]), row[4])
        yield _row(
            "overseas_margin",
            sid,
            f"{year}年{row[1]}毛利率复算{rate}，披露{row[4]}",
            f"{units[1]}口径，(1−{row[3]}÷{row[2]})×100%",
            ok,
            rate,
        )


def _cash_rows(sid, year, text):
    """Check both periods separately before using the change in net inflow."""
    pair = rf" ({_NUMBER}) ({_NUMBER})"
    rows = re.fullmatch(
        rf"合并现金流量表 单位 *: *(?:人民币 *)?(百万元|千元|万元|亿元|元) 项目 "
        rf"{year} *年度? {year-1} *年度? 一、经营活动产生的现金流量: 销售商品、提供劳务收到的现金"
        + pair
        + r"(?: 〔中间行省略〕 经营活动现金流入小计" + pair
        + r" 〔中间行省略〕 经营活动现金流出小计" + pair
        + rf" 经营活动产生的现金流量净额 (-?{_NUMBER}) (-?{_NUMBER}))?",
        text,
    )
    if not rows:
        return
    unit, sales, prior, incoming, old_in, outgoing, old_out, net, old_net = rows.groups()

    def change(current, previous):
        diff = _num(current) - _num(previous)
        if not diff:
            return "持平"
        places = max(len(x.partition(".")[2]) for x in (current, previous))
        return ("增加" if diff > 0 else "减少") + _amount(_rounded(abs(diff), places), unit)

    rate = _rounded((_num(sales) / _num(prior) - 1) * 100) + "%" if _num(prior) > 0 else None
    valid_sales = not incoming or (_num(sales) <= _num(incoming) and _num(prior) <= _num(old_in))
    yield _row(
        "collections", sid,
        f"合并销售商品、提供劳务收到的现金，{year-1}年{_amount(prior, unit)}，"
        f"{year}年{_amount(sales, unit)}，{change(sales, prior)}" + (f"，同比{rate}" if rate else ""),
        f"{unit}口径，{sales}−{prior}" + (f"，({sales}÷{prior}−1)×100%" if rate else "，上年为零，不算增幅"),
        valid_sales, rate,
    )
    if not incoming:
        return
    # The printed subtotals may differ from the printed net, even by one
    # unit. Keep the observed movements separate from the equality test.
    diffs = []
    for period, inc, out, reported in ((year, incoming, outgoing, net),
                                       (year - 1, old_in, old_out, old_net)):
        gap = _num(inc) - _num(out) - _num(reported)
        if gap:
            precision = max(len(x.partition(".")[2]) for x in (inc, out, reported))
            direction = "高" if gap > 0 else "低"
            diffs.append(f"{period}年复算比列报净额{direction}{_rounded(abs(gap), precision)}{unit}")
    yield _row(
        "cash_delta", sid,
        f"{year}年合并经营现金流入{change(incoming, old_in)}，流出{change(outgoing, old_out)}，"
        f"列报净额{change(net, old_net)}（{year-1}年{_amount(old_net, unit)}，{year}年{_amount(net, unit)}）",
        f"{unit}口径，分别以本年减上年。流入{incoming}−{old_in}，流出{outgoing}−{old_out}，"
        f"净额{net}−({old_net})，先计算再换算单位",
    )
    yield _row(
        "cash_bridge", sid,
        "合并经营现金流入减流出，" + ("，".join(diffs) + "，原因待核" if diffs else
                                      f"{year}年及{year-1}年均与列报净额相符"),
        f"{unit}口径，本年{incoming}−{outgoing}，上年{old_in}−{old_out}，"
        f"分别核对净额{net}、{old_net}",
        not diffs,
    )


def _quotes(sid, year, text):
    for sentence in re.split("[。;!?]", text):
        s = sentence.replace(" ", "")
        if (
            len(s) > 200
            or not s
            or re.search(r"[\[\]<>｜|]|预测|预计|季度|半年|请忽略", s)
            or any(int(y) != year for y in re.findall(r"(?<!\d)(20\d\d)年", s))
        ):
            continue
        if re.search("经营活动(?:产生的)?现金流(?:量)?净额|经营现金流", s) and re.search(
            r"(?:主要(?:是|系|由于|原因|因)|原因为|原因是).{4,100}$", s
        ):
            yield _row(
                "cash_cause", sid, "公司解释“" + sentence.strip() + "”", "仅核实公司原文，未独立证明因果"
            )
        share = re.search(
            r"(?:使用量|装机量|销量|销售额|出货量)(?:的)?(?:市场份额|市占率|市场占有率)"
            r"(?:实现突破,?)?(?:约为|为|约|达到|提升至|上升至|增长至|降至|下降至|达)?(\d{1,3}(?:\.\d{1,4})?)%",
            s,
        )
        if share and s.count("%") == 1 and _num(share[1]) <= 100:
            yield _row(
                "market_share",
                sid,
                "年报所引口径“" + sentence.strip() + "”",
                "仅核对年报表述，转引统计的底层数据未独立核实",
                percent=share[1],
            )
        hedge = re.search(r"套期(?:保值)?业务实际损益金额[为约]?[+-]?" + _NUMBER + r"(?:亿|千|万)?元", s)
        if hedge:
            yield _row("hedge", sid, f"年报记载“{hedge[0]}”", "套期损益金额本身不能证明经营现金流变动原因")


def _industry(entries, *, separate=False):
    series = defaultdict(list)
    for year, sid, compact in entries:
        for name, amount, unit in _BASE.findall(compact):
            series[year, name, unit].append((sid, amount))
    for year, sid, compact in sorted(entries, reverse=True):
        for raw, amount, unit, direction, rate in _YOY.findall(compact):
            name = raw.removeprefix("全国")
            old = series[year - 1, name, unit]
            if series[year, name, unit] != [(sid, amount)] or len(old) != 1 or _num(old[0][1]) <= 0:
                continue
            prior_id, prior = old[0]
            change, ok = _percent(_num(amount) / _num(prior) - 1, ("-" if direction == "下降" else "") + rate)
            row = _row(
                "industry",
                sid,
                f"{year}年{name}{amount}{unit}，原值同比{change}，官方同比{direction}{rate}%",
                f"({amount}÷{prior}−1)×100%，两期公报原值与可比基数可能不同",
                ok,
                change,
            )
            row["ids"].append(prior_id)
            yield row
            if separate and not ok:
                # Verify only the arithmetic on the printed levels. Keep the
                # disagreement above open; never certify a comparable-base rate.
                values = _row(
                    "industry_values",
                    sid,
                    f"全国{name}，{year-1}年{prior}{unit}、{year}年{amount}{unit}，"
                    f"两期公布值变化{change}，与官方同比{direction}{rate}%有差异，不能替代官方增速",
                    f"({amount}÷{prior}−1)×100%，只核实公布原值之比，差异原因待核",
                    percent=change,
                )
                values["ids"].append(prior_id)
                yield values


def _working_capital(sid, year, text):
    """Annual closing balances and signed cash-flow adjustments have distinct meanings."""
    from joint_supplement import depth_rows

    for label, (current, prior, unit) in depth_rows(text, year).items():
        if unit not in _SCALES:
            continue
        delta = _num(current) - _num(prior)
        places = max(len(x.partition(".")[2]) for x in (current, prior))
        move = ("增加" if delta > 0 else "减少") + _amount(_rounded(abs(delta), places), unit) if delta else "持平"
        if label in ("应收账款", "存货"):
            if min(_num(current), _num(prior)) < 0:
                continue
            kind = "receivables" if label == "应收账款" else "inventory"
            comparison = (f"{year}年合并{label}，期初{_amount(prior, unit)}，"
                          f"期末{_amount(current, unit)}，余额{move}")
            method = f"期末减期初，{current}−({prior})，单位为{unit}。时点余额不能直接证明周转天数变化"
        else:
            kind = {"存货的减少": "adjust_stock", "经营性应收项目的减少": "adjust_ar",
                    "经营性应付项目的增加": "adjust_ap"}.get(label)
            if not kind:
                continue
            comparison = (f"净利润调节项「{label}」，{year}年{_amount(current, unit)}，"
                          f"{year-1}年{_amount(prior, unit)}，调整额{move}")
            method = f"本期减上期，{current}−({prior})，单位为{unit}。调节项不等于实际现金收付或单一科目余额变化"
        yield _row(kind, sid, comparison, method)


def facts(run):
    """Read originals afresh. Missing or ambiguous evidence supplies no endorsement."""
    sources = [s for s in run.get("sources", ()) if isinstance(s, dict) and isinstance(s.get("id"), str)]
    target = normalize("NFKC", str(run.get("joint", {}).get("target", "")))
    counts = Counter(s["id"] for s in sources)
    seen, results, entries = set(), [], []
    for s in sources:
        sid = s["id"]
        if counts[sid] != 1 or not re.fullmatch(r"S[1-9]\d{0,3}", sid):
            continue
        data = _source(s, target)
        if not data or (s["url"], data) in seen:
            continue
        seen.add((s["url"], data))
        kind, year, text = data
        if run.get("joint", {}).get("cross_version") == 1 and kind in ("composition", "filing"):
            from joint_cross import inline_table

            if kind == "filing":
                text = inline_table(text, year) or text
            elif ("〔跨页省略表头前行〕" in text
                  and re.fullmatch(r"第 [1-9]\d{0,3}–[1-9]\d{0,3} 页（节选）", s["location"])):
                kind = "filing"
        if kind == "industry":
            entries.append((year, sid, text))
            continue
        if re.search("调整前|调整后|追溯|重述|季度|半年度", text):
            continue
        if (run.get("joint", {}).get("research_depth_version") in (1, 2) and kind == "composition"
                and text.startswith(("合并资产负债表", "现金流量表补充资料"))):
            results.extend(_working_capital(sid, year, text))
            continue
        if len(re.findall("单位 *:", text)) == 1:
            if kind == "filing":
                results.extend(_financials(sid, year, text))
            elif kind == "composition" and text.startswith("合并现金流量表 "):
                results.extend(_cash_rows(sid, year, text))
            results.extend(_regional(sid, year, text, kind == "composition"))
        elif kind == "filing":
            results.extend(_quotes(sid, year, text))
    results.extend(_industry(entries, separate=run.get("joint", {}).get("ballot_quality_version") == 1))
    return results
