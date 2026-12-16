"""Rebuild bounded, public-only exhibits from the cloud tool ledger.

No fetching, model calls, prompt content, user scenarios or stored expressions.
A calculation is only eligible while every input still matches its source.
"""
from __future__ import annotations

from collections import Counter
from decimal import Decimal, ROUND_HALF_UP, localcontext
import re
from urllib.parse import unquote

from evidence import calculate, check_conflicts, number_present, validate_fact
from providers import public_url
from reporting import _secrets, redact, safe_url


_MAX_RECORDS = 40
_MAX_CHARS = 24000
_NAMES = {
    "growth": "同比增长率", "gross_margin": "毛利率", "net_margin": "净利率",
    "operating_margin": "营业利润率", "expense_rate": "费用率",
    "debt_ratio": "资产负债率", "cash_profit_ratio": "经营现金流与净利润之比",
}


def _records(items, prefix):
    """Reject ambiguous IDs, including an old and a new record with the same ID."""
    if not isinstance(items, list):
        return {}
    rows = [r for r in items if isinstance(r, dict) and re.fullmatch(prefix + r"[1-9]\d{0,6}", str(r.get("id")))]
    counts = Counter(r["id"] for r in rows)
    return {r["id"]: r for r in rows if counts[r["id"]] == 1}


def _excluded(row):
    origin = " ".join(str(row.get(k, "")) for k in ("kind", "source", "provenance"))
    return (any(row.get(k) for k in ("superseded", "sensitive", "stale", "simulated", "demo", "hypothetical", "is_demo"))
            or row.get("status") in ("stale", "superseded", "conflict", "simulated")
            or re.search(r"假设|模拟|演示|待验证|\b(?:simulation|simulated|hypothetical|assumption|demo)\b", origin, re.I))


def _clean(value, secrets, limit=180):
    line = " ".join(redact(value, secrets).split())
    # URLs must appear only in the distinct validated citation line.
    line = re.sub(r"(?i)https?://\S+", "[链接已略]", line)
    return line if len(line) <= limit else line[:limit] + "…"


def _link(source, locator, secrets):
    url = safe_url(source.get("url", "")).split("#", 1)[0]
    decoded = unquote(url)
    if not url or re.search(r'[\s<>"\\]', url) or redact(decoded, secrets) != decoded:
        return ""
    # No DNS lookup. The original source was fetched when the fact was registered.
    public_url(url, resolve=False)
    page = re.search(r"(?:第\s*)?([1-9]\d{0,4})\s*页", locator)
    if source.get("pages") and page and url.lower().endswith(".pdf"):
        url += "#page=" + page[1]
    return url


def _number(value):
    number = Decimal(str(value))
    if not number.is_finite() or abs(number.adjusted()) > 40 or len(number.as_tuple().digits) > 40:
        raise ValueError("登记数值无效")
    return number


