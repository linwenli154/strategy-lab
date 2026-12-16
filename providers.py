"""Explicit model/search transports with safe response and routing diagnostics.

Generic adapters do not retry. The server-owned free service supplies its own
bounded routing transport; credentials and upstream response bodies stay private.

API references checked 2026-12-11 (see docs/PROVIDERS.md):
https://openrouter.ai/docs/guides/features/tool-calling
https://api-docs.deepseek.com/guides/tool_calls/
https://docs.tavily.com/documentation/api-reference/endpoint/search
"""
from __future__ import annotations

import ipaddress
import http.client
import json
import math
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone


class ServiceError(ValueError):
    """Safe user-facing error; upstream response bodies must never be shown."""

    def __init__(self, message, *, code="service_error", http_status=None, diagnostics=None):
        super().__init__(message)
        self.code = code
        self.http_status = http_status
        # A response can be real even when its action is truncated or invalid.
        # Keep only safe identifiers and numeric usage, never response content.
        self.diagnostics = _safe_diagnostics(diagnostics)


ENDPOINTS = {
    "OpenRouter": "https://openrouter.ai/api/v1/chat/completions",
    "DeepSeek": "https://api.deepseek.com/chat/completions",
    "通义千问": "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
    "豆包": "https://ark.cn-beijing.volces.com/api/v3/chat/completions",
    "Kimi": "https://api.moonshot.cn/v1/chat/completions",
}
ADAPTERS = {"OpenRouter": "OpenAI compatible", "DeepSeek": "OpenAI compatible",
            "通义千问": "OpenAI compatible", "豆包": "OpenAI compatible",
            "Kimi": "OpenAI compatible", "兼容 API": "OpenAI compatible",
            "自定义兼容 API": "OpenAI compatible"}

QWEN_LEGACY_REGIONS = {
    "dashscope.aliyuncs.com": "cn-beijing",
    "dashscope-intl.aliyuncs.com": "ap-southeast-1",
    "cn-hongkong.dashscope.aliyuncs.com": "cn-hongkong",
    "dashscope-us.aliyuncs.com": "us-east-1",
}
QWEN_REGIONS = {"cn-beijing", "ap-southeast-1", "cn-hongkong", "us-east-1",
                "eu-central-1", "ap-northeast-1"}


def resolve_model_endpoint(provider, endpoint="", region=""):
    """Validate the chosen provider's origin before a credential can be sent.

    Explicit bases are accepted and expanded to Chat Completions. A configured
    Qwen region must match the host; a key's own region can only be checked by the
    service. Never infer a different provider or retry against another origin.
    """
    if provider not in ADAPTERS:
        raise ServiceError("请选择受支持的服务商；其他服务请使用兼容 API。", code="provider_unknown")
    if not isinstance(endpoint, str) or not isinstance(region, str):
        raise ServiceError("服务地址或地域配置无效。", code="endpoint_invalid")
    endpoint = endpoint.strip() or ENDPOINTS.get(provider, "")
    try:
        public_url(endpoint, resolve=False)
        parsed = urllib.parse.urlsplit(endpoint)
    except (ValueError, TypeError):
        raise ServiceError("服务地址无效，请填写公开 HTTPS 接口。", code="endpoint_invalid") from None
    host, path = parsed.hostname.lower(), parsed.path.rstrip("/")
    if provider in {"兼容 API", "自定义兼容 API"}:
        # Preserve the 2.1 custom contract, including non-secret api-version style
        # query parameters already checked by public_url().
        return endpoint
    if parsed.query or parsed.fragment:
        raise ServiceError("模型接口地址不能包含查询参数或片段。", code="endpoint_invalid")
    if provider == "通义千问":
        host_region = QWEN_LEGACY_REGIONS.get(host)
        if not host_region:
            match = re.fullmatch(r"[a-z0-9][a-z0-9-]{0,80}\.([a-z0-9-]+)\.maas\.aliyuncs\.com", host)
            host_region = match.group(1) if match else None
        if host_region not in QWEN_REGIONS:
            raise ServiceError("百炼仅接受所选地域的官方 API Host，请从密钥创建窗口复制。", code="provider_endpoint_mismatch")
        if region and region != host_region:
            raise ServiceError("百炼地址与所选地域不一致；请使用同一地域的地址和密钥。", code="region_mismatch")
        allowed_paths = {"", "/compatible-mode/v1", "/compatible-mode/v1/chat/completions"}
        final_path = "/compatible-mode/v1/chat/completions"
    else:
        default = urllib.parse.urlsplit(ENDPOINTS[provider])
        if host != default.hostname:
            raise ServiceError("接口地址与所选服务商不一致，已停止以保护密钥。", code="provider_endpoint_mismatch")
        final_path = default.path
        allowed_paths = {"", default.path, default.path.removesuffix("/chat/completions")}
        if provider == "DeepSeek":
            allowed_paths.update({"/v1", "/v1/chat/completions"})
            if path.startswith("/v1"):
                final_path = "/v1/chat/completions"
    if path not in allowed_paths:
        raise ServiceError("该地址不是所选服务商支持的对话接口，请检查 API 地址。", code="endpoint_invalid")
    return urllib.parse.urlunsplit(("https", parsed.netloc, final_path, "", ""))


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe_usage_number(value):
    # Avoid bools, NaN, infinity, negatives and overflowing huge JSON integers.
    return type(value) in (int, float) and 0 <= value <= 10**18 and math.isfinite(value)


