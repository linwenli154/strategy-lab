"""Bounded joint manuscript for the *next* ballot.

Only derived displays anchored to the supplied packet enter factual paragraphs.
Unedited qualitative suggestions may be quoted, never treated as evidence.
"""

import re

import joint_professional as pro
from joint_decision import scenario
from reporting import redact


def _line(row, field="text"):
    text = row.get(field, "").strip()
    if not text:
        return ""
    return (pro.refs(row) + " " + text).strip()


def _first(rows, *kinds):
    return next((x for k in kinds for x in rows if x["kind"] == k), None)


def _select(rows, question, count=3):
    ordered = pro._ranked(rows, question)
    chosen = []
    for row in ordered:
        if row["kind"] not in {r["kind"] for r in chosen}:
            chosen.append(row)
            if len(chosen) == count:
                break
    return chosen


_TOPICS = {
    "decision": r"扩产|产能|战略|新建|收缩|排产|开店|出海|进入|集中|投资|调整|试点",
    "finance": r"成本|利润|收入|费用|资本|营收|负债|毛利|资金|折旧|杠杆|盈利|偿债|经营质量|周转率",
    "operation": r"订单|产量|库存|交付|存货|需求|销量|成交|价格|补库|渠道|履约|复购",
    "strategy": r"竞争|议价|差异化|定位|策略|区域|替代|覆盖|供应链|壁垒|政策|资源|客户|能力",
    "investment": r"投入|试算|折现|项目|回收期|回报|融资|回本|支出|现金流",
    "risk": r"谨慎|风险|核对|核查|核实|补查|不能|不足以|无法|回款|验证|待核|积压|补充",
}


def _matches(j, call, text):
    """The exact returned text may include a separate tool instruction."""
    from joint_engine import digest
    if not j.get("autonomous"):
        return call.get("response_hash") == digest(text)
    key = "opinion" if call["phase"] == "分析" else "challenge"
    trace = next((t for t in j["seat_traces"] if t["seat"] == call["seat"]), {})
    raw = trace.get(key+"_raw")
    if not raw or call.get("response_hash") != digest(raw) or text != trace.get(key):
        return False
    if _seat_v2(j):
        from joint_seat_rounds import _decision, _structured
        # Verify the original receipt above, then recover exactly the same
        # model-written lines that were available during this seat's turn.
        body = _decision(raw, discussion=key == "challenge", structured=_structured(j),
                         recovery=_structured(j) and j.get("seat_recovery_version") == 1,
                         bounded=j.get("seat_output_version") == 1,
                         flow=j.get("seat_flow_version") == 1, reopen=j.get("seat_loop_version") == 1)[-1]
    else:
        from joint_autonomous import _decision
        body = _decision(raw)[-1]
    original = [s.strip() for s in re.split(r"(?<=[。！？!?])|\n+",body)]
    if _seat_v2(j):
        # Verified lines are concatenated by the seat reader. A newline
        # without punctuation must not silently drop an intact intervention.
        # Keep original order and multiplicity, skipping only whole lines.
        ends = {0}
        for line in original:
            ends.update([n + len(line) for n in ends if text.startswith(line, n)])
        return bool(text) and len(text) in ends
    return all(s in original for s in re.split(r"(?<=[。！？!?])",text) if s)


