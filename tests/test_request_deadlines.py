"""Bounded HTTP tests use fake responses or local socketpairs, never APIs."""
import http.client
import io
import socket
import threading
import time
import urllib.error
from unittest.mock import Mock

import pytest

import providers
from providers import ServiceError, _RequestDeadline, _read_bounded, safe_request


class Response:
    def __init__(self, chunks, clock=None, seconds=0):
        self.chunks = iter(chunks)
        self.clock = clock
        self.seconds = seconds
        self.calls = 0
        self.headers = {'Content-Type': 'application/json'}
        self.closed = False

    def read1(self, maximum):
        self.calls += 1
        if self.clock is not None:
            self.clock[0] += self.seconds
        value = next(self.chunks, b'')
        assert len(value) <= maximum
        return value

    def read(self, maximum):
        raise AssertionError('Use bounded read1 instead of aggregate read')

    def geturl(self):
        return 'https://example.com/data'

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def open_fixture(monkeypatch, response):
    opener = Mock()
    opener.open.return_value = response
    monkeypatch.setattr(providers, 'public_url', lambda *args, **kwargs: args[0])
    build = Mock(return_value=opener)
    monkeypatch.setattr(providers.urllib.request, 'build_opener', build)
    return opener, build


def test_slow_trickle_does_not_reset_absolute_deadline(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(providers.time, 'monotonic', lambda: clock[0])
    response = Response([b'{', b'"secret-body', b'": 1}', b''], clock, .11)
    _, builder = open_fixture(monkeypatch, response)
    with pytest.raises(ServiceError) as error:
        safe_request('https://example.com/data', timeout=.25)
    assert error.value.code == 'request_deadline_exceeded'
    assert response.calls == 3 and response.closed
    assert 'secret-body' not in str(error.value)
    handlers = builder.call_args.args
    assert any(isinstance(handler, providers.SafeRedirect) for handler in handlers)
    assert any(isinstance(handler, providers._DeadlineHTTPSHandler) for handler in handlers)
    assert all(not handler._budget._timer.is_alive() for handler in handlers
               if isinstance(handler, providers._DeadlineHTTPSHandler))


def test_normal_body_and_size_limits_remain(monkeypatch):
    response = Response([b'{"ok":', b'true}', b''])
    open_fixture(monkeypatch, response)
    body, headers, url = safe_request('https://example.com/data', max_bytes=20)
    assert body == b'{"ok":true}' and headers['Content-Type'] == 'application/json'
    assert url == 'https://example.com/data' and response.closed
    oversized = Response([b'01234567890'])
    open_fixture(monkeypatch, oversized)
    with pytest.raises(ServiceError):
        safe_request('https://example.com/data', max_bytes=10)
    assert oversized.closed


def test_http_error_slow_body_uses_same_deadline_and_does_not_echo_secret(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(providers.time, 'monotonic', lambda: clock[0])
    body = Response([b'{', b'"error":', b'"private-key-body"}'], clock, .11)
    failure = urllib.error.HTTPError('https://example.com/data', 429, 'private-key-message', {}, body)
    opener, _ = open_fixture(monkeypatch, None)
    opener.open.side_effect = failure
    with pytest.raises(ServiceError) as error:
        safe_request('https://example.com/data', headers={'Authorization': 'Bearer private-key'}, timeout=.25)
    assert error.value.code == 'request_deadline_exceeded'
    assert 'private-key' not in str(error.value)
    assert body.closed


def test_http_error_safe_classification_and_body_cap_are_preserved(monkeypatch):
    data = b'{"error":{"code":429,"metadata":{"limit_source":"openrouter_free_tier_daily"}}}'
    failure = urllib.error.HTTPError('https://example.com/data', 429, 'fixture', {}, io.BytesIO(data))
    opener, _ = open_fixture(monkeypatch, None)
    opener.open.side_effect = failure
    with pytest.raises(ServiceError) as error:
        safe_request('https://example.com/data')
    assert error.value.code == 'platform_rate_limited'
    assert error.value.diagnostics['limit_source'] == 'openrouter_free_tier_daily'


def test_real_registered_socket_shutdown_interrupts_blocked_body_without_http_worker():
    left, right = socket.socketpair()
    budget = _RequestDeadline(.15)
    started = time.monotonic()
    response = None
    try:
        budget.register(left)
        right.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\nx')
        response = http.client.HTTPResponse(left)
        response.begin()
        with pytest.raises(ServiceError) as error:
            _read_bounded(response, budget, 1000)
        assert error.value.code == 'request_deadline_exceeded'
        assert time.monotonic() - started < 1.5
    finally:
        if response is not None:
            response.close()
        budget.close()
        left.close()
        right.close()
    assert not budget._timer.is_alive()


def test_real_registered_socket_header_wait_is_interrupted():
    left, right = socket.socketpair()
    budget = _RequestDeadline(.15)
    response = None
    started = time.monotonic()
    try:
        budget.register(left)
        right.sendall(b'HTTP/1.1 200 OK\r\nX-Slow: ')
        response = http.client.HTTPResponse(left)
        with pytest.raises((ServiceError, OSError, http.client.HTTPException)):
            response.begin()
            budget.remaining()
        assert time.monotonic() - started < 1.5
    finally:
        if response is not None:
            response.close()
        budget.close()
        left.close()
        right.close()
    assert not budget._timer.is_alive()


def test_real_continuous_small_chunks_cannot_extend_wall_budget():
    left, right = socket.socketpair()
    stopped = threading.Event()
    chunks = []
    budget = _RequestDeadline(.25)
    response = None

    def drip():
        try:
            right.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 10000\r\n\r\n')
            while not stopped.wait(.02):
                right.sendall(b'x')
                chunks.append(1)
        except OSError:
            pass

    writer = threading.Thread(target=drip, name='unit-local-drip')
    started = time.monotonic()
    try:
        budget.register(left)
        writer.start()
        response = http.client.HTTPResponse(left)
        response.begin()
        with pytest.raises(ServiceError) as error:
            _read_bounded(response, budget, 20_000)
        assert error.value.code == 'request_deadline_exceeded'
        assert len(chunks) >= 3  # Actual recurring bytes, not an idle socket.
        assert time.monotonic() - started < 1.5
    finally:
        stopped.set()
        budget.close()
        if response is not None:
            response.close()
        left.close()
        right.close()
        writer.join(timeout=1)
    assert not writer.is_alive() and not budget._timer.is_alive()


def test_tls_socket_registered_before_handshake_and_detached_raw_cleanup_is_safe(monkeypatch):
    raw, tls = Mock(), Mock()
    raw.shutdown.side_effect = OSError('detached raw socket')
    budget = _RequestDeadline(1)
    context = Mock()
    context.wrap_socket.return_value = tls
    connection = providers._DeadlineHTTPSConnection('example.com', budget=budget, context=context)
    def raw_connect(conn):
        conn.sock = raw
        budget.register(raw)
    monkeypatch.setattr(http.client.HTTPConnection, 'connect', raw_connect)
    tls.do_handshake.side_effect = lambda: (tls in budget._sockets) or pytest.fail('TLS socket unregistered')
    try:
        connection.connect()
        context.wrap_socket.assert_called_once_with(raw, server_hostname='example.com',
                                                    do_handshake_on_connect=False)
        tls.do_handshake.assert_called_once()
    finally:
        connection.close()
        budget.close()
    assert tls.shutdown.called and not budget._timer.is_alive()


def test_late_public_dns_never_reaches_open(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(providers.time, 'monotonic', lambda: clock[0])
    def late_dns(*args, **kwargs):
        clock[0] += 3
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', 443))]
    monkeypatch.setattr(providers.socket, 'getaddrinfo', late_dns)
    opener = Mock()
    monkeypatch.setattr(providers.urllib.request, 'build_opener', opener)
    with pytest.raises(ServiceError) as error:
        safe_request('https://example.com/data', timeout=1)
    assert error.value.code == 'request_deadline_exceeded'
    opener.assert_not_called()


def test_connection_dns_overrun_never_creates_socket(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(providers.time, 'monotonic', lambda: clock[0])
    def late_dns(*args):
        clock[0] += 2
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', 443))]
    monkeypatch.setattr(providers.socket, 'getaddrinfo', late_dns)
    create = Mock()
    monkeypatch.setattr(providers.socket, 'socket', create)
    budget = _RequestDeadline(1)
    try:
        with pytest.raises(ServiceError) as error:
            budget.connect_socket(('example.com', 443))
        assert error.value.code == 'request_deadline_exceeded'
        create.assert_not_called()
    finally:
        budget.close()


def test_socket_is_registered_before_tcp_connect_and_closed_after_failure(monkeypatch):
    monkeypatch.setattr(providers.socket, 'getaddrinfo', lambda *args: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', 443))])
    sock = Mock()
    budget = _RequestDeadline(1)
    def failed_connect(address):
        assert sock in budget._sockets
        raise OSError('fixture connection error, not displayed')
    sock.connect.side_effect = failed_connect
    monkeypatch.setattr(providers.socket, 'socket', Mock(return_value=sock))
    try:
        with pytest.raises(OSError):
            budget.connect_socket(('example.com', 443))
    finally:
        budget.close()
    assert sock.close.called and not budget._timer.is_alive()


def test_private_dns_still_fails_before_network_and_timer_is_reaped(monkeypatch):
    monkeypatch.setattr(providers.socket, 'getaddrinfo', lambda *args, **kwargs: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('10.0.0.1', 443))])
    opener = Mock()
    monkeypatch.setattr(providers.urllib.request, 'build_opener', opener)
    with pytest.raises(ServiceError) as error:
        safe_request('https://example.com/data')
    assert '内部网络' in str(error.value)
    opener.assert_not_called()
    assert not any(t.name == 'strategy-http-deadline' for t in threading.enumerate())


@pytest.mark.parametrize('timeout', [0, -1, True, float('nan'), float('inf')])
def test_invalid_timeout_never_creates_timer_or_network(timeout, monkeypatch):
    create = Mock()
    monkeypatch.setattr(providers.threading, 'Timer', create)
    with pytest.raises(ServiceError) as error:
        safe_request('https://example.com/data', timeout=timeout)
    assert error.value.code == 'request_invalid'
    create.assert_not_called()