LIMIT_SOURCES = frozenset({'openrouter_free_tier_per_minute', 'openrouter_free_tier_per_day',
                          'openrouter_free_tier_daily', 'upstream_provider_shared_pool',
                          'openrouter_in_flight_budget', 'openrouter_key_limit', 'openrouter_credits'})


def diagnostic_id(value, secret=""):
    """Keep only provider identifiers, including MLX repo IDs. Reject credential echoes."""
    if (isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_./:@+-]{1,250}", value)
            and not (secret and secret in value)
            and not re.search(r'(?i)://|(?:^|[/.:@])(?:sk-|tvly-|hf_|bearer[-_])|api[_-]?key|password|secret|credential', value)):
        return value
    return None


def _safe_diagnostics(value, secret=""):
    value = value if isinstance(value, dict) else {}
    result = {"actual_model": None, "request_id": None, "usage": {}}
    if isinstance(value.get('limit_source'), str) and value['limit_source'] in LIMIT_SOURCES:
        result['limit_source'] = value['limit_source']
    for field in ("actual_model", "request_id"):
        result[field] = diagnostic_id(value.get(field), secret)
    usage = value.get("usage")
    if isinstance(usage, dict):
        result["usage"] = {k: v for k, v in usage.items() if k in {
            "prompt_tokens", "completion_tokens", "total_tokens", "cost"} and _safe_usage_number(v)}
    routing = value.get('routing')
    if isinstance(routing, dict) and isinstance(routing.get('attempts'), list):
        attempts = []
        for item in routing['attempts'][:5]:
            if not isinstance(item, dict):
                continue
            safe = {}
            for field in ('requested_model', 'actual_model', 'request_id'):
                text = diagnostic_id(item.get(field), secret)
                if text:
                    safe[field] = text
            outcome = item.get('outcome')
            if isinstance(outcome, str) and re.fullmatch(r'[a-z_]{1,60}', outcome):
                safe['outcome'] = outcome
            status = item.get('http_status')
            if type(status) is int and 100 <= status <= 599:
                safe['http_status'] = status
            if _safe_usage_number(item.get('cost')):
                safe['cost'] = item['cost']
            if 'requested_model' in safe and 'outcome' in safe:
                attempts.append(safe)
        # Count observed changes, never trust an upstream supplied counter.
        switches = sum(a['requested_model'] != b['requested_model']
                       for a, b in zip(attempts, attempts[1:]))
        result['routing'] = {'attempts': attempts, 'switches': switches}
    return result