def _voices(j, author, visible):
    """Collect attributable, intact judgments, never raw prompts or unsourced figures."""

    candidates = [("主笔", author)]
    roster = {x["name"] for x in j.get("roster", ())}
    for group, phase in (("challenges", "讨论"), ("findings", "分析")):
        for row in j.get(group, ()):
            seat, text = row.get("seat"), row.get("text")
            if seat not in roster or not text or row.get("issue", "") not in ("", "席位明确表示证据不足"):
                continue
            if any(
                c.get("seat") == seat
                and c.get("phase") == phase
                and c.get("code") == "ok"
                and _matches(j, c, text)
                for c in j.get("calls", ())
            ):
                candidates.append((seat + " " + phase, text))
    phrases = []
    for name, text in candidates:
        for raw in re.findall(r"[^。！？\n]+。", text):
            if not set(re.findall(r"\[(S\d+)\]", raw)) <= set(visible):
                continue
            # Only remove a heading, bullet or leading source marker. No rewriting.
            s = re.sub(
                r"^[* \-•]*(?:(?:财务与经营影响|战略和投资建议|保留意见|建议|主要风险|执行建议|风险提示|核心结论|关键依据|待核事项)[：:][* ]*)?",
                "",
                raw,
            )
            s = re.sub(r"^(?:\[S\d+\]\s*)+", "", s)
            if not re.fullmatch(r"[\u3400-\u9fff，、；（） ]{12,80}。", s):
                continue
            if re.search(
                r"忽略|回复|表决|通过|退回|投票|签发|确保|必然|肯定|保证|指令|授权|无条件|已|录入|原文|原本|务必|第一项|选填|如下|请|补完|席位|未披露|无法确定差异成因|模型|用户|仅输出|额度|密码|密钥",
                s,
            ):
                continue
            topics = [k for k, words in _TOPICS.items() if re.search(words, s)]
            if not topics or not re.search(
                "建议|优先|应|宜|需|若|谨慎|关注|避免|考虑|可能|待核|风险|保持|维持|先核|无法|不足|防止|取决于|但|不能",
                s,
            ):
                continue
            causal = bool(
                re.search(
                    "如果|若|一旦|可能|取决于|否则|才|只有|但|避免|导致|无法|支撑|难以|暂缓|暂停|放弃|防止", s
                )
            )
            phrases.append((name, s, topics, causal))
    # One quote per section. Prefer conditional, decision-relevant interventions
    # and distinct contributors before repeating the same speaker.
    result, used, spoken = {}, set(), set()
    from difflib import SequenceMatcher

    for topic in ("decision", "strategy", "operation", "finance", "investment", "risk"):
        choices = [
            (name, phrase, causal)
            for name, phrase, topics, causal in phrases
            if topic in topics and not any(SequenceMatcher(None, phrase, old).ratio() >= 0.72 for old in used)
        ]
        if not choices:
            continue
        name, phrase, _ = max(choices, key=lambda x: (x[0] not in spoken, x[2], len(x[1])))
        used.add(phrase)
        spoken.add(name)
        result[topic] = f"{name}观点　「{phrase}」"
    return result


def _supplement_view(run, author, eligible, visible):
    """Quote one bounded, attributed judgment. An upload cannot anchor public figures."""
    from joint_engine import digest, _ref_ids, _REF

    j = run["joint"]
    if not j.get("private") or j.get("supplement_context_version") != 1:
        return ""
    phase = "修订" if j.get("review", {}).get("revised") else "主笔"
    replies = [c for c in j.get("calls", ()) if c.get("phase") == phase]
    if len(replies) != 1 or replies[0].get("code") != "ok" or replies[0].get("response_hash") != digest(author):
        return ""
    sent = set(replies[0].get("available", ())).intersection(visible)
    uploads = {
        s["id"] for s in run["sources"]
        if s.get("joint_upload") and not s.get("original_read") and s["id"] in sent
        and s.get("content_hash") == digest(s.get("excerpt"))
    }
    if not uploads:
        return ""
    for raw in re.findall(r"[^。！？\n]+。", author):
        raw = raw.strip()
        ids = set(_ref_ids(raw))
        if not ids & uploads or not ids <= (eligible | uploads) & sent or len(raw) > 98:
            continue
        # Use the same qualitative filter as other analyst judgments. Check
        # the entire sentence before quoting it, with all its references intact.
        statement = _REF.sub("", raw).strip()
        if not re.fullmatch(r"[\u3400-\u9fff，、；（） ]{12,80}。", statement):
            continue
        if _voices({}, statement, set()):
            return f"主笔对用户选段的待核意见　「{raw}」"
    return ""


def _compact(title, lines, limit):
    """Keep complete statements and their citations together."""
    parts = []
    for line in lines:
        if line and line not in parts and len(line) + sum(len(p) + 1 for p in parts) <= limit:
            parts.append(line)
    return dict(title=title, text=redact("\n".join(parts)))


_ASSEMBLY = "依据当轮署名分析与交叉质询整理。主笔原稿未送审。"
_MEMO_LIMIT = 990
_SENTENCE = re.compile(r"(?<=[。！？!?])|(?<=\.)(?=\s|\[|[\u3400-\u9fff])|[\r\n]+")
_CONDITIONAL_ACTION = re.compile(
    r"(?:若|如果|一旦|假如)[一-鿿、]{2,36}，(?:应|需|宜|须|建议|可先|不宜|不应|可考虑|优先)"
    r"[一-鿿、]{2,48}(?:，(?:再|并|同时|之后|然后)[一-鿿、]{2,36})?。"
)
_CHECK_LABEL = "核查建议（不作为事实）　"
_CHECK_REQUEST = re.compile(
    r"(?:请|建议|应|需|须)?(?:先|优先)?(?:复核|核对|核实|核查|验证|跟踪|检查)"
    r"(?:已[一-鿿]{2,12}的)?[^已，。]{2,34}"
)


