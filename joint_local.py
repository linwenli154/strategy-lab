"""Six distinct pinned checkpoints on Apple Silicon. No downloads or network fallback.

Each request runs in a short-lived, network-denied process so a model cannot read
the web app's environment and the next seat can reuse the GPU memory.
"""

import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys

_ROOT = Path(__file__).resolve().parent
_DEV = _ROOT / "output/dev"
_INSTALL = _DEV / "day05-mlx"
_PYTHON = _INSTALL / "env/bin/python"
_SANDBOX = Path("/usr/bin/sandbox-exec")
_MAX_INPUT = 8192
_MAX_OUTPUT = {"检索": 96, "选读": 200, "分析": 320, "讨论": 320, "主笔": 640, "表决": 192}
_TIMEOUT = 48
_SPECIAL = re.compile(r"<(?:\|[^>\s]{1,80}\||start_of_turn|end_of_turn|bos|eos|/?think|/?s)>")

# The isolated worker needs only a local module with pinned file checksums.
if __name__ == "__main__":
    sys.path.insert(0, str(_ROOT))
from scripts.panel_mlx import BUILDS, checked_folder

_MODELS = {
    "Qwen3": "mlx-community/Qwen3-1.7B-4bit",
    "Gemma3": "mlx-community/gemma-3-1b-it-4bit",
    "Llama3.2": "mlx-community/Llama-3.2-3B-Instruct-4bit",
    "Qwen2.5": "mlx-community/Qwen2.5-0.5B-Instruct-4bit",
    "LFM2.5": "mlx-community/LFM2.5-1.2B-Instruct-4bit",
    "Qwen3.5": "mlx-community/Qwen3.5-0.8B-4bit",
}

# Revisions and SHA-256 digests of the additional public static MLX builds.
_EXTRA = {
    "mlx-community/LFM2.5-1.2B-Instruct-4bit": {
        "revision": "dee2f8a2786e6648bb644a7ca40652842490034b",
        "files": {
            "chat_template.jinja": "3acb41f339d069a43037e6b9a9715cbeece8874eb25a7cabf1a33903d7724d6d",
            "config.json": "3201758c1b68e92a8102583626b0d76f70ff4c6fc2e2b99d32e96cdbe6788cea",
            "generation_config.json": "5ffd97da1dec4308543894569662d96e923ed01f7a9d8c7ff5aea7f800738cbd",
            "model.safetensors": "d837f243744bbdbe7dd032f90b482a1c45d5b6035b25c1d7804d0f4c74b5c004",
            "model.safetensors.index.json": "3074009e9be56358bf8edc25354572cbca2b5a625e02f8a2c2789a656f51f5a1",
            "special_tokens_map.json": "742aefe2b7dec496e8caffdba03a75d0c1a9925d53bd3f3e0d388c96b591b6f4",
            "tokenizer.json": "df1d8d5ec5d091b460562ffd545e4a5e91d17d4a0db7ebe733be34ed374377bd",
            "tokenizer_config.json": "2a52ec012d3df831ba434b081bef3726a6ee22501f062ad8353c557a0cfa0d01",
        },
    },
    "mlx-community/Qwen2.5-0.5B-Instruct-4bit": {
        "revision": "a5339a4131f135d0fdc6a5c8b5bbed2753bbe0f3",
        "files": {
            "added_tokens.json": "58b54bbe36fc752f79a24a271ef66a0a0830054b4dfad94bde757d851968060b",
            "config.json": "b045e57ea90b8f1b35f89f954b176a5c1faa02bd0af2c89bcec191239d66cef4",
            "merges.txt": "8831e4f1a044471340f7c0a83d7bd71306a5b867e95fd870f74d0c5308a904d5",
            "model.safetensors": "ddffab9cbc7bf6dde941c6724841eeca8981fcfa81ca20ff8efff1396326d153",
            "model.safetensors.index.json": "54001cb4c11197119c206dde28e7be08e5872aab6c6d271aed339ec77e84f870",
            "special_tokens_map.json": "76862e765266b85aa9459767e33cbaf13970f327a0e88d1c65846c2ddd3a1ecd",
            "tokenizer.json": "a8506e7111b80c6d8635951a02eab0f4e1a8e4e5772da83846579e97b16f61bf",
            "tokenizer_config.json": "f7c61e32b7a17d19bf8e7037dcb74079a833e53ea9801f24008cac68458f03b7",
            "vocab.json": "ca10d7e9fb3ed18575dd1e277a2579c16d108e32f27439684afa0e10b1440910",
        },
    },
    "mlx-community/Qwen3.5-0.8B-4bit": {
        "revision": "da28692b5f139cb0ec58a356b437486b7dac7462",
        "files": {
            "chat_template.jinja": "273d8e0e683b885071fb17e08d71e5f2a5ddfb5309756181681de4f5a1822d80",
            "config.json": "ba7770da23eae5ebd6827571f086e331956b33f4442a9e876fb4aa10969a6772",
            "model.safetensors": "f5a0d9dd3efa73510542a8023d610ff26be2b4b020d181cfc4bedaa1fcc5dd9e",
            "model.safetensors.index.json": "6e48f2fa5d6f033a6d77bf833abfa9698ca24d1715ecea4c67447bcfaee44650",
            "tokenizer.json": "87a7830d63fcf43bf241c3c5242e96e62dd3fdc29224ca26fed8ea333db72de4",
            "tokenizer_config.json": "e98f1901ac6f0adff67b1d540bfa0c36ac1a0cf59eb72ed78146ef89aafa1182",
            "vocab.json": "ce99b4cb2983d118806ce0a8b777a35b093e2000a503ebde25853284c9dfa003",
        },
    },
}
_SPECS = dict(BUILDS)
for _model, _spec in _EXTRA.items():
    _SPECS[_model] = dict(_spec, directory="day31-mlx/" + _model.split("/")[1])


