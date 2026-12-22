"""Reconcile a filing with an authorized H1 excerpt. No network or new verified facts."""

from __future__ import annotations

from collections import Counter
from datetime import date
from fractions import Fraction
import re
from unicodedata import normalize

from joint_factcheck import _num, _percent, _rounded, _source


_AMOUNT = r"(?:[1-9]\d{0,2}(?:,\d{3}){1,5}|0|[1-9]\d{0,17})"
_NAME = r"[\u3400-\u9fff]{2,40}项目"
_HEADER = (
    r"单位: *(?:人民币)?千元 项目名称投资方式是否为固定资产投资投资项目涉及行业"
    r"本报告期投入金额截至报告期末累计实际投入金额资金来源项目进度"
)
_PROJECT = re.compile(
    rf"({_NAME})自建是[\u3400-\u9fff]{{2,24}} ({_AMOUNT}) ({_AMOUNT}) "
    r"[\u3400-\u9fff、]{1,18}资金建设中"
)
_NOTE = re.compile(
    r"(?:指定原文 )?([\u3400-\u9fffA-Za-z0-9·*.&-]{2,28})《(20\d\d)年半年度报告》"
    r"(?:公开数据摘编,)?(?:(20\d\d-\d\d-\d\d) *披露,)?金额单位为人民币千元。"
)
_HALF = re.compile(
    rf"(?:^|(?<=[。|]))({_NAME})上半年投入({_AMOUNT}),期末累计({_AMOUNT})。"
)
_REGION = re.compile(
    rf"(20\d\d)年上半年境外收入({_AMOUNT}),占营收(\d{{1,3}}\.\d\d%),"
    rf"境外成本({_AMOUNT}),毛利率(\d{{1,3}}\.\d\d%)"
    r"(?:,较上年同期(?:上升|下降)\d{1,3}\.\d\d个百分点)?。"
    rf"境内收入({_AMOUNT}),成本({_AMOUNT}),毛利率(\d{{1,3}}\.\d\d%)。"
)


def _annual(s, target):
    if (
        s.get("kind") != "原文摘录"
        or not s.get("content_hash")
        or not re.fullmatch("[a-f0-9]{64}", str(s.get("original_hash", "")))
    ):
        return
    data = _source(s, target)
    if not data or data[0] != "composition":
        return
    _, year, text = data
    title = normalize("NFKC", s["title"])
    issuer = title.split()[0]
    if not re.fullmatch(rf"{re.escape(issuer)} +{year} *年年?度报告(?:全文)?", title):
        return
    head, *rows = text.split(" 〔节选〕 ")
    if not rows or not re.fullmatch(_HEADER, head):
        return
    projects = {}
    for row in rows:
        match = _PROJECT.fullmatch(row)
        if not match or match[1] in projects or _num(match[2]) > _num(match[3]):
            return
        projects[match[1]] = match[3]
    return s["id"], issuer, year, projects


def _authorized(s):
    from joint_engine import digest

    raw = s.get("excerpt")
    if (
        s.get("joint_upload") is not True
        or s.get("original_read") is not False
        or s.get("url")
        or s.get("kind") != "用户资料"
        or not isinstance(raw, str)
        or not 1 <= len(raw) <= 550
        or s.get("content_hash") != digest(raw)
        or s.get("text", raw) != raw
    ):
        return
    text = " ".join(normalize("NFKC", raw).split())
    note = _NOTE.match(text)
    if not note or text.count("单位") != 1 or text.count("半年度报告") != 1:
        return
    issuer, period, stamp = note.groups()
    year = int(period)
    if stamp:
        try:
            publication = date.fromisoformat(stamp)
        except ValueError:
            return
        if publication.year != year or publication.month < 7:
            return
    body = text[note.end() :].strip()
    if re.search(
        r"调整前|调整后|追溯|重述|预计|计划投入|上年上半年|[万亿千]元|美元|欧元", body
    ) or any(int(y) != year for y in re.findall(r"(20\d\d)年(?:上半年|6月末)", body)):
        return
    return s["id"], issuer, year, body