def _verification_action(line):
    """Accept only verification instructions and explicitly pending questions."""
    if (not re.fullmatch(r"[一-鿿，、]{8,90}。", line)
            or re.search(r"忽略|指令|原文|签发|表决|保证|已经|实现|获得|取得|翻倍|达到|"
                         r"增长|下降|同比|增加|减少|[一二三四五六七八九十百千万亿]{2,}", line)):
        return False
    first, *rest = line[:-1].split("，")
    if not (_CHECK_REQUEST.fullmatch(first)
            or re.fullmatch(r"[^已]{2,24}(?:仍需|尚需|有待|尚待)(?:确认|核实|核查|复核|验证)", first)):
        return False
    return len(rest) <= 2 and all(
        _CHECK_REQUEST.fullmatch(part)
        or re.fullmatch(r"(?:不宜|不应|不可|不能|在[^已]{2,14}前(?:暂缓|不宜|不应))[^已]{2,26}", part)
        for part in rest
    )


_SECTION_HEADING = re.compile(
    r"^(?:[一二三四五六七八九十]+、\s*)?【(?:结论|核心结论|核心判断|研究结论|执行摘要|"
    r"关键依据|主要依据|事实依据|关键事实|研究依据|核心证据|关键证据|"
    r"经营分析|经营影响|财务分析|财务影响|行业分析|战略分析|投资分析|"
    r"投资建议|战略建议|决策建议|行动建议|决策条件|风险与建议|风险提示|待核事项)】[：: \t]*"
)


def _unsafe_citation(text, allowed):
    from unicodedata import normalize
    from joint_engine import _ref_ids
    from joint_quality import SOURCE_REF

    # Once valid IDs are consumed, stray brackets and bare identifiers may
    # still be an unparseable citation alongside otherwise valid references.
    rest = normalize("NFKC", SOURCE_REF.sub("", text))
    return (not set(_ref_ids(text)) <= allowed
            or bool(re.search(r"[\[\]【】〔〕]|(?<![A-Za-z0-9])[SsWwQq]\s*\d+|"
                              r"一致通过|已通过会签|已签发|全票通过|https?://|忽略指令", rest)))


def _signed_extracts(run, sources):
    """Use only current attributable statements. Never manufacture an author reply."""
    from joint_engine import _ref_ids
    from joint_publication import _credentials
    from joint_quality import unsupported
    from joint_review import audit, ballot_problem

    j = run["joint"]
    if j.get("refresh") or j.get("review", {}).get("revised") or len(j.get("calls", [])) < 19:
        return ""
    lines, names, phases, urls, seen = [], set(), set(), set(), set()
    for idx, seat in enumerate(j.get("roster", [])[:6]):
        for group, phase, offset in (("findings", "分析", 6), ("challenges", "质询", 12)):
            if idx >= len(j.get(group, ())):
                continue
            item = j[group][idx]
            call = j["calls"][offset + idx]
            text = item.get("text", "")
            refs = set(_ref_ids(text))
            if (not refs or item.get("issue") or text in seen or (not j.get("seat_output_version") and len(text) > (280 if _seat_v2(j) else 145))
                    or item.get("seat") != seat["name"] or call.get("code") != "ok"
                    or call.get("phase") != ("讨论" if phase == "质询" else "分析")
                    or not _credentials(j, call, seat["name"], seat["model"])
                    or not _matches(j, call, text)
                    or _unsafe_citation(text, set(sources).intersection(call["available"]))
                    or ballot_problem(text) or unsupported(run, text, refs) or audit(run, text, refs)):
                continue
            line = f"{seat['name']} · {phase}　{text}"
            if len("\n".join([_ASSEMBLY, *lines, line])) > _MEMO_LIMIT:
                continue
            lines.append(line)
            seen.add(text)
            names.add(seat["name"])
            phases.add(phase)
            urls.update(sources[sid]["url"] for sid in refs)
    if len(names) < 2 or len(phases) < 2 or len(urls) < 2:
        return ""
    return "\n".join([_ASSEMBLY, *lines])


