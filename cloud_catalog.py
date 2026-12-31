"""Read-only public OpenRouter checks for the six Day 26 text reviewers.

An eligible route is a price/capability observation. Only a separate, authenticated
completion can establish access, response identity or a vote.
"""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from cloud_budget import MAX_COST as REQUEST_CAP, MAX_INPUT as INPUT_LIMIT, MAX_OUTPUT as OUTPUT_LIMIT
from cloud_budget import token_cost


MODELS_URL = "https://openrouter.ai/api/v1/models"
AUTHOR_OUTPUT = 1024
BALLOT_OUTPUT = 1536
GEMINI_BALLOT_OUTPUT = 1024
SEARCH_OUTPUT = 1024
LONG_OUTPUT = 2048
_EXTENSIONS = {
    "GPT": ("author", (LONG_OUTPUT, AUTHOR_OUTPUT)),
    "Claude": ("ballot", (BALLOT_OUTPUT,)),
    "Gemini": ("ballot", (GEMINI_BALLOT_OUTPUT,)),
    "Kimi": ("search", (LONG_OUTPUT, SEARCH_OUTPUT)),
}
_MILLION = 1_000_000
_PARAMETERS = {"max_tokens", "response_format", "structured_outputs"}

# Keep revisions and provider tags under review. Do not silently take a new
# target from an alias, a cheaper tier, or a provider supplied by a caller.
_ROUTES = {
    # family: (requested model, canonical revision, provider tag, provider display name)
    "GPT": ("openai/gpt-4.1-mini", "openai/gpt-4.1-mini-2025-04-14", "openai", "OpenAI"),
    "Claude": ("anthropic/claude-haiku-5.5", "anthropic/claude-haiku-5.5-20261007",
               "google-vertex/global", "Google"),
    "Gemini": ("google/gemini-2.5-flash-lite", "google/gemini-2.5-flash-lite",
               "google-ai-studio", "Google AI Studio"),
    "Grok": ("x-ai/grok-4.3", "x-ai/grok-4.3-20260430", "xai/zdr", "xAI"),
    "DeepSeek": ("deepseek/deepseek-v4-flash-0731", "deepseek/deepseek-v4-flash-20260731",
                 "coreweave/fp8", "CoreWeave"),
    "Kimi": ("moonshotai/kimi-k2.5", "moonshotai/kimi-k2.5-0127", "siliconflow/int4", "SiliconFlow"),
}
ROSTER = tuple(dict(family=family, model=route[0]) for family, route in _ROUTES.items())


def matches_route(spec):
    """Verify the requested identity only. Access and prices need separate checks."""
    if not isinstance(spec, dict) or not isinstance(spec.get("family"), str):
        return False
    fields = ("model", "canonical_slug", "provider", "provider_name")
    return _ROUTES.get(spec["family"]) == tuple(spec.get(key) for key in fields)


def phase_output(spec):
    """One common limit for the quote, reservation, dispatch and receipt."""
    role, tiers = _EXTENSIONS.get(spec.get("family"), ("", ()))
    cap = spec.get(f"{role}_max_tokens")
    if type(cap) is not int or cap not in tiers:
        return OUTPUT_LIMIT
    price = token_cost(spec, INPUT_LIMIT, cap)
    if price > REQUEST_CAP:
        return OUTPUT_LIMIT
    # Never promote a legacy token marker without an explicit matching quote.
    if (cap == LONG_OUTPUT or spec.get("family") == "Gemini") and spec.get(f"{role}_max_cost_usd") != float(price):
        return OUTPUT_LIMIT
    return cap


def _unique(rows, field, expected):
    if not isinstance(rows, list):
        return None
    matches = [r for r in rows if isinstance(r, dict) and r.get(field) == expected]
    return matches[0] if len(matches) == 1 else None


def _enough(value, minimum):
    return type(value) is int and value >= minimum


def _contains(items, key):
    return isinstance(items, list) and key in items


def _supports(row, family):
    parameters = row.get("supported_parameters")
    required = _PARAMETERS if family == "GPT" else _PARAMETERS | {"reasoning"}
    return (isinstance(parameters, list) and all(key in parameters for key in required)
            and _enough(row.get("context_length"), INPUT_LIMIT + OUTPUT_LIMIT))


def _amount(raw):
    if type(raw) not in (str, int, float) or len(str(raw)) > 40:
        raise ValueError
    value = Decimal(str(raw))
    if not value.is_finite() or not 0 <= value <= 1 or value.as_tuple().exponent < -18:
        raise ValueError
    return value


