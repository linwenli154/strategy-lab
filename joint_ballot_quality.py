"""Versioned consistency checks. Never infer or rewrite a reviewer's choice."""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP, localcontext
import re
from typing import NamedTuple

from joint_quality import SOURCE_REF

INDUSTRY_TREND = "两期公布原值的同比变化可直接代表下一年行业需求增速。"
INDUSTRY_ORDERS = "制定产能计划前应独立核对销量、库存和下游订单。"
INDUSTRY_FIRM = "全国指标增速可直接用于推算单家企业的营收增速。"

# Only clear textual counter-signals are actionable. Absence of a match
# does not establish that a claim is true or a forecast well supported.
_CONFLICT = "票面与理由可能相反。请按命题原意重选立场并说明理由。"
_QUESTION = {
    "conflict": _CONFLICT,
    "amount": "分项金额与原文换算结果不一致，请核对单位和数位。",
    "missing": "未取得唯一有效的分项票。请逐项写明立场、来源和理由。",
    "reference": "引用缺失、错位或格式错误。请逐个引用本命题所列可见原文。",
    "extra": "出现多余的命题编号。请只按本次清单回复。",
    "objection": "异议编号有误或未逐项回应。请核对本人收到的编号。",
    "whole": "整稿选择与说明有冲突或无法辨认。请明确重投。",
    "basis": "理由仅重复命题或泛称证据充分，请说明具体依据、经营机制或适用条件。",
}
_D = re.compile(r"(?<![A-Za-z0-9])D[0-9]+(?![A-Za-z0-9])")
_CLAIM = re.compile(r"^\s*(?:[-*]\s*)?\[?(P[0-9]+)(?![0-9])")
_STRAY = re.compile(r"\[\s*[Ss]|[Ss]\s*[0-9]|[【〔]\s*S")
_DIRECT = r"不宜|无法|不足以|不应|不能|不可|不等于|不能够|难以|难以直接|并非|≠|不"


def active(j):
    return j.get("ballot_quality_version") == 1


def _opposite(text, choice, reason):
    """Check the polarity of the proposition, including negative assertions."""
    from joint_continuation import ACCELERATE, MARGIN_TEST

    if choice not in ("支持", "反对"):
        return False
    reason = re.sub(r"\s+", "", SOURCE_REF.sub("", reason))
    yes = choice == "支持"
    if yes and re.search(
        "明确反对|反对(?:此|本|该)命题|不支持(?:此|本|该)命题|建议保留", reason
    ):
        return True
    if not yes and re.search(
        "明确支持|支持(?:此|本|该)命题|同意(?:此|本|该)命题", reason
    ):
        return True
    if text == MARGIN_TEST:
        if yes:
            return bool(
                re.search(
                    r"毛利率?.{0,5}(?<!不)(?:足以证明|必然带来|即可证明|已证明|可直接证明).{0,10}(?:回报|盈利)",
                    reason,
                )
            )
        return bool(
            re.search(
                r"毛利率?.{0,6}(?:≠|不等于|不能|无法|不代表|不证明|不足以|并非|难以).{0,14}(?:回报|盈利|收益)"
                r"|新厂.{0,4}(?:回报|盈利).{0,4}(?:待核|未明|难定|不确定)",
                reason,
            )
        )
    if text in (INDUSTRY_TREND, INDUSTRY_FIRM):
        if yes:
            return bool(
                re.search(
                    rf"(?:{_DIRECT})(?:直接|单独|简单|机械|必然)?(?:外推|代表|推算|等同|等于|替代|预测|套用|用于|证明)"
                    r"|(?:产量|需求|历史|全国|行业|同比|原值).{0,7}(?:≠|不等于|不能|并非|不同于|不可|不代表|难以)"
                    r"|(?:行业|统计|可比|企业|原值|全国|需求).{0,6}口径(?:不同|有别|不一致)",
                    reason,
                )
            )
        return bool(
            re.search(
                r"(?<![不未无])可直接(?:外推|代表|推算|等同|用于|预测|套用)", reason
            )
        )
    if text == INDUSTRY_ORDERS or text.startswith("新增扩产应分期"):
        if yes:
            return bool(
                re.search(
                    r"(?:无须|无需|不必|不需要).{0,4}(?:核对|核实|验证|分期|分阶段|确认)",
                    reason,
                )
            )
        return bool(
            re.search(
                r"(?<!不)(?:应|需|宜|必须)(?:先|分期|分阶段|独立).{0,5}(?:验证|核查|核对|核实|放行)",
                reason,
            )
        )
    if text == ACCELERATE:
        if yes:
            return bool(
                re.search(
                    r"(?:不宜|不能|不应|暂缓|暂停|不支持|反对).{0,6}(?:加快|提速|扩产|加速)",
                    reason,
                )
            )
        return bool(
            re.search(
                r"(?<!不)(?:宜|应|建议|明确支持)(?:立即)?(?:提速|加快|加速)(?:扩大|海外|扩产|建设)",
                reason,
            )
        )
    if text.startswith("归母净利润同比增速"):
        up = "高于" in text
        counter = "低于|慢于" if yes == up else "高于|快于"
        return bool(
            re.search(
                rf"(?:归母|净利|利润).{{0,7}}(?<!不)(?:{counter}).{{0,4}}(?:营收|营业收入)",
                reason,
            )
        )
    if text.startswith("境外收入占比与"):
        return bool(
            re.search(r"(?<!不)可(?:直接|互相)?替代|分母(?:相同|一致)", reason)
            if yes
            else re.search("分母不同|口径不同|不可替代|不能互相替代", reason)
        )
    if "基准" in text and yes:
        return bool(
            re.search(
                r"(?:不宜|不应|不能|不可|不适合).{0,8}(?:基准|外推|直接沿用|常态)",
                reason,
            )
        )
    return False


