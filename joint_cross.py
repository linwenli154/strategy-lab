"""Compare current, attributed originals. Publication count is not independent corroboration."""

from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, ROUND_HALF_UP, localcontext
import re
from unicodedata import normalize

from industry_sources import capacity_rows
from joint_checks import _LABELS, _NUMBER, _REPORT, _ROW, _UNIT, _annual
from official_transport import original_url, postal_article
from original_locator import postal_clause

_UNITS = {
    "元": 1,
    "千元": 1000,
    "万元": 10**4,
    "百万元": 10**6,
    "亿元": 10**8,
    "万亿元": 10**12,
    "件": 1,
    "万件": 10**4,
    "亿件": 10**8,
    "万千瓦": 10**4,
    "亿千瓦": 10**8,
}
_UNIT_ROW = re.compile(r"(" + "|".join(_LABELS) + r") *\((百万元|千元|万元|亿元|元)\) ")
_PREFIX = "交叉核验"
_CONFLICT = "数据冲突"
_DIFFERENT = "口径不同"


def _compact(text):
    return re.sub(r"(?<=[\u3400-\u9fff]) +(?=[\u3400-\u9fff])", "", normalize("NFKC", text))


def inline_table(text, year):
    """Normalize only complete tables with an explicit common unit on every row."""
    body = _compact(text)
    labels = _UNIT_ROW.findall(body)
    if (
        not re.match(rf"^{year} *年 *{year - 1} *年 *本年比上年增减", body)
        or len(labels) not in (3, 4)
        or len({x[1] for x in labels}) != 1
        or labels[0][0] not in _LABELS[:2]
        or labels[1][0] != _LABELS[2]
        or labels[-1][0] != _LABELS[-1]
        or len(labels) == 4
        and labels[2][0] != _LABELS[3]
    ):
        return None
    converted = "单位:" + labels[0][1] + " " + _UNIT_ROW.sub(r"\1 ", body)
    if len(_ROW.findall(converted[converted.index(labels[0][0]) :])) == len(labels) and len(
        list(_annual(converted, year))
    ) == len(labels):
        return converted


def _filing(s, pub):
    span = re.fullmatch(r"第 ([1-9]\d{0,3})–([1-9]\d{0,3}) 页（节选）", s["location"])
    split = bool(span and int(span[1]) + 1 == int(span[2]) and "〔跨页省略表头前行〕" in s["text"])
    if (
        s["publisher"] != "巨潮资讯网"
        or not original_url(s["url"])
        or not s["url"].startswith(f"https://static.cninfo.com.cn/finalpage/{pub}/")
        or not split
        and not re.fullmatch(r"第 *[1-9]\d{0,3} *页", s["location"])
    ):
        return
    name = normalize("NFKC", s["title"])
    m = _REPORT.fullmatch(name)
    if not m or "(" in name or int(m[1]) != pub.year - 1:
        return
    year = int(m[1])
    text = inline_table(s["text"], year) or _compact(s["text"])
    annual = dict(_annual(text, year))
    if not annual:
        return
    unit = _UNIT.search(text)[1]
    body = re.split(rf"{year} *年 *{year - 1} *年 *本年比上年增减(?: *{year - 2} *年)?", text)[-1]
    rows = _ROW.findall(body)
    unique = Counter(row[0] for row in rows)
    for label, value, prior, growth in rows:
        if unique[label] == 1 and Decimal(prior.replace(",", "")) > 0:
            yield dict(
                year=year,
                metric=label,
                amount=value,
                unit=unit,
                growth=growth,
                prior=prior,
                issuer=name.split()[0],
                summary=name.endswith("摘要"),
                consistent="与披露值一致" in annual.get(f"{year} 年{label}同比", ""),
            )


def _postal(s, pub):
    year = pub.year - 1
    if not s["location"].startswith("网页"):
        return
    if (
        s["publisher"] == "国家邮政局"
        and postal_article(s["url"])
        and f"/{pub:%Y%m}/" in s["url"]
        and s["title"] == f"{year}年邮政行业发展统计公报"
    ):
        for metric in ("快递业务量", "快递业务收入"):
            if m := postal_clause(metric).fullmatch(s["text"]):
                yield dict(year=year, metric=metric, amount=m[1], unit=m[2])
    if (
        s["publisher"] == "国家统计局"
        and re.fullmatch(rf"https://www\.stats\.gov\.cn/sj/zxfb/{pub:%Y%m}/t{pub:%Y%m%d}_\d+\.html", s["url"])
        and s["title"] == f"中华人民共和国{year}年国民经济和社会发展统计公报"
        and re.fullmatch(
            r"(?:全年)?邮政业完成邮政函件业务[\d.]+亿件，包裹业务[\d.]+亿件，"
            r"快递业务量[\d.]+亿件，快递业务收入[\d.]+亿元。",
            s["text"],
        )
    ):
        for metric, value, unit in re.findall(
            r"(快递业务量|快递业务收入)(" + _NUMBER + r")(亿件|亿元)", s["text"]
        ):
            yield dict(year=year, metric=metric, amount=value, unit=unit)


