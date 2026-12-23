"""Bounded public filing directions for a fresh review of a listed issuer."""

import re

from joint_supplement import _EXPENSES, _FINANCE, _PURCHASES


# The order is also the tie-breaker. The operations reader returns two
# independent tables per filing, e.g. “组合” includes 内销/外销, not only 境外.
_TOPICS = (
    ("产品与地区收入构成", "年报全文 专项组合", "地区|区域|内销|外销|国际|出口|海外|境外|产品结构|品类"),
    ("购建长期资产支付的现金", _PURCHASES, "扩产|扩建|购建|资本开支|资本支出|设备投资|固定资产|产能"),
    ("实物产销存与分行业收入", "年报全文 专项量价", "销量|产量|量价|库存|产销|订单|扩产|产能"),
    ("经营收现与营运资金", "年报全文 专项回款", "现金流|回款|收现|营运资金|周转|现金净额"),
    ("合并利润表期间费用", _EXPENSES, "利润|费用|盈利|成本|研发"),
    ("销售渠道收入与毛利", "年报全文 专项渠道", "销售模式|渠道|毛利|代工|经销|分销|直销"),
    ("偿债能力与应收存货", "年报全文 专项资金", "应收|负债|杠杆|偿债|存货|资产结构|杜邦"),
)


def tasks(run):
    """Use the question only for ordering, never as a query or a new issuer."""
    from joint_search import _target, _text, _YEAR
    from subject_scope import resolve_scope

    target = _text(run.get("joint", {}).get("target"), 2048)
    if not target or len(_YEAR.findall(target)) != 1:
        return []
    scope = resolve_scope(target)
    if scope["kind"] not in ("listed", "company") or len(scope["subjects"]) != 1:
        return []
    identity = _target(target, "")
    if not identity or identity[2]:
        return []
    question = run.get("question") or ""
    ranked = sorted(_TOPICS, key=lambda row: not re.search(row[2], question))
    return [dict(topic="营业收入与归母净利润", query=_FINANCE)] + [
        dict(topic=topic, query=query) for topic, query, _ in ranked[:5]
    ]