def issue_code(prop, item, visible):
    if not item:
        return "missing"
    refs, required = set(item["refs"]), set(prop["ids"])
    detail = item["reason"]
    cited = {"S" + m[1] for m in SOURCE_REF.finditer(detail)}
    if (
        not cited
        or refs != cited
        or _STRAY.search(SOURCE_REF.sub("", detail))
        or not refs <= set(visible)
        or not (required <= refs if prop["factual"] else required & refs)
    ):
        return "reference"
    if _opposite(prop["text"], item["choice"], detail):
        return "conflict"
    return ""


def depth_issue(j, prop, item, visible, seat):
    """Use identical validity rules for the ballot gate and published counts."""
    code = issue_code(prop, item, visible)
    if code:
        return code
    if j.get("research_depth_version") in (1, 2):
        from joint_depth import COLLECTIONS, INVENTORY

        text = prop["text"]
        reason = re.sub(r"\W+", "", SOURCE_REF.sub("", item["reason"]))
        # The same comparison can be phrased with revenue as the subject.
        # This affects the individual claim only, never the whole report.
        if (j.get("ballot_reader_version") == 2 and text.startswith("归母净利润同比增速")
                and item["choice"] in ("支持", "反对")):
            higher = ("高于" in text) == (item["choice"] == "支持")
            reverse = "高于|快于|强于" if higher else "低于|慢于|弱于"
            if re.search(
                rf"(?:^|[，。；])(?:营业收入|营收)(?:同比)?增速(?:明显|显著)?(?:{reverse})"
                r"(?:归母)?(?:净)?利润(?:同比)?增速", re.sub(r"\s+", "", SOURCE_REF.sub("", item["reason"])),
            ):
                return "conflict"
        if reason == re.sub(r"\W+", "", text) or re.fullmatch(
            r"(?:该|此|本)?(?:判断|观点|命题|建议|资料|证据|逻辑|数据|依据|结论|原文)"
            r"(?:很|较|非常|基本|完全)?(?:合理|充分|可靠|正确|有据|清晰|成立|可行|无误|可信|充足|没有问题)", reason
        ):
            return "basis"
        if item["choice"] == "支持" and (
            text == COLLECTIONS and re.search("无需核实回款|应先扩张再|扩张优先于回款", reason)
            or text == INVENTORY and re.search("无需减产|不应降低排产|不必去库存", reason)
        ):
            return "conflict"
        if (j.get("research_depth_version") == 2 and prop["factual"]
                and item["choice"] == "反对" and re.search("事实成立|命题正确|该比较属实|该命题成立", reason)):
            return "conflict"
    if (j.get("research_depth_version") in (1, 2) or j.get("evidence_review_version") == 1) and amount_warnings(
        j, seat, item["reason"], item["refs"]
    ):
        return "amount"
    return ""


