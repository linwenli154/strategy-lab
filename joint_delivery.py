"""Deliver independently verified rows and individually signed opinions.

The manuscript, the public record and each reviewer's answer remain separate.
Everything displayed here can be rebuilt from the run without another request.
"""

from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
import re

from joint_factcheck import facts
from joint_ratios import ratios
import joint_ballot_quality as quality

_MARK = re.compile(r"^\s*(?:[-*]\s*)?\[?P([1-4])\]?(?!\d)[ 　:：|｜、.，-]*")
_POS = re.compile(r"^(支持|反对|保留)(?=[\s,，.:：|｜、\[【（(。-]|$)")
_REF = re.compile(r"(?<![A-Za-z0-9])S([1-9][0-9]*)(?![A-Za-z0-9])")


def _refs(ids):
    return "".join(f"[{i}]" for i in ids)


def _usable(run):
    rows = facts(run)
    if run.get("joint", {}).get("cross_version") == 1:
        from joint_cross import conflicts, facts_from_pairs
        # Do not derive endorsements from conflicting annual statement totals.
        if conflicts(run):
            return
        rows.extend(facts_from_pairs(run))
    # Multiple incompatible observations with the same label are not interchangeable.
    groups = defaultdict(set)
    for row in rows:
        if row["kind"] not in ("industry", "industry_values"):
            groups[row["kind"]].add((row["text"], row["verified"]))
    seen = set()
    for row in rows:
        key = (row["kind"], row["text"])
        if row["verified"] and len(groups[row["kind"]]) <= 1 and key not in seen:
            seen.add(key)
            yield row


def propositions(run, visible):
    """Only pose claims grounded in the shared source packet, before sealing."""
    eligible = [x for x in _usable(run) if set(x["ids"]) <= set(visible)]
    by = {x["kind"]: x for x in eligible}
    result = []

    def add(text, kinds, *, factual=False):
        ids = list(dict.fromkeys(i for k in kinds if k in by for i in by[k]["ids"]))
        if ids and len(result) < 4:
            result.append(
                dict(id=f"P{len(result) + 1}", text=text, ids=ids, factual=factual)
            )

    from joint_continuation import investment, MARGIN_TEST

    if investment(run.get("joint", {})) and "overseas_margin" in by:
        add(MARGIN_TEST, ["overseas_margin"])
        add("新增扩产应分期放行，先验证订单覆盖、爬坡进度和项目现金回报。",
            ["overseas_margin", "cash", "overseas_share"])
    elif (
        "growth_gap" in {r["kind"] for r in ratios(run)}
        and {"profit", "revenue"} <= by.keys()
    ):
        p, r = (Decimal(by[k]["percent"]) for k in ("profit", "revenue"))
        if p != r:
            add(
                "归母净利润同比增速"
                + ("高于" if p > r else "低于")
                + "营业收入同比增速。",
                ["profit", "revenue"],
                factual=True,
            )
    if not investment(run.get("joint", {})) and {"overseas_share", "market_share"} <= by.keys():
        add(
            "境外收入占比与海外动力电池使用量市占率的分母不同，不能互相替代。",
            ["overseas_share", "market_share"],
            factual=True,
        )
    if {"cash", "revenue"} <= by.keys():
        from joint_depth import focus, COLLECTIONS

        if focus(run) == "collections":
            add(COLLECTIONS, ["cash", "collections", "receivables", "adjust_ar", "inventory"])
        add(
            "制定下一年度经营预算时，宜以本年经营现金流净额占营收的比例为基准。",
            ["cash", "collections", "cash_cause", "cash_delta"],
        )
    if "overseas_margin" in by:
        add(
            "根据现有境外业务表现，宜加快海外产能投资。",
            ["overseas_margin", "overseas_share", "market_share", "hedge"],
        )
    sector = "industry" if "industry" in by else "industry_values"
    if quality.active(run["joint"]):
        # facts() yields industry comparisons newest first. The older
        # denominator added on review must not replace the question year.
        current = next((x for x in eligible if x["kind"] in ("industry", "industry_values")), None)
        if current:
            sector = current["kind"]
            by[sector] = current
    if sector in by and (sector == "industry" or quality.active(run["joint"])):
        add(quality.INDUSTRY_TREND, [sector])
        if quality.active(run["joint"]):
            add(quality.INDUSTRY_ORDERS, [sector])
            from joint_depth import focus, INVENTORY

            if focus(run) == "inventory":
                add(INVENTORY, [sector])
            add(quality.INDUSTRY_FIRM, [sector])
    if not result and by:
        add("在下一期经营计划中，宜延续本期趋势作为基准假设。", list(by))
    if investment(run.get("joint", {})):
        from joint_continuation import investment_records, ACCELERATE

        ids = list(investment_records(run, visible))
        for prop in result:
            if prop["text"] == ACCELERATE or prop["text"].startswith("新增扩产"):
                prop["ids"] = list(dict.fromkeys(prop["ids"] + ids))
    return result