def _folder(spec):
    folder = _DEV / spec["directory"]
    if folder.resolve() != folder or not folder.is_dir():
        raise ValueError("local_build_missing")
    expected = set(spec["files"])
    for path in folder.iterdir():
        if (
            path.is_symlink()
            or not path.is_file()
            or (
                path.name not in expected
                and path.name.lower() not in {"readme.md", "notice.txt", "license.txt"}
            )
        ):
            raise ValueError("local_build_changed")
    return checked_folder(spec)


def _phase(messages):
    if (
        not isinstance(messages, list)
        or len(messages) != 2
        or any(
            not isinstance(m, dict)
            or set(m) != {"role", "content"}
            or not isinstance(m["content"], str)
            or not m["content"].strip()
            or _SPECIAL.search(m["content"])
            for m in messages
        )
        or [m["role"] for m in messages] != ["system", "user"]
    ):
        return None
    header = messages[-1]["content"].partition("\n")[0]
    return next((phase for phase in _MAX_OUTPUT if header == "任务：" + phase), None)


_CURRENT_PROTOCOL = "请独立核对引用和计算依据。"
_EVIDENCE_START = "\n证据包（摘要须复核，用户资料未经独立核验）\n"
_EVIDENCE_LINE = re.compile(
    r"^(\[S[1-9]\d?\]) (原文|摘要|用户提供|前版原文留存，读取于\S+|授权选段，待核|补查原文|前版留存原文 \S+) \S"
)


def _choices(phase, prompt, *, current=False):
    """Only constrain the first field. Never add a reference or repair a vote after decoding."""
    if phase == "表决":
        return ("同意｜", "保留｜", "退回｜")
    if phase in ("检索", "选读"):
        return ()
    # Exclude inline examples, the question, and references quoted in other readers' answers.
    if current:
        # Source excerpts are normalized to single lines by the engine. The
        # first non-source line begins the work instructions or another seat's text.
        if prompt.count(_EVIDENCE_START) != 1:
            return ()
        packet = prompt.partition(_EVIDENCE_START)[2]
        originals, supplied = [], []
        for line in packet.splitlines():
            match = _EVIDENCE_LINE.match(line)
            if not match:
                break
            if match[2] in ("原文", "补查原文"):
                originals.append(match[1])
            elif match[2] in ("授权选段，待核", "用户提供"):
                supplied.append(match[1])
        # Prefer a fresh anchor for public claims. Uploaded evidence can
        # still be discussed and cited separately in the rest of the reply.
        labels = originals or supplied
    else:
        packet = prompt.rpartition("\n证据包（")[2]
        labels = re.findall(r"^(\[S[1-9]\d?\]) (?:原文|摘要|用户提供|前版原文留存，读取于\S+) ", packet, re.M)
    if not labels:
        return ()
    return (*dict.fromkeys(labels), "证据不足")


def _short_reply(messages, phase):
    """Only new local one-sentence prompts opt into the additional grammar."""
    return (
        phase in ("分析", "讨论", "表决")
        and messages[0]["content"].endswith(_CURRENT_PROTOCOL)
        and messages[1]["content"].endswith("仅写一句完整的中文句子，以句号结束。")
    )


