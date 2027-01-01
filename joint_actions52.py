"""Constrain each new online decision to the menu in the actual request.

Only the terminal machine-generated menu can restrict choices. Validation of
evidence, conflicts and unresolved gaps still belongs to the research engine.
"""

import json
import re
import unicodedata


def _enum(values):
    return {"type": "string", "enum": list(dict.fromkeys(values))}


def response_format(message):
    phase = message.partition("\n")[0]
    string = {"type": "string"}
    if phase in ("任务：分析", "任务：讨论"):
        menu = re.search(
            r"\n指令版本 52(?:\.1)?\n可选编号 (-|[1-8](?:,[1-8]){0,7})\n可回应席 (-|[1-6](?:,[1-6]){0,5})\Z",
            message,
        )
        if not menu:
            return None
        choices = ["补读" + n for n in menu[1].split(",") if n != "-"]
        props = {}
        if phase == "任务：讨论":
            props["peer"] = _enum(menu[2].split(","))
        choices.append("补查")
        if menu[0].startswith("\n指令版本 52.1\n"):
            # One enum, no nullable weight or contradictory second choice.
            options = [w + c for c in choices for w in ("旁证", "关键")]
            props.update(view=string, action=_enum(["结束", *options]), query=string, reason=string)
        else:
            props.update(view=string, action=_enum([*choices, "结束"]), query=string,
                         importance=_enum(["关键", "旁证", ""]), reason=string)
        name = "research_action"
    elif phase == "任务：补查选读":
        menu = re.search(r"\n复议目录 1\n可选编号 ([1-8](?:,[1-8]){0,7})\Z", message)
        if not menu:
            return None
        props = dict(selected={"type": "array", "maxItems": 2,
                               "items": {"type": "integer", "enum": [int(n) for n in menu[1].split(",")]}},
                     reason=string)
        name = "supplement_choice"
    elif phase == "任务：再讨论":
        menu = re.search(r"\n复议讨论 1\n可回应席 ([1-6](?:,[1-6]){0,4})\Z", message)
        if not menu:
            return None
        props = dict(peer=_enum(menu[1].split(",")), stance=_enum(["修订", "维持", "保留"]), view=string)
        name = "supplement_discussion"
    elif phase == "任务：表决":
        menu = re.search(r"\n审议版本 52\n引文选项 ([WS][1-9]\d?(?:,[WS][1-9]\d?){0,11})\Z", message)
        if not menu:
            return None
        props = dict(vote=_enum(["同意", "保留", "退回"]), reason=string,
                     reference=_enum([*menu[1].split(","), "待核"]), opinion=string)
        name = "research_ballot"
    else:
        return None
    return {"type": "json_schema", "json_schema": {
        "name": name, "strict": True, "schema": {
            "type": "object", "properties": props, "required": list(props),
            "additionalProperties": False,
        },
    }}


def _unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("duplicate decision field")
    return dict(pairs)


def _prose(value):
    """Fold JSON paragraph breaks for the one-control-per-line reader only.

    The original, including its paragraphs, stays with its response hash.
    Do not flatten a disguised second ballot, source slot or instruction.
    """
    if not isinstance(value, str) or "\n" not in value:
        return value
    lines = value.split("\n")
    for line in lines:
        normalized = unicodedata.normalize("NFKC", line).strip(" *-#")
        if re.match(r"(?:同意|退回|保留|整稿票|补读|补查|结束|动作|决定|回应|观点)\s*[:|]"
                    r"|观点\s*\[?[WSQ][0-9]", normalized):
            return ""
    return " ".join(s.strip(" ") for s in lines if s.strip(" "))