def ballot_prompt(j):
    from joint_opinions import active, prompt
    if active(j):
        return prompt(j)
    props = j["propositions"]
    if j.get("publication", {}).get("ballot_protocol") == 3:
        revised = j.get("review", {}).get("revised")
        issues = ("整稿票之后，只回应系统分配给你的异议编号，每项单独一行，逐条写出依据。"
                  if revised else "初审不写异议编号。")
        if j["publication"].get("separate_votes") == 2:
            if revised:
                issues = ("只回应实际分配给你的异议，每项一行，格式为编号、冒号、处理结果、逗号和依据。"
                          "整稿理由若认为报告论据不充分，应投保留或退回。")
            else:
                issues = (f"本轮共写{1 + len(props)}行，第一行是唯一的整稿票和理由。"
                          "其后仅允许下列命题编号开头，每个编号各写一行，不添加其他编号。")
        return (
            "只审下方完整正文，检验数字、引用、假设和结论。不要替其它席位投票。\n稿件指纹 "
            + j["seal"] + "\n稿件正文\n" + j["draft"]
            + "\n独立命题（可反对，不是稿件主张）\n"
            + "\n".join(p["id"] + " " + p["text"] + " " + _refs(p["ids"]) for p in props)
            + "\n只提交纯文本票单，不要分析过程、序号或标题。第一行只能选一个词，同意｜、保留｜、退回｜，"
              "紧接一条针对正文的具体理由，限三十字。关键错误退回，依据存疑保留，论证充分才同意。"
              "区分对报告的评价和对经营行动的态度。明确写出认可的论证或稿件缺陷，理由不再出现第二个票型。"
            + ("整稿票只投一次，票型与理由用全角竖线隔开。不得逐句重复投票。"
               if j["publication"].get("review_layout") == 1 else "")
            + ("严格分行：只在第一行开头写一次票型和竖线，禁止按章节分别投票。"
               "其余各行必须以对应的D或P编号开头，不可合并编号。"
               if j["publication"].get("separate_votes") == 1 else "")
            + issues
            + f"最后{len(props)}行按顺序评议命题。每行写P编号、单一立场（支持、反对、保留三选一）、"
              "相应[S编号]和十五字内的实质依据，用空格隔开。只引命题所列的来源，比较事实须引齐，"
              "每个来源单独用方括号。证据不够时对该命题投保留，不要复述命题。"
        )
    if j.get("research_depth_version") in (1, 2):
        revised = j.get("review", {}).get("revised")
        compact = ""
        if j.get("research_depth_version") == 2:
            compact = ("只允许下列格式。首行票后须紧跟理由，严格限50字，无空行，禁止长段或编号论述。"
                       "分项考查命题本身，事实成立投支持，事实不成立投反对，证据不足投保留。"
                       "稿件无需赞成每条待判命题。不要把稿件未采纳某命题作为退回理由。\n")
        return (
            "你只投自己的票。逐项核验口径、金额、建议和反例，重大错误退回，关键疑点保留，"
            "稿件依据充分才可同意。待判命题独立于整稿，反对命题不必否决整稿。\n稿件指纹 " + j["seal"] + "\n稿件正文\n" + j["draft"]
            + "\n待判命题（可能错误）\n"
            + "\n".join(p["id"] + " " + p["text"] + " " + _refs(p["ids"]) for p in props)
            + "\n" + compact + "只写纯文本，第一行必须以‘同意｜’‘保留｜’‘退回｜’之一直接开头，接整稿具体理由。"
            + ("随后按系统指定编号逐项回应异议，每项独占一行，切勿回应他席编号。"
               if revised else "初审没有异议编号，勿写任何D编号。")
            + f"最后{len(props)}行，按顺序每个命题一行，行首用对应P编号。"
            "每行格式为 P编号 支持或反对或保留 [S编号] 实质依据。三种立场只能写一个词。"
            "支持即认同命题字面意义。每项只用所列来源，事实比较须引全部来源，"
            "其他判断至少引一份。分别用方括号。理由限30字，说明对应机制或条件，"
            "不能只复述命题。无需重复金额。不加标题、序号、项目符号或额外段落。"
        )
    message = (
        "独立审议同一稿件。重大错误退回，重要疑点保留。整稿与分项独立投票，不替他席表态。\n"
        "稿件指纹 "
        + j["seal"]
        + "\n稿件正文\n"
        + j["draft"]
        + "\n以下是待判断的独立命题，未必成立。请依据原文逐条判断。\n"
        + "\n".join(x["id"] + " " + x["text"] + " " + _refs(x["ids"]) for x in props)
        + f"\n仅输出{len(props) + 1}行。首行写整稿票，同意｜理由、保留｜理由、退回｜理由 三选一，"
        "理由60字内，如有反馈请含自己的D编号。随后每个P编号各一行，格式为 P编号 立场 [S编号] 具体依据。"
        "立场三选一 支持、反对、保留。引用该项对应的真实资料编号，逐个写方括号。依据限25字，说明判断原因或决策条件，不加标题。"
    )

    if j.get("delivery_version") == 2:
        message = message.replace("首行写整稿票，", "首行直接以选择词开头，不写票名。")
    if j.get("continuation"):
        message += ("\n第一行仅写一个整稿选择及理由，若有自己的D编号就在该行写全。"
                    "后续每项至少引该命题末尾所列的一条原文。不得仅引用授权选段。"
                    "条件判断与实际结果分开，未核实的判断可以保留。")
    if quality.active(j):
        message += ("\n支持表示赞同命题原句，含否定词时不要反选。请自查立场与理由是否相符。"
                    "事实比较须引用两边来源，判断须引所列来源之一。只能逐个写[S1][S2]形式。"
                    "D编号仅列本人收到的全部异议，无则省略。")
    if j.get("evidence_review_version") == 1:
        message += ("\n首行只能以 同意｜ 或 保留｜ 或 退回｜ 开头，随后写理由。"
                    "分项选择词不得用作整稿票。按原单位核实金额，先核对小数点。")
        if not j.get("review", {}).get("revised"):
            message += "本轮初审没有D编号，勿自行编造。"
    return message


_DISPOSITION = re.compile(
    r"(?m)^([ \t　]*D[1-9][0-9]{0,2})(?:[ \t　]*[:：][ \t　]*|[ \t　]+)"
    r"(已解决|部分解决|保留)[ \t　]*[，,：:｜|][ \t　]*(?=[^\s｜|：:，,])"
)
_CLAIM_LINE = re.compile(
    r"(?m)^([ \t　]*P[1-4])(?:[ \t　]*[:：][ \t　]*|[ \t　]+)"
    r"(支持|反对|保留)[ \t　]*[：:｜|][ \t　]*(?=\[S[1-9][0-9]*\])"
)


