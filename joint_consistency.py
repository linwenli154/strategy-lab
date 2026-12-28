"""Deterministic second reading of attributed annual evidence.

Flag narrow, falsifiable statements. A flag never supplies a vote, changes the
manuscript or treats a forecast or a segment as consolidated annual history.
"""

from collections import Counter, defaultdict
from datetime import date
from fractions import Fraction
import re
from typing import NamedTuple
from unicodedata import normalize

from joint_checks import _YOY
from joint_cross import _eligible, comparisons
from joint_factcheck import _num, _rounded, _source
from joint_finance import _read
from joint_professional import _sources


# Match only the specified measure. A bridge for net cash cannot refute
# "产品经营现金流未披露" or "未提供现金流预测".
_ALIASES = {
    "cash": ("经营现金流净额", r"经营(?:活动|性)?(?:产生的)?(?:现金流量?|净现金流量?)(?:净额)?"),
    "revenue": ("营业收入", r"营业收入|营收"),
    "profit": ("归母净利润", r"归母净利(?:润)?|归属于上市公司股东的净利润"),
    "other": ("扣非归母净利润", r"扣非归母净利(?:润)?|归属于上市公司股东的扣除非经常性损益的净利润"),
}
_MISSING = r"(?:(?:尚未|并未|没有|未)(?:能)?(?:提供|披露|公布|列示|取得|给出|找到|见到)|缺少|缺乏|未见)"
_UP = "增长|增加|上升|上涨|提升|提高|回升|上行"
_DOWN = "下降|减少|下滑|下跌|降低|回落|萎缩"
_MOVEMENT = re.compile(
    rf"(?:数据)?(?:(?:较上年|较去年|比上年|同比|较上期)?(?:实际)?"
    rf"(?P<word>{_UP}|{_DOWN}|持平|不变)(?!率|幅度|速度|的原因|空间|可能)(?:了)?"
    r"(?:(?:约为?|近|超过|逾|不足)?(?P<rate>[+-]?\d{1,5}(?:\.\d{1,4})?)%)?"
    r"|同比(?:为)?(?P<signed>[+-]?\d{1,5}(?:\.\d{1,4})?)%)"
)
_EXCLUDE = re.compile(
    "若|假如|假设|预计|预期|预测|可能|情景|方案|计划|未来|下一年|明年|后年|前年|去年同期|"
    "上年度|上年同期|上期数据|季度|季报|半年|月度|累计|环比|单季|下半年|滚动|年化|"
    "分部|分项|分地区|分产品|板块|子公司|母公司单体|分公司|境外|海外|海外业务|项目|增量|渠道|同业|"
    "反例|误称|误写|错误|有误|并非|并不是|并没有|不应|不宜|不足以|不能|无法断言|不可|不代表|"
    "未必|未能证明|未能说明|尚不能|不等于|待验证|尚待|有待|是否|并未说明|并未证明|"
    "有人认为|据说|原稿|草稿|审稿|质疑|引述|驳斥|不成立|没有证据|未经核实|如果|条件下"
)
_EXPANSION = re.compile(
    r"(?:因此|所以|据此|故|从而|足以证明|足以说明|表明|意味着|证明|说明|就|便|即|即可判定)"
    r"(?:公司|企业|我们|本公司)?(?:应当|应该|应|可以|可|适宜|适合|必须|建议|具备|足以|宜)"
    r"(?:直接|立即|立刻|马上|无条件|全面|加快|进一步|大幅|进行|启动|支持|推进){0,3}"
    r"(?:扩产|扩大产能|扩建产线|新增产能|新建产线|增加产能|扩张产能)"
)
_INDUSTRY_INFERENCE = re.compile(
    r"(?:证明|足以说明|意味着|说明|导致|表明|因此)(?:行业|本地|企业|公司|市场|本公司)?"
    r"(?:的)?(?:需求|订单|销量|利润|产能)(?:必然|一定|也|同步|已经|将)?"
    r"(?:下滑|萎缩|下降|走弱|增长|上涨|回暖|改善|过剩|不足|疲软|减少|增加|降低)"
)