def _fmt(number):
    text = format(number, ",f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _fact(fact, source, run, secrets):
    if (fact.get("status") != "verified" or fact.get("reasons") or _excluded(fact)
            or not source or _excluded(source) or source.get("original_read") is not True
            or source.get("issuer", run["company"]) != run["company"]
            or source.get("company", run["company"]) != run["company"]
            or not source.get("text") or len(source["text"]) > 260000):
        return None
    if not all(isinstance(fact[k], str) for k in ("company", "metric", "period", "scope", "currency", "unit", "quote", "locator")):
        return None
    if not re.fullmatch(r"[0-9]{4}(?:-(?:0[1-9]|1[0-2]))?", fact["period"]):
        return None
    value = _number(fact["value"])
    link = _link(source, fact["locator"], secrets)
    if not link:
        return None
    # Revalidate against the surviving document, not a search result or the AI answer.
    checked = validate_fact(fact, [source], run["company"], run.get("identity") or "")
    quote = _clean(fact["quote"], secrets, 800)
    if checked["status"] != "verified" or not number_present(value, quote):
        return None
    label = f"[{fact['id']}] {fact['period']} {fact['metric']} · {_fmt(value)} {fact['unit']}"
    title = _clean(source.get("title") or "原始资料", secrets)
    where = _clean(fact["locator"], secrets)
    text = "\n".join([
        _clean(f"{fact['company']} · {fact['period']} {fact['period_type']} · {fact['scope']} · {fact['currency']} · {fact['unit']}", secrets, 350),
        f"[{source['id']}] {title} · {where}",
        "原文摘录　" + quote,
        link,
    ])
    return {"label": label, "text": text}


def _calculation(item, facts, cards):
    op = item.get("operation")
    ids = item.get("input_ids")
    if (item.get("status") != "valid" or _excluded(item) or op not in _NAMES
            or not isinstance(ids, list) or not 2 <= len(ids) <= 5 or len(set(ids)) != len(ids)):
        return None
    inputs = [facts[i] for i in ids]
    if any(r["unit"] in ("%", "百分比", "件") for r in inputs):
        return None
    if op != "growth" and len({r["metric"] for r in inputs}) != len(ids):
        return None
    # Use the registry for the accepted input order, scope and formula only.
    expected = calculate(op, inputs)
    if any(item.get(k) != expected[k] for k in ("scope", "currency", "unit", "period", "formula", "precision")):
        return None
    if (item.get("company", inputs[0]["company"]) != inputs[0]["company"]
            or item.get("assumptions", []) != expected["assumptions"]
            or item.get("inputs", expected["inputs"]) != expected["inputs"]):
        return None
    # Independently recompute from the F records, never evaluate formula strings.
    values = [_number(r["value"]) for r in inputs]
    terms = [f"({_fmt(v)})" if v < 0 else _fmt(v) for v in values]
    if op == "growth":
        numerator, denominator = values[1] - values[0], values[0]
        substitution = f"({terms[1]} − {terms[0]}) ÷ {terms[0]} × 100"
    elif op == "gross_margin":
        numerator, denominator = values[0] - values[1], values[0]
        substitution = f"({terms[0]} − {terms[1]}) ÷ {terms[0]} × 100"
    else:
        numerator, denominator = sum(values[:-1]), values[-1]
        substitution = "(" + " + ".join(terms[:-1]) + ") ÷ " + terms[-1] + " × 100"
    result = (100 * numerator / denominator).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
    stored = _number(item["value"])
    delta = result - stored
    label = f"[{item['id']}] {item['period']} {_NAMES[op]} · {_fmt(result)}%"
    lines = [f"登记公式　{expected['formula']}", f"原值代入　{substitution} ≈ {_fmt(result)}%（保留 6 位小数）"]
    if delta:
        label += " · 有差异"
        lines.append(f"登记值 {_fmt(stored)}%，复算值比登记值{'高' if delta > 0 else '低'} {_fmt(abs(delta))} 个百分点。")
    else:
        lines.append("复算与登记结果一致。")
    lines.extend(expected["assumptions"])
    for key in ids:
        lines.extend([cards[key]["label"], cards[key]["text"]])
    return {"label": label, "text": "\n".join(lines)}


def trace_tools(run) -> list[dict]:
    """Return display-ready, self-contained fact and calculation exhibits."""
    if (not isinstance(run, dict) or not run.get("company") or run.get("data_stale")
            or run.get("workspace_kind") == "local" or _excluded(run)):
        return []
    secrets = _secrets(run)
    sources = _records(run.get("sources"), "S")
    facts, cards = {}, {}
    invalid = (ValueError, KeyError, TypeError, ArithmeticError, AttributeError)
    for key, fact in _records(run.get("facts"), "F").items():
        if len(cards) >= _MAX_RECORDS:
            break
        try:
            card = _fact(fact, sources.get(fact.get("source_id")), run, secrets)
        except invalid:
            continue
        if card:
            facts[key] = fact
            cards[key] = card
    # The historical ledger checks use floats and update status in place.
    # Keep both the caller's records and original decimal inputs intact.
    checked = check_conflicts([dict(f, value=float(f["value"]), reasons=[]) for f in facts.values()])
    facts = {f["id"]: facts[f["id"]] for f in checked if f["status"] == "verified"}
    output = []
    remaining = _MAX_CHARS

    def append_if_fits(card):
        nonlocal remaining
        size = len(card["text"]) + len(card["label"])
        if size <= remaining and len(output) < _MAX_RECORDS:
            output.append(card)
            remaining -= size

    with localcontext() as ctx:
        ctx.prec = 160
        for item in _records(run.get("calculations"), "C").values():
            if len(output) >= _MAX_RECORDS:
                break
            try:
                card = _calculation(item, facts, cards)
            except invalid:
                continue
            if card:
                append_if_fits(card)
    for key in facts:
        append_if_fits(cards[key])
    return output