def _cited_header(raw, panel):
    """A standalone choice followed by source-led lines, before all P rows."""
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    if not lines or lines[0] not in ("同意", "保留", "退回"):
        return raw
    ids = [p["id"] for p in panel.get("propositions", [])]
    if not ids or len(lines) < len(ids) + 2:
        return raw
    notes, rows = lines[1:-len(ids)], lines[-len(ids):]
    if not all(re.fullmatch(rf"{p}\s+(支持|反对|保留)\s+\[S[1-9][0-9]*\].+", row)
               for p, row in zip(ids, rows)):
        return raw
    visible = set(panel["publication"].get("visible", []))
    for note in notes:
        if (not re.fullmatch(r"(?:\[S[1-9][0-9]*\])+\s*[^\s].+", note)
                or not {"S" + n for n in _REF.findall(note)} <= visible
                or re.search(r"同意|退回|保留|[｜|]|[DP][0-9]+",note)):
            return raw
    if any(re.search(r"同意|退回|[｜|]|[DP][0-9]+",row.split("]",1)[1]) for row in rows):
        return raw
    return "\n".join([lines[0] + "｜" + " ".join(notes), *rows])


def receipt_panel(panel, seat):
    """Scope a replay to its own seat, even for identical model output."""
    if (panel.get("publication") or {}).get("section_reader") in ("first-2", "revision-2"):
        return dict(panel, calls=[c for c in panel.get("calls", []) if c.get("seat") == seat])
    return panel


def _cited_sections(lines, panel, original):
    """Read a split choice only for a complete, unambiguous, receipted ballot."""
    from joint_engine import digest
    from joint_review import ballot_problem, requests_return

    pub = panel["publication"]
    revised = pub["section_reader"] == "revision-2"
    phase = "复审" if revised else "表决"
    fingerprint = digest(original)
    receipts = [
        c for c in panel.get("calls", [])
        if c.get("phase") == phase and c.get("code") == "ok"
        and c.get("seal") == panel.get("seal") and c.get("response_hash") == fingerprint
    ]
    # The engine reads a reply before appending its vote. Two models can
    # submit identical prose even though they received different D numbers.
    pending = [r for r in receipts if not any(v["seat"] == r["seat"] for v in panel.get("votes", []))]
    if len(pending) == 1:
        receipts = pending
    props = panel.get("propositions", [])
    if not receipts or not props or len(lines) < len(props) + 2:
        return ""
    visible = set(pub.get("visible", [])).intersection(pub.get("citable", []))
    for receipt in receipts:
        visible.intersection_update(receipt.get("available", []))
    # A first edition can be replayed with the second edition's review still
    # in scope. Never import later sources, D numbers or instructions into it.
    rulings = panel.get("review", {}).get("rulings", []) if revised else []
    middle, rows = lines[1:-len(props)], lines[-len(props):]
    start = next((i for i, row in enumerate(middle) if row.startswith("D")), len(middle))
    notes, dispositions = middle[:start], middle[start:]
    if not notes or not all(re.match(r"^\[S[1-9][0-9]*\]", note) for note in notes):
        return ""
    if not all(re.match(r"^D[1-9][0-9]*\s*[:：]", row) for row in dispositions):
        return ""
    for receipt in receipts:
        expected = [r["id"] for r in rulings if r["seat"] == receipt["seat"]]
        if re.findall(r"D[0-9]+", original) != expected or not quality._addressed(
            "\n".join(dispositions), set(expected)
        ):
            return ""
    ids = [p["id"] for p in props]
    if ids != [f"P{i + 1}" for i in range(len(props))] or re.findall(r"P[0-9]+", original) != ids:
        return ""
    for row in lines[1:]:
        refs = ["S" + m[1] for m in quality.SOURCE_REF.finditer(row)]
        plain = re.sub(r"\s+", "", quality.SOURCE_REF.sub("", row))
        if (len(refs) != len(set(refs)) or not set(refs) <= visible
                or re.search(r"[\[\]｜|]|[Ss]\d|同意|退回|(?:拒绝|不予|无法|不能)通过", plain)
                or lines[0] == "同意" and requests_return(plain)):
            return ""
    explanations = [quality.SOURCE_REF.sub("", note) for note in notes]
    for plain in explanations:
        if "保留" in plain or len(re.sub(r"\W", "", plain)) < 4:
            return ""
    if ballot_problem(" ".join(explanations)):
        return ""
    entries = parse_positions("\n".join(rows))
    for prop, row in zip(props, rows):
        if not re.fullmatch(rf"{prop['id']}\s+(支持|反对|保留)\s+\[S[1-9][0-9]*\].+", row):
            return ""
        item = entries.get(prop["id"])
        if (not item or re.search(r"保留|明确反对|明确支持", item["reason"])
                or not set(item["refs"]) <= set(prop["ids"])
                or quality.depth_issue(panel, prop, item, visible, receipts[0]["seat"])):
            return ""
    return "\n".join([lines[0] + "｜" + " ".join(notes), *dispositions, *rows])