_PACKET_HEADING = re.compile(
    r"^(?:原文|摘要|用户提供|前版原文留存|前版留存原文|授权选段|补查原文|交叉核验|"
    r"已取得连续两期的原值|证据包|财务分析与复算|原文与数字核对)"
)
_TABLE_HEADING = re.compile(
    r"单位[：:]|本年末比上年末增减|本年比上年增减|项目期末余额|项目期初余额|"
    r"行业分类项目|产品名称单位|主要产品产量及其增长速度|披露精度相符年报摘要|"
    r"编制单位|金额占营业收入比重|20\d\d年20\d\d年同比|^原发文"
)


def _line_allowed(body, *, end=False, prevent_copy=False):
    """Validate only the tokens *after* the selected field, not its content or position."""
    if re.search(r"[\r\n\t\u2028\u2029｜|]|\s{2,}", body):
        return False
    if re.match(r"\s*[*#`]", body):
        return False
    if prevent_copy:
        # Match labels and column headers, not names, values or a stance.
        # A model may drop the space between a label and the copied source.
        joined = re.sub(r"[\s·]+", "", body)
        if _PACKET_HEADING.match(joined) or _TABLE_HEADING.search(joined):
            return False
    if end or body.endswith(("。", "！", "？")):
        # A citation, punctuation or a heading alone is not an explanation.
        substance = re.sub(r"\[S\d+\]|^(?:理由|依据|原因)[：:]?", "", body.strip())
        return len(re.findall(r"[a-zA-Z\u3400-\u9fff]", substance)) >= 6
    return True


def _sampler(tokenizer, choices, *, short=False):
    """Greedy decoding over legal prefix tokens, then model text.

    There is no preferred label, vote weighting or generated justification here.
    Multiple labels can share an initial token (e.g. [S1] and [S11]).
    """
    import mlx.core as mx
    from mlx_lm.sample_utils import make_sampler

    greedy = make_sampler(temp=0)
    if not choices:
        return greedy
    paths = [tokenizer.encode(label, add_special_tokens=False) for label in choices]
    if any(not path or tokenizer.decode(path) != label for label, path in zip(choices, paths)):
        raise ValueError("invalid_choice_tokens")
    body = []
    stops = set(tokenizer.eos_token_ids) if short else set()
    special = set(getattr(tokenizer, "all_special_ids", ())) if short else set()
    prevent_copy = "证据不足" in choices

    def one_line(logits):
        # Select the highest-scoring legal next token before it is generated.
        # Decode the whole suffix to support UTF-8 characters split over tokens.
        # Never replace, append or repair a completed model response.
        for _ in range(24):
            token = greedy(logits)
            candidate = token.item()
            if candidate in stops:
                if _line_allowed(tokenizer.decode(body), end=True):
                    return token
            elif candidate not in special and _line_allowed(
                tokenizer.decode(body + [candidate]), prevent_copy=prevent_copy
            ):
                body.append(candidate)
                return token
            logits = mx.put_along_axis(
                logits, token[..., None], mx.array(-float("inf"), logits.dtype), axis=-1
            )
        raise ValueError("no_legal_short_reply_token")

    def sample(logits):
        nonlocal paths
        if not paths:
            return one_line(logits) if short else greedy(logits)
        ids = mx.array(sorted({path[0] for path in paths}))
        index = mx.argmax(mx.take(logits, ids, axis=-1), axis=-1)
        token = mx.take(ids, index)
        selected = token.item()
        paths = [path[1:] for path in paths if path[0] == selected and len(path) > 1]
        return token

    return sample


def _selection_count(text):
    """Read the bounded, contiguous title list, excluding the user's question."""
    start = "\n选读任务，仅返回你选中的编号。禁止复述标题、撰写摘要、编造资料。\n"
    end = "\n标题不是证据。第一行只输出一至三个编号"
    if text.count(start) != 1 or text.count(end) != 1:
        return None
    block, sep, _ = text.partition(start)[2].partition(end)
    if not sep:
        return None
    if block == "无可选标题":
        return 0
    lines = block.splitlines()
    if 1 <= len(lines) <= 8 and all(s.startswith(f"{n}. ") for n, s in enumerate(lines, 1)):
        return len(lines)
    return None