def _quote(pricing):
    """Standard-tier text only. Optional media, search and explicit caching stay off."""
    prompt = _amount(pricing["prompt"])
    completion = _amount(pricing["completion"])
    if not prompt or not completion:
        raise ValueError
    if (_amount(pricing.get("internal_reasoning", 0)) > completion
            or _amount(pricing.get("input_cache_read", 0)) > prompt):
        raise ValueError
    tiers = pricing.get("overrides", [])
    if not isinstance(tiers, list):
        raise ValueError
    for level in tiers:
        if not isinstance(level, dict) or not _enough(level.get("min_prompt_tokens"), INPUT_LIMIT + 1):
            raise ValueError
    known = {"prompt", "completion", "overrides", "internal_reasoning", "input_cache_read",
             "input_cache_write", "input_cache_write_1h", "input_audio_cache", "audio",
             "image", "video", "web_search"}
    # Reject nonzero per-request fees, discounts of uncertain duration and unknown charges.
    if any(_amount(value) for key, value in pricing.items() if key not in known):
        raise ValueError
    return prompt, completion, prompt * INPUT_LIMIT + completion * OUTPUT_LIMIT


def _inspect(get, models, spec):
    family, model = spec["family"], spec["model"]
    item = _unique(models, "id", model)
    if not item or item.get("canonical_slug") != spec["canonical_slug"]:
        return "model_unverified", "目录缺少唯一匹配的模型版本。"
    expiry = item.get("expiration_date")
    if expiry is not None:
        try:
            end = datetime.strptime(expiry, "%Y-%m-%d").date()
        except (ValueError, TypeError):
            return "expiry_unknown", "模型下线日期无法核实。"
        spec["expiration_date"] = end.isoformat()
        if end <= datetime.now(timezone.utc).date():
            return "expired", "模型已到公开目录列明的下线日期。"
    architecture = item.get("architecture") or {}
    if (not _supports(item, family) or not isinstance(architecture, dict)
            or not _contains(architecture.get("input_modalities"), "text")
            or not _contains(architecture.get("output_modalities"), "text")
            or not _contains(item.get("endpoints"), "/api/v1/chat/completions")
            or (item.get("reasoning") or {}).get("mandatory", False)):
        return "unsupported", "目录未确认文字会审、结构化输出或上下文要求。"

    data = get(f"{MODELS_URL}/{model}/endpoints")["data"]
    endpoint = _unique(data.get("endpoints"), "tag", spec["provider"])
    if (data.get("id") != model or not endpoint or endpoint.get("model_id") != model
            or endpoint.get("provider_name") != spec["provider_name"]
            or endpoint.get("service_tier") is not None
            or type(endpoint.get("status")) is not int or endpoint["status"] != 0):
        return "route_unavailable", "指定服务商的标准端点缺失、状态异常或身份不匹配。"
    if (not _supports(endpoint, family)
            or not _enough(endpoint.get("max_completion_tokens"), OUTPUT_LIMIT)
            or (endpoint.get("max_prompt_tokens") is not None
                and not _enough(endpoint["max_prompt_tokens"], INPUT_LIMIT))):
        return "route_unsupported", "指定端点未确认结构化输出或所需的输入输出长度。"
    try:
        prompt, completion, estimate = _quote(endpoint["pricing"])
    except (ValueError, KeyError, TypeError, InvalidOperation):
        return "price_unverified", "端点单价、计费区间或附加费无法按预算核实。"
    spec.update(input_price=float(prompt * _MILLION), output_price=float(completion * _MILLION),
                max_cost_usd=float(estimate))
    if estimate > REQUEST_CAP:
        return "over_budget", "单次估算费用超过 0.05 美元。"
    role, tiers = _EXTENSIONS.get(family, ("", ()))
    for cap in tiers:
        extended = prompt * INPUT_LIMIT + completion * cap
        if (extended <= REQUEST_CAP
                and all(_enough(r.get("context_length"), INPUT_LIMIT + cap) for r in (item, endpoint))
                and _enough(endpoint.get("max_completion_tokens"), cap)
                and all(r.get("max_completion_tokens") is None or _enough(r["max_completion_tokens"], cap)
                        for r in (item, item.get("top_provider") or {}) if isinstance(r, dict))):
            spec[f"{role}_max_tokens"] = cap
            spec[f"{role}_max_cost_usd"] = float(extended)
            break
    return "catalog_ok", "公开目录与端点报价通过，账户权限、隐私路由和真实响应需单独验证。"


def inspect_catalog(get):
    """Return all six rows, even on an offline host. No API key, paid call or cache fallback."""
    try:
        models = get(MODELS_URL)["data"]
    except Exception:
        models = None
    rows = []
    for family, (model, revision, tag, provider_name) in _ROUTES.items():
        spec = dict(family=family, model=model, canonical_slug=revision,
                    provider=tag, provider_name=provider_name, expiration_date=None,
                    input_price=None, output_price=None, max_cost_usd=None)
        if not isinstance(models, list):
            status, note = "catalog_unavailable", "无法读取公开模型目录，未验证可用性。"
        else:
            try:
                status, note = _inspect(get, models, spec)
            except Exception:
                # Do not expose remote response bodies or transport error messages.
                status, note = "route_unverified", "无法读取或核验该模型的端点信息。"
        spec.update(ok=status == "catalog_ok", status=status, note=note)
        rows.append(spec)
    return rows
