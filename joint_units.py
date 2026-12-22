"""Exact RMB amounts supported by visible, independently checked statement rows.

The caller gates this helper by study version. Pass the intersection of the
seat's visible IDs and the exact citations of the sentence being checked.
"""

from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP, localcontext
import re
from unicodedata import normalize

from joint_checks import _NUMBER, _UNIT
from joint_depth import available
from joint_factcheck import _source
from joint_supplement import depth_rows

_UNITS = {
    "元": 1,
    "千元": 1_000,
    "万元": 10_000,
    "百万元": 1_000_000,
    "亿元": 100_000_000,
    "万亿元": 1_000_000_000_000,
}
_DEPTH = {
    "应收账款": "receivables",
    "存货": "inventory",
    "存货的减少": "adjust_stock",
    "经营性应收项目的减少": "adjust_ar",
    "经营性应付项目的增加": "adjust_ap",
}
_CASH = re.compile(
    r"(销售商品、提供劳务收到的现金|经营活动现金流入小计|经营活动现金流出小计|经营活动产生的现金流量净额)"
    rf" (-?{_NUMBER}) (-?{_NUMBER})(?= |$)"
)


def _pairs(year, text, approved):
    # _source and available() already enforced issuer, document, unit, year,
    # full excerpt grammar, integrity and per-row verification. Read cells
    # from the excerpt, never from the rounded prose or a model's answer.
    if text.startswith("合并现金流量表 "):
        units = _UNIT.findall(text)
        if len(units) != 1:
            return
        for label, current, previous in _CASH.findall(text):
            if label == "销售商品、提供劳务收到的现金":
                if "collections" not in approved:
                    continue
            elif not {"cash_delta", "cash_bridge"} <= approved:
                continue
            yield current, previous, units[0]
    else:
        for label, pair in depth_rows(text, year).items():
            if _DEPTH.get(label) in approved:
                yield pair


def _spell(value):
    # Same canonical spelling as quantities(), including integer zeroes.
    raw = format(value, "f")
    return raw.rstrip("0").rstrip(".") if "." in raw else raw


def _amounts(result, pair):
    current, prior, unit = pair
    a = Decimal(current.replace(",", "")) * _UNITS[unit]
    b = Decimal(prior.replace(",", "")) * _UNITS[unit]
    # “减少 X 元” uses the magnitude. Never strip a sign on a table cell.
    for yuan in {a, b, a - b, abs(a - b)}:
        for name, factor in _UNITS.items():
            result.add((_spell(yuan / factor), name))
        # Work from the original decimal cell (or exact difference). Never
        # derive 万元 from an already rounded 亿元 value.
        for unit_name in ("万元", "亿元"):
            factor = _UNITS[unit_name]
            if abs(yuan) >= factor:
                rounded = (yuan / factor).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                result.add((_spell(rounded), unit_name))


def exact_amounts(run, visible) -> set[tuple[str, str]]:
    """Reread original cells only for nonconflicting, visible, approved rows."""
    allowed = set(visible or ())
    if not allowed:
        return set()
    approved = defaultdict(set)
    for row in available(run, allowed):
        if row["verified"] and len(row["ids"]) == 1 and row["ids"][0] in allowed:
            approved[row["ids"][0]].add(row["kind"])
    result = set()
    target = normalize("NFKC", str(run.get("joint", {}).get("target", "")))
    with localcontext() as ctx:
        ctx.prec = 56
        for src in run.get("sources", ()):
            if not isinstance(src, dict) or src.get("id") not in approved:
                continue
            entry = _source(src, target)
            if entry and entry[0] == "composition":
                for pair in _pairs(entry[1], entry[2], approved[src["id"]]):
                    _amounts(result, pair)
    return result
