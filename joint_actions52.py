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
            r"\n指令版本 52\n可选编号 (-|[1-8](?:,[1-8]){0,7})\n可回应席 (-|[1-6](?:,[1-6]){0,5})\Z",
            message,
        )
        if not menu:
            return None
        choices = ["补读" + n for n in menu[1].split(",") if n != "-"]
        props = {}
        if phase == "任务：讨论":
            props["peer"] = _enum(menu[2].split(","))
        choices.append("补查")
        props.update(view=string, action=_enum([*choices, "结束"]), query=string,
                     importance=_enum(["关键", "旁证", ""]), reason=string)
        name = "research_action"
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


def _load(raw, keys):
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


def ballot(raw, message):
    fmt = response_format(message)
    if not fmt or fmt["json_schema"]["name"] != "research_ballot":
        return ""
    props = fmt["json_schema"]["schema"]["properties"]
    row = _load(raw, set(props))
    if not row or not row["reason"] or not row["opinion"]:
        return ""
    if any(row[k] not in props[k]["enum"] for k in ("vote", "reference")):
        return ""
    ref = row["reference"]
    if ref.startswith("S"):
        ref = "[" + ref + "]"
    return row["vote"] + "｜" + row["reason"] + "\n观点 " + ref + " " + row["opinion"]
