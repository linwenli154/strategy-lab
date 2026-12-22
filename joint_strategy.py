"""Decision-specific strategy workpaper. No network, generated opinions or votes.

Use the same current-turn scope and method cards as the research brief.  A
strategy suggestion never becomes a verified fact or a recommendation from a
panelist. Only row-level observations may cite sources.
"""

from collections import Counter
from decimal import Decimal
import re
from unicodedata import normalize

from joint_cross import _eligible, comparisons
from joint_factcheck import _source, facts
from method_advisor import CARDS, decision_text, recommend, valid_codes
from subject_labels import REGION


# Each entry contains the local test, the tempting but unsuitable shortcut,
# and one search focus for each of the six research roles.
_TESTS = {
    "forces": (
        "逐项核对同行降价、新进入者成本、替代产品总成本、客户转单成本和供应商集中度。找一个压力能被转嫁的反例。",
        "单看内部资源，无法判断客户和供应商能分走多少利润。",
        ("产品替代方案", "竞争格局 份额", "客户集中度", "毛利率 价格", "进入壁垒 投入", "供应商议价 风险"),
    ),
    "pestel": (
        "核对政策方向、融资成本、客户接受度、技术替代、环保要求和适用法规。按已生效与未生效两种情况重做进入判断。",
        "竞争格局不能回答当地准入和合规成本问题。",
        ("政策发展规划", "适用法规 准入", "客户需求 调研", "融资成本 汇率", "技术替代", "环保标准 生效日"),
    ),
    "vrio": (
        "指定一项资源，核对客户是否愿意付费、同行有无同类能力、复制所需时间和成本、组织能否稳定交付。",
        "市场吸引力无法证明某项能力难以复制。",
        (
            "核心技术 产品",
            "同行替代技术",
            "交付周期 良率",
            "研发投入 收益",
            "复制成本 专利",
            "竞争者追赶 风险",
        ),
    ),
    "swot": (
        "把可控能力与短板同竞争者比较。把外部机会与威胁分别同客户订单、竞争报价核对。每个判断都列一个反例。",
        "只分析行业压力会漏掉自身执行约束。",
        ("核心优势 业务", "竞争格局", "短板 产能", "利润 现金流", "发展机会", "需求变化 风险"),
    ),
    "tows": (
        "先比较用优势争取机会和借外援补足短板，再比较用优势防守和收缩止损。逐条列明投入、执行人和退出条件。",
        "只列优劣势无法决定先投入哪项资源。",
        ("发展战略", "需求 竞争", "资源约束", "现金流 回款", "投资进度", "主要风险"),
    ),
    "portfolio": (
        "逐个分部核对外部收入、可控利润、占用资本及增量现金回报。抵销内部交易后再比较追加投入、维持和退出。",
        "合并利润会掩盖业务之间对资本的争夺。",
        ("分部 业务", "细分市场份额", "协同 产能", "分部利润 抵销", "资本配置", "商誉 减值 风险"),
    ),
    "position": (
        "在相同客群里对比低成本、差异化和聚焦细分三条路径。分别测算节省成本、实际溢价与服务成本，剔除促销和渠道差异。",
        "综合优劣势清单不能说明客户是否愿意支付溢价。",
        ("业务模式 定位", "竞争 价格带", "单位成本", "产品毛利率", "渠道投入", "替代 风险"),
    ),
    "groups": (
        "按成交价格带和实际覆盖渠道分组，先找能争夺同一客户的竞争者，再比较复购与客户迁移。",
        "规模相近不等于争夺同一批客户。",
        ("产品定位", "竞争对手", "渠道 覆盖", "成交价格", "市场份额", "客户流失 风险"),
    ),
    "chain": (
        "从采购、生产、交付到服务分段比较单位投入与达标产出，查明局部节省是否转为下游返工或退货。",
        "整体利润率不足以定位哪个环节值得投入。",
        ("主要业务", "供应商竞争", "生产效率", "营业成本", "技改投入", "交付风险"),
    ),
}

