"""Cash claims for new research v2 only. A missing measure stays unverified."""
from __future__ import annotations

from decimal import Decimal
import re


_NET = (r"(?:经营(?:活动(?:产生的?)?)?(?:净)?现金流(?:量)?(?:净额)?|现金流(?:量)?净额"
        r"|(?<!投资)(?<!筹资)现金流(?=同比|增长|下降|改善|加快|[+\-−\d]))")
_RECEIPTS = r"销售商品、?提供劳务收到的现金|销售(?:商品)?(?:收现|收款|回款)(?:额|金额)?|收现额"
_AR = r"应收账款(?:余额)?"
_TIMING = (r"(?:回款|收款|收现|应收账款)(?:的)?(?:时间|周期|速度|效率|质量|情况|能力|风险|节奏|周转|天数|率)"
           r"|账期|账龄|周转天数|回款|收款效率")
_NOTICE = {
    "cash": (_NET, "经营现金流净额变化须引用已核验的年报原值和同比。"),
    "collections": (_RECEIPTS, "销售收现变化须引用合并现金流量表的销售收款行。"),
    "receivables": (_AR, "应收账款余额变化须引用合并资产负债表的期初与期末数。"),
    "timing": (_TIMING, "回款周期、效率和质量仍待核实，经营净现金流、销售收现或应收余额均不足以证明。"),
}
_CHANGE = re.compile(
    r"提升|增强|提高|上升|增[长幅加]|微增|降[低幅]|下降|微降|减少|改善|好转|扩大|下滑|"
    r"恶化|加速|变快|放缓|加快|变慢|延长|缩短|拉长|稳定|持平|稳健|转好|优化|"
    r"明显|大幅|更快|更慢|偏慢|偏快|变差|已|变短|变长|良好|健康|显著|缓慢|"
    r"达到|超过|等于|少于|[一二三四五六七八九十百两]+天|[+\-]?\d[\d,.]*\s*(?:[%％天日]|(?:万|亿|千)?元)"
)
_CAUTION = re.compile(
    r"无法|未能|不能|不足以|不可|未证实|待核|待验证|未给出|未明确|未明示|未披露|缺少|缺乏|"
    r"未见|尚无|难以|不代表|不意味|无从|不等于|有待|不宜认定|需要?核实|不一定|尚待"
)
_CONDITION = re.compile(r"若|假如|假设|如果|仅当|一旦|除非|只有|以便|条件为|当.+时|待.{1,20}(?:后|再)")
_PLAN = re.compile(r"(?:建议|宜|应当|优先|务必|应(?!收)|需要?|计划|目标|跟踪|关注|拟|有望).{0,12}$")
_RATE = re.compile(r"(?<![.\d])([+\-−]?\d+(?:\.\d+)?)\s*[%％]")


def active(run):
    from joint_decision import active as decisions

    version = run.get("joint", {}).get("research_depth_version")
    # Preserve the actual evidence scope used by earlier voting prompts.
    guard = run.get("joint", {}).get("vote_guard_version")
    return (type(version) is int and version == 2) or (
        type(guard) is int and guard in (1, 2) and decisions(run)
    )


def is_cash_trigger(trigger):
    return trigger == "现金流|回款" or any(trigger == pattern for pattern, _ in _NOTICE.values())


def _facts(run, visible=None):
    # _usable recomputes original cells, rejects conflicting or unverified data.
    # No cached model statement, generated check or reviewer vote counts here.
    from joint_delivery import _usable

    allowed = None if visible is None else set(visible)
    return {f["kind"]: f for f in _usable(run) if f["kind"] in _NOTICE
            and (allowed is None or set(f["ids"]) <= allowed)}


def cash_boundaries(run):
    if not active(run):
        return []
    q = run.get("question", "") + " " + run["joint"].get("context", "")[:170]
    evidence = _facts(run)
    scopes = []
    if re.search("现金流", q):
        scopes.append("cash")
    if re.search(r"回款|收现|收款", q):
        scopes.append("collections")
    if re.search(r"应收账款|回款", q):
        scopes.append("receivables")
    if re.search(_TIMING, q):
        scopes.append("timing")
    return [_NOTICE[kind] for kind in scopes if kind not in evidence]


def _assertion(clause, match):
    """Qualifiers must apply locally. A later recommendation cannot erase a prior fact."""
    prefix, suffix = clause[:match.start()], clause[match.end():]
    if _CONDITION.search(prefix) or _CAUTION.search(prefix[-16:]) or _CAUTION.match(suffix):
        return False
    if re.fullmatch(r"则", prefix.strip()) and re.match(r"改善(?:是|为)当务之急", suffix):
        return False
    if _PLAN.search(prefix) and not re.search("已经|已然|同比|实际|证实", suffix):
        return False
    if re.match(r"(?:尚|仍)?(?:有待|待核|需核|未能|尚未|还需)", suffix):
        return False
    return bool(_CHANGE.search(suffix) or re.search(
        r"(?:已|明显|大幅|实际)(?:提升|改善|缩短|加快)(?:了)?$|(?:确认|核实|证实)(?:了)?$", prefix))


def _claim_valid(kind, fact, clause, match, citations):
    if not fact or not set(fact["ids"]) <= citations:
        return False
    # Verify an explicitly stated signed growth rate against its own metric,
    # never a nearby percentage from another line in the same filing.
    tail = clause[match.end():]
    if pct := _RATE.search(tail):
        if not fact.get("percent") or "百分点" in tail:
            return False
        rate = Decimal(pct[1].replace("−", "-"))
        if re.search(r"下降|减少|下滑|降幅|微降|下跌", tail[:pct.start()]):
            if rate < 0:
                return False
            rate = -rate
        if rate != Decimal(fact["percent"]):
            return False
    if kind in ("cash", "collections") and fact.get("percent"):
        rate = Decimal(fact["percent"])
        if rate <= 0 and re.search(r"上升|增长|增加|微增", tail):
            return False
        if rate >= 0 and re.search(r"下滑|下降|减少|微降", tail):
            return False
    return True