def response_diagnostics(data, secret=""):
    """Safe metadata from a real response, including unsuccessful completions."""
    data = data if isinstance(data, dict) else {}
    return _safe_diagnostics({"actual_model": data.get("model"),
                              "request_id": data.get("id"), "usage": data.get("usage"),
                              "routing": data.get('_routing')}, secret)


RESEARCH_ACTION_NAMES = ("plan", "clarify", "search", "read", "extract", "calculate",
                         "simulate", "compare", "complete_task", "replan", "report")


def research_response_format():
    """Strict envelope; arguments retain the engine's full per-tool validation.

    Tool arguments are variable objects. Encoding them in a JSON string avoids
    open-ended schemas that strict structured-output providers cannot support.
    This function returns a fresh object so callers cannot mutate the policy.
    """
    return {"type": "json_schema", "json_schema": {
        "name": "research_action", "strict": True,
        "schema": {"type": "object", "properties": {
            "action": {"type": "string", "enum": list(RESEARCH_ACTION_NAMES)},
            "arguments_json": {"type": "string", "description": "完整、有效的 JSON 对象字符串，包含此动作所需的参数。"}},
            "required": ["action", "arguments_json"], "additionalProperties": False}}}


def report_response_format():
    """Plain report text inside a strict envelope for compatible free routing."""
    return {"type": "json_schema", "json_schema": {
        "name": "material_report", "strict": True,
        "schema": {"type": "object", "properties": {
            "report": {"type": "string", "description": "完整、简明的研究报告正文，可使用 Markdown。"}},
            "required": ["report"], "additionalProperties": False}}}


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


def _service_http_error(status, body=b""):
    """Classify a bounded response locally; never interpolate upstream text.

    Providers sometimes return a quota error as HTTP 400/403 instead of 402.
    Only known machine codes influence the safe message; untrusted bodies,
    including echoed credentials, are never returned or logged.
    """
    upstream_code = ""
    limit_source = None
    try:
        value = json.loads(body)
        if isinstance(value, dict):
            error = value.get("error")
            if isinstance(error, dict):
                candidate = error.get("code") or error.get("type")
                metadata = error.get('metadata')
                if isinstance(metadata, dict) and isinstance(metadata.get('limit_source'), str):
                    if metadata['limit_source'] in LIMIT_SOURCES:
                        limit_source = metadata['limit_source']
            else:
                candidate = value.get("code")
            if isinstance(candidate, str):
                upstream_code = candidate.lower()
    except (ValueError, TypeError, UnicodeDecodeError):
        pass
    diagnostics = {'limit_source': limit_source} if limit_source else None
    if status == 429 and limit_source in {
            'openrouter_free_tier_per_minute', 'openrouter_free_tier_per_day', 'openrouter_free_tier_daily'}:
        return ServiceError('免费模型服务的共享额度暂时用尽，切换型号也受同一限制；已有研究已保留，请稍后继续。',
                            code='platform_rate_limited', http_status=status, diagnostics=diagnostics)
    if upstream_code == "allocationquota.freetieronly":
        return ServiceError("该模型免费额度已用尽或到期，账户已开启用完即停；请在服务商控制台查看额度。",
                            code="free_quota_exhausted", http_status=status)
    if upstream_code in {"insufficient_quota", "insufficient_balance", "arrearage", "quota_exceeded",
                         "accountquotaexceeded", "allocationquota.exceeded"}:
        return ServiceError("服务账户余额或调用额度不足，请检查所选模型的额度及账户预算。",
                            code="quota_exhausted", http_status=status)
    messages = {
        400: ("request_invalid", "请求参数或工具能力不受当前模型支持，请检查模型和调用模式。"),
        401: ("authentication_failed", "密钥无效、已过期或与当前平台不匹配，请重新检查连接。"),
        402: ("quota_exhausted", "服务账户额度不足，请检查余额或预算。"),
        403: ("access_denied", "服务拒绝当前权限、地域或来源网络；请核对密钥地域和模型开通状态。"),
        404: ("model_unavailable", "当前型号或接口没有符合权限、隐私和参数要求的可用服务。"),
        408: ("timeout", "服务请求超时；已有成果保留，请核对用量后再继续。"),
        413: ("request_too_large", "请求内容超出服务限制，请缩小资料或问题范围。"),
        422: ("request_invalid", "请求参数与当前模型不兼容，请检查模型和调用模式。"),
        429: ("rate_limited", "请求频率或账户额度受限，请检查服务商限制后手动继续。"),
    }
    code, message = messages.get(status, ("upstream_unavailable", "服务暂时不可用，请稍后手动继续。"))
    return ServiceError(message, code=code, http_status=status, diagnostics=diagnostics)


