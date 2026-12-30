"""Bounded public search directions. Never send a question or upload as a query."""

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


_DIRECTIONS = (
    ("经营与市场变化", "主营业务 产品 订单 需求", "业务|销量|订单|产品|经营|需求"),
    ("竞争与战略", "市场竞争 技术 研发 发展战略", "市场|战略|竞争|技术|研发|份额|创新"),
    ("投资与项目", "投资 公告 项目 进展", "投资|项目|收购|并购|参股|入股|扩产|资本开支"),
    ("资金与回报", "经营现金流 营业收入 利润 回款", "收入|营收|利润|财务|回款|毛利|现金|盈利|成本"),
    ("政策与风险", "政策 风险 监管 合规", "风险|政策|监管|合规"),
)


def followup_tasks(run):
    """Two targeted lookups, with a sector-specific baseline for industries."""
    question = run["question"]
    scope = run["joint"]["professional_basis"]["scope"]
    ranked = sorted(_DIRECTIONS, key=lambda row: (
        match.start() if (match := re.search(row[2], question)) else len(question) + 1
    ))
    chosen = ranked[:2]
    if scope["kind"] == "industry":
        chosen[1] = ("行业供需与规模", "行业 产量 需求 市场规模 增速", "")
    amendment = run["joint"].get("refresh") or {}
    if amendment.get("seat_followup") == 1:
        # Only predefined public lookup terms can leave the project. The
        # original question, private excerpts and model prose never do.
        from joint_seat_sources import _focus
        terms = _focus(question)
        gaps = amendment["seat_gaps"]
        if amendment.get("seat_issues"):
            gaps += " " + amendment["seat_issues"]
        missing = [word for word in _focus(gaps) if word not in terms]
        if terms:
            chosen[0] = ("追问重点 · " + "、".join(terms[:3]), " ".join(terms[:4]), "")
        if missing:
            chosen[1] = ("首轮待核 · " + "、".join(missing[:3]), " ".join(missing[:4]), "")
    return [dict(topic=topic, query=query) for topic, query, _ in chosen]


def followup_rows(run, searcher, query):
    """Discover in the same public index as the first edition, with no extra model step."""
    from joint_search import SearchSession
    j = run["joint"]
    session = getattr(searcher, "seat_session", searcher)
    if (j["refresh"].get("seat_followup") == 1 and isinstance(SearchSession, type)
            and isinstance(session, SearchSession)):
        from joint_seat_sources import discover, read
        from providers import ServiceError
        try:
            leads = discover(session, j["target"], query)
            seen = {row.get("url") for row in run["sources"]}
            selected = [n for n, row in enumerate(leads, 1) if row["url"] not in seen][:2]
            if not selected:
                return []
            return read(session, j["target"], query, leads, selected)
        except ServiceError:
            raise
        except (OSError, ValueError):
            # A failed public read contributes no new evidence. The caller
            # still enforces cancellation, authorization and spend errors.
            return []
    if j["refresh"]["protocol"] == 2 and hasattr(searcher, "prefer_existing_articles"):
        searcher.prefer_existing_articles(run)
    return searcher(j["target"], query, limit=2)[:2]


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