def _scoped_dispositions(rows, panel, review, rec):
    """Independently read a literal manuscript vote and assigned issue replies.

    A reviewer can approve a report that explicitly leaves a subquestion
    unresolved. Do not erase an objection to the *report*, manufacture P
    positions or alter any raw text. Only for a verified, derived reading.
    """
    from joint_review import requests_return, objection, ballot_problem

    assigned = [r["id"] for r in review.get("rulings", []) if r["seat"] == rec["seat"]]
    if not assigned or len(rows) <= len(assigned):
        return ""
    header, notes, positions = rows[0], rows[1:1 + len(assigned)], rows[1 + len(assigned):]
    if (not re.fullmatch(r"(?:整稿票?[：: ]*)?同意[｜|][^｜|]{5,180}", header)
            or re.search(r"不同意|退回|保留意见|不予|不认可|拒绝|不应|异议|否决|改投|不能通过|不通过", header)
            or re.search(r"错误|不成立|有误|不支持|不可信|应修改", re.sub(
                r"(?:未发现|未见|没有)(?:关键|明显|重大)?(?:错误|问题)", "", header))):
        return ""
    # D responses are seat-specific. An absent position remains missing.
    raw = "\n".join(rows)
    if (re.findall(r"D[0-9]+", raw) != assigned or not quality._addressed(raw, set(assigned))
            or re.findall(r"P[0-9]+", raw) != [p["id"] for p in panel["propositions"]][:len(positions)]):
        return ""
    for row in positions:
        if (not re.fullmatch(r"P[1-4][ ：:]+(?:支持|保留|反对)[ ，,:：]+(?:\[S[1-9][0-9]*\])+.{4,180}", row)
                or re.search(r"同意|退回|整稿|本稿|签发|票型|改投|[｜|]", row)):
            return ""
    qualified = False
    for number, row in zip(assigned, notes):
        m = re.fullmatch(rf"{number}[：:]\s*(已解决|部分解决|保留)[，,](.{{3,200}})", row)
        if not m:
            return ""
        reason = re.sub(r"\s+", "", m[2])
        if (re.search(r"整稿|主结论|核心|主要结论|关键结论|结论|同意|退回|反对|改投|异议|签发|否决|"
                      r"不(?:予|应|能|可|宜|支持|通过|认可|成立)|[｜|]|错误|有误|矛盾|冲突|保留意见", reason)
                or requests_return(reason) or objection(reason) or ballot_problem(reason)):
            return ""
        if re.search(r"(?:证据|依据|材料)(?:明显|严重)?不足", reason):
            # Narrow, affirmative descriptions of acknowledged limits only.
            if not (re.fullmatch(
                    r"[^，。；,;]{2,32}已(?:明确|标注|标明|注明)(?:为)?(?:证据|依据|材料)不足[，,]"
                    r"未(?:作推断|作断言|推断|据此推断)。?", reason)
                    or re.fullmatch(
                    r"[^，。；,;]{2,32}(?:仍|尚)(?:证据|依据|材料)不足[，,](?:稿件|正文|报告)(?:已)?"
                    r"(?:保留不确定性|标明局限|披露缺口|注明局限)(?:但未补齐数据)?。?", reason)):
                return ""
            subject = re.split(r"已(?:明确|标注|标明|注明)|(?:仍|尚)(?=证据|依据|材料)", reason, maxsplit=1)[0]
            if re.search(r"报告|正文|稿件|本稿|判断|论证|建议|推论|不足", subject):
                return ""
            qualified = True
    return header if qualified else ""


def _advisory_notes(rows, panel):
    """Read only explicit non-approvals preceding extra, numbered observations.

    Supplemental reviews assign no D numbers. Observations never become
    a ruling or a proposition vote, and they cannot produce an approval.
    """
    first = re.fullmatch(r"(保留|退回)[｜|]([^｜|]{5,180})", rows[0])
    if not first or re.search(r"改投|同意|票型|撤回|[DP]\d", first[2]):
        return ""
    props = [p["id"] for p in panel["propositions"]]
    if not props or len(rows) <= len(props) + 1:
        return ""
    notes, positions = rows[1:-len(props)], rows[-len(props):]
    ids = []
    for note in notes:
        m = re.fullmatch(r"D([1-9]\d{0,2})[ ：:|｜]+(?:(?:同意|保留|退回)[｜|])?([^|｜]{4,240})", note)
        if not m or re.search(r"同意[：:]|改投|整稿|票型|撤回|签发|[PD]\d", m[2]):
            return ""
        ids.append(int(m[1]))
    if ids != sorted(set(ids)):
        return ""
    for key, row in zip(props, positions):
        if (not re.fullmatch(rf"{key}\s+(?:支持|保留|反对)\s+(?:\[S[1-9]\d*\]\s*)+.{{4,180}}", row)
                or re.search(r"改投|票型|撤回|签发|整稿|同意|退回|[｜|]", row)):
            return ""
    return rows[0]


def _section_comments(rows, panel):
    """Separate an explicit review of the overall conclusion from section notes.

    A section alone is never a manuscript vote. Keep the full receipt for
    audit; never infer, split or repair votes on the independent propositions.
    """
    from joint_review import requests_return, objection, ballot_problem

    header, *tail = rows
    first = re.fullmatch(r"(同意|保留|退回)[｜|]([^｜|]{5,180})", header)
    if not first or not tail or re.search(r"[PD]\d|同意|退回|保留|改投|票型", first[2]):
        return ""
    choice, rationale = first.groups()
    if choice == "同意":
        if not re.match(r"(?:整稿|正文|报告|主笔观点与核心结论|总体结论|核心结论)", rationale):
            return ""
        if not re.search(r"一致|明确|合理|恰当|准确|充分|成立|审慎", rationale):
            return ""
    titles = {s["title"] for s in panel["publication"]["sections"]}
    seen = set()
    props = []
    for row in tail:
        item = re.fullmatch(r"(同意|保留|退回)[｜|]([^｜|]{4,240})", row)
        if not item:
            return ""
        label, note = item.groups()
        if (re.search(r"整稿|正文|本稿|本报告|签发|改投|票型|应当通过|同意|退回|保留意见|D\d", note)
                or requests_return(note) or objection(note) or ballot_problem(note)):
            return ""
        if note.startswith("P"):
            # Even if two claims are grouped, this is not a second manuscript vote.
            cited = re.match(r"^(?:P[1-4]\s*)+", note)
            if not cited or not re.search(r"\[S[1-9]\d*\]", note):
                return ""
            ids = re.findall(r"P[1-4]", cited[0])
            if re.findall(r"P\d+", note) != ids or (choice == "同意" and label != choice):
                return ""
            props.extend(ids)
        else:
            # Repeated labels are only section comments for distinct, named
            # chapters of the actual submitted manuscript, in the same voice.
            section, sep, detail = note.partition("部分")
            if (not sep or section not in titles or section in seen or props
                    or len(detail.strip("，,：:。 ")) < 5 or label != choice or re.search(r"P\d", note)):
                return ""
            seen.add(section)
    if choice == "同意" and (len(seen) < 2 or re.search(
            r"不|未|缺|反对|有误|错误|矛盾|争议|否决|存疑|建议修改|异议|保留|驳回",
            rationale + "".join(tail))):
        return ""
    if props != [p["id"] for p in panel["propositions"]]:
        return ""
    return header


