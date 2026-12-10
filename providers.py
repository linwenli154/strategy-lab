"""Explicit model/search transports. No hidden fallback, credential persistence or retries.

API references checked 2026-12-07:
https://openrouter.ai/docs/guides/features/tool-calling
https://api-docs.deepseek.com/guides/tool_calls/
https://docs.tavily.com/documentation/api-reference/endpoint/search
"""
from __future__ import annotations

import ipaddress
import json
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone


class ServiceError(ValueError):
    """Safe user-facing error; upstream response bodies must never be shown."""


ENDPOINTS = {
    "OpenRouter": "https://openrouter.ai/api/v1/chat/completions",
    "DeepSeek": "https://api.deepseek.com/chat/completions",
}
ADAPTERS = {"OpenRouter": "OpenAI compatible", "DeepSeek": "OpenAI compatible",
            "自定义兼容 API": "OpenAI compatible"}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def public_url(url, *, resolve=True):
    """Only public HTTPS. Recheck every redirect; credentials/query secrets are rejected."""
    if not isinstance(url, str) or len(url) > 2500:
        raise ServiceError("链接无效或过长。")
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ServiceError("仅允许不含登录凭据的公开 HTTPS 链接。")
    if any(re.search(r"(?i)^(?:api[_-]?key|token|access[_-]?token|password|secret|signature|sig)$", key)
           for key, _ in urllib.parse.parse_qsl(parsed.query)):
        raise ServiceError("公开链接不得包含密钥或授权令牌参数。")
    if parsed.port not in (None, 443):
        raise ServiceError("仅允许公开 HTTPS 端口。")
    if any(k.lower() in {'api_key','apikey','access_token','token','key','password','secret','signature'} for k,_ in urllib.parse.parse_qsl(parsed.query)):
        raise ServiceError('不允许通过链接传递密钥或访问令牌。')
    host = parsed.hostname.lower()
    if host in {"localhost", "metadata.google.internal"} or host.endswith((".local", ".internal")):
        raise ServiceError("不允许访问本机或内部网络。")
    try:
        ips = [ipaddress.ip_address(host)]
    except ValueError:
        if not resolve:
            return url
        try:
            ips = [ipaddress.ip_address(x[4][0]) for x in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)]
        except OSError:
            raise ServiceError("无法解析服务地址，请检查网址或稍后重试。") from None
    if not ips or any(not ip.is_global for ip in ips):
        raise ServiceError("不允许访问本机或内部网络。")
    return url


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        public_url(newurl)
        if req.has_header("Authorization"):
            raise ServiceError("服务重定向已停止，以免将密钥发送到其他地址。")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def safe_request(url, data=None, headers=None, timeout=30, max_bytes=8_000_000):
    public_url(url)
    request = urllib.request.Request(url, data=data, headers=headers or {})
    try:
        with urllib.request.build_opener(SafeRedirect()).open(request, timeout=timeout) as response:
            body = response.read(max_bytes + 1)
            if len(body) > max_bytes:
                raise ServiceError("返回内容过大，请选择更小的原文或缩小问题范围。")
            return body, dict(response.headers), response.geturl()
    except urllib.error.HTTPError as exc:
        messages = {400: "请求格式或工具能力不受该模型支持，可改用结构化动作模式。",
                    401: "密钥无效或已过期，请在模型与连接中检查。",
                    402: "服务账户额度不足，请检查余额或预算。",
                    403: "服务拒绝当前权限或来源网络，请检查授权。",
                    404: "模型或原文地址不存在，请检查型号或来源。",
                    429: "请求过于频繁或额度受限，请稍后手动继续。"}
        raise ServiceError(messages.get(exc.code, f"服务返回 HTTP {exc.code}，请稍后继续。")) from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise ServiceError("连接超时或网络不可用；已有成果保留。超时请求可能已计费，请检查后再继续。") from None


def post_json(url, payload, key, timeout):
    body, _, _ = safe_request(url, json.dumps(payload, ensure_ascii=False).encode(),
                             {"Authorization": "Bearer " + key, "Content-Type": "application/json",
                              "User-Agent": "StrategyLab/2.1"}, timeout)
    try:
        value = json.loads(body)
        if not isinstance(value, dict):
            raise ValueError()
        return value
    except (ValueError, UnicodeDecodeError):
        raise ServiceError("服务未返回有效 JSON；请检查模型与接口类型。") from None


def parse_action(content):
    if not isinstance(content, str):
        raise ServiceError("模型未返回结构化动作。")
    text = content.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I)
    try:
        item = json.loads(text)
    except (ValueError, TypeError):
        raise ServiceError("模型未返回可校验的结构化动作；可改用普通问答，当前研究未被示例替代。") from None
    if not isinstance(item, dict) or not isinstance(item.get("action"), str) or not isinstance(item.get("arguments", {}), dict):
        raise ServiceError("动作格式不合法，未执行任何模型指令。")
    return {"action": item["action"], "arguments": item.get("arguments", {})}


