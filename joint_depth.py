"""Versioned evidence and decision checks for the six-seat cloud review.

Facts are re-extracted from attributed documents. They never count as a reviewer's
response. The author, individual voters and re-export see the same evidence.
"""
from __future__ import annotations

from decimal import Decimal
import re
from unicodedata import normalize

from joint_quality import SOURCE_REF

COLLECTIONS = "下一年度应先核实并改善回款质量，再放行新增扩张投入。"
INVENTORY = "当区域订单走弱且库存持续上升时，应先降低排产并去库存，再评估长期产能。"
_TERMS = {
    "collections": r"销售.{0,12}现金|销售收现|销售收款|销售回款|商品收现|收现额|收款额",
    "receivables": r"应收账款|应收款项",
    "inventory": r"存货",
    "adjust_ar": r"经营性应收",
    "adjust_ap": r"经营性应付",
    "adjust_stock": r"存货.{0,5}(?:减少|调节|调整)",
    "cash_delta": r"现金流[入出]|经营活动流[入出]",
    "industry": r"产量|公布值|公布原值|公报原值|原值|规上工业",
    "industry_values": r"产量|公布值|公布原值|公报原值|原值|规上工业",
}
_RANK = tuple(_TERMS)
_AMOUNT = re.compile(
    r"(?<![\d.])([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*"
    r"(%|(?:万亿|亿|百万|万|千)?(?:元|吨|辆|台|人|套|件|部|平方米|千瓦时))"
)
_COUNTER = re.compile("若|假如|如果|当.{1,24}时|除非|一旦|反之|只有|待.{1,18}(?:再|后)|条件是")
_ACTION = re.compile("扩大|扩张|投资|收缩|放缓|启动|暂缓|调整|暂停|改善|收紧|放行|复核|减产|排产|限产|增产|去库存|压降|增配|恢复|降低")
_SIGNAL = re.compile("订单|负荷|库存|库销比|开工|利用率|回款|应收|毛利|复购|周转|现金流|价格|利润率|产销率|收益率|逾期")
_LIMIT = re.compile("不能|不宜|不足以|未能|无法|缺乏|未见|未证实|不等于|不可|缺少|不代表|不意味|还需|仍需|待核|并不|尚需|不应|不必然|有待")
_DEMAND = re.compile(r"(?:产量|产出).{0,24}(?:表明|证明|反映|说明|导致|意味着).{0,9}(?:需求|供给|供应|产能).{0,6}(?:下滑|减少|收缩|下降|过剩|疲软|走弱|回暖|扩张|增加)")
_RECEIPTS = re.compile(r"(?:经营.*?现金流|现金净流入).{0,16}(?:表明|反映|说明|证明|意味着).{0,8}(?:回款|收款).{0,7}(?:改善|稳定|转好|加快)")


def active(j):
    return type(j.get("research_depth_version")) is int and j["research_depth_version"] in (1, 2)


def focus(run):
    """Do not inject a capital expansion recommendation into unrelated questions."""
    if not active(run.get("joint", {})):
        return ""
    q = run.get("question", "")
    if re.search(r"库存|去库", q) and re.search(r"产能|排产|生产", q):
        return "inventory"
    if re.search("回款|收现|收款", q) and re.search("扩产|扩张|投资|扩建", q):
        return "collections"
    return ""


def new_ids(j):
    return list(dict.fromkeys(sid for row in j.get("review", {}).get("log", []) for sid in row["new_ids"]))


def available(run, visible):
    """A compatible computed value must have *all* its sources in view."""
    from joint_delivery import _usable

    allowed = set(visible)
    return [x for x in _usable(run) if set(x["ids"]) <= allowed]


def links(row):
    return "".join("[" + s + "]" for s in row["ids"])


def evidence_rows(run, visible):
    """One explicit change or an unresolved entry for every supplementary source."""
    fresh = new_ids(run["joint"])
    if not fresh:
        return []
    records = available(run, visible)
    rows = []
    for sid in fresh:
        options = [x for x in records if sid in x["ids"] and x["kind"] in _TERMS]
        options.sort(key=lambda x: _RANK.index(x["kind"]))
        if options:
            row = options[0]
            rows.append(dict(id=sid, kind=row["kind"], refs=row["ids"], text=row["text"], method=row["method"]))
        elif sid in visible:
            rows.append(dict(id=sid, kind="excerpt", refs=[sid], text="仅有摘录，须说明其证据局限", method=""))
        else:
            rows.append(dict(id=sid, kind="unavailable", refs=[], text="本次未完整呈现，不能据此下结论", method=""))
    return rows


def _values(text):
    from joint_engine import _rate_signs

    value = _rate_signs(normalize("NFKC", text).replace("−", "-"))
    return {(Decimal(n.replace(",", "")), unit) for n, unit in _AMOUNT.findall(value)}