class _RequestDeadline:
    """One shutdown-only timer; no extra HTTP worker or unbounded retry queue.

    DNS is synchronous and cannot be forcibly interrupted by this timer. Once it
    returns, the deadline is checked before connecting or sending. Registered
    sockets are shut down on expiry, including during TLS/headers/body reads.
    Closing our connection does not assert upstream generation was cancelled.
    """

    def __init__(self, timeout):
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
            raise ServiceError('请求等待时间无效，未发送请求。', code='request_invalid')
        self.deadline = time.monotonic() + timeout
        self.expired = threading.Event()
        self._lock = threading.Lock()
        self._sockets = []
        self._closed = False
        self._timer = threading.Timer(timeout, self._expire)
        self._timer.daemon = True
        self._timer.name = 'strategy-http-deadline'
        self._timer.start()

    @staticmethod
    def _shutdown(sock):
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except (OSError, ValueError):
            pass
        try:
            sock.close()
        except (OSError, ValueError):
            pass

    def _expire(self):
        with self._lock:
            if self._closed:
                return
            self.expired.set()
            sockets = tuple(self._sockets)
        for sock in sockets:
            self._shutdown(sock)

    def remaining(self):
        remaining = self.deadline - time.monotonic()
        if self.expired.is_set() or remaining <= 0:
            self.expired.set()
            raise ServiceError('本次请求等待时间已用尽，本地连接已停止；上游是否完成仍未知。',
                               code='request_deadline_exceeded')
        return remaining

    def register(self, sock):
        with self._lock:
            expired = self._closed or self.expired.is_set() or time.monotonic() >= self.deadline
            if not expired:
                self._sockets.append(sock)
        if expired:
            self._shutdown(sock)
            self.remaining()
            raise ServiceError('本次请求已结束，未继续发送。', code='request_deadline_exceeded')
        sock.settimeout(self.remaining())

    def read_timeout(self):
        remaining = self.remaining()
        with self._lock:
            sockets = tuple(self._sockets)
        for sock in sockets:
            try:
                sock.settimeout(remaining)
            except (OSError, ValueError):
                # Redirected or TLS-wrapped sockets may already be detached.
                pass
        return remaining

    def resolve_addresses(self, host, port):
        return socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)

    def connect_socket(self, address, timeout=None, source_address=None):
        """Register the raw socket before connect; recheck after blocking DNS."""
        self.remaining()
        host, port = address
        addresses = self.resolve_addresses(host, port)
        self.remaining()
        last_error = None
        for family, kind, proto, _, sockaddr in addresses:
            sock = None
            try:
                self.remaining()
                sock = socket.socket(family, kind, proto)
                self.register(sock)
                if source_address:
                    sock.bind(source_address)
                sock.connect(sockaddr)
                self.remaining()
                return sock
            except OSError as error:
                last_error = error
                if sock is not None:
                    sock.close()
                self.remaining()
            except BaseException:
                if sock is not None:
                    sock.close()
                raise
        if last_error is not None:
            raise last_error
        raise OSError('No connection address')

    def close(self):
        with self._lock:
            self._closed = True
            sockets, self._sockets = tuple(self._sockets), []
        self._timer.cancel()
        # All work stays in the caller's existing HTTP thread. Shutdown also
        # disposes sockets if TLS/open failed before a response context existed.
        for sock in sockets:
            self._shutdown(sock)
        if self._timer is not threading.current_thread():
            self._timer.join(timeout=0.1)