def _selection_options(chosen, count):
    """All and only the legal next choices. An empty string denotes EOS."""
    free = tuple(str(n) for n in range(1, count + 1) if str(n) not in chosen)
    if not chosen:
        return (*free, "放弃")
    more = () if "放弃" in chosen or len(chosen) >= 3 else tuple("," + n for n in free)
    return (*more, "\n备查｜", "")


def _selection_sampler(tokenizer, count):
    """Only constrain the syntax of local ID choices. The model ranks tokens.

    No selection is imputed after decoding. A model may decline every lead or
    continue with a free-form search plan, which still passes the search filter.
    """
    import mlx.core as mx
    from mlx_lm.sample_utils import make_sampler

    greedy = make_sampler(temp=0)
    chosen = []
    paths = []
    free_text = False

    def sample(logits):
        nonlocal paths, free_text
        if free_text:
            return greedy(logits)
        if not paths:
            for label in _selection_options(chosen, count):
                if label:
                    tokens = tokenizer.encode(label, add_special_tokens=False)
                    if not tokens or tokenizer.decode(tokens) != label:
                        raise ValueError("invalid_selection_tokens")
                    paths.append((tokens, label))
                else:
                    paths.extend(([token], "") for token in tokenizer.eos_token_ids)
        legal = mx.array(sorted({path[0] for path, _ in paths}))
        pos = mx.argmax(mx.take(logits, legal, axis=-1), axis=-1)
        token = mx.take(legal, pos)
        value = token.item()
        paths = [(p[1:], label) for p, label in paths if p[0] == value]
        for rest, label in paths:
            if not rest:
                if label.startswith("\n") or not label:
                    free_text = True
                else:
                    chosen.append(label.lstrip(","))
                paths = []
                break
        return token

    return sample


def _opinion_fields(text, phase):
    """Read only the final local contract, never a title or user-supplied ID."""
    if phase not in ("分析", "讨论"):
        return None
    prefix, marker, tail = text.rpartition("正文一句，不超过70字，")
    if not marker or "\n结束｜说明目前能判断到哪一步" not in tail:
        return None
    sources = re.match(r"每句开头只用可见引文编号((?:\[S[1-9]\d?\]、?)+)。", tail)
    if not sources and not tail.startswith("尚无原文，只说明缺口"):
        return None
    labels = tuple(sources[1].split("、")) if sources else ()
    peers = re.fullmatch(r"第一行只写回应｜数字，对方从([1-6、]+)中自选。不得重复原意见。", prefix.split("\n")[-1])
    targets = ()
    if peers and phase == "讨论":
        targets = tuple(f"回应｜{n}\n" for n in peers[1].split("、")) + ("无法回应\n",)
    actions = ["\n结束｜"]
    choices = re.search(r"序号只选([1-8、]+)之一", tail)
    if choices:
        actions.extend(f"\n补读｜{n}｜" for n in choices[1].split("、"))
    if phase == "分析" and "\n补查｜" in tail:
        actions.append("\n补查｜")
    return dict(peer=targets, source=(*labels, "证据不足"), action=tuple(actions))


def _opinion_sampler(tokenizer, fields):
    """Constrain field separators and valid choices, leaving judgments,
    queries and justifications to the model. Never fill in a missing field.
    """
    import mlx.core as mx
    from mlx_lm.sample_utils import make_sampler

    greedy = make_sampler(temp=0)
    options = dict(fields, weight=("关键｜", "旁证｜"), query_weight=("｜关键｜", "｜旁证｜"))
    stage = "peer" if fields["peer"] else "source"
    body, choose = [], None
    stops = set(tokenizer.eos_token_ids)
    special = set(getattr(tokenizer, "all_special_ids", ()))

    def advance(next_stage):
        nonlocal stage, choose
        stage, choose = next_stage, None
        body.clear()

    def sample(logits):
        nonlocal choose
        if stage in options:
            if choose is None:
                choose = _sampler(tokenizer, options[stage])
            token = choose(logits)
            body.append(token.item())
            value = tokenizer.decode(body)
            if value in options[stage]:
                if stage == "action":
                    advance({"\n结束｜": "reason", "\n补查｜": "query"}.get(value, "weight"))
                else:
                    advance({"peer": "source", "source": "view"}.get(stage, "reason"))
            return token
        # Only a complete sentence can transition from a view to a decision.
        # An early stop or token cap is left unaltered for downstream checks.
        for _ in range(32):
            token = greedy(logits)
            ident = token.item()
            if ident in stops:
                return token
            text = tokenizer.decode(body + [ident])
            if stage == "query" and body and re.search(r"[｜|\n]", text):
                advance("query_weight")
                return sample(logits)
            if ident not in special and _line_allowed(text):
                body.append(ident)
                if stage == "view" and text.endswith(("。", "！", "？")):
                    advance("action")
                return token
            logits = mx.put_along_axis(
                logits, token[..., None], mx.array(-float("inf"), logits.dtype), axis=-1
            )
        raise ValueError("no_legal_opinion_token")

    return sample