def review_header(raw, panel, review):
    """Recover an explicit whole-report decision only from a bound review receipt.

    Never promote a P item or a D disposition to a vote. Return only the
    verbatim choice and rationale. The caller applies the usual veto checks.
    """
    from joint_engine import digest

    pub = panel.get("publication") or {}
    if (panel.get("route") != "cloud" or panel.get("delivery_version") != 2
            or panel.get("ballot_reader_version") != 2 or pub.get("ballot_protocol") != 3
            or not (panel.get("refresh") or review and review.get("revised"))):
        return ""
    rows = [s.strip() for s in raw.splitlines() if s.strip()]
    props = [p["id"] for p in panel.get("propositions", [])]
    if not props or not rows:
        return ""
    receipts = [c for c in panel.get("calls", []) if c.get("phase") == "复审"
                and c.get("seal") == panel.get("seal") and c.get("code") == "ok"
                and c.get("response_id_hash") and c.get("response_hash") == digest(raw)]
    if len(receipts) != 1:
        return ""
    rec = receipts[0]
    allowed = set(rec["available"])
    refs = set(re.findall(r"\[S([1-9][0-9]*)\]", raw))
    if not {"S" + num for num in refs} <= allowed or re.search(r"[\[\]]", re.sub(r"\[S[1-9][0-9]*\]", "", raw)):
        return ""
    if (panel.get("receipt_reread") == 2 and pub.get("section_reader") == "revision-2"
            and review and review.get("revised") and panel.get("vote_guard_version") == 2):
        literal = _scoped_dispositions(rows, panel, review, rec)
        if literal:
            return literal
    if panel.get("receipt_reread") == 2 and panel.get("refresh") and not review:
        literal = _advisory_notes(rows, panel) or _section_comments(rows, panel)
        if literal:
            return literal
    if len(rows) < len(props) + 1 or props != re.findall(r"P[0-9]+", raw):
        return ""
    # Require exactly the announced proposition rows, with their own reasons.
    # The proposition reader independently decides whether those votes count.
    for pid, row in zip(props, rows[-len(props):]):
        item = re.fullmatch(rf"{pid}[ ：:]+(支持|反对|保留|同意)[ ，,:：]+(?:\[S[1-9][0-9]*\])+\s*(.+)", row)
        if not item or len(item[2]) < 4 or re.search(r"退回|同意|保留|[｜|]|整稿|签发|本稿|本报告|改投|票型", item[2]):
            return ""
    parts = rows[:-len(props)]
    if review and review.get("revised"):
        # Only a narrowly delimited issue-level reservation may be separated.
        # Objections to the manuscript itself must never be discarded.
        ids = {r["id"] for r in review.get("rulings", []) if r["seat"] == rec["seat"]}
        if not ids or not quality._addressed(raw, ids) or len(parts) != len(ids) + 1:
            return ""
        if any(not re.fullmatch(r"D[1-9][0-9]*[：:]保留[，,](?:证据|资料|依据|材料)不足。?", row)
               for row in parts[1:]):
            return ""
        parts = parts[:1]
    elif any(re.search(r"D[0-9]+", row) for row in rows):
        return ""
    if len(parts) > 2:
        # Some reviewers return a reservation on publication followed by
        # cited point-by-point confirmations. Never infer assent from these.
        if (parts[0] != "保留" or len(parts) < 6 or len(parts) % 2
                or not re.search(r"缺|未能|不足|存疑|尚需", parts[1])):
            return ""
        for label, detail in zip(parts[2::2], parts[3::2]):
            if (label != "同意" or not re.fullmatch(r"(?:\[S[1-9][0-9]*\])+\s*[^\[\]。！？]{5,125}。", detail)
                    or re.search(r"退回|同意|保留|否决|通过|整稿|报告|稿件|签发|表决|[｜|]", detail)):
                return ""
        parts = parts[:2]
    if len(parts) == 2 and parts[0] not in ("同意", "保留", "退回"):
        return ""
    match = re.fullmatch(r"(同意|保留|退回)(?:[ \t　]+|[｜|：:]\s*)(.{5,180})", " ".join(parts))
    if not match:
        return ""
    choice, reason = match[1], match[2].strip()
    if re.search(r"同意|保留|退回|[｜|]|D[0-9]|改投|票型|选择|签发|不予通过|无法通过", reason):
        return ""
    if choice == "同意" and re.search(r"不同意|不赞成|无法认可|反对|否决|错误|不成立|有误|不可信|建议修改|建议重写|不支持|不予|不通过|不认可|"
                                       r"(?:报告|本稿|稿件|整稿|正文|结论).{0,9}(?:错误|不足|不成立|不可|存疑|欠缺|不够)", reason):
        return ""
    return choice + "｜" + reason