class _Metric(NamedTuple):
    year: int
    sid: str
    name: str
    pattern: str
    text: str
    percent: Fraction | None
    sector: bool


def _verified(run, visible, *, previous_industry=False):
    """Hidden originals can veto an inconsistency, never supply the correction."""
    joint = run.get("joint") or {}
    study = joint.get("professional_basis", run.get("study")) or {}
    scope = study.get("scope") or {}
    target = normalize("NFKC", joint.get("target") or "").strip()
    label = normalize("NFKC", scope.get("label") or "").strip()
    if (
        not target
        or " vs " in target
        or scope.get("options")
        or scope.get("requires_pair")
        or scope.get("kind") in ("group", "comparison", "benchmark", "topic", "materials")
        or (label and not (target == label or target.startswith(label + " ")))
    ):
        return
    years = {int(y) for y in re.findall(r"(?<!\d)(20\d\d) *年", target)}
    if len(years) > 1:
        return
    sector = scope.get("kind") == "industry"
    if previous_industry:
        if not sector or len(years) != 1:
            return
        years = {next(iter(years)) - 1}
    issuer = re.split(r"[ (]", target)[0]
    base = re.sub(r"^(?:全国|中国|国内)", "", label or issuer)
    base = re.sub(r"(?:行业|产业|市场|赛道)$", "", base)
    if sector and (
        study.get("brief", {}).get("region") not in (None, "", "全国", "中国", "国内", "中国大陆")
    ):
        return
    docs = list(_sources(run))
    counts = Counter(s["id"] for s in docs)
    docs = [s for s in docs if _eligible(s, counts)]
    if any(x["label"].endswith("数据冲突") for x in comparisons(docs)):
        return
    observations = defaultdict(list)
    editions = set()
    for s in docs:
        data = _source(s, target)
        if not data:
            continue
        kind, year, text = data
        if (years and year not in years) or sector != (kind == "industry"):
            continue
        pub = date.fromisoformat(s["published_at"])
        if pub > date.today() or pub.isoformat() != s["published_at"]:
            continue
        sid = s["id"]
        if sector:
            for raw, amount, unit, direction, rate in _YOY.findall(text):
                topic = raw.removeprefix("全国").removeprefix("规模以上工业")
                if not base or topic != base + "产量":
                    continue
                editions.add(pub)
                pct = _num(rate) * (-1 if direction == "下降" else 1)
                pattern = rf"(?:规模以上工业)?(?:{re.escape(base)})?产量"
                fact = f"{year}年{raw}{amount}{unit}，官方同比{direction}{rate}%"
                metric = _Metric(year, sid, topic, pattern, fact, pct, True)
                observations[topic].append(((amount, unit, pct), metric))
            continue
        part = _read(s, [issuer], years)
        if not part:
            continue
        _, _, pub, cells = part
        if not cells:
            return
        for key, (name, pattern) in _ALIASES.items():
            if key not in cells:
                continue
            editions.add(pub)
            current, old = cells[key]
            unit = cells["unit"]
            pct = 100 * (current / old - 1) if old > 0 else None
            amount = _rounded(current, 6).rstrip("0").rstrip(".")
            detail = f"{issuer}{year}年{name}{amount}{unit}"
            if pct is not None:
                detail += f"，同比{_rounded(pct)}%"
            metric = _Metric(year, sid, name, pattern, detail, pct, False)
            observations[key].append(((current, old, unit), metric))
    if len(editions) != 1:
        return
    for group in observations.values():
        if len({value for value, _ in group}) != 1:
            continue
        shown = next((x for _, x in group if x.sid in visible), None)
        if shown:
            yield shown, issuer


def _claims(text):
    text = normalize("NFKC", text).replace("−", "-")
    text = re.sub(r"\[S[1-9]\d*\]|[ \t*#]", "", text)
    for sentence in re.split(r"[。;!\n]|(?<=\?)", text):
        if not sentence or re.search('[?「」“”"《》]', sentence):
            continue
        yield sentence.strip("-•·")


