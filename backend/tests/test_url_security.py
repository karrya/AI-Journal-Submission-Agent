import socket
from threading import Thread
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock

import pytest

from app.crawlers.url_security import (
    ResolvedUrl,
    SafeHttpClient,
    UrlSecurityError,
    UrlSecurityPolicy,
)


def test_url_policy_normalizes_public_https_hostname():
    policy = UrlSecurityPolicy()
    resolved = policy.resolve(
        "HTTPS://Example.COM./guide",
        resolver=lambda host, port: [(socket.AF_INET, "93.184.216.34")],
    )
    assert resolved.host == "example.com"
    assert resolved.port == 443
    assert resolved.ip_addresses == ("93.184.216.34",)


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com",
        "https://user:pass@example.com",
        "https://localhost",
        "https://127.0.0.1",
        "https://[::1]",
        "https://example.com:8443",
        "file:///etc/passwd",
    ],
)
def test_url_policy_rejects_unsafe_targets(url):
    with pytest.raises(UrlSecurityError):
        UrlSecurityPolicy().resolve(url)


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.2", "169.254.1.1", "::1", "fe80::1"])
def test_url_policy_rejects_private_dns_answers(address):
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    with pytest.raises(UrlSecurityError):
        UrlSecurityPolicy().resolve(
            "https://example.com",
            resolver=lambda host, port: [(family, address)],
        )


def test_url_policy_translates_dns_failures():
    def fail(host, port):
        raise socket.gaierror("temporary DNS outage")

    with pytest.raises(UrlSecurityError, match="解析"):
        UrlSecurityPolicy().resolve("https://example.com", resolver=fail)


def test_url_policy_rejects_mixed_public_and_private_dns_answers():
    with pytest.raises(UrlSecurityError):
        UrlSecurityPolicy().resolve(
            "https://example.com",
            resolver=lambda host, port: [
                (socket.AF_INET, "93.184.216.34"),
                (socket.AF_INET, "127.0.0.1"),
            ],
        )


class FixtureHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/robots.txt":
            body = b"User-agent: *\nDisallow: /\nAllow: /final\nAllow: /redirect\nAllow: /journal*\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/final")
            self.end_headers()
            return
        body = b"<html><title>Fixture</title><body>safe</body></html>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


def test_safe_client_follows_allowed_redirects_and_limits_content():
    server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = SafeHttpClient(allow_local_http=True, max_bytes=16)
        with pytest.raises(UrlSecurityError, match="页面超过大小限制"):
            client.get(f"http://127.0.0.1:{server.server_port}/final")
        client = SafeHttpClient(allow_local_http=True, max_bytes=1024)
        result = client.get(f"http://127.0.0.1:{server.server_port}/redirect")
        assert result.status == 200
        assert result.final_url.endswith("/final")
        assert len(result.redirects) == 1
        assert "safe" in result.text
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_safe_client_posts_json_without_sending_credentials_to_redirects():
    server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = SafeHttpClient(allow_local_http=True)
        result = client.post_json(
            f"http://127.0.0.1:{server.server_port}/search",
            {"text_query": "Journal One"},
            headers={"Authorization": "Bearer secret"},
        )
        assert result.status == 200
        assert result.text == '{"text_query": "Journal One"}'
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_safe_client_honors_robots_txt_rules():
    server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = SafeHttpClient(allow_local_http=True)
        with pytest.raises(UrlSecurityError, match="robots"):
            client.get(f"http://127.0.0.1:{server.server_port}/private")
        result = client.get(f"http://127.0.0.1:{server.server_port}/final")
        assert result.status == 200
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_robots_specific_allow_rule_wins_over_global_disallow():
    server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = SafeHttpClient(allow_local_http=True)
        result = client.get(f"http://127.0.0.1:{server.server_port}/journal/40313")
        assert result.status == 200
        robots = client.get(f"http://127.0.0.1:{server.server_port}/robots.txt")
        assert robots.status == 200
        with pytest.raises(UrlSecurityError, match="robots"):
            client.get(f"http://127.0.0.1:{server.server_port}/private")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_safe_client_rate_limits_requests_to_same_host():
    server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        import time
        client = SafeHttpClient(allow_local_http=True, min_interval_seconds=0.05)
        started = time.monotonic()
        for _ in range(2):
            client.get(f"http://127.0.0.1:{server.server_port}/final")
        assert time.monotonic() - started >= 0.04
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_default_client_rejects_local_http_before_connecting():
    with pytest.raises(UrlSecurityError):
        SafeHttpClient().get("http://127.0.0.1:8000/admin")