def ballot_lines(raw, panel):
    """Recover omitted newlines only for a complete, ordered set of explicit votes.

    Never rewrite the receipt or infer a position from the overall vote. A
    second overall choice or an ambiguous boundary invalidates the reading.
    """
    from joint_opinions import active, split
    if active(panel):
        raw, _ = split(raw, bounded=panel.get("seat_output_version") == 1)
    if panel.get("ballot_reader_version") != 2:
        return raw
    reader = panel.get("publication", {}).get("section_reader")
    if panel.get("refresh") and panel.get("line_recount") == 1:
        raw = _cited_header(raw, panel)
    if reader in ("first-1", "revision-1", "first-2", "revision-2"):
        original = raw
        # Only normalize the *label* of an explicit, numbered secondary
        # response. Keep the header and all reasons subject to conflict checks.
        # Ownership, coverage and evidence are checked independently per seat.
        if reader in ("revision-1", "revision-2"):
            raw = _DISPOSITION.sub(r"\1：\2，", raw)
        raw = _CLAIM_LINE.sub(r"\1 \2 ", raw)
        if reader in ("first-2", "revision-2"):
            lines = [line.strip() for line in raw.splitlines() if line.strip()]
            if lines and lines[0] in ("同意", "保留", "退回"):
                return _cited_sections(lines, panel, original)
    if len(re.findall(r"(?:同意|保留|退回)\s*[｜|:：]", raw)) > 1:
        return ""
    if not re.search(r"。[ \t]*[｜|]?[ \t]*P[1-4]", raw):
        return raw
    ids = [p["id"] for p in panel.get("propositions", [])]
    if not ids or re.findall(r"P[0-9]+", raw) != ids:
        return ""
    split = re.sub(
        r"(?<=。)[ \t]*[｜|]?[ \t]*(?=P[1-4]\s+(?:支持|反对|保留)\s*\[S[1-9]\d*\])",
        "\n", raw,
    )
    if list(parse_positions(split)) != ids:
        return ""
    return split


def normalized_line(raw):
    """Accept a literal header or labelled issue notes, never a second ballot."""
    lines = [s.strip() for s in raw.splitlines() if s.strip()]
    if not lines:
        return ""
    header = re.sub(
        r"^整稿(?:票)?[：: \t]*(?=(?:同意|保留|退回)\s*[|｜:：])", "", lines[0]
    )
    notes = []
    for s in lines[1:]:
        if _MARK.match(s):
            continue
        if re.fullmatch(r"D[1-9]\d*\s*[：:].+", s) and not re.search(
            r"(?:同意|保留|退回)\s*[｜|]", s
        ):
            notes.append(s)
        else:
            return "不明确的多行回票"
    if len(notes) != len({n.split("：")[0].split(":")[0].strip() for n in notes}):
        return "重复的争议答复"
    return " ".join([header, *notes])


def main_line(raw):
    lines = [s.strip() for s in raw.strip().splitlines() if s.strip()]
    if len(lines) > 1 and all(_MARK.match(s) for s in lines[1:]):
        return lines[0]
    return raw


def parse_positions(raw):
    """No implicit assent from the main ballot. Ignore repeated claim identifiers."""
    found = defaultdict(list)
    for line in raw.splitlines():
        line = line.strip().replace("**", "")
        m = _MARK.match(line)
        if not m:
            continue
        bucket = found["P" + m[1]]
        body = line[m.end() :].strip()
        vote = _POS.match(body)
        if not vote or re.search(
            r"(?:支持|反对|保留)\s*[、/或|｜]\s*(?:支持|反对|保留)|\bP[1-9]", body
        ):
            bucket.append(None)
            continue
        detail = body[vote.end() :].strip(" \t|｜:：、，,")
        refs = list(dict.fromkeys("S" + i for i in _REF.findall(detail)))
        reason = _REF.sub("", detail)
        reason = re.sub(r"[\[【（(][,，、\s]*[\]】）)]", "", reason).strip(
            " \t|｜:：、，,。."
        )
        if (
            len(re.sub(r"\W", "", reason)) < 4
            or reason in {"具体依据", "具体理由", "资料充分", "证据充分", "依据充分"}
            or (
                vote[1] == "支持"
                and re.search(
                    "不支持|不能支持|不足以支持|不应支持|明确反对|建议保留", reason
                )
            )
        ):
            bucket.append(None)
        else:
            bucket.append(dict(choice=vote[1], reason=detail, refs=refs))
    return {k: vs[0] for k, vs in found.items() if len(vs) == 1 and vs[0]}


def _verified_ballots(run):
    import joint_engine as je
    from joint_provider import matches_model

    j = run["joint"]
    revised = j.get("review", {}).get("revised")
    phase = "复审" if revised or j.get("refresh") else "表决"
    calls = j["calls"][1 if j.get("refresh") else 26 if revised else 19 :]
    counts = Counter(c.get("response_id_hash") for c in j["calls"])
    for i, seat in enumerate(j["roster"]):
        name = seat["name"]
        votes = [v for v in j["votes"] if v["seat"] == name]
        receipts = [c for c in calls if c["seat"] == name]
        if len(votes) != 1 or len(receipts) != 1:
            continue
        v, c = votes[0], receipts[0]
        if not (
            c.get("code") == "ok"
            and c["phase"] == phase
            and c["seal"] == v["seal"] == j["seal"]
            and c.get("response_id_hash")
            and counts[c["response_id_hash"]] == 1
            and c.get("usage", {}).get("total_tokens", 0) > 0
            and c["requested"] == seat["model"]
            and matches_model(name, c["actual"])
            and matches_model(name, c["requested"])
            and c["response_hash"] == je.digest(v["raw"])
        ):
            continue
        prompt, visible = je._prompt(run, phase, i)
        if c["available"] == visible and c["prompt_hash"] == je.digest(prompt):
            yield name, parse_positions(ballot_lines(v["raw"], receipt_panel(j, name))), set(visible)