class _DeadlineHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host, *, budget, **kwargs):
        self._budget = budget
        super().__init__(host, **kwargs)
        self._create_connection = budget.connect_socket

    def connect(self):
        self.timeout = self._budget.remaining()
        # HTTPConnection handles proxy tunnels and TCP options. Its raw socket
        # is registered by connect_socket before either connect or CONNECT.
        http.client.HTTPConnection.connect(self)
        self._budget.remaining()
        hostname = self._tunnel_host or self.host
        self.sock = self._context.wrap_socket(self.sock, server_hostname=hostname,
                                              do_handshake_on_connect=False)
        self._budget.register(self.sock)
        self.sock.do_handshake()
        self._budget.remaining()


class _DeadlineHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, budget):
        super().__init__()
        self._budget = budget

    def https_open(self, request):
        def connection(host, **kwargs):
            kwargs['timeout'] = self._budget.remaining()
            return _DeadlineHTTPSConnection(host, budget=self._budget, **kwargs)
        return self.do_open(connection, request, context=self._context)


def _read_bounded(response, budget, max_bytes, *, truncate=False):
    chunks, total = [], 0
    reader = getattr(response, 'read1', None) or response.read
    while total <= max_bytes:
        budget.read_timeout()
        try:
            part = reader(min(65_536, max_bytes + 1 - total))
        except (OSError, ValueError, http.client.HTTPException):
            budget.remaining()
            raise
        budget.remaining()
        if not part:
            break
        chunks.append(part)
        total += len(part)
        if total > max_bytes:
            if truncate:
                return b''.join(chunks)[:max_bytes]
            raise ServiceError('返回内容过大，请选择更小的原文或缩小问题范围。')
    return b''.join(chunks)


def safe_request(url, data=None, headers=None, timeout=30, max_bytes=8_000_000):
    budget = _RequestDeadline(timeout)
    try:
        public_url(url)
        budget.remaining()
        request = urllib.request.Request(url, data=data, headers=headers or {})
        try:
            with urllib.request.build_opener(SafeRedirect(), _DeadlineHTTPSHandler(budget)).open(
                    request, timeout=budget.remaining()) as response:
                body = _read_bounded(response, budget, max_bytes)
                return body, dict(response.headers), response.geturl()
        except urllib.error.HTTPError as exc:
            try:
                body = _read_bounded(exc, budget, 65_536, truncate=True)
            except (OSError, ValueError, http.client.HTTPException):
                budget.remaining()
                body = b''
            finally:
                exc.close()
            budget.remaining()
            raise _service_http_error(exc.code, body) from None
    except ServiceError:
        budget.remaining()
        raise
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException):
        budget.remaining()
        raise ServiceError('连接超时或网络不可用；已有成果保留。请求可能已到达上游，请核对后继续。',
                           code='network_error') from None
    finally:
        budget.close()


def post_json(url, payload, key, timeout):
    body, _, _ = safe_request(url, json.dumps(payload, ensure_ascii=False).encode(),
                             {"Authorization": "Bearer " + key, "Content-Type": "application/json",
                              "User-Agent": "StrategyLab/2.2"}, timeout)
    try:
        value = json.loads(body)
        if not isinstance(value, dict):
            raise ValueError()
        return value
    except (ValueError, UnicodeDecodeError):
        raise ServiceError("服务未返回有效 JSON；请检查模型与接口类型。") from None