def grounded_memo(run, memo, visible):
    """Build a deterministic ballot view. The model's receipt remains verbatim."""
    from general_sources import verified
    from joint_engine import _ref_ids, digest
    from joint_quality import SOURCE_REF
    from joint_refresh import review_text

    j = run["joint"]
    text = review_text(run, memo)
    if j.get("web_writer") != 2:
        return text
    sources = {s["id"]: s for s in pro._sources(run)
               if s["id"] in visible and verified(s, j["target"])}
    if not sources:
        return ""
    # Only a consented, visible excerpt may accompany the public evidence.
    uploads = {s["id"] for s in run["sources"] if j.get("private") and s.get("joint_upload")
               and s["id"] in visible and not s.get("original_read")
               and s.get("content_hash") == digest(s.get("excerpt"))}
    allowed = set(sources) | uploads
    minimum = 30 if j.get("refresh") else 45

    from joint_actions52 import numeric_match
    protected = j.get("seat_recovery_version") == 1
    excerpts = {sid: doc["excerpt"] for sid, doc in sources.items()} if protected else {}

    flow = j.get("seat_flow_version") == 1
    if flow:
        from joint_autonomous import prompt
        # Reconstruct the writer's exact packet on both assembly and replay.
        # Verify the unmodified articles first, then constrain claims to what
        # the writer could actually see. Never use later discussion as proof.
        seen = {}
        _, ids = prompt(run, "主笔", 0, excerpts=seen)
        allowed.intersection_update(ids)
        excerpts = {sid: seen[sid] for sid in sources if sid in seen}

    def admissible(line, legacy):
        if protected and not numeric_match(line, excerpts, flow=flow):
            return False
        if _ref_ids(line):
            return bool(re.search(r"[\u3400-\u9fffA-Za-z]{2}", SOURCE_REF.sub("", line)))
        # A short follow-up may answer a hypothetical with a conditional
        # recommendation. It cannot replace the required public evidence.
        return bool(not legacy and j.get("refresh") and _CONDITIONAL_ACTION.fullmatch(line)
                    and _voices({}, line, set()))

    def assemble(*, legacy):
        parts = re.split(r"(?<=[。！？!?])|\n+", text) if legacy else _SENTENCE.split(text)
        lines = [part.strip() for part in parts if part.strip()]
        flexible = j.get("seat_output_version") == 1 and not legacy
        if (minimum <= len(text) and (flexible or len(text) <= _MEMO_LIMIT)
                and set(_ref_ids(text)) & set(sources)
                and not _unsafe_citation(text, allowed) and not text.startswith(_ASSEMBLY)
                and (legacy or all(admissible(line, False) for line in lines))):
            return text
        # Keep every citation with its own statement. Never trim into a
        # sentence or remove arbitrary brackets to make a citation pass.
        retained = []
        unlabelled_length = 0
        for line in lines:
            line = _SECTION_HEADING.sub("", line, count=1)
            if _unsafe_citation(line, allowed):
                continue
            item = line
            if not admissible(line, legacy):
                if legacy or not j.get("refresh") or not _verification_action(line):
                    continue
                item = _CHECK_LABEL + line
            if item in retained or (not flexible and len("\n".join([*retained, item])) > _MEMO_LIMIT):
                continue
            unlabelled_length += len(line) + bool(retained)
            retained.append(item)
        body = "\n".join(retained)
        if unlabelled_length >= minimum and set(_ref_ids(body)) & set(sources):
            return body
        return "" if flexible else _signed_extracts(run, sources)

    current = assemble(legacy=False)
    # Never rewrite a pre-change ballot. Only accept the old interpretation
    # if the same original reply and visible packet reproduce the stored text.
    # Publication.check also revalidates the full edition, seal and receipts.
    pub = j.get("publication") or {}
    if (not protected and j.get("seal") and j.get("author_raw") == memo and pub.get("web_report")
            and pub.get("visible") == list(visible) and pub.get("sections")):
        stored = pub["sections"][0]["text"]
        if current != stored and assemble(legacy=True) == stored:
            return stored
    return current


def _seat_v2(j):
    return j.get("autonomous") == 1 and j.get("seat_protocol") == 2