def decisions(j, ballots):
    output = []
    for prop in j["propositions"]:
        positions = []
        for seat in j["roster"]:
            name = seat["name"]
            entries, visible = ballots.get(name, ({}, set()))
            item = entries.get(prop["id"])
            if not item:
                positions.append(
                    dict(
                        seat=name,
                        choice="未确认",
                        reason="未取得唯一、完整且可核对的分项意见",
                        refs=[],
                        valid=False,
                    )
                )
                continue
            refs = set(item["refs"])
            required = set(prop["ids"])
            valid = refs <= visible and (
                required <= refs if prop["factual"] else bool(required & refs)
            )
            if quality.active(j):
                flag = quality.depth_issue(j, prop, item, visible, name)
                positions.append(dict(seat=name, valid=not flag, **item, issue=flag))
            else:
                positions.append(dict(seat=name, valid=valid, **item))
        valid = [p["choice"] for p in positions if p["valid"]]
        same = valid[0] if len(valid) == 6 and len(set(valid)) == 1 else ""
        # A contradiction of a verified comparison cannot overturn the underlying table.
        consensus = (
            same if same == "支持" or (same == "反对" and not prop["factual"]) else ""
        )
        output.append(dict(**prop, consensus=consensus, positions=positions))
    return output


def _render(run, rows, items):
    data = {r["kind"]: r for r in rows}
    sections = []

    def section(title, lines):
        if lines:
            sections.append(dict(title=title, text="\n\n".join(lines)))

    def line(x):
        return f"{x['text']} {_refs(x['ids'])}\n{x['method']}"

    quotes = {"market_share", "cash_cause", "hedge"}
    numeric = [r for r in rows if r["kind"] not in quotes and not r["kind"].startswith("cross_")]
    if run["joint"].get("cross_version") == 1:
        from joint_cross import section as cross_section
        if comparison := cross_section(run["joint"]):
            sections.append(comparison)
    order = (
        "revenue",
        "profit",
        "other",
        "cash",
        "collections",
        "cash_delta",
        "overseas_share",
        "overseas_margin",
    )
    numeric.sort(
        key=lambda r: order.index(r["kind"]) if r["kind"] in order else len(order)
    )
    section(
        "行业数据" if {"industry", "industry_values"} & data.keys() else "财务与经营数据",
        [line(r) for r in numeric],
    )
    comparisons = [
        x for x in ratios(run) if set(x["ids"]) <= {s for r in rows for s in r["ids"]}
    ]
    section(
        "盈利能力与现金转化",
        [r["title"] + "　" + line(r) + "\n" + r["boundary"] for r in comparisons],
    )
    bounds = [line(r) for r in rows if r["kind"] in quotes]
    exceptions = [x for x in facts(run) if not x["verified"]]
    bounds += ["原值核对有差异，单列待查　" + line(r) for r in exceptions]
    if "market_share" in data and "overseas_share" in data:
        bounds.append(
            "境外收入占比以公司总营收为分母。海外动力电池使用量市占率以该海外市场的总使用量为分母，两者不能相减来衡量竞争力。"
            + _refs(data["market_share"]["ids"] + data["overseas_share"]["ids"])
        )
    if {"collections", "revenue"} <= data.keys() and all(
        data[k].get("percent") for k in ("collections", "revenue")
    ):
        diff = Decimal(data["collections"]["percent"]) - Decimal(
            data["revenue"]["percent"]
        )
        if diff:
            bounds.append(
                f"销售收款增速比营收增速{'低' if diff < 0 else '高'} {abs(diff):.2f} 个百分点（按展示增速相减）。收款可能包含税款或跨期回款，不能据此断言账期变化。"
                + _refs(data["collections"]["ids"] + data["revenue"]["ids"])
            )
    if "cash" in data and "hedge" in data:
        bounds.append(
            "套期损益是损益口径。归因到经营现金流还需逐笔结算时间、现金流分类及对应经营收付明细。现有金额不能直接当作经营现金流增量。"
            + _refs(data["hedge"]["ids"] + data["cash"]["ids"])
        )
    section("原文解释与证据边界", bounds)

    def position(p):
        note = (
            "（金额与复算结果冲突，待澄清，不计入共识）"
            if p.get("issue") == "amount" else
            "（票面与理由可能相反，待该席澄清，不计入共识）"
            if p.get("issue") == "conflict" else
            "（缺少实质依据，不计入共识）"
            if p.get("issue") == "basis" else
            "（引用未满足核对条件，不计入共识）"
            if not p["valid"] and p["choice"] != "未确认"
            else ""
        )
        return f"{p['seat']} · {p['choice']}{note}　{p['reason']}"

    common = [i for i in items if i["consensus"]]
    debates = [i for i in items if not i["consensus"]]
    section(
        "六席共同结论",
        [
            f"{i['id']}　六席一致{i['consensus']}以下命题　{i['text']} {_refs(i['ids'])}\n"
            + "\n".join(position(p) for p in i["positions"])
            for i in common
        ]
        or ["本轮没有达到六席逐项一致且引用齐全条件的命题。上列已核数据可独立使用。"],
    )
    for i in debates:
        count = Counter(p["choice"] if p["valid"] else "待核" for p in i["positions"])
        tally = "　".join(
            f"{k} {count[k]} 席" for k in ("支持", "反对", "保留", "待核") if count[k]
        )
        section(
            "分歧与未决判断 · " + i["id"],
            [
                "待判断命题　" + i["text"] + " " + _refs(i["ids"]),
                tally,
                *[position(p) for p in i["positions"]],
            ],
        )
    next_steps = []
    industry = next((x for x in rows if x["kind"] in ("industry", "industry_values")), None)
    if quality.active(run["joint"]) and industry:
        next_steps.append(
            "核对公报指标的统计范围和可比基期，再结合订单、库存、成交价格及企业份额检验需求假设。"
            + _refs(industry["ids"])
        )
    if "cash" in data:
        next_steps.append(
            "经营预算　把销售收款、采购付款和税费分别做月度预测，再与应收账款账龄及票据到期结构勾稽。若收款增速持续落后于收入，按账期延长重算资金缺口。"
            + _refs(data["cash"]["ids"])
        )
    if "overseas_margin" in data:
        next_steps.append(
            "海外投资　按工厂核对锁定订单、投产节奏、单位物流成本和汇率敞口。用订单覆盖率下降及本币升值分别做压力测试，核实项目现金回报后再决定扩产节奏。"
            + _refs(data["overseas_margin"]["ids"])
        )
    if next_steps:
        section("下一步核查", ["以下为后续核查建议，未纳入会签。", *next_steps])
    key = {r["kind"]: r for r in comparisons}
    summary = " ".join(
        key[k]["text"] + _refs(key[k]["ids"])
        for k in ("growth_gap", "cash_share")
        if k in key
    )
    if not summary:
        summary = rows[0]["text"] + " " + _refs(rows[0]["ids"])
    summary += (
        f" 本轮有 {len(common)} 项六席共识，{len(debates)} 项未形成可引用的共识。"
    )
    if not items:
        summary += " 本轮仅交付核实材料，未取得可逐项审议的命题。"
    return dict(
        title=run["joint"]["target"] + " · 研究报告",
        status="分项研究报告已交付" if common else "仅交付可核对部分",
        summary=summary,
        sections=sections,
        decisions=items,
        verified=rows,
        exceptions=exceptions,
        comparisons=comparisons,
    )