def _eligible(s, counts):
    from joint_engine import digest

    sid = s.get("id")
    return (
        isinstance(sid, str)
        and re.fullmatch(r"S[1-9]\d{0,3}", sid)
        and counts[sid] == 1
        and s.get("original_read") is True
        and s.get("kind") == "原文摘录"
        and not s.get("joint_upload")
        and not s.get("joint_archive")
        and all(
            isinstance(s.get(k), str) and 0 < len(s[k]) <= 550
            for k in ("url", "title", "publisher", "location", "text", "published_at")
        )
        and s.get("excerpt") == s["text"]
        and s.get("content_hash") == digest([s["url"], s["text"]])
        and re.fullmatch("[0-9a-f]{64}", str(s.get("original_hash")))
    )


def _equivalent(a, b, key):
    """Compare declared precision after unit conversion, including trailing zeros."""

    def scaled(row):
        amount = Decimal(row[key].replace(",", ""))
        scale = 1 if key == "growth" else _UNITS[row["unit"]]
        return amount * scale, Decimal(1).scaleb(amount.as_tuple().exponent) * scale

    with localcontext() as ctx:
        ctx.prec = 55
        (x, dx), (y, dy) = sorted((scaled(a), scaled(b)), key=lambda t: t[1])
        return (x / dy).quantize(Decimal(1), rounding=ROUND_HALF_UP) * dy == y


def comparisons(sources):
    """At most one pair per scope, year and metric. Reject ambiguous duplicates."""
    groups = defaultdict(dict)
    counts = Counter(s["id"] for s in sources if isinstance(s, dict) and isinstance(s.get("id"), str))
    for s in sources:
        if isinstance(s, dict) and "text" not in s:
            s = dict(s, text=s.get("excerpt"))
        if not isinstance(s, dict) or not _eligible(s, counts):
            continue
        try:
            pub = date.fromisoformat(s["published_at"])
        except ValueError:
            continue
        if pub.isoformat() != s["published_at"] or pub > date.today():
            continue
        for row in [*capacity_rows(s), *_postal(s, pub), *_filing(s, pub)]:
            metric = row["metric"]
            key = row.get("issuer", ""), row["year"], metric.removeprefix("并网")
            groups[key].setdefault(
                (s["url"], metric, row["amount"], row["unit"], row.get("growth"), row.get("prior")), (s, row)
            )
    verdicts = []
    for (issuer, year, metric), group in groups.items():
        if len(group) > 2:
            other = [item[0]["id"] for item in group.values()]
            verdicts.append(
                dict(
                    id=other[0],
                    label=f"{_PREFIX} · {issuer} {year} 年{metric} · {_CONFLICT}",
                    detail="同一指标存在多个版本，不能任选两份核对。请复核"
                    + "、".join(f"[{sid}]" for sid in other[1:])
                    + "。",
                )
            )
            continue
        if len(group) != 2:
            continue
        (left, a), (right, b) = group.values()
        if (
            left["url"] == right["url"]
            or left["original_hash"] == right["original_hash"]
            or (
                a["summary"] == b["summary"] or left["published_at"] != right["published_at"]
                if issuer
                else left["publisher"] == right["publisher"]
            )
        ):
            continue

        def caption(s, row):
            origin = ("年报摘要" if row["summary"] else "年报全文") if issuer else s["publisher"]
            prior = f"、上年 {row['prior']}{row['unit']}" if "prior" in row else ""
            growth = f"，同比 {row['growth']}%" if "growth" in row else ""
            return f"{origin} {row['amount']}{row['unit']}{prior}{growth}"

        ids = [left["id"], right["id"]]
        detail = f"{caption(left, a)}。[{ids[1]}] {caption(right, b)}。"
        if a["metric"] != b["metric"]:
            status = _DIFFERENT
            detail += "一处标明并网，另一处未注明，不能合并。"
        else:
            mismatch = [
                tag
                for key, tag in [("amount", "当期值"), ("prior", "上年值"), ("growth", "同比")]
                if key in a and key in b and not _equivalent(a, b, key)
            ]
            if not a.get("consistent", True) or not b.get("consistent", True):
                mismatch.append("同比复算与披露值")
            status = _CONFLICT if mismatch else "披露精度相符"
            if mismatch:
                detail += "、".join(mismatch) + "不一致，需查更正或统计口径，暂不采用。"
            elif a["unit"] != b["unit"]:
                larger, smaller = sorted((a["unit"], b["unit"]), key=_UNITS.get, reverse=True)
                detail += f"1{larger}＝{_UNITS[larger] // _UNITS[smaller]:,}{smaller}，按较粗精度对照。"
        detail += "同一企业披露，不算独立佐证。" if issuer else "两机构可能共用底层数据。"
        topic = f"{issuer} {year} 年{metric}".strip()
        label = f"{_PREFIX} · {topic} · {status}"
        verdicts.append(dict(id=ids[0], label=label, detail=detail))
    return sorted(verdicts, key=lambda r: _CONFLICT not in r["label"])