# A proposed experiment and a reversible action for different economics.
# Neither a company's name nor the question proves its actual business mix.
_TRIALS = {
    "bank": (
        "银行业务",
        "风险管理与业务团队按同批贷款核对净息差、逾期迁徙及资本占用。",
        "若扣除信用和资本成本后仍有增量收益且满足资本约束，再试增额度。若逾期迁徙恶化或资本不足，暂停扩额。",
    ),
    "saas": (
        "订阅软件",
        "客户成功团队按同批到期合同核对续费、降级和获客成本回收期，剔除新签干扰。",
        "若续费与存量客户贡献同时改善，再追加获客投入。若折扣侵蚀续费毛利，暂停放量。",
    ),
    "group": (
        "集团分部",
        "财务团队统一分部口径，核对内部交易抵销、资本占用及增量现金回报。",
        "若分部增量回报覆盖资金成本，再分批配置资本。若收益依赖内部转移定价，暂停追加。",
    ),
    "home": (
        "家居业务",
        "渠道和交付团队按门店跟踪签单、退单、安装验收及回款，区分经销商进货与终端成交。",
        "若同店验收订单与回款同步改善，再复制试点。若退单或安装积压上升，暂停拓店。",
    ),
    "retail": (
        "连锁零售",
        "运营团队配对可比门店，跟踪客流、转化率、客单价和新增门店分流。",
        "若剔除分流后同店贡献与经营现金流改善，再复制样板店。若租金和获客成本吃掉新增毛利，暂停开店。",
    ),
    "auto": (
        "整车业务",
        "销售与生产团队分车型核对终端交付、经销库存和单车毛利。",
        "若终端交付和单车毛利改善且经销库存稳定，再调整排产。若批发量上升而终端交付走弱，暂停增产。",
    ),
    "storage": (
        "储能市场",
        "项目团队按当地规则核对并网资格、招标成交价、实际利用小时和电池衰减。",
        "若并网与结算规则已确认且保守收益能覆盖运维和衰减成本，再试点。若准入未确认或收益依赖未落地补贴，暂停投资。",
    ),
    "power": (
        "电力市场",
        "项目团队分地区核对并网进度、可利用小时、消纳限制和结算电价。",
        "若已核准并网且保守发电收入覆盖成本，再分期投入。若消纳受限或结算无法确认，暂停追加。",
    ),
    "pet": (
        "宠物食品",
        "渠道团队按宠物品类和价格带核对合规资质、终端复购、退货及渠道折扣。",
        "若复购带来的毛利覆盖获客和履约成本，再扩大试销。若复购依赖持续低价或资质不齐，暂停铺货。",
    ),
    "manufacturing": (
        "制造业务",
        "产销团队按地区核对有效订单、库存库龄、产能利用率及单位成本。",
        "若订单能消化新增产出且回款可覆盖增量支出，再分批扩产。若库存积压或订单撤销，暂停增产。",
    ),
    "generic": (
        "目标业务",
        "业务团队选定一个客群，用可比成交、履约成本和实际回款验证方案。",
        "若目标客群的增量贡献为正且回款达标，再扩大试点。若试点仅靠让利维持或出现逾期，暂停投入。",
    ),
}

_NAMED = {
    "forces": r"五力|porter",
    "pestel": r"pestel|pestle",
    "vrio": r"vrio",
    "swot": r"swot",
    "tows": r"tows",
    "portfolio": r"业务组合|波士顿矩阵|bcg",
    "groups": r"战略群组",
    "chain": r"价值链",
    "position": r"竞争战略|成本领先|差异化战略",
}
_ENTRY = re.compile("准入|进入|出海|入局|落地海外|出口到")
_EXPAND = re.compile("扩产|投产|扩张|扩建|增产|排产|缩产|去库存|新建产线|扩大生产|新增产能|投资建厂")
_LOCAL = {"", "国内", "中国", "中国大陆", "中国内地", "全国", "境内"}