def _sentences(body):
    return [s.strip() for s in re.split(r"[。！？\n]", body) if s.strip()]


def trace(run, body, visible):
    """A bare [S] reference cannot satisfy the material-use check."""
    output = []
    for row in evidence_rows(run, visible):
        found, cited = "", False
        for line in _sentences(body):
            refs = {"S" + n for n in SOURCE_REF.findall(line)}
            if row["id"] not in refs or not refs <= set(visible):
                continue
            cited = True
            if row["kind"] in _TERMS:
                if not set(row["refs"]) <= refs or not re.search(_TERMS[row["kind"]], line):
                    continue
                amounts = _values(row["text"])
                if row["kind"].startswith("industry"):
                    # The newest period's growth rate alone does not prove
                    # that the older comparison base was actually considered.
                    amounts = {x for x in amounts if x[1] != "%"}
                    old = re.search(r"(20\d\d)年([\d,.]+)([^、，,\s]+)", row["text"])
                    if old and row["kind"] == "industry_values":
                        if not re.search(old[1] + r"\s*年", line):
                            continue
                        amounts = _values(old[0])
                if not amounts.intersection(_values(line)):
                    continue
            elif row["kind"] != "excerpt" or len(SOURCE_REF.sub("", line)) < 10:
                continue
            found = line
            break
        output.append(dict(**row, cited=cited, sentence=found))
    return output


def conditions(body):
    return [s for s in _sentences(body) if _COUNTER.search(s) and _SIGNAL.search(s) and _ACTION.search(s)]


def writing_rules(run, visible):
    """Construct a finite evidence list, never an example citation or a target vote."""
    rows = [r for r in available(run, visible) if r["verified"] and set(r["ids"]) <= set(visible)]
    allowed = [s["id"] for s in run["sources"] if s.get("original_read") is True and s["id"] in visible]
    field = focus(run)
    if field == "inventory":
        rows = [r for r in rows if r["kind"] in ("industry", "industry_values")]
        if rows:
            allowed = list(dict.fromkeys(sid for row in rows for sid in row["ids"]))
    tags = "".join(f"[{i}]" for i in allowed if re.fullmatch("S[1-9][0-9]*", i))
    parts = ["\n本稿可引公开原文仅有 " + (tags or "无") + "。对话和旧稿中的编号都不作证据。"]
    if field == "inventory" and rows:
        parts.append("事实段逐行使用以下已核数据和各行末尾引文，完整保留两期年份、产量、两个增速和引文。")
        for row in rows[:3]:
            parts.append(row["text"].replace("两期公布值变化", "两期公报原值变化")
                         + "".join(f"[{sid}]" for sid in row["ids"]) + "。")
        parts.append("公报仅能证明产量。不得给企业设减产比例、库存目标值或预测数。"
                     "其余段落不写数字和引文。说明订单与价格如何区分供需假设，"
                     "写出订单和库存反向变化时两种排产动作、现金占用与丢单代价、长期投资复核条件。")
    elif field == "collections":
        parts.append("每个新增表的年份和引用各用一句。提出对回款压力的替代解释和可排除它的指标。"
                     "明确应先核对的项目、具体动作、放行条件及误判代价。")
    return "\n".join(parts)


def voting_rules(j, ids):
    """Name every required line without proposing a position for any seat."""
    props = j.get("propositions", [])
    count = 1 + len(props) + len(ids)
    output = [f"\n严格输出{count}行。只投一张整稿票。第1行用同意、保留或退回，紧跟竖线｜和具体理由，禁止用句号分隔。"]
    if j.get("opinion_protocol") == 1:
        output = [f"\n严格输出{count + 1}行。首行评价正文，第二行写有原文依据的独立观点。"]
    if ids:
        output.append("接着依次写" + "、".join(ids) + "，每行按 编号：处置词，具体事实或仍缺什么。只写处置词无效，逗号不可写竖线。")
    if props:
        output.append("最后按" + "、".join(p["id"] for p in props) +
                      "每项一行。立场须附指定引文及机制或反例。增速比较按带符号数值大小判断。")
    return "".join(output)


def _quota_claim(sentence):
    # Industry output is not a plant's target. A historical percentage can
    # be correct yet lack any evidential basis as a recommended action.
    return bool(re.search(
        r"(?:建议|应当|计划|目标|宜|企业应|预计|可将|参考).{0,18}"
        r"(?:减产|增产|削减|调减|下调|收缩|压降|降低|削去|上调|削产|排产|库存目标|控制在)"
        r"[^，；。]{0,15}\d+(?:\.\d+)?\s*[%％]", sentence))