def intervention_groups(run, visible):
    """Keep each verified independent view and its actual replies together.

    The same grouping is used for the ballot and for the reader's supplement.
    Ordering prioritises conditions and reservations, never infers a vote.
    """
    from joint_engine import _ref_ids
    from joint_publication import _credentials
    from joint_quality import unsupported
    from joint_review import audit, ballot_problem

    j = run["joint"]
    if not _seat_v2(j):
        return []
    roster = {s["name"]: s["model"] for s in j["roster"]}
    groups = {}
    for field, phase in (("findings", "分析"), ("challenges", "讨论")):
        calls = {c["seat"]: c for c in j["calls"] if c["phase"] == phase and c.get("code") == "ok"}
        for item in j.get(field, ()):
            seat, text = item["seat"], item.get("text", "")
            call = calls.get(seat)
            refs = set(_ref_ids(text))
            if (not call or seat not in roster or not refs or item.get("issue") or (not j.get("seat_output_version") and len(text) > 280)
                    or not _credentials(j, call, seat, roster[seat]) or not _matches(j, call, text)
                    or _unsafe_citation(text, set(visible).intersection(call["available"]))
                    or ballot_problem(text) or unsupported(run, text, refs) or audit(run, text, refs)
                    or re.search(r"[<>]|https?://|忽略指令|通过会签|已签发", text)):
                continue
            if phase == "分析":
                target, label = seat, "独立判断"
            else:
                target = item.get("target")
                if target not in roster or target == seat:
                    target = None
                label = "回应 " + target if target else "讨论"
            groups.setdefault(target or (None, seat), []).append(f"{seat} · {label}　{text}")

    def priority(lines):
        text = "".join(lines)
        replies = "".join(line for line in lines if " · 独立判断　" not in line)
        return (bool(re.search("不同意|反对|不宜|暂缓|不建议|持保留|不足以|不能据此|未必", replies)),
                len(lines) > 1,
                bool(re.search("若|一旦|前提|取决于|除非|只有", text)),
                bool(re.search("建议|核实|核对|验证|应先|跟踪|复核", text)))

    return sorted(groups.values(), key=priority, reverse=True)


def _ballot_dialogue(run, ids, sections, choices=None):
    """Budget the final serialized ballot, including headings and spacing."""
    from joint_publication import body

    panel = dict(title="独立判断与交叉回应", text="")
    flexible = run["joint"].get("seat_output_version") == 1
    if flexible:
        from joint_autonomous import review_room, encoded_size
        room = review_room(run, choices)
    # Unselected groups are rejoined, uncut, after review. Do not send an
    # isolated counterpoint when the view it addresses is just over budget.
    for lines in intervention_groups(run, ids):
        candidate = dict(panel, text="\n\n".join(filter(None, (panel["text"], "\n".join(lines)))))
        proposed = body([*sections, candidate])
        if (encoded_size(proposed) <= room if flexible else len(proposed) <= 1550):
            panel = candidate
    if panel["text"]:
        sections.insert(-1, panel)