_ACTION = re.compile(
    r"^[：:，,、\s]*"
    r"(?P<action>已部分解决|仅部分解决|部分解决|已解决|仍保留|保留|仍未解决|未解决|已消除|部分消除)"
    r"[：:，,、。；;\s+｜|—-]*(?P<basis>.*)$"
)


def _addressed(raw, expected):
    """A D number needs its own disposition and reason, separate from P votes."""
    refs = _D.findall(raw)
    if set(refs) != expected or len(refs) != len(expected):
        return False
    if not expected:
        return True
    lines = [s.strip() for s in raw.splitlines() if s.strip()]
    responses = set()
    for index, line in enumerate(lines):
        if index and not re.match(r"^D[1-9][0-9]*\s*[:：]", line):
            continue
        marks = list(_D.finditer(line))
        for i, mark in enumerate(marks):
            end = marks[i + 1].start() if i + 1 < len(marks) else len(line)
            part = line[mark.end() : end].strip().lstrip("]】）)")
            m = _ACTION.fullmatch(part)
            if not m:
                return False
            basis = SOURCE_REF.sub("", m["basis"])
            plain = re.sub(r"[^\u3400-\u9fffA-Za-z0-9]", "", basis)
            if len(plain) < 3 or plain in {
                "理由",
                "依据",
                "具体理由",
                "具体依据",
                "见上文",
                "见原文",
                "见前文",
                "无异议",
                "已解决",
                "部分解决",
                "未解决",
            }:
                return False
            responses.add(mark[0])
    return responses == expected


def issues(j, *, first=False):
    """Return structured issues bound to the exact phase, seat and original claim."""
    if not active(j):
        return []
    from joint_delivery import ballot_lines, parse_positions, receipt_panel

    review = j.get("review") or {}
    prior = first and "first" in review
    panel = review["first"] if prior else j
    props = panel.get("propositions") or []
    depth = j.get("research_depth_version") in (1, 2)
    if not props and not depth:
        return []
    # The frozen initial ballot contains its own checks, not the version flags.
    scoped = (
        dict(panel, research_depth_version=j["research_depth_version"], target=j.get("target", ""))
        if depth and prior
        else dict(panel, evidence_review_version=1) if prior and j.get("evidence_review_version") == 1 else panel
    )
    if prior and j.get("ballot_reader_version") == 2:
        scoped = dict(scoped, ballot_reader_version=2)
    revised = bool(not prior and review.get("revised"))
    phase = "复审" if revised or j.get("refresh") else "表决"
    visibility = {
        c["seat"]: set(c["available"]) for c in j["calls"] if c["phase"] == phase
    }
    known = {p["id"] for p in props}
    result = []
    for vote in panel["votes"]:
        seat, raw = vote["seat"], vote["raw"]
        raw = ballot_lines(raw, receipt_panel(dict(j, **panel) if prior else j, seat))

        def add(key, code, choice=""):
            result.append(
                dict(
                    seat=seat,
                    phase=phase,
                    proposition=key,
                    code=code,
                    question=_QUESTION[code],
                    choice=choice,
                )
            )

        if vote["choice"] not in ("同意", "保留", "退回"):
            add("整稿", "whole")
        if depth:
            header = next(
                (line.strip() for line in raw.splitlines() if line.strip()), ""
            )
            if draft_amount_warnings(scoped, header, visibility.get(seat, set())):
                add("整稿", "amount", vote["choice"])
                result[-1]["question"] = (
                    "整稿票理由中的金额与原文换算不符，请核对单位和数位。"
                )
        expected = {
            r["id"] for r in review.get("rulings", []) if revised and r["seat"] == seat
        }
        if depth and not _addressed(raw, expected):
            add("整稿", "objection")
            result[-1]["question"] = (
                "请每个异议编号单独写明已解决、部分解决或保留，并附具体依据。无本席编号时请勿填写。"
            )
        elif not depth and set(_D.findall(raw)) != expected:
            add("整稿", "objection")
        if any(
            (m := _CLAIM.match(s.replace("**", ""))) and m[1] not in known
            for s in raw.splitlines()
        ):
            add("整稿", "extra")
        entries = parse_positions(raw)
        for prop in props:
            item = entries.get(prop["id"])
            code = depth_issue(scoped, prop, item, visibility.get(seat, set()), seat)
            if code:
                add(prop["id"], code, item["choice"] if item else "")
    return result