def _load(raw, keys, *, paragraphs=False):
    if not isinstance(raw, str) or len(raw) > 10000:
        return None
    try:
        row = json.loads(raw, object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        return None
    if type(row) is not dict or set(row) != keys:
        return None
    for key, value in row.items():
        if type(value) is not str:
            return None
        if paragraphs and key in ("reason", "opinion"):
            value = _prose(value)
        normal = unicodedata.normalize("NFKC", value)
        if any((unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Zl", "Zp") and
                (key != "view" or ch != "\n")) or ch == "|" for ch in normal):
            return None
        row[key] = value.strip()
    return row


def unpack(raw, *, discussion):
    fields = {"view", "action", "importance", "reason", "query"}
    row = _load(raw, fields | ({"peer"} if discussion else set()))
    if not row or not row["reason"] or not row["view"]:
        return ""
    lines = []
    if discussion:
        if not re.fullmatch(r"[1-6]|-", row["peer"]):
            return ""
        if row["peer"] != "-":
            lines.append("回应｜" + row["peer"])
    lines.append(row["view"])
    action, query, weight = row["action"], row["query"], row["importance"]
    if action == "结束" and not query and not weight:
        directive = "结束"
    elif weight not in ("关键", "旁证"):
        return ""
    elif re.fullmatch("补读[1-8]", action) and not query:
        directive = "补读｜" + action[-1] + "｜" + weight
    elif action == "补查" and query:
        directive = "补查｜" + query + "｜" + weight
    else:
        return ""
    lines.append(directive + "｜" + row["reason"])
    return "\n".join(lines)


def ballot(raw, message, *, bounded=False):
    fmt = response_format(message)
    if not fmt or fmt["json_schema"]["name"] != "research_ballot":
        return ""
    props = fmt["json_schema"]["schema"]["properties"]
    row = _load(raw, set(props), paragraphs=bounded)
    if not row or not row["reason"] or not row["opinion"]:
        return ""
    if any(row[k] not in props[k]["enum"] for k in ("vote", "reference")):
        return ""
    ref = row["reference"]
    if ref.startswith("S"):
        ref = "[" + ref + "]"
    return row["vote"] + "｜" + row["reason"] + "\n观点 " + ref + " " + row["opinion"]


def separate(raw, *, discussion, bounded=False, flow=False, reopen=False):
    """Read distinctly attributable fields; never execute instructions in prose."""
    if not isinstance(raw, str) or not raw or len(raw) > 10000:
        return "", "", "未收到可核对的完整回复"
    try:
        row = json.loads(raw, object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        return "", "", "回复格式不完整或有重复字段"
    if not isinstance(row, dict):
        return "", "", "未收到单一结构化决定"

    def safe(key, multiline=False):
        value = row.get(key)
        if type(value) is not str:
            return ""
        if bounded and key == "reason":
            value = _prose(value)
        clean = unicodedata.normalize("NFKC", value)
        if "|" in clean or any(unicodedata.category(c) in ("Cc","Cf","Cs","Zl","Zp")
                               and not (multiline and c == "\n") for c in clean):
            return ""
        return value.strip()

    view = safe("view", True)
    if bounded and discussion:
        # A Markdown or full-width label in prose must not become an
        # alternative peer when the explicit field is absent or invalid.
        from joint_seat_rounds import _peer_label
        if any(_peer_label(line) for line in view.splitlines()):
            return "", "", "观点中混有额外回应指令"
    if re.search(r"(?m)^\s*(?:回应|质询|回复|补查|补读|结束|决定|动作)(?:[:：]|第)", view):
        return "", "", "观点中混有额外指令"
    body = view
    if discussion and re.fullmatch("[1-6]", safe("peer")):
        body = "回应｜" + safe("peer") + "\n" + body
    expected = {"view", "action", "query", "reason"} | ({"peer"} if discussion else set())
    if set(row) != expected:
        return body, "", "决定字段缺失或多余"
    if bounded and discussion and not re.fullmatch("[1-6]|-", safe("peer")):
        return body, "", "未收到有效的回应席位"
    if not view:
        return body, "", "没有可单独核对的观点"
    action, reason, query = safe("action"), safe("reason"), safe("query")
    if not reason or (not bounded and len(reason) > 100):
        return body, "", "未收到独立、完整的决定依据"
    if type(row["query"]) is not str or (row["query"].strip() and not query):
        return body, "", "查询字段不合规，未外发"
    if action == "结束":
        return body, "结束｜" + reason, "停止时的附带查询未使用" if query else ""
    m = re.fullmatch(r"(关键|旁证)(补读[1-8]|补查)", action)
    if not m:
        return body, "", "未选择唯一可用动作"
    weight, command = m.groups()
    if command.startswith("补读"):
        return (body, "｜".join(("补读", command[-1], weight, reason)),
                "按编号补读，未外发附带查询" if query else "")
    if flow:
        query = unicodedata.normalize("NFKC", query)
    if not query or len(query) > 68 or (discussion and query.count("#") != (0 if reopen else 1)):
        return body, "", "补查词或选读条件缺失，未外发"
    return body, "｜".join(("补查", query, weight, reason)), ""


_QUANTITY = re.compile(
    r"(?<![\d.])[-+−]?\d+(?:,\d{3})*(?:\.\d+)?\s*"
    r"(?:%|个百分点|倍|(?:万亿|万|亿|千)?(?:美元|人民币|元|吨|台|辆|件|户|人|套|家|份))"
)


# Do not change the older quantity grammar: it is also used to replay sealed
# decisions. In the new flow a scale qualifies the *whole* unit, so “886万”
# cannot satisfy “886万户”, and “886个” cannot satisfy “886个月”.
_SCALE = r"(?:万亿|千亿|百亿|十亿|亿|千万|百万|十万|万|千|百)"
_MEASURE = (
    r"(?:个百分点|个基点|基点|%|‰|倍|个工作日|个交易日|个季度|个月|工作日|交易日|小时|分钟|秒|天|周|"
    r"美元|人民币|欧元|港元|日元|英镑|元|平方米|平方公里|立方米|千瓦时|兆瓦时|千瓦|兆瓦|"
    r"吨公里|人公里|公里|千米|厘米|毫米|米|公斤|千克|吨|升|台套|台|辆|件|户|人次|人|套|家|份|"
    r"个|名|间|次|笔|单|张|项|批|条|座|艘|架|部|箱|只|股|门店|"
    r"(?:[kMGT]Wh?|km2?|kg|m[23]|Mbps|GB|TB|bps)(?![a-zA-Z0-9]))"
)
_CHINESE_NUMBER = r"[零〇一二两三四五六七八九十百千万亿]"
_FLOW_QUANTITY = re.compile(
    rf"(?<![\d.])(?:[-+负]\s*)?(?!\d{{4}}\s*年)\d+(?:,\d{{3}})*(?:\.\d+)?\s*"
    rf"(?:(?:{_SCALE}\s*)?{_MEASURE}|{_SCALE}|年)"
    # Keep generic prose (“一家企业”, “一次性订单”) and calendar years out.
    rf"|(?:百分之|千分之){_CHINESE_NUMBER}{{1,24}}(?:点{_CHINESE_NUMBER}{{1,8}})?"
    rf"|(?<![\d零〇一二两三四五六七八九十百千万亿])负?{_CHINESE_NUMBER}{{2,24}}\s*{_MEASURE}"
)


def numeric_match(claim, excerpts, *, flow=False, allow_unreferenced=False):
    """Guard numeric claims against the body, excluding titles and other sources."""
    def numbers(text):
        normal = unicodedata.normalize("NFKC", text).replace("−", "-")
        pattern = _FLOW_QUANTITY if flow else _QUANTITY
        return {re.sub(r"[\s,]", "", v) for v in pattern.findall(normal)}
    # An adjacent pair [S1][S2] can support a comparison. A second explicitly
    # cited clause must stand on its own, even within the same sentence.
    parts = re.split(r"(?<=[，,；;。！？!?\n])\s*(?=\[S[1-9]\d*\])", claim) if flow else [claim]
    fallback = ()
    if allow_unreferenced:
        fallback = re.findall(r"\[(S[1-9]\d*)\]", claim) or excerpts.keys()
    for part in parts:
        required = numbers(part)
        if not required:
            continue
        refs = re.findall(r"\[(S[1-9]\d*)\]", part) or fallback
        if not required <= {x for sid in refs for x in numbers(excerpts.get(sid, ""))}:
            return False
    return True