def build(run):
    """Do not promote a stale project, a partial checkpoint or unsealed drafts."""
    import joint_engine as je
    import joint_revision as jr
    from providers import ServiceError

    try:
        j = run.get("joint") or {}
        review = j.get("review") or {}
        if (
            j.get("delivery_version") == 2
            and review.get("stage") == "stopped"
            and not review["revised"]
            and run.get("status") == "partial"
            and jr._original_ok(run)
            and j["votes"] == review["first"]["votes"]
        ):
            original = dict(j, **review["first"], calls=j["calls"][:25])
            original.pop("review")
            return build(
                dict(
                    run,
                    joint=original,
                    sources=run["sources"][: original["source_count"]],
                )
            )
        if (
            j.get("delivery_version") not in (1, 2)
            or j["route"] != "cloud"
            or run.get("data_stale")
            or run.get("status") not in ("completed", "partial")
            or not run.get("report")
            or run["report"] != j["draft"]
            or j["seal"] != je.digest(je._selection(run))
            or len(j["roster"]) != 6
            or len({s["name"] for s in j["roster"]}) != 6
        ):
            return None
        review = j.get("review")
        if review and (
            not review["revised"]
            or review["stage"] != "done"
            or not jr._original_ok(run)
            or review["packet_hash"] != jr._packet_hash(run)
        ):
            return None
        if len(j["calls"]) != (32 if review else 25):
            return None
        if "cross_version" in j:
            from joint_cross import for_run
            if type(j["cross_version"]) is not int or j["cross_version"] != 1 or for_run(run) != j["checks"]:
                return None
        if "decision_version" in j:
            from joint_decision import active as decisions_active
            if not decisions_active(run) or "professional_version" not in j or not j.get("professional_basis"):
                return None
        if "professional_version" in j:
            from joint_professional import active
            if not active(run) or j.get("cross_version") != 1:
                return None
        rows = list(_usable(run))
        if not rows:
            return None
        _, visible = je._prompt(run, "复审" if review else "表决", 0)
        if j["propositions"] != propositions(run, visible):
            return None
        ballots = {
            name: (entries, visible)
            for name, entries, visible in _verified_ballots(run)
        }
        report = _render(run, rows, decisions(j, ballots))
        if j.get("research_depth_version") in (1, 2):
            from joint_depth import report_sections

            report["sections"][:0] = report_sections(run, visible)
        if quality.active(j):
            first = quality.issues(j, first=True) if review else []
            latest = quality.issues(j)
            report["ballot_checks"] = dict(initial=first, current=latest)
            lines = [f"{row['phase']}　{row['seat']} {row['proposition']}　{row['question']}"
                     for row in first + latest]
            if lines:
                report["sections"].append(dict(title="票面核对与澄清", text="\n\n".join([
                    "首轮原票保留备查。仅当本次立场、理由与资料编号均符合要求时，分项票才计入共识。",
                    *lines,
                ])))
        if j.get("continuation"):
            from joint_continuation import enrich

            enrich(run, report, visible)
        if j.get("professional_version") == 1:
            from joint_professional import sections as professional_sections
            report["sections"].extend(professional_sections(run))
        return report
    except (
        KeyError,
        IndexError,
        TypeError,
        ValueError,
        InvalidOperation,
        ServiceError,
    ):
        return None


def readback(run):
    """Read old responses again without amending any historical vote or seal."""
    import joint_engine as je

    j = run["joint"]
    if (
        j.get("delivery_version") != 1
        or run.get("status") not in ("completed", "partial")
        or run.get("data_stale")
    ):
        return []
    if j["seal"] != je.digest(je._selection(run)) or not build(run):
        return []
    trusted = {name for name, _, _ in _verified_ballots(run)}
    results = []
    for vote in j["votes"]:
        if vote["seat"] not in trusted:
            continue
        choice, reason = je._parse(vote["raw"], review=j.get("review"), version=2)
        results.append(
            dict(
                seat=vote["seat"], original=vote["choice"], choice=choice, reason=reason
            )
        )
    return results