def gaps(j):
    """Status gate only. No extra votes and no automatic acceptance."""
    rows = issues(j)
    return [f"票面待核　{x['seat']} {x['proposition']}　{x['question']}" for x in rows]


def address(j, seat):
    """A fixed-vocabulary reminder. Never interpolate model prose into a system message."""
    if not active(j):
        return ""
    first = (j.get("review") or {}).get("first") or {}
    if not first.get("propositions"):
        return ""
    from joint_delivery import ballot_lines, parse_positions, receipt_panel

    old = next((v for v in first["votes"] if v["seat"] == seat), None)
    if not old:
        return ""
    entries = parse_positions(ballot_lines(old["raw"], receipt_panel(dict(j, **first), seat)))
    previous = {p["text"]: p["id"] for p in first["propositions"]}
    current = {p["id"]: p for p in j.get("propositions", [])}
    mapped = {
        previous[p["text"]]: pid for pid, p in current.items() if p["text"] in previous
    }
    parts = [old["choice"] if old["choice"] in ("同意", "退回", "保留") else "无效"]
    for old_pid, pid in mapped.items():
        if old_pid in entries:
            parts.append(f"{pid}{entries[old_pid]['choice']}")
    out = ["你的初审票（按本次命题重排）" + "、".join(parts) + "。重新独立判断。"]
    seen = set()
    for issue in issues(j, first=True):
        if issue["seat"] != seat:
            continue
        key = issue["proposition"]
        if key != "整稿" and key not in mapped:
            continue
        target = mapped.get(key, key)
        if issue["code"] in seen:
            continue
        seen.add(issue["code"])
        out.append(f"{target}待澄清。{issue['question']}")
    return "".join(out)


# Only match explicit full-year, company-level amounts. Do not infer which
# profit or cash-flow line a generic headline number describes.
_METRICS = {
    "营业收入": ("营收", "营业收入"),
    "营业总收入": ("营业总收入",),
    "归属于上市公司股东的净利润": ("归母净利润", "归属于上市公司股东的净利润"),
    "经营活动产生的现金流量净额": (
        "经营现金流净额",
        "经营现金流量净额",
        "经营活动现金流净额",
        "经营活动现金流量净额",
        "经营活动产生的现金流量净额",
    ),
}
_AMOUNT_NAMES = {alias: label for label, words in _METRICS.items() for alias in words}
_YUAN = {
    "元": 1,
    "千元": 1_000,
    "万元": 10_000,
    "百万元": 1_000_000,
    "亿元": 100_000_000,
}
_NUM = r"[+-]?(?:[0-9]{1,3}(?:,[0-9]{3}){1,5}|[0-9]{1,18})(?:\.[0-9]{1,6})?"
_QUOTED = re.compile(
    r"(?:^|[，,、。；;：:｜|（(])(?:该公司|本公司|公司)?(?:20[0-9]{2}年(?:度)?|当年|本年|本期|全年)?"
    r"(?:公司)?(?P<metric>" + "|".join(_AMOUNT_NAMES) + r")"
    r"(?:为|是|达|约为|约|[:：])?(?:人民币)?(?P<value>" + _NUM + r")"
    r"(?P<unit>亿元|百万元|万元|千元|元)(?=$|[，,、。；;）)！!])"
)
_CONVERSION = re.compile(
    rf"与披露值一致。(?P<year>20[0-9]{{2}})年折算为(?P<base>{_NUM})"
    rf"÷(?P<scale>[0-9,]+)≈(?P<result>{_NUM})亿元。?$"
)
_UNCERTAIN = re.compile(
    r"若|假如|假设|如果|情景|预测|预计|预期|目标|预算|计划|有望|可能|估算|推演|模拟|拟|举例|例如|假定|"
    r"去年|前年|上年|上期|上个|往年|同期|历年|明年|来年|下年|下一年|下期|未来|"
    r"半年|季度|[一二三四1-4]季|[0-9]月|[QH][1-4]|两年|多年|三年|分别|[0-9]{4}[/–—~至到-][0-9]{2}|"
    r"并非|不是|有误|误写|误称|错误|应为|更正|待核|疑似|[？?]|"
    r"美元|外币|港元|欧元|境外|海外|分部|子公司|母公司|产品线|分地区|地区|同行|同业",
    re.I,
)