def _direct_explanation(run, clause, citations, visible):
    """Recognize a narrowly worded issuer explanation, not a speed or quality claim."""
    from joint_engine import digest
    from official_transport import original_url

    claim = re.fullmatch(
        r"(?:公司称|公司解释称|年报称)?经营(?:活动)?现金流(?:量)?(?:净额)?"
        r"(增长|下降|增加|减少)主要(?:是|因|由于)(?:销售)?回款(增加|减少)", clause.strip()
    )
    if not claim:
        return False
    wording = (r"经营(?:活动)?现金流(?:量)?(?:净额)?" + claim[1] +
               r"(?:\d+(?:\.\d+)?%)?，主要(?:是|因|由于)(?:[^。；！？否不未]{1,28}，)?销售回款" + claim[2] + r"[。；]")
    for s in run.get("sources", []):
        if s.get("id") not in citations or visible is not None and s["id"] not in visible:
            continue
        excerpt = s.get("excerpt", "")
        if (s.get("original_read") is True and not s.get("joint_upload") and original_url(s.get("url"))
                and s.get("content_hash") == digest([s["url"], excerpt])
                and s.get("text") == excerpt
                and re.search(wording, excerpt)):
            return True
    return False


def _net_from_statement(run, visible, citations, fact):
    """Accept a direction from a balanced statement only when the two
    raw net amounts also match the verified annual summary in yuan."""
    from unicodedata import normalize
    from joint_delivery import _usable
    from joint_factcheck import _source, _num
    from joint_checks import _ROW, _UNIT
    from joint_units import _CASH, _UNITS
    from joint_ratios import _annual_table

    if not fact or len(fact["ids"]) != 1:
        return None
    rows = {row["kind"]: row["ids"] for row in _usable(run)
            if row["kind"] in ("cash_delta", "cash_bridge")}
    ids = rows.get("cash_delta")
    if not ids or ids != rows.get("cash_bridge") or not set(ids) <= citations:
        return None
    if visible is not None and not set(ids) <= set(visible):
        return None
    amounts = {}
    for src in run["sources"]:
        key = src.get("id")
        if key not in ids + fact["ids"]:
            continue
        entry = _source(src, normalize("NFKC", run["joint"]["target"]))
        if not entry or key in amounts:
            return None
        kind, year, text = entry
        units = _UNIT.findall(text)
        if len(units) != 1 or units[0] not in _UNITS:
            return None
        if kind == "composition":
            pairs = _CASH.findall(text)
        elif kind == "filing":
            _, body = _annual_table(year, text)
            pairs = _ROW.findall(body)
        else:
            return None
        values = [(year, _num(a) * _UNITS[units[0]], _num(b) * _UNITS[units[0]])
                  for label, a, b, *_ in pairs if label == "经营活动产生的现金流量净额"]
        if len(values) != 1:
            return None
        amounts[key] = values[0]
    if len(amounts) == 2 and len(set(amounts.values())) == 1:
        return dict(ids=ids, percent=fact["percent"])
    return None


def cash_unsupported(run, body, visible=None):
    """Require a matching original in the assertion's own sentence. Timing
    and quality have no audited basis in the current statement extractors."""
    if not active(run):
        return []
    from joint_quality import SOURCE_REF

    evidence = _facts(run, visible)
    issues = []
    for sentence in re.split(r"[。！？!?\n]", body):
        citations = {"S" + m[1] for m in SOURCE_REF.finditer(sentence)}
        raw = SOURCE_REF.sub("", sentence)
        for clause in re.split(r"[，；;]|(?<!\d),|,(?!\d)", raw):
            if _direct_explanation(run, clause, citations, visible):
                continue
            # Remove a precise receipt label before checking broad '回款';
            # a sales amount does not authorize conclusions about collection speed.
            timing = re.sub(r"销售回款(?=(?:额|金额|同比|为\s*\d|[+\-]?\d))", "销售收现额", clause)
            if any(_assertion(timing, m) for m in re.finditer(_TIMING, timing)):
                issues.append(_NOTICE["timing"][1])
            for kind in ("cash", "collections", "receivables"):
                label, notice = _NOTICE[kind]
                for match in re.finditer(label, clause):
                    if not _assertion(clause, match):
                        continue
                    if kind == "cash" and clause[match.end():].startswith(("入", "出", "表")):
                        continue
                    if kind == "receivables" and clause[match.end():].startswith(("周转", "账龄")):
                        continue
                    # Compare each metric only with its own direction. In
                    # "销售收现下降而经营现金流增加", the two can diverge.
                    other = re.search(
                        rf"(?:但|而|且|同时|与|和)(?:{_NET}|{_RECEIPTS}|{_AR})",
                        clause[match.end():],
                    )
                    part = clause
                    if other and _CHANGE.search(clause[match.end():match.end() + other.start()]):
                        part = clause[:match.end() + other.start()]
                    fact = evidence.get(kind)
                    if kind == "cash" and fact and not set(fact["ids"]) <= citations and not _RATE.search(part):
                        fact = _net_from_statement(run, visible, citations, fact)
                    if not _claim_valid(kind, fact, part, match, citations):
                        issues.append(notice)
    return list(dict.fromkeys(issues))