def _flags(sentence, m, issuer):
    # Consider only direct statements about the measured period. Be conservative
    # about ambiguous case studies, competing companies and forward scenarios.
    if any(int(y) != m.year for y in re.findall(r"(20\d\d)年", sentence)):
        return
    if _EXCLUDE.search(sentence.replace(issuer, "")) or re.search(
        r"(?<!较)(?<!比)(?:上年|去年|上期)", sentence
    ):
        return
    who = re.escape(issuer)
    subject = rf"(?:{who}(?:\(\d{{6}}\))?|公司|本公司|该公司|企业|公司年报|年报|原文|资料|数据|合并|本期|当期|全年|本年|实际|的|全国|官方|统计局|公报|{m.year}年)"
    metric = rf"(?:{m.pattern})"
    prefix = (
        rf"(?:^|[,、:｜|]|但|且|而|及|和|同时|其中|以及|然而|显示|可见|根据|仅凭|仅因|由于){subject}{{0,6}}"
    )
    after = r"(?:的)?(?:实际值|数据|数值|金额|具体数据|总额)?"
    missing = rf"(?:{_MISSING}{subject}{{0,5}}{metric}{after}|{metric}{after}(?:尚|仍|也)?(?:{_MISSING}|缺失|缺乏|未列明|没有披露))"
    if re.search(prefix + missing + r"(?=$|[,、:]|但|而|且|因此|所以|也)", sentence):
        yield "missing", f"原文已披露{m.name}，稿件误列为缺失", "请引用已披露的年度数据，另列尚缺的证据。"
    match = re.search(prefix + metric, sentence)
    if not match:
        return
    tail = sentence[match.end() :]
    if change := _MOVEMENT.match(tail):
        word = change["word"] or ""
        if change["signed"]:
            number = _num(change["signed"])
            direction = (number > 0) - (number < 0)
        else:
            direction = 1 if re.fullmatch(_UP, word) else -1 if re.fullmatch(_DOWN, word) else 0
        pct = m.percent
        if pct is not None and not (m.sector and re.search("推算|原值|重算|复算|估算", sentence)):
            if (pct > 0) - (pct < 0) != direction:
                yield "direction", f"{m.name}的变动方向与原文相反", f"稿件写作“{change[0]}”，请复核增减方向。"
            elif (value := change["rate"] or change["signed"]) and not re.search(
                "约|近|逾|超过|不足|以上|以下|左右", tail
            ):
                places = len(value.partition(".")[2])
                if _num(_rounded(abs(pct), places)) != abs(_num(value)):
                    yield (
                        "rate",
                        f"{m.name}的同比幅度与原文不符",
                        f"稿件写作“{word}{value}%”，请复核年度基数和指标。",
                    )
    if re.match(r"(?:率|占比|预测|增速|明细|预算|目标|波动|质量|风险)", tail):
        return
    if _EXPANSION.search(tail) and not re.search(
        "订单|在手合同|瓶颈|产线负荷|利用率|验证后|核实后|方可", sentence
    ):
        yield "inference", "单项指标不足以直接支持扩产", "扩产须核对订单、库存消化、产能利用率与项目现金流。"
    if m.sector and _INDUSTRY_INFERENCE.search(tail):
        yield (
            "inference",
            "行业产量不能单独证明需求或企业订单变化",
            "需要核对同期订单、渠道库存、价格和企业实际销量。",
        )


def audit(run, text, visible):
    """Return actionable contradictions, never infer approval from an empty list."""
    if not isinstance(text, str) or not text.strip() or not visible:
        return []
    allowed = {sid for sid in visible if isinstance(sid, str)}
    claims = list(_claims(text))
    result = {}
    for metric, issuer in _verified(run, allowed):
        for sentence in claims:
            for kind, issue, remedy in _flags(sentence, metric, issuer):
                result.setdefault(
                    issue, dict(kind=kind, ids=[metric.sid], text=metric.text + "。" + remedy, issue=issue)
                )
    return list(result.values())