def parse_action(content):
    if not isinstance(content, str):
        raise ServiceError("模型未返回结构化动作。", code="action_invalid")
    text = content.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I)
    try:
        item = json.loads(text)
    except (ValueError, TypeError):
        raise ServiceError("模型未返回可校验的结构化动作；可改用普通问答，当前研究未被示例替代。",
                           code="action_invalid") from None
    if isinstance(item, dict) and "arguments_json" in item:
        if set(item) != {"action", "arguments_json"} or not isinstance(item["arguments_json"], str):
            raise ServiceError("动作格式不合法，未执行任何模型指令。", code="action_invalid")
        try:
            arguments = json.loads(item["arguments_json"])
        except (ValueError, TypeError):
            raise ServiceError("模型工具参数不是有效 JSON，未执行。", code="action_invalid") from None
        item = {"action": item.get("action"), "arguments": arguments}
    if not isinstance(item, dict) or not isinstance(item.get("action"), str) or not isinstance(item.get("arguments", {}), dict):
        raise ServiceError("动作格式不合法，未执行任何模型指令。", code="action_invalid")
    return {"action": item["action"], "arguments": item.get("arguments", {})}


class ModelAdapter:
    """Actual model ID and endpoint are used for every request, including connection tests."""
    def __init__(self, provider, model, key, endpoint="", native_tools=True, timeout=45,
                 max_tokens=5000, transport=None, region="", reasoning_effort="low",
                 structured_research=False, structured_report=False):
        if not isinstance(key, str) or not key.strip() or not isinstance(model, str) or not model.strip():
            raise ServiceError("缺少模型 ID 或 API 密钥。")
        self.provider, self.model, self.key = provider, model.strip(), key.strip()
        self.endpoint = resolve_model_endpoint(provider, endpoint, region)
        self.native_tools = bool(native_tools)
        self.timeout = max(5, min(float(timeout), 120))
        self.max_tokens = max(64, min(int(max_tokens), 8000))
        if provider == "Kimi" and reasoning_effort not in {"low", "high", "max"}:
            raise ServiceError("Kimi 推理强度配置无效，请选择 low、high 或 max。", code="request_invalid")
        self.reasoning_effort = reasoning_effort
        self.transport = transport or post_json
        self.last_actual_model = None
        self.last_diagnostics = _safe_diagnostics(None)
        self.structured_research = bool(structured_research)
        self.structured_report = bool(structured_report)

    def _call(self, messages, tools=None, max_tokens=None, response_format=None):
        payload = {"model": self.model, "messages": messages,
                   "max_tokens": max_tokens or self.max_tokens, "stream": False}
        if response_format is not None:
            payload["response_format"] = response_format
        if tools:
            payload.update(tools=tools, tool_choice="auto", parallel_tool_calls=False)
        # Stateless turns carry an evidence snapshot, not internal model reasoning.
        # Disabling thinking for direct DeepSeek avoids a reasoning replay dependency.
        if self.provider == "DeepSeek" or (self.provider == "豆包" and self.model.startswith("doubao-seed-")):
            payload["thinking"] = {"type": "disabled"}
        elif self.provider == "通义千问":
            payload["enable_thinking"] = False
        elif self.provider == "Kimi":
            # K3.1 always reasons. Its completion budget covers reasoning too.
            # Respect the configured budget; never silently retry or raise it.
            payload["max_completion_tokens"] = payload.pop("max_tokens")
            if self.model.startswith("kimi-k3.1"):
                payload["reasoning_effort"] = self.reasoning_effort
            # Do not assume optional parallel control is available on every Kimi
            # model. decide() still rejects multiple proposed actions.
            payload.pop("parallel_tool_calls", None)
        self.last_actual_model = None
        self.last_diagnostics = _safe_diagnostics(None)
        try:
            data = self.transport(self.endpoint, payload, self.key, self.timeout)
        except ServiceError as exc:
            self.last_diagnostics = _safe_diagnostics(exc.diagnostics, self.key)
            # Keep specialised budget/idempotency errors meaningful to legacy
            # callers while sanitising the newly attached routing metadata.
            exc.diagnostics = self.last_diagnostics
            raise
        self.last_diagnostics = response_diagnostics(data, self.key)
        self.last_actual_model = self.last_diagnostics["actual_model"]
        try:
            message = data["choices"][0]["message"]
            finish = data["choices"][0].get("finish_reason")
            if not isinstance(message, dict):
                raise TypeError()
        except (KeyError, IndexError, TypeError):
            raise ServiceError("模型返回为空或不符合兼容接口规范。",
                               code="response_invalid", diagnostics=self.last_diagnostics) from None
        if finish == "length":
            raise ServiceError("模型输出达到长度限制，动作未执行。请缩小问题或提高输出上限；思考模型的思考也占用额度。",
                               code="output_truncated", diagnostics=self.last_diagnostics)
        if finish == "content_filter" or message.get("refusal"):
            raise ServiceError("服务商未提供可用回答，当前请求被限制；请调整问题后再试。",
                               code="response_rejected", diagnostics=self.last_diagnostics)
        return message, dict(self.last_diagnostics["usage"])

    def decide(self, messages, tools):
        response_format = None
        if self.structured_research:
            response_format = research_response_format()
            messages = [*messages, {"role": "system", "content":
                '本轮仅输出一个短小的登记动作，不输出思考或解释。严格使用响应结构：'
                '{"action":"动作名","arguments_json":"完整JSON对象字符串"}。'
                'arguments_json 解码后的对象就是先前说明中的 arguments；保持原有参数、证据及预算要求。'
                '计划只安排完成当前问题必需的少量任务，描述简短；报告只写证据支持的必要结论。'}]
        message, usage = self._call(messages, tools if self.native_tools else None,
                                    response_format=response_format)
        calls = message.get("tool_calls") or []
        if self.structured_research and calls:
            raise ServiceError('模型没有遵守本次登记动作的输出格式，未执行动作。',
                               code='action_invalid', diagnostics=self.last_diagnostics)
        if calls:
            if not isinstance(calls, list) or len(calls) != 1:
                raise ServiceError("模型一次提出多个动作；为控制费用和依赖，本轮未执行。",
                                   code="action_invalid", diagnostics=self.last_diagnostics)
            try:
                fn = calls[0]["function"]
                arguments = json.loads(fn["arguments"])
                if not isinstance(arguments, dict):
                    raise ValueError()
                if not isinstance(fn["name"], str) or not fn["name"].strip():
                    raise ValueError()
                action = {"action": fn["name"], "arguments": arguments}
            except (KeyError, ValueError, TypeError):
                raise ServiceError("模型工具参数无效，未执行。", code="action_invalid",
                                   diagnostics=self.last_diagnostics) from None
        else:
            try:
                if self.structured_research:
                    # JSON mode guarantees syntax, not the application schema.
                    # Apply the same strict envelope locally for every model.
                    try:
                        envelope = json.loads(message.get('content'))
                        if (not isinstance(envelope, dict) or set(envelope) != {'action', 'arguments_json'}
                                or not isinstance(envelope.get('action'), str)
                                or envelope['action'] not in RESEARCH_ACTION_NAMES
                                or not isinstance(envelope.get('arguments_json'), str)):
                            raise ValueError()
                    except (ValueError, TypeError):
                        raise ServiceError('模型动作结构无效，未执行动作。', code='action_invalid') from None
                action = parse_action(message.get("content"))
            except ServiceError as exc:
                raise ServiceError(str(exc), code=exc.code, http_status=exc.http_status,
                                   diagnostics=self.last_diagnostics) from None
        action.update(usage=usage, provider=self.provider, model=self.model,
                      actual_model=self.last_actual_model, request_id=self.last_diagnostics["request_id"],
                      tool_mode="native" if calls else "structured")
        if 'routing' in self.last_diagnostics:
            action['routing'] = self.last_diagnostics['routing']
        return action

    def chat(self, messages):
        response_format = None
        if self.structured_report:
            response_format = report_response_format()
            messages = [*messages, {"role": "system", "content":
                '本轮严格返回 JSON 对象 {"report":"报告正文"}。report 为可直接展示的 Markdown 文本。'
                '直接回答当前问题，给出完整而简明的结论、资料依据和必要的数据缺口；避免复述全部上传数据，'
                '优先使用已提供的程序统计，不编造计算或外部核验。不要输出思考、过程说明或其他字段。'}]
        message, usage = self._call(messages, response_format=response_format)
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            raise ServiceError("模型没有返回有效回答。", code="empty_response",
                               diagnostics=self.last_diagnostics)
        if self.structured_report:
            try:
                report = json.loads(content)
            except (TypeError, ValueError):
                raise ServiceError("模型未返回有效的报告结构，本次分析未完成。",
                                   code="report_invalid", diagnostics=self.last_diagnostics) from None
            if not isinstance(report, dict) or set(report) != {"report"} or not isinstance(report["report"], str):
                raise ServiceError("模型报告结构不合法，本次分析未完成。",
                                   code="report_invalid", diagnostics=self.last_diagnostics)
            content = report["report"].strip()
            if not content:
                raise ServiceError("模型没有返回有效报告正文。", code="empty_response",
                                   diagnostics=self.last_diagnostics)
        result = {"content": content, "usage": usage, "provider": self.provider,
                "model": self.model, "actual_model": self.last_actual_model,
                "request_id": self.last_diagnostics["request_id"], "time": now(), "online": False}
        if 'routing' in self.last_diagnostics:
            result['routing'] = self.last_diagnostics['routing']
        return result

    complete = chat

    def test_connection(self):
        limit = min(self.max_tokens, 2048 if self.provider == "Kimi" else 128)
        message, usage = self._call([{"role": "user", "content": "仅回复 OK。"}], max_tokens=limit)
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            raise ServiceError("模型未返回有效回答，连接尚未验证；请检查模型权限或输出额度。",
                               code="empty_response", diagnostics=self.last_diagnostics)
        return {"status": "已验证", "provider": self.provider, "model": self.model,
                "actual_model": self.last_actual_model,
                "request_id": self.last_diagnostics["request_id"],
                "endpoint": self.endpoint, "time": now(), "usage": usage,
                "note": "只验证本次连接；不代表所有工具能力均可用。"}