def resolved(url="https://example.com/journal"):
    return ResolvedUrl(url, "example.com", 443, ("93.184.216.34",), "https")


def test_curl_transport_pins_dns_reuses_session_and_streams_body(monkeypatch):
    session = Mock()
    response = Mock(status_code=200, headers={"content-type": "text/html; charset=utf-8"})
    response.iter_content.return_value = [b"<title>", b"Journal</title>"]
    session.request.return_value = response
    client = SafeHttpClient(session=session, respect_robots=False)
    monkeypatch.setattr(client.policy, "resolve", lambda url: resolved(url))

    result = client.get("https://example.com/journal")

    assert result.text == "<title>Journal</title>"
    session.curl.setopt.assert_called_once()
    assert session.request.call_args.kwargs["allow_redirects"] is False
    assert session.request.call_args.kwargs["stream"] is True
    response.close.assert_called_once()
    client.close()
    session.close.assert_called_once()


def test_curl_transport_merges_custom_request_headers(monkeypatch):
    session = Mock()
    response = Mock(status_code=200, headers={"content-type": "application/json"})
    response.iter_content.return_value = [b"{}"]
    session.request.return_value = response
    client = SafeHttpClient(session=session, respect_robots=False)
    monkeypatch.setattr(client.policy, "resolve", lambda url: resolved(url))

    client.get(
        "https://example.com/sources",
        headers={"User-Agent": "AcademicSubmissionAgent/0.1 JournalDiscovery"},
    )

    headers = session.request.call_args.kwargs["headers"]
    assert headers["User-Agent"] == "AcademicSubmissionAgent/0.1 JournalDiscovery"
    assert headers["Accept"] == (
        "text/html,application/xhtml+xml,application/json,text/plain;q=0.9,*/*;q=0.8"
    )
    client.close()


def test_oversize_multichunk_response_closes_before_raising(monkeypatch):
    session = Mock()
    response = Mock(status_code=200, headers={"content-type": "text/html"})
    response.iter_content.return_value = [b"12345", b"67890"]
    session.request.return_value = response
    client = SafeHttpClient(session=session, respect_robots=False, max_bytes=8)
    monkeypatch.setattr(client.policy, "resolve", lambda url: resolved(url))

    with pytest.raises(UrlSecurityError, match="大小"):
        client.get("https://example.com/journal")

    response.close.assert_called_once()


def test_redirect_rebinds_dns_and_reuses_cookie_session(monkeypatch):
    session = Mock()
    redirect = Mock(
        status_code=302,
        headers={"location": "https://other.example/final"},
    )
    redirect.iter_content.return_value = []
    final = Mock(status_code=200, headers={"content-type": "text/html"})
    final.iter_content.return_value = [b"final"]
    session.request.side_effect = [redirect, final]
    client = SafeHttpClient(session=session, respect_robots=False)

    def resolve(url):
        host = "other.example" if "other.example" in url else "example.com"
        address = "93.184.216.35" if host == "other.example" else "93.184.216.34"
        return ResolvedUrl(url, host, 443, (address,), "https")

    monkeypatch.setattr(client.policy, "resolve", resolve)
    result = client.get("https://example.com/start")

    assert result.final_url == "https://other.example/final"
    assert session.request.call_count == 2
    assert session.curl.setopt.call_count == 2
    first_pin = session.curl.setopt.call_args_list[0].args[1]
    second_pin = session.curl.setopt.call_args_list[1].args[1]
    assert first_pin == ["example.com:443:93.184.216.34"]
    assert second_pin == ["other.example:443:93.184.216.35"]


def test_robots_opt_out_still_enforces_url_security():
    with pytest.raises(UrlSecurityError, match="HTTPS"):
        SafeHttpClient(respect_robots=False).get("http://127.0.0.1:8000/admin")


def test_default_session_ignores_environment_proxies(monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:9")

    client = SafeHttpClient()

    assert client.session.trust_env is False
    client.close()


def test_robots_opt_out_allows_local_private_fixture_path():
    server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = SafeHttpClient(allow_local_http=True, respect_robots=False)
        result = client.get(f"http://127.0.0.1:{server.server_port}/private")
        assert result.status == 200
        assert "safe" in result.text
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
