"""Trace explicit financial fields back to a bounded, local-only table preview."""
from __future__ import annotations

import csv
from decimal import Decimal, ROUND_HALF_UP, localcontext
from io import StringIO
import re
from typing import NamedTuple

from analysis import CURRENCY_ALIASES, NUMERIC_FIELDS
from financial_import import FIELD_ALIASES
from local_materials import MAX_COLUMNS, MAX_FILES, MAX_PREVIEW_ROWS, MAX_TEXT_CHARS

_UNKNOWN = "未明示"
_MISSING = {"", "-", "—", "不详", "未知", "未披露", "未明示", "N/A"}
_MAX_SERIES = 80
_MAX_PERIODS = 5
_FIELDS = {
    key: key for key in (*NUMERIC_FIELDS, "期间", "企业", "单位", "币种", "合并范围", "期间口径")
}
_FIELDS.update({alias: key for key, aliases in FIELD_ALIASES.items() for alias in aliases if key in _FIELDS})
_FIELDS.update({"年份": "期间", "年": "期间", "企业名称": "企业", "公司名称": "企业", "主体": "企业",
                "口径": "合并范围", "指标": "指标", "项目": "指标", "指标名称": "指标",
                "金额": "金额", "数值": "金额", "值": "金额",
                "归属于上市公司股东的净利润": "归母净利润", "经营活动产生的现金流量净额": "经营现金流"})