def _confirmed_amounts(j, cited):
    """Recheck the scale and rounding of annual conversions from joint_checks."""
    for row in j.get("checks", []):
        sid = row.get("id")
        if sid not in cited or not re.fullmatch(r"S[1-9][0-9]*", sid or ""):
            continue
        label = re.fullmatch(
            r"(20[0-9]{2})年(.+)同比", row.get("label", "").replace(" ", "")
        )
        if not label or label[2] not in _METRICS:
            continue
        detail = row.get("detail", "").replace(" ", "")
        conv = _CONVERSION.search(detail)
        if not conv or conv["year"] != label[1]:
            continue
        scale = conv["scale"].replace(",", "")
        if scale not in {"100", "10000", "100000", "100000000"}:
            continue
        unit = next(k for k, v in _YUAN.items() if v * int(scale) == _YUAN["亿元"])
        if not detail.startswith(f"{label[1]}年{conv['base']}{unit}，"):
            continue
        base = Decimal(conv["base"].replace(",", "")) * _YUAN[unit]
        shown = Decimal(conv["result"].replace(",", ""))
        if (base / _YUAN["亿元"]).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        ) == shown:
            yield label[2], label[1], base, sid


def amount_warnings(j, seat, reason, refs) -> list[str]:
    """Annotate a conflicting quoted amount without editing or changing the vote."""
    if j.get("research_depth_version") in (1, 2):
        return _check_money(j, reason, refs, seat, require_citation=False)
    text = re.sub(r"\s+", "", SOURCE_REF.sub("", reason or ""))
    if not refs or _UNCERTAIN.search(text):
        return []
    years = set(re.findall(r"(?<![0-9])(20[0-9]{2})(?=年|[-—~至到])", text))
    scope = set(re.findall(r"(?<![0-9])(20[0-9]{2})\s*年", j.get("target", "")))
    if len(years | scope) > 1:
        return []
    warnings = []
    with localcontext() as ctx:
        ctx.prec = 44
        confirmed = list(_confirmed_amounts(j, set(refs)))
        for item in _QUOTED.finditer(text):
            metric = _AMOUNT_NAMES[item["metric"]]
            values = {(y, base) for name, y, base, _ in confirmed if name == metric}
            if len(values) != 1:
                continue
            year, base = values.pop()
            if (years | scope) - {year}:
                continue
            value, unit = item["value"], item["unit"]
            quoted = Decimal(value.replace(",", ""))
            expected = (base / _YUAN[unit]).quantize(quoted, rounding=ROUND_HALF_UP)
            if quoted == expected:
                continue
            sid = next(s for name, _, _, s in confirmed if name == metric)
            actual = (base / _YUAN["亿元"]).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            warnings.append(
                f"{seat} 的金额需澄清。原意见写作“{item['metric']}{value}{unit}”，"
                f"据 [{sid}]，{year} 年{metric}折算约为 {actual} 亿元。"
            )
    return list(dict.fromkeys(warnings))


# A newer study receives the actual quoted annual number as well as the scale.
# Legacy sealed ballots above retain their exact interpretation.
_ADJUSTED = "归属于上市公司股东的扣除非经常性损益的净利润"
_NAMES = {
    **_AMOUNT_NAMES,
    "扣非归母净利润": _ADJUSTED,
    "归母扣非净利润": _ADJUSTED,
    _ADJUSTED: _ADJUSTED,
}
_SHORT = {label: aliases[0] for label, aliases in _METRICS.items()}
_SHORT[_ADJUSTED] = "扣非归母净利润"
_YEAR = re.compile(r"(?<![0-9])(20[0-9]{2})\s*年")
# This is joint_checks._annual's explicit result, never a model-authored number.
_ANNUAL = re.compile(
    rf"(?P<year>20[0-9]{{2}})年(?P<now>{_NUM})(?P<unit>百万元|千元|万元|亿元|元)，"
    rf"(?P<prior_year>20[0-9]{{2}})年(?P<prev>{_NUM})(?P=unit)。"
    rf"（(?P=now)−(?P=prev)）÷(?P=prev)×100%≈(?P<delta>{_NUM})%，"
    rf"原文(?P<rate>{_NUM})%，与披露值一致。(?P<conversion>.*)"
)