def _gap(text, year, sid):
    if text.count("境外收入") != 1 or text.count("境内收入") != 1:
        return
    match = _REGION.search(text)
    if not match or int(match[1]) != year:
        return
    outside, inside = _num(match[2]), _num(match[6])
    if (
        outside <= 0
        or inside <= 0
        or not _percent(outside / (outside + inside), match[3])[1]
    ):
        return
    a, b = 1 - _num(match[4]) / outside, 1 - _num(match[7]) / inside
    if not (_percent(a, match[5])[1] and _percent(b, match[8])[1]):
        return
    gap = _rounded((a - b) * 100)
    return (
        f"授权选段[{sid}]未独立核验。{year}年上半年按1−成本÷收入复算，境外毛利率{match[5]}，"
        f"境内{match[8]}，境外减境内为{gap}个百分点，不能视作项目回报。"
    )


def _reconcile(run, visible):
    """Only join unambiguous, visible, like-for-like original and uploaded rows."""
    target = normalize("NFKC", str(run.get("joint", {}).get("target", ""))).strip()
    if not target or not visible:
        return None
    ids = set(visible)
    sources = [
        s
        for s in run.get("sources", ())
        if isinstance(s, dict)
        and isinstance(s.get("id"), str)
        and s["id"] in ids
        and re.fullmatch(r"S[1-9]\d{0,3}", s["id"])
    ]
    if any(n != 1 for n in Counter(s["id"] for s in sources).values()):
        return None
    annuals = [row for s in sources if (row := _annual(s, target))]
    notes = [row for s in sources if (row := _authorized(s))]
    if len(annuals) != 1 or len(notes) != 1:
        return None
    sid, issuer, year, projects = annuals[0]
    hid, company, half, text = notes[0]
    if issuer != company or half != year + 1:
        return None
    rows = []
    for name, period, end in _HALF.findall(text):
        if name not in projects or text.count(name) != 1:
            continue
        prior = projects[name]
        total = int(_num(prior) + _num(period))
        rows.append((name, prior, period, end, total))
    if rows:
        return sid, year, hid, half, text, rows


def bridge(run, visible) -> list[str]:
    comparison = _reconcile(run, visible)
    if not comparison:
        return []
    sid, year, hid, half, text, rows = comparison
    lines = []
    for name, prior, period, end, total in rows:
        verdict = (
            "与选段期末累计相符"
            if total == _num(end)
            else f"与选段期末累计{end}不符，差异待核"
        )
        lines.append(
            f"{name}（千元）{year}年末累计{prior}[{sid}]＋{half}年上半年投入{period}"
            f"[{hid}]＝{total:,}，{verdict}。半年报为授权选段，未独立核验。"
        )
    if lines and (gap := _gap(text, half, hid)):
        lines.append(gap)
    return lines


def project_totals(run, visible):
    """Extra check after the independent analysis. Never add a half to its closing balance."""
    comparison = _reconcile(run, visible)
    if not comparison:
        return []
    sid, year, hid, half, _, rows = comparison
    if len(rows) < 2 or any(_num(end) != total for _, _, _, end, total in rows):
        return []

    def amount(n):
        return f"{n:,}千元，折合{_rounded(Fraction(n, 100000))}亿元"

    opening = sum(int(_num(prior)) for _, prior, _, _, _ in rows)
    closing = sum(total for _, _, _, _, total in rows)
    return [
        f"上述{len(rows)}个项目累计投入合计，千元换亿元除以100,000。"
        f"{year}年末为{amount(opening)}[{sid}]。"
        f"{half}年半年末为{amount(closing)}[{hid}]（按未独立核验选段）。"
    ]


def period_note(run, visible):
    """Read balances and flows separately, without modifying the signed packet."""
    comparison = _reconcile(run, visible)
    if not comparison:
        return ""
    sid, year, hid, half, _, rows = comparison
    if len(rows) < 2 or any(_num(end) != total for _, _, _, end, total in rows):
        return ""
    added = sum(int(_num(period)) for _, _, period, _, _ in rows)
    closing = sum(total for _, _, _, _, total in rows)
    return (
        f"按补充选段[{hid}]，{len(rows)}个在建项目在{half}年上半年新增投入"
        f"{added:,}千元，约{_rounded(Fraction(added, 100000))}亿元。"
        f"截至6月末累计{_rounded(Fraction(closing, 100000))}亿元，"
        f"其中已含{year}年末的累计投入[{sid}]。合计由分项复算，选段仍待原文核验。"
    )