_CURRENCIES = {"CNY": "人民币", "USD": "美元", "HKD": "港元", "EUR": "欧元", "JPY": "日元"}
_YOY = re.compile(r"(.*?)(?:同比(?:增长率|增长|增减|增幅|增速)?|yoy)(?:[（(][%％][）)])?$")
_UNIT = re.compile(r"(.+?)[（(]((?:人民币)?(?:百万元|万元|亿元|千元|元))[）)]$")
_AMOUNT = re.compile(r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?")


class _Record(NamedTuple):
    period: str
    amount: str
    growth: str | None
    location: str
    excerpt: str
    description: str


def _period(text):
    """Keep annual and monthly records separate, including the comparison month."""
    if match := re.fullmatch(r"((?:19|20)[0-9]{2})(?:年度?)?", text):
        return match[1]
    if match := re.fullmatch(r"((?:19|20)[0-9]{2})(?:年|[-/])(0?[1-9]|1[012])月?", text):
        return f"{match[1]}-{int(match[2]):02d}"
    if match := re.fullmatch(r"((?:19|20)[0-9]{2})-?[Qq]([1-4])", text):
        return f"{match[1]}-Q{match[2]}"
    return None


def _amount(raw):
    if not raw or len(raw) > 40:
        return None
    if raw.startswith("(") and raw.endswith(")"):
        digits = raw[1:-1]
    else:
        digits = raw[1:] if raw[0] in "+-" else raw
    return raw if _AMOUNT.fullmatch(digits) else None


def _column_name(position):
    name = ""
    while position:
        position, digit = divmod(position - 1, 26)
        name = chr(65 + digit) + name
    return name


def _growth(value, header, fmt):
    """Keep typed percentages literal. A real Excel % format scales its stored number."""
    if value.endswith(("%", "％")) and _amount(value[:-1]):
        return value
    header_percent = bool(re.search("[%％]", header))
    if fmt == "General":
        return value + "%" if header_percent and _amount(value) else None
    # Older uploads may have lost the display format. Do not infer the scale
    # of a numeric XLSX cell from its magnitude or from a custom format.
    match = re.fullmatch(r"(?:#,##)?0(?:\.(0{1,15}))?(%?)", fmt or "")
    if not match or not (header_percent or match[2]):
        return None
    if len(value) > 40 or not re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?(?:[eE]-[0-9]{1,3})?", value):
        return None
    with localcontext() as ctx:
        ctx.prec = 64
        scale = 100 if match[2] else 1
        precision = len(match[1] or "")
        shown = (Decimal(value) * scale).quantize(Decimal(1).scaleb(-precision), rounding=ROUND_HALF_UP)
        text = format(shown, "f")
        return text + "%" if _amount(text) else None


def _field(text):
    text = text.strip().lower()
    if match := _UNIT.fullmatch(text):
        return _FIELDS.get(match[1].strip()), match[2]
    return _FIELDS.get(text), ""


def _columns(header):
    """Resolve unambiguous aliases only. Never pick an arbitrary duplicate column."""
    columns = {}
    for i, label in enumerate(header):
        key, _ = _field(label)
        if match := _YOY.fullmatch(label.lower()):
            metric, _ = _field(match[1])
            if match[1] and metric not in NUMERIC_FIELDS:
                continue
            key = "同比" + (metric or "")
        elif not key:
            key = _period(label)
        if not key:
            continue
        if key in columns:
            return {}
        columns[key] = i
    return columns


def _metric_cells(columns, header, row):
    """Yield the period, metric, source column, optional growth column and unit."""
    if "指标" in columns:
        metric, unit = _field(row[columns["指标"]])
        if metric not in NUMERIC_FIELDS:
            return
        if "期间" in columns and "金额" in columns:
            period = _period(row[columns["期间"]])
            amount_unit = _field(header[columns["金额"]])[1]
            if period and not (unit and amount_unit and unit != amount_unit):
                yield period, metric, columns["金额"], columns.get("同比"), unit or amount_unit
        elif "期间" not in columns:
            years = [key for key in columns if _period(key)]
            for period in years:
                # A generic growth column is unambiguous only for two adjacent years.
                linked = len(years) == 2 and period == max(years) and min(years) == str(int(period[:4])-1) + period[4:]
                yield period, metric, columns[period], columns.get("同比") if linked else None, unit
    elif "期间" in columns and (period := _period(row[columns["期间"]])):
        metrics = [key for key in columns if key in NUMERIC_FIELDS]
        for metric in metrics:
            growth = columns.get("同比" + metric)
            if growth is None and len(metrics) == 1:
                growth = columns.get("同比")
            yield period, metric, columns[metric], growth, _field(header[columns[metric]])[1]


def _batches(records):
    """Keep both sides of conflicting source records without choosing a winner."""
    records.sort(key=lambda r: r.period, reverse=True)
    if len({r.period for r in records}) != len(records):
        for r in records:
            yield [r], "同组有重复期间，逐行列示，未合并或计算同比。"
    else:
        note = f"仅列最近 {_MAX_PERIODS} 个期间。" if len(records) > _MAX_PERIODS else ""
        yield records[:_MAX_PERIODS], note


def _extract_table(material, source_id):
    meta = material.get("summary") or {}
    text = material.get("text", "")
    if (material.get("kind") not in {"csv", "xlsx"} or meta.get("truncated", True)
            or not text or len(text) > MAX_TEXT_CHARS
            or any("重复列名" in w for w in material.get("warnings", []))):
        return []
    reader = csv.reader(StringIO(text), strict=True)
    header = next(reader, [])
    if not 1 <= len(header) <= MAX_COLUMNS or header != meta.get("column_names"):
        return []
    columns = _columns(header)
    if not columns:
        return []
    rows = list(reader)
    if len(rows) != meta.get("rows") or not 1 <= len(rows) <= MAX_PREVIEW_ROWS:
        return []
    mapping = meta.get("row_numbers") or []
    physical = (len(mapping) == len(rows) and all(type(i) is int and i > 1 for i in mapping)
                and mapping == sorted(set(mapping)))
    table = "工作表 " + meta["sheet"] if meta.get("sheet") else "CSV"
    formats = meta.get("numeric_formats") if material["kind"] == "xlsx" else {}
    if material["kind"] == "xlsx" and not physical:
        formats = None
    if not physical:
        table += " 预览行（含表头，已略空行）"
    groups = {}
    for line, row in enumerate(rows):
        if len(row) > len(header):
            continue
        row += [""] * (len(header) - len(row))
        number = mapping[line] if physical else line + 2
        fields = {k: row[columns[k]] for k in ("企业", "合并范围", "期间口径", "币种", "单位") if k in columns}
        if any(len(value) > 100 for value in fields.values()):
            continue
        description = " ｜ ".join(f"{header[columns[k]]}={v}" for k, v in fields.items() if v)
        fields = {k: v for k, v in fields.items() if v.upper() not in _MISSING}
        entity = fields.get("企业") or _UNKNOWN
        scope = fields.get("合并范围") or _UNKNOWN
        basis = fields.get("期间口径", "")
        raw_currency = fields.get("币种", "")
        for period, metric, col, growth_col, tagged_unit in _metric_cells(columns, header, row):
            amount = _amount(row[col])
            if amount is None or (formats and formats.get(f"{_column_name(col+1)}{number}", "").endswith("%")):
                continue
            raw_unit = fields.get("单位", "")
            if raw_unit and tagged_unit and raw_unit.removeprefix("人民币") != tagged_unit.removeprefix("人民币"):
                continue
            unit = (raw_unit or tagged_unit).removeprefix("人民币") or _UNKNOWN
            currency = _CURRENCIES.get(CURRENCY_ALIASES.get(raw_currency.upper()), raw_currency or _UNKNOWN)
            if "人民币" in raw_unit + tagged_unit:
                if currency not in (_UNKNOWN, "人民币"):
                    continue
                currency = "人民币"
            growth = None
            if growth_col is not None:
                value = row[growth_col]
                address = f"{_column_name(growth_col+1)}{number}"
                fmt = formats.get(address, "General") if formats is not None else None
                growth = _growth(value, header[growth_col], fmt)
            # Missing period basis can mix cumulative and single-month values.
            isolated = entity == _UNKNOWN or (period[4:] and not basis)
            key = (entity, scope, basis, currency, unit, metric, period[4:], number if isolated else None)
            if key not in groups and len(groups) > _MAX_SERIES:
                continue
            cells = [columns[k] for k in ("期间", "指标") if k in columns] + [col]
            if growth is not None:
                cells.append(growth_col)
            location = "、".join(f"{_column_name(i+1)}{number}" for i in cells)
            excerpt = " ｜ ".join(f"{header[i]}={row[i]}" for i in cells)
            if growth is not None and fmt != "General" and not value.endswith(("%", "％")):
                excerpt += f"（{address} 格式 {fmt}，按显示精度为 {growth}）"
            record = _Record(period, amount, growth, location, excerpt, description)
            groups.setdefault(key, []).append(record)

    output = []
    for (entity, scope, basis, currency, unit, metric, grain, _), records in groups.items():
        if grain and not basis:
            basis = "期间口径未明示"
        for group, note in _batches(records):
            notes = list(dict.fromkeys(r.description for r in group if r.description))
            if meta.get("formula_cells"):
                notes.append("工作表含公式，仅读取文件缓存，未执行公式。")
            if any(r.growth is not None for r in group[1:]):
                notes.append("同比仅核对最近一期与上年同期，其他期间的同比未经复算。")
            if note:
                notes.append(note)
            output.append(dict(
                metric=metric, entity=entity, scope=f"{scope} · {basis}" if basis else scope,
                currency=currency, unit=unit, year=group[0].period, values={r.period: r.amount for r in group},
                growth=group[0].growth, page=None, basis_page=None, title=material["name"], source_id=source_id,
                location=table + " · " + " / ".join(r.location for r in group),
                quote="\n".join(r.excerpt for r in group),
                basis="用户上传，未经外部核验。" + "\n".join(notes),
            ))
            if len(output) > _MAX_SERIES:
                return output
    return output


def extract_local(project) -> list[dict]:
    """Extract uploaded rows without ever accessing model services or external files."""
    result = []
    for i, material in enumerate((project.get("materials") or [])[:MAX_FILES], 1):
        try:
            result.extend(_extract_table(material, f"L{i}"))
        except csv.Error:
            continue
        if len(result) > _MAX_SERIES:
            result = result[:_MAX_SERIES]
            for record in result:
                record["basis"] += f"\n仅列前 {_MAX_SERIES} 组证据，未对全部记录核查差异。"
            break
    return result