class _Amount(NamedTuple):
    sid: str
    year: str
    metric: str
    raw: str
    unit: str
    yuan: Decimal

    def display(self):
        original = self.raw + self.unit
        if self.unit == "亿元":
            return original
        scaled = self.yuan / _YUAN["亿元"]
        shown = scaled.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        # Never round a nonzero amount to zero in a correction or model hint.
        if scaled and not shown:
            return original + "=" + format(scaled, "f") + "亿元"
        return original + ("=" if scaled == shown else "≈") + f"{shown}亿元"


def _annual_amount(row):
    label = re.fullmatch(
        r"(20[0-9]{2})年(.+)同比", row.get("label", "").replace(" ", "")
    )
    if not label or label[2] not in _SHORT:
        return
    detail = row.get("detail", "").replace(" ", "")
    pair = _ANNUAL.fullmatch(detail)
    if (
        not pair
        or pair["year"] != label[1]
        or int(pair["prior_year"]) + 1 != int(label[1])
    ):
        return
    now, prev, delta, rate = [
        Decimal(pair[k].replace(",", "")) for k in ("now", "prev", "delta", "rate")
    ]
    if prev <= 0 or delta != rate:
        return
    if ((now - prev) * 100 / prev).quantize(rate, rounding=ROUND_HALF_UP) != rate:
        return
    yuan = now * _YUAN[pair["unit"]]
    if pair["conversion"]:
        # Reject a source whose recorded conversion conflicts with its original.
        cv = _CONVERSION.search(detail)
        if not cv or cv["year"] != label[1] or cv["base"] != pair["now"]:
            return
        scale = _YUAN["亿元"] // _YUAN[pair["unit"]]
        if cv["scale"].replace(",", "") != str(scale):
            return
        if (now / scale).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) != Decimal(
            cv["result"].replace(",", "")
        ):
            return
    return _Amount(row["id"], label[1], label[2], pair["now"], pair["unit"], yuan)


def _money_table(j, visible):
    scope = set(_YEAR.findall(j.get("target", "")))
    if len(scope) > 1:
        return {}
    candidates = {}
    for row in j.get("checks", []):
        sid = row.get("id")
        if sid not in visible or not re.fullmatch(r"S[1-9][0-9]*", sid or ""):
            continue
        item = _annual_amount(row)
        if not item or (scope and item.year not in scope):
            continue
        old = candidates.setdefault(item.metric, item)
        if old and (old.year, old.yuan) != (item.year, item.yuan):
            candidates[item.metric] = None
    return {key: candidates[key] for key in _SHORT if candidates.get(key)}


def amount_guide(j, visible) -> str:
    """A bounded prompt hint, generated solely from the seat's visible checks."""
    if j.get("research_depth_version") not in (1, 2) or not visible:
        return ""
    with localcontext() as ctx:
        ctx.prec = 56
        lines = [
            f"{a.year}年{_SHORT[a.metric]}{a.display()}[{a.sid}]"
            for a in list(_money_table(j, set(visible)).values())[:4]
        ]
    return "已核金额 " + "；".join(lines) if lines else ""