def _choice(run):
    study = run.get("study") or {}
    scope = study.get("scope") or {}
    if scope.get("requires_pair") or scope.get("options"):
        return None
    question = run.get("question", "")
    if not scope:
        from subject_scope import resolve_scope

        scope = resolve_scope(question)
        if scope.get("requires_pair") or scope.get("options"):
            return None
    brief = study.get("brief", {})
    advice = study.get("advice") or {}
    if not valid_codes(advice.get("methods")):
        advice = recommend(question, scope, brief)
    region = brief.get("region", "")
    if not re.fullmatch(REGION + "|北京|上海|深圳|广州|广东|四川|成都|浙江|江苏|山东|重庆", region or ""):
        region = ""
    text = decision_text(question)
    subject = normalize("NFKC", scope.get("label", ""))
    sector = advice.get("profile", {}).get("code", "generic")
    if sector not in _TRIALS:
        sector = "generic"
    if sector == "generic" or scope.get("kind") == "industry":
        for pattern, name in (
            ("储能", "storage"),
            ("风电|发电|电力|太阳能", "power"),
            ("宠物食品", "pet"),
            ("水泥|钢铁|建材|化工|制造|家电", "manufacturing"),
        ):
            if re.search(pattern, subject + text):
                sector = name
                break
    # Dishonouring an explicit exclusion by falling back to the same method
    # is particularly confusing on follow-ups ("不用五力，再看自身优势").
    omitted = {
        code for code, pat in _NAMED.items() if re.search(pat, question, re.I) and not re.search(pat, text)
    }
    named = [code for code, pat in _NAMED.items() if re.search(pat, text)]
    sector_level = scope["kind"] == "industry" and sector != "group"
    old = [k for k in advice["methods"] if k in _TESTS]
    choices = []
    if len(named) == 1 or named and not re.search("还是|哪个|哪种|怎么选|如何选|更合适", text):
        choices.extend(named)
    if re.search("政策|环境法规|合规|监管|关税|宏观|法令|生效", text) or (
        region not in _LOCAL and _ENTRY.search(text)
    ):
        choices.append("pestel")
    if re.search("业务组合|多元化|分部资本|集团资本|分部回报|剥离|分部收益|资本配置", text):
        choices.append("portfolio")
    if re.search("成本领先|差异化|聚焦战略|竞争战略|竞争定位|低价竞争|定价策略", text):
        choices.append("position")
    if re.search("行业吸引力|进入|准入|市场压力|竞争格局|竞争压力|议价|替代品|行业空间", text):
        choices.append("forces")
    if re.search(
        "我们凭什么|自身优势|竞争优势|能力差距|护城河|壁垒能否|稀缺|模仿|核心能力|竞争力|凭什么赢", text
    ):
        if not sector_level or re.search("企业|我们|公司", text):
            choices.append("vrio")
    if re.search("内外部|优劣势|战略诊断|机会和威胁", text):
        choices.append("swot")
    if re.search("实施路径|战略落地|行动方案|如何实施|应对策略", text):
        choices.append("tows")
    if scope["kind"] in ("comparison", "benchmark"):
        choices.append("groups")
    if _EXPAND.search(text) and not sector_level:
        choices.append("tows")
    if sector_level and not re.search("企业|我们|公司", text):
        old = [code for code in old if code not in ("tows", "vrio", "swot")]
    choices += old + ["forces" if sector_level else "swot", "chain", "groups"]
    lens = next((k for k in choices if k not in omitted), None)
    if not lens:
        return None
    return lens, sector, region, scope, text


def search_focus(run, index):
    """Closed keywords only. Never relay a question, attachment or previous answer."""
    if type(index) is not int or not 0 <= index < 6:
        return ""
    route = _choice(run)
    if not route or route[3]["kind"] == "materials":
        return ""
    terms = _TESTS[route[0]][2][index]
    regional = route[2] if route[2] not in _LOCAL else ""
    return (regional + " " + terms).strip()


def _line(kind, title, text, method, boundary, ids=()):
    return dict(
        kind=kind, title=title, text=text, method=method, boundary=boundary, ids=list(dict.fromkeys(ids))
    )