def _opinion_complete(text):
    # Stop only after both model-generated sentences, including the reason.
    if not text.endswith(("。", "！", "？")):
        return False
    body, sep, last = text.rpartition("\n")
    return bool(sep and body.endswith(("。", "！", "？")) and re.fullmatch(
        r"(?:结束｜|(?:补读｜[1-8]|补查｜[^｜|\n]{2,68})｜(?:关键|旁证)｜)"
        r"[^｜|\n]{4,}[。！？]", last
    ))


def _sentence_complete(text, phase):
    """Stop only at a declared end-of-sentence delimiter, never at a length cap."""
    if phase not in ("分析", "讨论", "表决") or not text.rstrip().endswith(("。", "！", "？")):
        return False
    if phase == "表决":
        return bool(re.fullmatch(r"(同意|保留|退回)｜[^\n｜|]{10,180}[。！？]\s*", text))
    return len(text.strip()) >= 23


def _infer(request):
    """Worker only. No model-specific templates for conclusions or votes."""
    import mlx_lm
    from mlx_lm.sample_utils import make_repetition_penalty

    family = request["family"]
    messages = request["messages"]
    phase = _phase(messages)
    if family not in _MODELS or not phase:
        return {"error": "joint_input"}
    model_id = _MODELS[family]
    spec = _SPECS[model_id]
    try:
        folder = _folder(spec)
    except (OSError, ValueError):
        return {"error": "local_build_changed"}
    try:
        model, tokenizer = mlx_lm.load(
            str(folder),
            tokenizer_config={"trust_remote_code": False, "local_files_only": True},
            trust_remote_code=False,
        )
        if family == "Gemma3":
            tokenizer.add_eos_token("<end_of_turn>")
        prompt = tokenizer.apply_chat_template(
            messages,
            tokenize=True,
            add_generation_prompt=True,
            enable_thinking=False,
        )
        current = messages[0]["content"].endswith(_CURRENT_PROTOCOL)
        choices = _choices(phase, messages[-1]["content"], current=current)
        count = _selection_count(messages[-1]["content"]) if phase == "选读" else None
        fields = _opinion_fields(messages[-1]["content"], phase)
        sampler = (
            _selection_sampler(tokenizer, count) if count is not None
            else _opinion_sampler(tokenizer, fields) if fields is not None
            else _sampler(tokenizer, choices, short=_short_reply(messages, phase))
        )
    except Exception:
        return {"error": "local_load_error"}
    if len(prompt) > _MAX_INPUT:
        return {"error": "input_limit"}
    penalty = make_repetition_penalty(1.06, context_size=48)

    def reduce_loops(tokens, logits):
        # Leave all first-field choices untouched. Limit loops on small checkpoints
        # without penalizing words or numbers from the source packet.
        return penalty(tokens[len(prompt) :], logits) if len(tokens) > len(prompt) + 8 else logits

    chunks = []
    one_sentence = messages[-1]["content"].endswith("仅写一句完整的中文句子，以句号结束。")
    delimiter = False
    for event in mlx_lm.stream_generate(
        model,
        tokenizer,
        prompt=prompt,
        sampler=sampler,
        max_tokens=_MAX_OUTPUT[phase],
        logits_processors=[reduce_loops],
    ):
        chunks.append(event.text)
        if (
            (one_sentence or fields)
            and event.generation_tokens < _MAX_OUTPUT[phase]
            and (not fields or _opinion_complete("".join(chunks)))
            and _sentence_complete("".join(chunks), phase)
        ):
            delimiter = True
            break
    return dict(
        model=model_id,
        revision=spec["revision"],
        weight_sha256=spec["files"]["model.safetensors"],
        text="".join(chunks),
        prompt_tokens=event.prompt_tokens,
        completion_tokens=event.generation_tokens,
        finish_reason="sentence" if delimiter else event.finish_reason,
    )