def for_run(run):
    from joint_checks import compute

    normal = compute(run["sources"])
    if run["joint"].get("cross_version") != 1:
        return normal
    extra = comparisons(run["sources"])
    # Newly supported tables still need the annual arithmetic checks.
    counts = Counter(s["id"] for s in run["sources"] if isinstance(s, dict) and isinstance(s.get("id"), str))
    for src in run["sources"]:
        if not isinstance(src, dict):
            continue
        s = dict(src, text=src.get("text", src.get("excerpt")))
        if not _eligible(s, counts) or s["publisher"] != "巨潮资讯网":
            continue
        try:
            pub = date.fromisoformat(s["published_at"])
        except ValueError:
            continue
        if pub > date.today() or not any(_filing(s, pub)):
            continue
        year = pub.year - 1
        table = inline_table(s["text"], year) or _compact(s["text"])
        for label, detail in _annual(table, year):
            row = dict(id=s["id"], label=label, detail=detail)
            if row not in normal:
                normal.append(row)
    return (extra + normal)[:12]


def conflicts(run):
    if run["joint"].get("cross_version") == 1:
        return [x for x in comparisons(run["sources"]) if x["label"].endswith(_CONFLICT)]
    return []


def section(j):
    checks = [
        f"[{x['id']}] {x['label']}\n{x['detail']}"
        for x in j.get("checks", [])
        if x["label"].startswith(_PREFIX)
    ]
    if checks:
        return dict(title="多来源对照", text="\n\n".join(checks))


def facts_from_pairs(run):
    """Only matched pairs qualify. Keep publication scope in all rendered claims."""
    for index, item in enumerate(comparisons(run["sources"])):
        if not item["label"].endswith("披露精度相符"):
            continue
        yield dict(
            kind=f"cross_{index}",
            ids=[item["id"], *re.findall(r"\[(S\d+)\]", item["detail"])],
            text=item["label"],
            method=item["detail"],
            verified=True,
        )


def visible_checks(j, visible):
    """Only include a comparison when both original excerpts are in this packet."""
    from joint_engine import _ref_ids

    lines = []
    for x in j.get("checks", []):
        line = f"[{x['id']}] {x['label']} {x['detail']}"
        if set(_ref_ids(line)) <= set(visible) and sum(map(len, lines)) + len(line) <= 745:
            lines.append(line)
        if len(lines) == 4:
            break
    return "原文与数字核对\n" + "\n".join(lines) + "\n" if lines else ""


def guidance(run):
    tips = []
    checks = run["joint"].get("checks", [])
    if any(x["label"].startswith(_PREFIX) for x in checks):
        tips.append(
            "对照数字同时引用双方。不得把转引或同一企业的两份文件称为独立佐证。口径不同的值分列，冲突值暂停采用。"
        )
    pubs = {
        s.get("publisher")
        for s in run.get("sources", ())
        if s.get("original_read") and not s.get("joint_upload")
    }
    if "世界银行" in pubs:
        tips.append("WDI 只是宏观背景，按实际样本年份表述。不得代替目标市场规模、投资回报或当年实际值。")
    if "国家能源局" in pubs:
        tips.append("全国发电装机容量是年末存量，不能当作发电量、当年新增装机或企业销量。")
    return "核对要求　" + "".join(tips) + "\n" if tips else ""


def issues(run, body):
    pairs = comparisons(run.get("sources", ()))
    gaps = [x["label"] + "，暂缓签发，需回到原表核实。" for x in pairs if x["label"].endswith(_CONFLICT)]
    positive = re.sub(
        r"(?:并非|不(?:能|算|代表|是|构成|可视为)|不得称为|不应称为)[^。；，]{0,10}独立(?:印证|证实|验证|佐证)",
        "",
        body,
    )
    if pairs and re.search(
        r"(?:两个?|两家|多家|多个|两份|多方|双重)(?:来源|机构|资料|文件|原文|数据)?(?:相互|互相|已)?独立(?:印证|证实|验证|佐证)",
        positive,
    ):
        gaps.append("发布方或文件数量不等于独立数据源数量，请交代原始数据归属。")
    originals = [s for s in run.get("sources", ()) if s.get("original_read") and not s.get("joint_upload")]
    if originals and all(s.get("publisher") == "世界银行" for s in originals):
        gaps.append("只取得宏观背景数据，缺少目标行业直接证据。")
    if any(s.get("publisher") == "国家能源局" for s in originals):
        if re.search(
            r"(?:发电量|新增装机(?:容量)?|售电量)(?:约|达到?|为|是|为约)?\s*[\d,.]+\s*[万亿]千瓦(?!时)", body
        ):
            gaps.append("请区分年末装机存量、年度新增量和发电量。")
    return gaps