class ModelAdapter:
    """Actual model ID and endpoint are used for every request, including connection tests."""
    def __init__(self, provider, model, key, endpoint="", native_tools=True, timeout=45,
                 max_tokens=5000, transport=None):
        if not key or not model:
            raise ServiceError("缺少模型 ID 或 API 密钥。")
        self.provider, self.model, self.key = provider, model.strip(), key.strip()
        self.endpoint = ENDPOINTS.get(provider) or endpoint.strip()
        public_url(self.endpoint, resolve=False)
        self.native_tools = bool(native_tools)
        self.timeout = max(5, min(float(timeout), 120))
        self.max_tokens = max(64, min(int(max_tokens), 8000))
        self.transport = transport or post_json

    def _call(self, messages, tools=None, max_tokens=None):
        payload = {"model": self.model, "messages": messages,
                   "max_tokens": max_tokens or self.max_tokens, "stream": False}
        if tools:
            payload.update(tools=tools, tool_choice="auto", parallel_tool_calls=False)
        # Stateless turns carry an evidence snapshot, not internal model reasoning.
        # Disabling thinking for direct DeepSeek avoids a reasoning replay dependency.
        if self.provider == "DeepSeek":
            payload["thinking"] = {"type": "disabled"}
        data = self.transport(self.endpoint, payload, self.key, self.timeout)
        try:
            message = data["choices"][0]["message"]
            finish = data["choices"][0].get("finish_reason")
        except (KeyError, IndexError, TypeError):
            raise ServiceError("模型返回为空或不符合兼容接口规范。") from None
        if finish == "length":
            raise ServiceError("模型输出达到长度限制，动作未执行。请缩小问题或提高输出上限。")
        usage = data.get("usage") or {}
        safe_usage = {k: v for k, v in usage.items() if k in {
            "prompt_tokens", "completion_tokens", "total_tokens", "cost"} and isinstance(v, (int, float))}
        return message, safe_usage

    def decide(self, messages, tools):
        message, usage = self._call(messages, tools if self.native_tools else None)
        calls = message.get("tool_calls") or []
        if calls:
            if len(calls) != 1:
                raise ServiceError("模型一次提出多个动作；为控制费用和依赖，本轮未执行。")
            try:
                fn = calls[0]["function"]
                arguments = json.loads(fn["arguments"])
                if not isinstance(arguments, dict):
                    raise ValueError()
                action = {"action": fn["name"], "arguments": arguments}
            except (KeyError, ValueError, TypeError):
                raise ServiceError("模型工具参数无效，未执行。") from None
        else:
            action = parse_action(message.get("content"))
        action.update(usage=usage, provider=self.provider, model=self.model)
        return action

    def chat(self, messages):
        message, usage = self._call(messages)
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            raise ServiceError("模型没有返回有效回答。")
        return {"content": content, "usage": usage, "provider": self.provider,
                "model": self.model, "time": now(), "online": False}

    complete = chat

    def test_connection(self):
        message, usage = self._call([{"role": "user", "content": "仅回复 OK。"}], max_tokens=16)
        return {"status": "已验证", "provider": self.provider, "model": self.model,
                "endpoint": self.endpoint, "time": now(), "usage": usage,
                "note": "只验证本次连接；不代表所有工具能力均可用。"}


def make_model(config, key):
    return ModelAdapter(config.get("provider", "OpenRouter"), config.get("model", ""), key,
                        config.get("endpoint", ""), config.get("native_tools", True),
                        config.get("timeout", 45), config.get("max_tokens", 5000))


class TavilySearch:
    """Independent paid search; summaries never become verified facts without a read."""
    provider = "Tavily"

    def __init__(self, key, timeout=30, transport=None):
        if not key:
            raise ServiceError("缺少独立检索服务 Tavily 的密钥。")
        self.key, self.timeout = key.strip(), timeout
        self.transport = transport or post_json

    def search(self, query, max_results=5):
        if not isinstance(query, str) or not query.strip() or len(query) > 1000:
            raise ServiceError("检索问题为空或过长。")
        data = self.transport("https://api.tavily.com/search", {
            "query": query, "search_depth": "basic", "max_results": min(max(int(max_results), 1), 8),
            "include_answer": False, "include_raw_content": False, "include_usage": True,
        }, self.key, self.timeout)
        results = []
        for item in (data.get("results") or [])[:8]:
            url = item.get("url", "")
            try:
                public_url(url, resolve=False)
            except ServiceError:
                continue
            results.append({"url": url, "title": str(item.get("title", ""))[:500],
                            "snippet": str(item.get("content", ""))[:2000],
                            "published_at": item.get("published_date"),
                            "retrieved_at": now(), "original_read": False})
        return {"results": results, "usage": data.get("usage") or {}, "provider": self.provider,
                "retrieved_at": now(), "cached": False}