_ERRORS = {
    "input_limit": "资料超过本机模型输入上限，请减少材料。",
    "joint_input": "研究请求格式错误。",
    "local_build_changed": "模型文件缺失或校验未通过，请检查本机安装。",
    "local_load_error": "模型或分词器载入失败，请检查本机推理环境。",
    "local_runtime_error": "本机推理执行失败。",
}


def _receipt(model_id, phase, data):
    from providers import ServiceError

    spec = _SPECS[model_id]
    if isinstance(data, dict) and isinstance(data.get("error"), str) and data["error"] in _ERRORS:
        raise ServiceError(_ERRORS[data["error"]], code=data["error"])
    if (
        not isinstance(data, dict)
        or data.get("model") != model_id
        or data.get("revision") != spec["revision"]
        or data.get("weight_sha256") != spec["files"]["model.safetensors"]
        or not isinstance(data.get("text"), str)
        or type(data.get("prompt_tokens")) is not int
        or not 0 < data["prompt_tokens"] <= _MAX_INPUT
        or type(data.get("completion_tokens")) is not int
        or not 0 < data["completion_tokens"] <= _MAX_OUTPUT[phase]
    ):
        raise ServiceError("无法核对本机推理回执。", code="response_invalid")
    p, c = data["prompt_tokens"], data["completion_tokens"]
    # The engine records measured usage but excludes truncated text from the report.
    content = re.sub(r"<think>.*?</think>", "", data["text"], flags=re.S).strip()
    unmatched = re.search(r"</?think>", content)
    reason = data.get("finish_reason")
    natural = reason == "stop" or (
        reason == "sentence" and _sentence_complete(content, phase) and c < _MAX_OUTPUT[phase]
    )
    return dict(
        content="" if unmatched else content,
        truncated=not natural or bool(unmatched),
        finish_reason=reason if reason in ("stop", "length", "sentence") else "unknown",
        actual_model=model_id,
        revision=spec["revision"],
        weight_sha256=data["weight_sha256"],
        usage=dict(prompt_tokens=p, completion_tokens=c, total_tokens=p + c, cost=0),
    )


def _run(payload, seconds):
    from providers import ServiceError

    env = dict(
        PATH="/usr/bin:/bin",
        HOME=str(_INSTALL),
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        TOKENIZERS_PARALLELISM="false",
    )
    try:
        child = subprocess.run(
            [
                str(_SANDBOX),
                "-p",
                "(version 1)(allow default)(deny network*)",
                str(_PYTHON),
                "-IB",
                str(Path(__file__).resolve()),
            ],
            input=payload,
            cwd=_INSTALL,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=seconds,
            check=True,
        )
        return json.loads(child.stdout)
    except subprocess.TimeoutExpired:
        raise ServiceError("本机模型响应超时。", code="timeout") from None
    except (OSError, ValueError, subprocess.SubprocessError):
        raise ServiceError(_ERRORS["local_runtime_error"], code="local_runtime_error") from None


class _Client:
    def __init__(self):
        self.models = _MODELS.copy()

    def chat(self, family, messages):
        from local_model import _DEVICE
        from providers import ServiceError
        from research_tasks import remaining_request_seconds

        phase = _phase(messages)
        if family not in _MODELS or not phase:
            raise ServiceError(_ERRORS["joint_input"], code="joint_input")
        payload = json.dumps(dict(family=family, messages=messages), ensure_ascii=False).encode()
        if len(payload) > 18000:
            raise ServiceError(_ERRORS["input_limit"], code="input_limit")
        if not _DEVICE.acquire(blocking=False):
            raise ServiceError("本机模型正在处理其他研究。", code="local_busy")
        try:
            data = _run(payload, min(_TIMEOUT, remaining_request_seconds()))
        finally:
            _DEVICE.release()
        return _receipt(_MODELS[family], phase, data)


def make_client():
    from providers import ServiceError

    if (
        os.environ.get("STRATEGY_JOINT_LOCAL") != "1"
        or sys.platform != "darwin"
        or platform.machine() != "arm64"
        or not _SANDBOX.is_file()
        or not _PYTHON.is_file()
        or any(
            not (_DEV / spec["directory"] / name).is_file()
            for spec in _SPECS.values()
            for name in spec["files"]
        )
    ):
        raise ServiceError("本机六模型推理未启用或模型文件不全。", code="service_unavailable")
    return _Client()


if __name__ == "__main__":
    try:
        response = _infer(json.load(sys.stdin))
    except Exception:
        response = {"error": "local_runtime_error"}
    print(json.dumps(response, ensure_ascii=False))