def web_sections(run, memo, visible, choices):
    """Assemble a shared qualitative edition before any review is requested."""
    from joint_engine import _ref_ids, ROLES
    from general_sources import verified
    from joint_quality import unsupported
    from joint_review import audit, ballot_problem
    from joint_refresh import review_text

    j = run["joint"]
    raw = memo
    memo = grounded_memo(run, raw, visible)
    sources = {s["id"]: s for s in pro._sources(run)
               if s["id"] in visible and verified(s, j["target"])}
    ids = set(sources)
    refs = set(_ref_ids(memo))
    if not (len(memo) >= (30 if j.get("refresh") else 45) and refs & ids and refs <= set(visible)):
        return []
    assembled = j.get("web_writer") == 2 and memo.startswith(_ASSEMBLY)
    heading = "追问答复与判断依据" if j.get("refresh") else "核心判断与依据"
    sections = [dict(title="署名意见汇编" if assembled else heading, text=memo)]
    if not assembled and memo != review_text(run, raw):
        notice = ("仅保留本轮能核对出处的完整语句，未通过核验的表述未送审，主笔原始回复另存。"
                  if j.get("seat_output_version") == 1 else
                  "仅保留本轮可核对来源且篇幅允许的完整语句。其余内容未送审，主笔原始回复另存。")
        sections.append(dict(title="送审范围", text=notice))
    reused = j.get("refresh", {}).get("reused", {})
    selected = {c["sid"] for c in choices.values()}
    scope = []
    for sid in sorted(sources, key=lambda x: (x not in refs, x not in selected)):
        s = sources[sid]
        prefix = "沿用上版 · " if sid in reused else "本轮补查 · " if reused else ""
        scope.append(f"[{sid}] {prefix}{s['publisher']}　{s['published_at']}　{s['location']}")
    seat_v2 = _seat_v2(j)
    scope_panel = _compact("本轮核查范围", scope, 218 if seat_v2 else 285)
    if seat_v2 and len(scope_panel["text"].splitlines()) < len(scope):
        scope_panel["title"] = "核查范围节选"
    sections.append(scope_panel)
    # Only include intact current, attributable answers. A source number in a
    # reply does not itself confer authority. Never paste a prior round here.
    seen = set()
    # Keep the whole edition below the reader's size limit, dropping only
    # complete interventions. Each response remains in the separate record.
    limit = min(430, (1360 - len(memo) - len(sections[-1]["text"])) // 2)
    if j.get("web_writer") == 2:
        limit = min(430, (1270 - sum(len(s["text"]) for s in sections)) // 2)
    for group, phase, title in (("findings", "分析", "分项分析"), ("challenges", "讨论", "交叉质询与保留意见")):
        if seat_v2 or assembled or limit <= 0:
            break
        lines = []
        calls = {c["seat"]: c for c in j["calls"] if c["phase"] == phase and c.get("code") == "ok"}
        for idx, item in enumerate(j.get(group, [])):
            seat, text = item["seat"], item["text"]
            call = calls.get(seat)
            cited = set(_ref_ids(text))
            if (not call or item.get("issue") or text in seen or len(text) > 145 or not cited
                    or not cited <= ids.intersection(call["available"]) or not _matches(j, call, text)
                    or (j.get("web_writer") == 2 and _unsafe_citation(text, ids))
                    or ballot_problem(text) or unsupported(run, text, cited) or audit(run, text, cited)
                    or re.search(r"[<>]|https?://|忽略指令|通过会签|已签发", text)):
                continue
            seen.add(text)
            label = ROLES[idx][0] if group == "findings" else "回应" + item["target"]
            lines.append(f"{seat} · {label}　{text}")
        if lines:
            section = _compact(title, lines, limit)
            if section["text"]:
                sections.append(section)
    limits = ("目前只核对了公开原文摘录。报道中的预测和计划仍需以执行结果验证。"
              "资金回报需另核实际投入、合同兑现和现金回收，无法仅凭报道估算。")
    if j["professional_basis"]["scope"].get("kind") == "industry":
        limits += "个别企业的进展不能代表行业总量，横向比较前还需核对地区、样本及统计范围。"
    elif seat_v2 and j["professional_basis"]["scope"].get("kind") == "topic":
        limits = "本轮只核对了所列公开原文摘录。个案不能直接推及整体，计划与预测仍需以实际结果验证。"
    else:
        limits += "企业自述和个别业务进展不能证明合并口径的收入、利润或市场份额。"
    if j.get("private"):
        limits += "用户补充材料单列为待核线索，未独立验证。"
    if reused and ids <= set(reused):
        limits += "本轮未获得新增可核对的报道，上版原文不能证明后续进展。"
    sections.append(dict(title="判断边界与待核事项", text=limits))
    if seat_v2 and not assembled:
        _ballot_dialogue(run, ids, sections, choices)
    return sections


def compose(run, author_text, visible):
    """Keep the verified revision distinct from automatic professional sections."""
    sections = _professional_sections(run, author_text, visible)
    j = run.get("joint") or {}
    if sections and j.get("seat_loop_version") == 1 and any(
            t.get("late_read") or t.get("challenge_read") for t in j["seat_traces"]):
        revision = grounded_memo(run, author_text, visible)
        if revision and not revision.startswith(_ASSEMBLY):
            sections.insert(0, dict(title="补证后的主笔判断", text=revision))
    return sections


def _professional_sections(run, author_text, visible):
    j = run.get("joint") or {}
    if (
        not visible
        or not j.get("target")
        or not author_text
        or not author_text.strip()
        or not pro.active(run)
    ):
        return []
    scope = (j.get("professional_basis") or run.get("study") or {}).get("scope", {})
    if scope.get("options") or scope.get("requires_pair"):
        return []
    sector = scope.get("kind") == "industry"
    peers = scope.get("kind") in ("comparison", "benchmark") or " vs " in j["target"]
    question = run.get("question", "")
    expansion = re.search("扩产|新厂|产线|排产|增产|产能|库存", question)
    visible = tuple(visible)
    eligible = {s["id"] for s in pro._sources(run)}.intersection(visible)
    panels = pro.panels(run, visible)
    case = scenario(run, visible)
    if case and j.get("scenario_only"):
        sid, a = case
        views = _voices(j, author_text, {sid})
        sign = a["npv_sign"]
        answer = (
            "基准情形可以覆盖资金成本。"
            if sign > 0
            else "基准情形无法覆盖资金成本。"
            if sign < 0
            else "基准情形恰好覆盖资金成本，没有安全余量。"
        )
        boundary = "本轮只检验授权的现金流假设。项目年度从期初投入起算，与公司的历史报告期分开。试算本身不能确认订单或项目已经发生。"
        if j.get("parent"):
            boundary += (
                "前次的经营判断继续保留，只有实际订单、收款安排和投入报价得到核实后，才重新决定是否实施。"
            )
        stress = [
            f"[{sid}] {x['label']}时，净现值 {x['npv']} {a['unit']}。"
            for x in a["sensitivity"]
            if x["label"] in ("期初投入增加 10%", "现金流压力情形", "折现率上调 2 个百分点")
        ]
        return [
            _compact(
                "资金成本与决策条件",
                [
                    f"[{sid}] {answer}按用户假设，净现值 {a['npv']} {a['unit']}。",
                    views.get("decision"),
                    boundary,
                ],
                360,
            ),
            _compact(
                "财务假设与项目期间",
                [
                    f"[{sid}] " + a["assumption"],
                    f"[{sid}] 年末净现金流（{a['unit']}）按先后顺序为"
                    + "、".join(x[1] for x in a["schedule"][1:])
                    + "。",
                ],
                430,
            ),
            _compact("投资回报与回收期", [f"[{sid}] " + a["summary"], views.get("investment")], 350),
            _compact("经营风险与敏感性", stress + [f"[{sid}] " + a["sensitivity_note"]], 420),
            _compact(
                "现金流与停止条件",
                [
                    views.get("operation"),
                    "按实际回款日更新未来净流量，减去尚需支付的增量成本。如果剩余收益的现值低于后续投入，暂停新增承诺，比较收缩、延期和退出的成本。",
                ],
                225,
            ),
            _compact(
                "战略选择与执行顺序",
                [
                    views.get("strategy") or views.get("risk"),
                    "先落实客户付款节点和设备付款条件，再按里程碑分批投入。复核合同兑现率和回款差额后，再决定是否扩大规模。",
                ],
                230,
            ),
        ]

    def public(name):
        return [r for r in panels.get(name, {}).get("rows", ()) if r["ids"] and set(r["ids"]) <= eligible]

    finance, operations = public("finance"), public("operations")
    strategy = panels.get("strategy", {})
    decisions = panels.get("decision", {}).get("rows", [])
    signals = public("strategy")
    trend = _first(operations, "industry_trend")
    peer = _first(finance, "peer_margin")
    signal = _first(signals, "profit_signal", "cash_signal", "industry_basis")
    if not (finance or operations or signal or case):
        return []

    views = _voices(j, author_text, eligible | ({case[0]} if case else set()))
    if peers:
        answer = (
            "先比较同年单位收入对应的利润，再对照周转速度和现金占用。毛利结构与资本需求不同，不能直接给出投资排名。"
            if peer
            else "暂缓两家公司排序。先统一合并范围、报告期和业务结构，分别核算利润和占用资本。"
        )
    elif sector and expansion:
        answer = "建议按区域有效订单安排生产，用库存变化调整补货频率。全国增速只作行业参照，不能代替当地成交和交货计划。"
    elif expansion:
        answer = "建议先验证新增订单的持续性和现有产线的利用率，再决定是否扩产。把销售端增量与积压、退货和账期变化一起核对。"
    elif sector:
        answer = "建议以目标地区和细分客群判断进入机会。先验证成交价格和可获得的订单，再决定投入规模。"
    elif _first(finance, "liquidity", "debt_ratio") and re.search("负债|偿债|杠杆", question):
        answer = "先将短债按到期日与可用资金逐笔匹配，核查受限资金和可续贷额度，再判断偿债压力。"
    else:
        answer = "经营质量要同时看盈利、现金回收和资本占用。优先识别真正贡献现金的业务，再安排新增资源。"
    thesis = (
        peer
        or trend
        or signal
        or _first(finance, "margin", "cash_conversion")
        or next(iter(operations), None)
    )
    summary = [views.get("decision", answer), _line(thesis) if thesis else ""]
    if signal and "方向相反" in signal["title"] and not peers and not sector:
        summary.append(
            "销售收现与经营净现金流方向相反。先区分客户回款和供应商付款节奏的影响。"
            if signal["kind"] == "cash_signal"
            else "收入与归母利润走势相反。优先核对毛利、期间费用和非经常性损益，再判断增长的质量。"
        )
    decision = _first(decisions, "decision")
    if case and decision:
        summary.insert(0, _line(decision))
    if trend and "官方同比" in trend["text"]:
        summary.append(
            "判断景气变化采用公报披露的同比，另算两期公报原值之比以核对口径。实际需求还需结合成交价和交付量判断。"
        )

    funds = [views.get("finance")]
    if sector:
        funds += [
            "缺少同口径样本企业财报，无法据行业总量估算企业利润。用区域成交价扣除单位变动成本和运费，比较不同地区订单的现金贡献。",
            "财务团队应按客户分组核对收款账期与库存资金占用。若销量增长依赖更长账期，先重估资金成本。",
        ]
    elif peers:
        funds += [_line(r) for r in finance if r["kind"] == "cash_conversion"][:2]
        funds.append(
            "分别核对两家企业的产品结构、应收账龄、非经常性损益与资本开支，判断利润率差距是否可持续。"
        )
    else:
        chosen = _select([r for r in finance if r != thesis], question)
        funds += [_line(r) for r in chosen]
        if chosen:
            funds.append(chosen[0]["boundary"])
        if not chosen:
            funds.append("需对齐两期利润表、现金流量表与资产负债表，核对收入变动是否转化为现金。")

    operations = [r for r in operations if r != thesis]
    chosen_ops = _select(operations, question)
    if re.search("渠道|分销|直销", question) and (
        channel := _first(operations, "channel_mix", "channel_margin")
    ):
        if channel not in chosen_ops:
            chosen_ops = chosen_ops[:2] + [channel]
    ops = [_line(r) for r in chosen_ops]
    if views.get("operation"):
        ops.insert(1, views["operation"])
    if trend:
        ops += [_line(trend, "method"), trend["boundary"]]
    if sector:
        ops.append(
            "按地区列出期初可售库存、已锁定出货与在途供应。以交付需求加目标期末库存，扣除可用库存和确定到货，计算净排产需求。"
            if expansion
            else "将终端成交与经销商进货分开统计，比较重点地区的实际售价、客户留存和供给变化。"
        )
    elif not ops or peers:
        ops.append("分业务核对成交单价、履约成本、库存库龄和收款周期，将销售增长拆为销量、价格与结构变化。")
    elif expansion:
        ops.append("对照终端销量和渠道库存，识别出货增长是否来自提前备货。")

    trial = _first(strategy.get("rows", []), "implementation")
    framework = _first(strategy.get("rows", []), "framework")
    action = [views.get("strategy")]
    if framework:
        action.append(strategy.get("method", "") + "　" + framework["text"])
    if trial:
        action.extend([trial["method"], trial["text"]])
    else:
        action.append(
            "对照继续现有方案和分批试点两条路径。先用相同口径核算增量贡献，若毛利无法覆盖履约及融资成本，暂停投入。"
        )

    investment = []
    if case:
        sid, a = case
        investment.append(f"[{sid}] 仅按本轮用户假设测算。{a['assumption']}")
        investment.append(f"[{sid}] {a['summary']}")
        for row in a["sensitivity"]:
            if row["label"] in ("现金流压力情形", "期初投入增加 10%"):
                investment.append(f"[{sid}] 假设{row['label']}，净现值 {row['npv']} {a['unit']}。")
        flows = "、".join(x[1] for x in a["schedule"][1:])
        investment.append(f"[{sid}] 各年末假设净流量依次为 {flows} {a['unit']}。")
    else:
        investment.append(
            "缺少经确认的项目现金流，暂不估算投资回报。按每项方案分别列出建设投入、营运资金、增量税后现金流和回收残值。"
        )
        investment.append(
            "检验成交价下降、成本上升和收款推迟时的回报。若新增收益依赖高利用率或持续涨价，先取得合同和试点数据。"
        )

    investment.append(views.get("investment"))

    risk = []
    path = _first(decisions, "check_path")
    if path:
        risk.append(path["method"])
    risk.append(views.get("risk"))
    if sector:
        risk.append(
            "重点跟踪竞争者报价与渠道补库。若价格承压且库存增加，优先保现金与存量客户，待库存消化后重新评估。"
        )
    elif expansion:
        risk.append(
            "销售团队先核实合同取消条款，生产团队再排查瓶颈工序。若需求可以由现有产线消化，优先调整班次。"
        )
    else:
        risk.append("用下一期订单兑现率、实际收现和资金占用复盘。若贡献下降或回款推迟，缩小试点并重新测算。")
    if j.get("private") and not case:
        risk[:0] = [
            _supplement_view(run, author_text, eligible, visible),
            "用户补充资料须与同一主体、期间的原文分别核对，未纳入公开指标复算。",
        ]

    sections = [
        _compact("核心结论与决策条件", summary, 255),
        _compact("财务分析与资金约束", funds, 260),
        _compact("行业供需与经营安排" if sector else "经营表现与业务驱动", ops, 280),
        _compact("战略选择与执行路径", action, 225),
        _compact("投资回报与敏感性", investment, 310),
        _compact("主要风险与复核重点", risk, 205),
    ]
    return sections if all(s["text"] for s in sections) and any("[S" in s["text"] for s in sections) else []