def _observations(run, visible, scope, region, finance, operations):
    """Find a current, visible observation. Never use draft/vote text or raw excerpts."""
    from datetime import date

    target = normalize("NFKC", run.get("joint", {}).get("target", ""))
    subject = normalize("NFKC", scope.get("label", ""))
    if (
        not target
        or not subject
        or not target.startswith(subject)
        or scope["kind"] in {"comparison", "benchmark", "topic", "materials"}
    ):
        return {}, False
    years = re.findall(r"(?<!\d)(20\d\d)\s*年", target)
    industry = scope["kind"] == "industry"
    # National data cannot stand in for a regional market.
    if industry and region not in _LOCAL:
        return {}, False
    docs = [s for s in run.get("sources", []) if isinstance(s, dict) and isinstance(s.get("id"), str)]
    counts = Counter(s["id"] for s in docs)
    allowed = set(visible) if visible is not None else set(counts)
    if any(item["label"].endswith("数据冲突") for item in comparisons(docs)):
        return {}, True
    if industry and re.fullmatch(r"(?:全国|中国|国内)?(?:风电|风力发电)(?:行业|产业|市场)?", subject):
        from industry_sources import capacity_rows

        capacity = {}
        for source in docs:
            src = dict(source, text=source.get("text", source.get("excerpt")))
            if src["id"] not in allowed or not _eligible(src, counts):
                continue
            for stat in capacity_rows(src):
                if stat["metric"] == "风电装机容量" and (not years or int(max(years)) == stat["year"]):
                    capacity[src["id"]] = stat
        if capacity:
            year = max(r["year"] for r in capacity.values())
            available = {sid: stat for sid, stat in capacity.items() if stat["year"] == year}
            for row in (operations or {}).get("rows", []):
                ids = row.get("ids", [])
                if row.get("kind") == "capacity_share" and ids and set(ids) <= set(available):
                    item = available[ids[0]]
                    return {
                        "capacity_share": dict(
                            ids=ids,
                            text=f"{year} 年末全国风电装机容量{item['amount']}{item['unit']}，同比增长{item['growth']}%。",
                        )
                    }, False
        return {}, False
    originals = []
    periods = {}
    for s in docs:
        s = dict(s, text=s.get("text", s.get("excerpt")))
        if s["id"] not in allowed or not _eligible(s, counts):
            continue
        data = _source(s, target)
        if not data or (data[0] == "industry") != industry:
            continue
        pub = date.fromisoformat(s["published_at"])
        if pub.isoformat() != s["published_at"] or pub > date.today():
            continue
        originals.append(s)
        periods[s["id"]] = data[1]
    if not periods:
        return {}, False
    latest = max(map(int, years)) if years else max(periods.values())
    # Only combine a single year's matched corporate tables. Prior-year
    # statistical bulletins remain available as denominators for industry rates.
    if not industry:
        originals = [s for s in originals if periods[s["id"]] == latest]
        if len({s["published_at"] for s in originals}) > 1:
            return {}, True
    views = {}
    for row in facts(dict(run, sources=originals)):
        if not row.get("verified") or periods[row["ids"][0]] != latest:
            continue
        kind = row["kind"]
        if kind in ("industry", "industry_values"):
            base = re.sub(r"^(?:全国|中国|国内)", "", subject)
            base = re.sub(r"(行业|产业|市场|赛道)$", "", base)
            if not base or not re.search(re.escape(base) + r"(?:产量|销量|业务量|业务收入)", row["text"]):
                continue
        elif kind not in ("cash", "collections", "profit", "revenue", "overseas_margin"):
            continue
        if kind in views and views[kind]["text"] != row["text"]:
            return {}, True
        views[kind] = row
    # These panels have just been computed by joint_professional. Use their
    # typed presence as a routing hint, never parse prose to infer a trend.
    for panel in (finance or {}, operations or {}):
        for row in panel.get("rows", []):
            ids = row.get("ids", [])
            if not ids or not set(ids) <= set(periods) or periods[ids[0]] != latest:
                continue
            if not industry and any(periods[sid] != latest for sid in ids):
                continue
            if row.get("kind") not in {
                "industry_trend",
                "channel_margin",
                "channel_mix",
                "price_volume",
                "region_mix",
                "business_mix",
                "product_mix",
                "capacity",
                "inventory",
                "cash_conversion",
                "margin",
                "liquidity",
                "sales_volume",
            }:
                continue
            if industry != (row["kind"] == "industry_trend"):
                continue
            views.setdefault(row["kind"], {"ids": ids})
    return views, False


