"""Read public originals and validate numeric evidence before registered calculations.

Validation is deliberately conservative: a model quote and number must be found in
the actual downloaded source. Metadata conflicts stop the affected calculation.
It is a provenance/scope check, not an assurance that an issuer's disclosure is true.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from hashlib import sha256
from html.parser import HTMLParser
from io import BytesIO
import math
import re

from providers import ServiceError, now, public_url, safe_request


class PlainHTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.title, self.skip, self.in_title = [], [], 0, False

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "noscript", "svg"}:
            self.skip += 1
        if tag == "title":
            self.in_title = True
        if tag in {"p", "div", "tr", "br", "h1", "h2", "h3", "li"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript", "svg"}:
            self.skip = max(0, self.skip - 1)
        if tag == "title":
            self.in_title = False

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)
            if self.in_title:
                self.title.append(data)


JOINED_DECIMALS = re.compile(r'\d\.\d{3,}(?:,\d{3})*\.\d')
_CELL = re.compile(r'[+-]?\d+(?:,\d{3})*\.\d+')


def _page_text(page):
    """Keep separate PDF text runs for adjacent amounts. Never guess a split."""
    parts = []

    def collect(text, _cm, tm, _font, _size):
        if text:
            parts.append((text, tm[4], tm[5]))

    plain = page.extract_text(visitor_text=collect) or ''
    if not JOINED_DECIMALS.search(plain) or ''.join(p[0] for p in parts) != plain:
        return plain
    result = []
    previous, x, y = '', 0, 0
    for text, left, top in parts:
        if (previous and previous[-1].isdigit() and text[0].isdigit()
                and abs(top - y) < 1 and left > x
                and _CELL.fullmatch(previous.strip()) and _CELL.fullmatch(text.strip())):
            result.append(' ')
        result.append(text)
        previous, x, y = text, left, top
    return ''.join(result)


class SourceReader:
    def __init__(self, timeout=30, transport=None):
        self.timeout = timeout
        self.transport = transport or safe_request

    def read(self, url):
        public_url(url, resolve=False)
        body, headers, final_url = self.transport(url, headers={"User-Agent": "StrategyLab/2.1 research"},
                                                   timeout=self.timeout, max_bytes=15_000_000)
        content_type = next((v for k, v in headers.items() if k.lower() == "content-type"), "")
        pages, title = [], ""
        if body.startswith(b"%PDF") or "application/pdf" in content_type:
            try:
                from pypdf import PdfReader
                pdf = PdfReader(BytesIO(body))
                if pdf.is_encrypted:
                    raise ServiceError("原文 PDF 已加密，请换用公开未加密版本。")
                total_pages = len(pdf.pages)
                remaining = 240000
                for i, page in enumerate(pdf.pages[:200]):
                    text = _page_text(page)[:remaining]
                    if text:
                        pages.append({"page": i + 1, "text": text})
                        # PDF text order alone cannot identify the year above two subcolumns.
                        if '调整后' in text and '调整前' in text:
                            from annual_evidence import adjusted_layout
                            pages[-1]['adjusted_layout'] = adjusted_layout(page)
                    remaining -= len(text)
                    if remaining <= 0:
                        break
                text = "\n".join(f"[第 {p['page']} 页]\n{p['text']}" for p in pages)
                title = str((pdf.metadata or {}).get("/Title", ""))[:500]
                truncated = total_pages > len(pages) or remaining <= 0
            except ServiceError:
                raise
            except Exception:
                raise ServiceError("无法提取 PDF 文字，请换用网页原文或上传可核对的数据。扫描件不自动识别。") from None
            kind = "PDF"
        else:
            if not any(x in content_type.lower() for x in ("text/", "html", "xml")) and content_type:
                raise ServiceError("当前仅支持公开 HTML、文本和 PDF 原文。")
            match = re.search(r"charset=([\w-]+)", content_type, re.I)
            encoding = match.group(1) if match else "utf-8"
            try:
                html = body.decode(encoding)
            except (UnicodeDecodeError, LookupError):
                html = body.decode("gb18030", errors="replace")
            parser = PlainHTML()
            parser.feed(html)
            text = re.sub(r"[ \t]+", " ", "".join(parser.parts))
            text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
            title = "".join(parser.title).strip()[:500]
            truncated = len(text) > 240000
            text = text[:240000]
            kind = "网页"
        if len(text.strip()) < 50:
            raise ServiceError("原文没有足够可读取文字；可能需要登录、脚本或 OCR，未当作已核实来源。")
        return {"url": final_url, "original_url": url, "title": title, "text": text,
                "pages": pages, "original_read": True, "retrieved_at": now(), "cached": False,
                "kind": kind, "truncated": truncated, "content_hash": sha256(body).hexdigest(),
                "published_at": None, "business_period": None,
                "correction_notice": any(word in title for word in ("更正", "修订", "Correction", "Restated"))}


METRICS = {"营业收入", "营业成本", "毛利润", "净利润", "归母净利润", "营业利润", "销售费用", "管理费用",
           "研发费用", "财务费用", "所得税费用", "利润总额", "资产总额", "负债总额", "所有者权益",
           "流动资产", "流动负债", "存货", "应收账款", "经营现金流", "资本支出", "毛利率", "净利率"}
UNIT_FACTORS = {"元": Decimal(1), "千元": Decimal(1000), "万元": Decimal(10000), "百万元": Decimal(1000000), "亿元": Decimal(100000000),
                "%": Decimal("0.01"), "百分比": Decimal("0.01"), "件": Decimal(1)}


def compact(text):
    return re.sub(r"\s+", "", str(text)).replace("，", ",").replace("−", "-")


def number_present(value, quote):
    try:
        expected = Decimal(str(value))
    except InvalidOperation:
        return False
    for token in re.findall(r"(?<![\d.])-?\d[\d,]*(?:\.\d+)?(?![\d.])", compact(quote)):
        try:
            if Decimal(token.replace(",", "")) == expected:
                return True
        except InvalidOperation:
            pass
    return False


def validate_fact(candidate, sources, company, identity=""):
    allowed = {"metric", "value", "unit", "currency", "period", "period_type", "scope", "company",
               "source_id", "locator", "quote", "published_at", "event_date"}
    fact = {k: candidate.get(k) for k in allowed}
    reasons = []
    source = next((s for s in sources if s["id"] == fact.get("source_id")), None)
    if source is None or not source.get("original_read"):
        reasons.append("尚未读取原始来源，检索摘要不能核实数值")
    text = source.get("text", "") if source else ""
    quote = str(fact.get("quote") or "")
    if not quote or len(quote) < 10 or compact(quote) not in compact(text):
        reasons.append("证据原句未在原文中匹配")
    if fact.get("company") != company:
        reasons.append("企业主体与项目不一致")
    identifiers = [company] + re.findall(r"\b[\dA-Z]{4,8}(?:\.[A-Z]{1,3})?\b", identity)
    if not any(compact(x) in compact(text) for x in identifiers if x):
        reasons.append("原文无法核对当前企业名称或证券代码")
    if fact.get("metric") not in METRICS:
        reasons.append("字段不在可核验财务字段清单")
    if fact.get("metric") and compact(fact["metric"]) not in compact(quote):
        # A table locator can carry the column name while the quote contains its row.
        locator = str(fact.get("locator") or "")
        if fact["metric"] not in locator or compact(locator) not in compact(text):
            reasons.append("原句/表名无法对应所提字段")
    try:
        value = Decimal(str(fact.get("value")))
        if not value.is_finite():
            raise InvalidOperation()
        fact["value"] = float(value)
        if not number_present(value, quote):
            reasons.append("数值未在证据原句中找到，不允许模型自行换算")
    except (InvalidOperation, ValueError, TypeError):
        fact["value"] = None
        reasons.append("数值缺失或不是有限数字")
    period = str(fact.get("period") or "")
    if not re.fullmatch(r"\d{4}(?:-\d{2})?", period) or period[:4] not in text:
        reasons.append("报告期缺失或与原文不匹配")
    elif period[:4] not in quote and period[:4] not in str(fact.get('locator') or ''):
        reasons.append("证据片段缺少报告期表头，请包含年份对应关系，不能仅凭原文出现该年份")
    if fact.get("period_type") not in {"完整财年", "单月", "单季", "年初累计"}:
        reasons.append("缺少单期/累计口径")
    unit, currency, scope = str(fact.get("unit") or ""), str(fact.get("currency") or ""), str(fact.get("scope") or "")
    if unit not in UNIT_FACTORS or unit not in text:
        reasons.append("单位不支持或未在原文中找到")
    elif unit.endswith("元"):
        # A substring hit for 元 in 千元, or 万元 in 百万元, is not
        # evidence of the claimed scale. Prefer the actual quoted row.
        scales = r"百万元|亿元|万元|千元|(?<![美港欧日澳新])元"
        printed = set(re.findall(scales, compact(quote)))
        if not printed:
            printed = set(re.findall(scales, compact(text)))
        if printed != {unit}:
            reasons.append("金额单位不匹配或存在多个单位，请提供明确的原表头与数值行")
    if currency not in {"人民币", "CNY", "美元", "USD", "港元", "HKD", "欧元", "EUR"} or currency not in text:
        reasons.append("币种缺失或原文未匹配")
    if not scope or scope not in text:
        reasons.append("合并/母公司/分部范围未在原文中匹配")
    if not fact.get("locator"):
        reasons.append("缺少原始页码或表名")
    if source and source.get("pages") and fact.get("locator"):
        page_match = re.search(r"(?:第\s*)?(\d+)\s*页", str(fact["locator"]))
        if page_match:
            page = next((p for p in source["pages"] if p["page"] == int(page_match[1])), None)
            if not page or compact(quote) not in compact(page["text"]):
                reasons.append("引用页码与证据原句不一致")
        elif compact(fact['locator']) not in compact(text):
            reasons.append("引用表名未在原文中找到")
    elif source and fact.get('locator') and compact(fact['locator']) not in compact(text):
        reasons.append("引用表名未在原文中找到")
    fact.update(status="needs_review" if reasons else "verified", reasons=reasons,
                verification="程序核对原文、主体、期间、单位与口径；不等于审计确认", checked_at=now())
    return fact


def check_conflicts(facts):
    groups = {}
    for fact in facts:
        if fact.get("status") not in {"verified", "conflict"}:
            continue
        key = tuple(fact.get(k) for k in ("company", "metric", "period", "period_type", "scope", "currency", "unit"))
        groups.setdefault(key, []).append(fact)
    for group in groups.values():
        if len({f["value"] for f in group}) > 1:
            for f in group:
                f["status"] = "conflict"
                reason = "同主体同口径来源数值冲突，需更正公告或人工确认取舍"
                if reason not in f["reasons"]:
                    f["reasons"].append(reason)
    # Do not silently accept a broken income/balance-sheet relationship.
    by_scope = {}
    for f in facts:
        if f["status"] == "verified":
            key = tuple(f.get(k) for k in ("company", "period", "period_type", "scope", "currency", "unit"))
            by_scope.setdefault(key, {})[f["metric"]] = f
    for group in by_scope.values():
        for result, left, right, sign in (("毛利润", "营业收入", "营业成本", -1),
                                          ("资产总额", "负债总额", "所有者权益", 1)):
            if {result, left, right} <= set(group):
                expected = group[left]["value"] + sign * group[right]["value"]
                tolerance = max(0.02, abs(expected) * .0001)
                if abs(group[result]["value"] - expected) > tolerance:
                    for metric in (result, left, right):
                        group[metric]["status"] = "conflict"
                        group[metric]["reasons"].append("报表勾稽关系不成立，相关测算已暂停")
    return facts


def calculate(operation, records, *, percentage_points=1, tax_rate=None):
    """Only registered deterministic formulas; returns lineage and explicit units."""
    if not records or any(r.get("status") != "verified" for r in records):
        raise ValueError("输入记录缺失、存在冲突或尚未核验，已暂停依赖这些记录的测算。")
    if len({r.get("company") for r in records}) != 1 or len({r.get("scope") for r in records}) != 1:
        raise ValueError("不能混用企业主体或合并范围。")
    if len({r.get("currency") for r in records}) != 1 or len({r.get("unit") for r in records}) != 1:
        raise ValueError("币种或单位不同，请先核对并进行有来源的换算。")
    if operation != "growth" and len({(r["period"], r["period_type"]) for r in records}) != 1:
        raise ValueError("期间或单期/累计口径不一致。")
    values = [Decimal(str(r["value"])) for r in records]
    metrics = [r["metric"] for r in records]
    unit = records[0]["unit"]
    assumptions = []
    if operation == "net_profit_uplift":
        if len(records) != 1 or metrics != ["营业收入"]:
            raise ValueError("净利率百分点测算必须使用一条已核验营业收入。")
        pp = Decimal(str(percentage_points))
        if not pp.is_finite() or abs(pp) > 100:
            raise ValueError("百分点参数必须为 -100 到 100 的有限数值。")
        result = values[0] * pp / 100
        formula = f"营业收入 × ({pp} ÷ 100)"
        assumptions = ["基期营业收入保持不变；百分点变化不同于净利率增长百分比", "本项是新增净利润，不再重复扣税"]
    elif operation in {"gross_margin", "net_margin", "operating_margin", "expense_rate", "debt_ratio", "cash_profit_ratio"}:
        expected = {"gross_margin": ["营业收入", "营业成本"], "net_margin": ["净利润", "营业收入"],
                    "operating_margin": ["营业利润", "营业收入"], "debt_ratio": ["负债总额", "资产总额"],
                    "cash_profit_ratio": ["经营现金流", "净利润"]}
        if operation=='net_margin' and metrics==['归母净利润','营业收入']:
            expected['net_margin']=['归母净利润','营业收入']
            assumptions.append('使用归母净利润口径，不能与合并净利润率混用')
        if operation in expected and metrics != expected[operation]:
            raise ValueError("计算字段或顺序不符：" + "、".join(expected[operation]))
        if operation == "expense_rate" and (metrics[-1] != "营业收入" or any(m not in {"销售费用", "管理费用", "研发费用", "财务费用"} for m in metrics[:-1])):
            raise ValueError("费用率需要费用记录，最后一项为营业收入。")
        if operation == "gross_margin":
            numerator, denominator = values[0] - values[1], values[0]
            formula = "(营业收入 − 营业成本) ÷ 营业收入 × 100"
        else:
            numerator, denominator = sum(values[:-1]), values[-1]
            formula = "(" + " + ".join(metrics[:-1]) + ") ÷ " + metrics[-1] + " × 100"
        if denominator == 0:
            raise ValueError("分母为零，不能计算比率。")
        result = numerator / denominator * 100
        unit = "%"
    elif operation == "growth":
        if len(records) != 2 or len(set(metrics)) != 1:
            raise ValueError("增长率需要先前和当前两条相同字段记录。")
        if any(r["period_type"] != "完整财年" for r in records) or int(records[1]["period"][:4]) - int(records[0]["period"][:4]) != 1:
            raise ValueError("此同比计算要求连续完整财年；缺期或累计值不直接比较。")
        if values[0] <= 0:
            raise ValueError("基期为零或负数，常规增长率不适用。")
        result = (values[1] / values[0] - 1) * 100
        formula, unit = "(本期 ÷ 上一完整财年 − 1) × 100", "%"
    elif operation == "after_tax_change":
        if len(records) != 1 or tax_rate is None:
            raise ValueError("税后换算必须显式提供税率假设，不自动假定税率。")
        rate = Decimal(str(tax_rate))
        if not rate.is_finite() or not 0 <= rate <= 1:
            raise ValueError("税率假设须为 0 至 1。")
        result = values[0] * (1 - rate)
        formula = f"税前变化 × (1 − {rate})"
        assumptions = [f"用户/模型明确提出的税率假设 {rate}；不代表公司有效税率"]
    else:
        raise ValueError("未登记的计算操作，不执行任意代码。")
    return {"operation": operation, "formula": formula, "value": float(result.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)),
            "unit": unit, "currency": records[0]["currency"], "period": records[-1]["period"], "scope": records[0]["scope"],
            "input_ids": [r["id"] for r in records], "inputs": [{k: r[k] for k in ("id", "value", "unit", "period", "metric")} for r in records],
            "precision": 6, "assumptions": assumptions, "status": "valid", "created_at": now()}


def verified_financial_rows(run):
    """Rows used by UI; only same-scope verified data, no filling absent fields with 0."""
    groups = {}
    for fact in run.get("facts", []):
        if fact.get("status") != "verified" or fact.get("company") != run.get("company"):
            continue
        key = tuple(fact[k] for k in ("period", "period_type", "currency", "unit", "scope"))
        row = groups.setdefault(key, dict(zip(("期间", "期间口径", "币种", "单位", "合并范围"), key)))
        row['企业']=run.get('company','')
        row.setdefault('字段记录',{}).setdefault(fact['metric'],[]).append(fact['id'])
        row[fact["metric"]] = fact["value"]
    return sorted(groups.values(), key=lambda row: row["期间"])