_AMBIGUOUS = re.compile(
    r"假想|即使|假使|倘|预计|预估|展望|推测|测算|暂估|预案|意向|假说|预算|力争|"
    r"错误|有误|举例|假定|错误示例|示例|比如|不实|更正|误报|误把|错把|错写|有待|未证实|不确定|未核|传闻|据称|"
    r"上半|下半|[一二三四]季度|[一二三四五六七八九十]月|前[一二三四五六七八九十0-9]+个?月|"
    r"今年|前年|以往|前期|过往|历史|前一年|上一年|上一期|上个年度|上一报告期|去年|近[一二三四五0-9]+年|一年前|下年度|今年以来|年初至今|"
    r"(?<!\d)(?:[0-9]{2}年|20[0-9]{2}(?!年|[0-9.]|元|万|亿|千))|"
    r"板块|分公司|部门|业务线|事业部|业务收入|门店|分渠道|分市场|分产品|分行业|单体|合营|"
    r"人民币以外|美金|外汇|汇率|折合|累计至|调整前|调整后|重述|扣除后|调整口径|"
    r"同比(?:增加|减少)额|增量|增减额|差额|亏损|上下限|区间|下限|上限|范围|以[上下]|不少于|不超过|至多|至少"
)
_STATEMENT = re.compile(
    r"(?:^|[，,、。；;：:｜|（(])(?:[0-9]+[.、])?"
    r"(?:报告显示|年报显示|据年报|数据显示|年报披露|财报显示|据披露|其中|实现)?"
    r"(?:该公司|本公司|公司|本集团|集团)?(?:20[0-9]{2}年(?:度)?|本年|当年|本期|报告期内?|全年)?"
    r"(?:该公司|本公司|公司|本集团|集团|全年)?(?:实现|合并)?"
    r"(?P<name>" + "|".join(_NAMES) + r")"
    r"(?:为|是|达|约为|约|[:：=]|合计为?)?(?:人民币)?"
    r"(?P<number>" + _NUM + r")(?P<unit>万亿元|亿元|百万元|万元|千元|元)"
    r"(?=$|[，,、。；;）)！!]|同比|较上年|和|及)"
)
_SENTENCES = re.compile(r"[。；;！!\r\n]+|(?<!\d)\.(?=\s|$)")


def _check_money(j, text, visible, seat, *, require_citation):
    if not text or not visible:
        return []
    visible = set(visible)
    require_citation = require_citation or bool(SOURCE_REF.search(text))
    company = re.match(
        r"^([\u3400-\u9fffA-Za-z]{2,24})(?=\s|[（(]|20[0-9]{2}年|$)",
        j.get("target", ""),
    )
    warnings = []
    with localcontext() as ctx:
        ctx.prec = 56
        for sentence in _SENTENCES.split(text):
            if "元" not in sentence:
                continue
            cited = {"S" + m[1] for m in SOURCE_REF.finditer(sentence)}
            if (require_citation and not cited) or cited - visible:
                continue
            body = SOURCE_REF.sub("", sentence)
            if _STRAY.search(body) or re.search(r"[0-9]\s+[0-9]", body):
                continue
            body = re.sub(r"\s+|\*\*", "", body).replace("−", "-").replace("负", "-")
            if _UNCERTAIN.search(body) or _AMBIGUOUS.search(body):
                continue
            if len(cited) > 1 and re.search(r"\][^\[\s]+.*\[", sentence):
                # Different clauses have separate documentary references.
                # Their scope is uncertain, so do not pool evidence across them.
                continue
            if company:
                body = re.sub(
                    r"(^|[，,、：:｜|])((?:20[0-9]{2}年)?)" + re.escape(company[1]),
                    r"\1\2",
                    body,
                )
            periods = set(_YEAR.findall(body))
            if len(periods) > 1:
                continue
            table = _money_table(j, cited or visible)
            for match in _STATEMENT.finditer(body):
                amount = table.get(_NAMES[match["name"]])
                if not amount or (periods and amount.year not in periods):
                    continue
                unit = match["unit"]
                value = Decimal(match["number"].replace(",", ""))
                factor = 10**12 if unit == "万亿元" else _YUAN[unit]
                exact = amount.yuan / factor
                if "约" in match[0] and abs(exact - value) <= Decimal(1).scaleb(
                    value.as_tuple().exponent
                ):
                    continue
                if exact.quantize(value, rounding=ROUND_HALF_UP) == value:
                    continue
                warnings.append(
                    f"{seat} 的金额需澄清。{match['name']}列为 {match['number']}{unit}，"
                    f"据 [{amount.sid}]，{amount.year} 年{amount.metric}为 {amount.display()}。"
                )
    return list(dict.fromkeys(warnings))


def draft_amount_warnings(j, text, visible) -> list[str]:
    """Only check a definite statement against original references in that sentence."""
    if j.get("research_depth_version") not in (1, 2):
        return []
    return _check_money(j, text, visible, "整稿", require_citation=True)