def make_model(config, key):
    return ModelAdapter(config.get("provider", "OpenRouter"), config.get("model", ""), key,
                        config.get("endpoint", ""), config.get("native_tools", True),
                        config.get("timeout", 45), config.get("max_tokens", 5000),
                        region=config.get("region", ""), reasoning_effort=config.get("reasoning_effort", "low"))


class TavilySearch:
    """Independent paid search; summaries never become verified facts without a read."""
    provider = "Tavily"

    def __init__(self, key, timeout=30, transport=None):
        if not isinstance(key, str) or not key.strip():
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
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            raise ServiceError("检索服务未返回有效结果列表，检索尚未验证。", code="search_response_invalid")
        results = []
        for item in data["results"][:8]:
            if not isinstance(item, dict):
                continue
            url = item.get("url", "")
            try:
                public_url(url, resolve=False)
            except ServiceError:
                continue
            results.append({"url": url, "title": str(item.get("title", ""))[:500],
                            "snippet": str(item.get("content", ""))[:2000],
                            "published_at": item.get("published_date"),
                            "retrieved_at": now(), "original_read": False})
        usage = data.get("usage") or {}
        safe_usage = {"credits": usage["credits"]} if isinstance(usage, dict) and _safe_usage_number(usage.get("credits")) else {}
        return {"results": results, "usage": safe_usage, "provider": self.provider,
                "retrieved_at": now(), "cached": False}