def _basis(signals):
    if item := signals.get("capacity_share"):
        return _line(
            "capacity_basis",
            "风电装机基准",
            item["text"],
            "用全国风电装机与总装机核对存量结构。",
            "年末存量不能证明当年新增装机、发电量、订单或企业市占率。",
            item["ids"],
        )
    for name in ("industry_values", "industry"):
        if name in signals:
            item = signals[name]
            return _line(
                "industry_basis",
                "行业基准",
                item["text"] + "。",
                "比较同期公报，另查终端订单及成交价格。",
                "产量与业务量不能直接证明需求、议价权或企业订单变化。",
                item["ids"],
            )
    for left, right, a, b, note in (
        (
            "cash",
            "collections",
            "经营现金流净额",
            "销售收现",
            "经营净额受付款影响，须区分收现变化与采购付款时点。",
        ),
        ("revenue", "profit", "营业收入", "归母净利润", "合并增速差不能证明某个产品、渠道或地区具有定价权。"),
    ):
        if not all(signals.get(k, {}).get("percent") is not None for k in (left, right)):
            continue
        x, y = signals[left], signals[right]
        m, n = x["percent"], y["percent"]
        split = Decimal(m) * Decimal(n) < 0
        return _line(
            "cash_signal" if left == "cash" else "profit_signal",
            "策略约束 · 方向相反" if split else "策略约束 · 合并口径",
            f"{a}同比 {m}%，{b}同比 {n}%。",
            "同一年度各自同上年比较。",
            note,
            x["ids"] + y["ids"],
        )
    # A calculation establishes a starting point, never a competitive moat.
    # Refer to the original numeric panels without quoting generated conclusions.
    questions = {
        "channel_margin": ("渠道毛利率", "履约与获客成本后，渠道排序是否仍成立？"),
        "channel_mix": ("渠道收入结构", "核对出货与终端售出，区分压货与真实成交。"),
        "product_mix": ("产品收入结构", "分清结构变化和同款涨价，另核复购。"),
        "business_mix": ("分业务收入", "剔除内部交易，比较分部增量回报。"),
        "region_mix": ("地区收入结构", "核对当地市场容量和汇率影响。"),
        "price_volume": ("量价变化", "剔除品类组合影响，检查同款实际净价。"),
        "capacity": ("产能利用", "核对瓶颈产线及已签未交订单。"),
        "inventory": ("库存占用", "对照库龄与锁定订单，区分备货和积压。"),
        "cash_conversion": ("现金转化", "核对销售收现与采购付款时点。"),
        "margin": ("归母净利率", "分开成本、费用和非经常性影响。"),
        "liquidity": ("流动比率", "核对短债到期表与可动用资金。"),
        "industry_trend": ("行业增速", "复核区域订单和价格，不能由全国增速推断单家企业销量。"),
    }
    for key, (topic, check) in questions.items():
        if key in signals:
            return _line(
                "test_basis",
                "待核假设",
                f"从{topic}出发，{check}",
                "请对照同一版的复算表。",
                "原文只支持基础指标，不能直接证明竞争优势。",
                signals[key]["ids"],
            )