def quality_gaps(run, body, visible):
    from joint_ballot_quality import draft_amount_warnings

    j = run["joint"]
    alerts = draft_amount_warnings(j, body, visible)
    field = focus(run)
    if j.get("decision_guard_version") == 1:
        unknown = {"S" + n for n in SOURCE_REF.findall(body)} - set(visible)
        if unknown:
            alerts.append("下列引用未在本轮资料中找到，请删除无依据的表述或重新取证。" +
                          "".join(f"[{sid}]" for sid in sorted(unknown)))
        if field == "inventory" and any(_quota_claim(s) for s in _sentences(body)):
            alerts.append("行业公报不足以确定单家企业的排产或库存调整比例，请先验证企业订单与可用库存。")
    if field and not conditions(body):
        alerts.append("需把可观察的经营信号与触发后的具体行动写在同一条件句。")
    if field and not _LIMIT.search(body):
        alerts.append("需解释数据的局限或仍待验证的替代解释。")
    for s in re.split(r"[。！？；\n]", body):
        if not _LIMIT.search(s) and (_DEMAND.search(s) or _RECEIPTS.search(s)):
            alerts.append("仅凭总量变化不能判定单一经营原因，需补充直接证据或改为待验证假设。")
    if not j.get("review", {}).get("revised"):
        kinds = {x["kind"] for x in available(run, visible)}
        if field == "collections" and "cash" in kinds and "collections" not in kinds:
            alerts.append("决策涉及回款，需补查销售收现及营运资金，不能以经营净现金流代替收款。")
        if field == "inventory" and "industry_values" in kinds:
            alerts.append("两期原值变化与官方同比有差异，需补查历史基数并核对统计口径。")
    else:
        for row in trace(run, body, visible):
            if row["kind"] not in ("excerpt", "unavailable") and not row["sentence"]:
                alerts.append(f"补查 [{row['id']}] 未在正文同句列明指标、可核数值及相应来源。")
    return list(dict.fromkeys(alerts))


def desk(run, index):
    """Direct each desk to test a different explanation of this decision."""
    field = focus(run)
    if field == "collections":
        return ("扩张的增量收益与停止条件", "终端需求与渠道赊销的替代解释", "应收和存货周转的现金占用",
                "区分销售收现与经营净现金流", "现金预算能否覆盖投资和偿债", "反驳优先方案并提出反转信号")[index]
    if field == "inventory":
        return ("短期排产与不可逆产能投资", "供给限制和需求变化两种假设", "订单、发运、库销比如何共同验证",
                "区分统计口径与现金占用", "产能利用率与停复产边际成本", "提出能推翻原决策的反向信号")[index]
    return ""


def guidance(run, visible, *, revision=False):
    from joint_ballot_quality import amount_guide

    j = run["joint"]
    parts = [amount_guide(j, visible)]
    if revision:
        rows = evidence_rows(run, visible)
        for r in rows:
            if r["refs"]:
                tags = "".join(f"[{s}]" for s in r["refs"])
                parts.append(f"补查 {tags}　{r['text']}")
    if focus(run) == "inventory":
        parts.append("检验供给收缩和需求走弱两种解释。产量不能判定其原因。区分短期排产和长期产能承诺。")
        if revision:
            parts.append("补查年份须写明最早一年及其对应产量。每组原值之比单列起止年份、两份公报引文和原值字样。")
    elif focus(run) == "collections":
        parts.append("明确回款与扩张顺序。净现金流、销售收款、应收余额和间接法调整项口径不同。")
        if revision:
            parts.append("解释资金占用的机制，区分期末余额和调节项。金额按已核表述直接引用，降幅勿叠加负号。")
    return "\n".join(part for part in parts if part)


def report_sections(run, visible):
    j = run["joint"]
    body = j["draft"]
    result = []
    if j.get("review", {}).get("revised"):
        lines = []
        for row in trace(run, body, visible):
            label = "原句及数值可定位" if row["kind"] in _TERMS else "仅定位到引文"
            state = label if row["sentence"] else "仅找到引用，待核实" if row["cited"] else "未在主笔正文定位"
            lines.append(f"新增 [{row['id']}]　{state}\n{row['text']} " + "".join(f"[{s}]" for s in row["refs"])
                         + ("\n主笔原句　" + row["sentence"] if row["sentence"] else ""))
        if lines:
            result.append(dict(title="补查怎样影响修订稿", text="\n\n".join(
                ["逐条核对新增资料和修订稿。原句匹配只确认数值与引文位置，因果解释仍需审议。", *lines])))
    if focus(run):
        actions = conditions(body)
        if j.get("decision_guard_version") == 1:
            actions = [s for s in actions if {"S" + n for n in SOURCE_REF.findall(s)} <= set(visible)
                       and not (focus(run) == "inventory" and _quota_claim(s))]
        if actions:
            result.append(dict(title="决策条件与反向信号", text="\n\n".join(
                ["以下是主笔提出的条件性建议。六席的分项表决另列。", *actions[:4]])))
    return result