def _trial(lens, sector, region, text):
    name, step, rule = _TRIALS[sector]
    if lens == "portfolio":
        name, step, rule = _TRIALS["group"]
    elif lens == "position":
        step = "销售与财务团队在同一客群对照标准款与差异款，扣除折扣、履约和售后成本。"
        rule = (
            "若净溢价稳定覆盖新增成本且复购不降，再扩大差异款。若只有低价能成交，暂停溢价投入并验证降本空间。"
        )
    elif lens == "vrio":
        step = "业务团队选同类客户，对比采用该能力前后的成本、成交与复购，再向同行核实复制周期。"
        if sector != "generic":
            step += _TRIALS[sector][1]
        rule = "若价值可复现、同行难复制且团队能兑现，再优先投入。若竞争者低成本复制或收益未兑现，暂停按独有优势估值。"
    elif lens == "pestel" and sector not in ("power", "storage"):
        step = "合规团队核对当地许可和生效时间。" + step
        rule = "若准入与结算要求明确，先小范围验证。若关键许可缺失或成本超出预算，暂停进入。"
    elif _EXPAND.search(text) and re.search("收现|回款|应收", text) and sector not in ("bank", "saas"):
        step = "财务与销售团队按客户核对到期实收、逾期账龄和新增订单付款条件。"
        rule = "若到期实收改善且新增订单能覆盖增量支出，再分批扩张。若逾期拉长或销售收现持续走弱，暂停投入，优先催收。"
    elif _EXPAND.search(text) and sector in ("manufacturing", "generic"):
        step = "产销团队按地区核对在手订单、库存库龄、现有产线利用率及瓶颈工序。"
        rule = "若订单走弱且库存上升，先降低排产并暂停扩产。若订单恢复且库存消化，先提高现有产线利用率，再评估新增产能。"
    return _line(
        "implementation",
        "试行与停止条件",
        rule,
        step,
        f"建议核验范围　{region + ' · ' if region else ''}{name}。执行前须确认适用范围和数据口径。",
    )


def analyze(run, visible=None, *, finance=None, operations=None):
    """Deterministic, source-bounded strategic workplan for the current decision."""
    choice = _choice(run)
    if not choice:
        return dict(method="", reason="", rows=[], gaps=["请先确认主体或指定可用的战略方法。"])
    lens, sector, region, scope, text = choice
    signals, conflict = _observations(run, visible, scope, region, finance, operations)
    if sector == "generic" and ("capacity" in signals or "sales_volume" in signals):
        sector = "manufacturing"
    if lens == "swot" and not re.search(
        "swot|内外部|优劣势|战略诊断|tows|竞争战略|差异化战略|成本领先", run.get("question", ""), re.I
    ):
        if ("channel_margin" in signals or "price_volume" in signals) and re.search("定位|竞争|定价", text):
            lens = "position"
        elif "collections" in signals and "cash" in signals and re.search("收现|回款|应收", text):
            lens = "tows"
    card = CARDS.get(lens) or dict(
        name="竞争战略",
        why="同一客群可通过更低成本、差异化或聚焦来服务。",
        needs="同客群成交价、单位全成本、复购和竞争报价",
        limit="未扣除渠道及服务成本前，不能以售价判断溢价能力。",
    )
    check, alternative, _ = _TESTS[lens]
    reason = card["why"] + alternative
    if lens == "pestel" and region not in _LOCAL:
        reason = f"先核对{region}适用规则。" + reason
    rows = []
    gaps = []
    basis = _basis(signals)
    if basis:
        rows.append(basis)
    if basis and basis["kind"] in ("cash_signal", "profit_signal") and lens == "vrio":
        gaps.append("合并经营指标不能证明稀缺性。请补充同业对照与客户付费或替代记录。")
    if lens == "pestel" and sector == "storage":
        gaps.append("先查当地并网申请、招标文件和收益结算规则。宏观发电占比不能替代储能市场规模。")
    if conflict:
        gaps.append("原文存在冲突或版本差异。先核对修订公告与统计口径，再据此判断。")
    if scope["kind"] in ("industry", "topic", "materials") and lens in ("vrio", "swot", "portfolio", "tows"):
        gaps.append("先明确一家企业、业务单元及对照对象。以下为拟核实的条件，不代表行业内某家企业已经满足。")
    if not basis:
        gaps.append("当前可见资料不足以核实该判断，以下仅为研究建议。")
    gaps.append("优先核对" + card["needs"].removeprefix("经核实的") + "。")
    rows.append(_trial(lens, sector, region, text))
    rows.append(_line("framework", "方法核查", check, "", card["limit"]))
    return dict(method=card["name"], reason=reason, rows=rows, gaps=gaps)
