# Journal Discovery Browser Retrieval Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** Make journal discovery retrieve real ScienceDirect content through secure HTTP/browser channels, with explicit robots policy and human CAPTCHA continuation instead of failing at the local robots preflight.

**Architecture:** Keep `SafeHttpClient` and `FetchResult` contracts while replacing raw `http.client` transport with a cookie-persistent, DNS-pinned `curl_cffi.Session`. Inject that client into Playwright, attempt one headless browser fallback for JavaScript/401/403/CAPTCHA responses, then optionally open one headed browser for human verification while renewing the owned discovery-task lease. Never persist challenge pages as evidence.

**Tech Stack:** Python 3, `curl_cffi` 0.17.0, Playwright 1.65.2, SQLAlchemy, pytest, Vue 3, Vitest.

**Spec:** `docs/superpowers/specs/2026-12-01-journal-discovery-browser-retrieval-design.md`

## Global Constraints

- Scope is journal network identification only; do not modify registration, email, submission, or database schemas.
- Preserve public HTTPS, standard ports, public-IP validation, per-hop redirect validation, Content-Type, 2 MB size, and timeout limits.
- `DISCOVERY_RESPECT_ROBOTS` defaults to `true`; `false` skips only robots admission and both HTTP and Playwright must share it.
- Use fixed Chrome 136 TLS/UA/client-hint profiles; do not randomize per request.
- `DISCOVERY_INTERACTIVE_BROWSER` defaults to `false`; `DISCOVERY_CHALLENGE_TIMEOUT_SECONDS=600`.
- Do not implement CAPTCHA solving, Sentinel tokens, proxies, IP rotation, or bulk concurrent crawling.
- Do not save Cookie, Storage, challenge tokens, full browser profiles, or challenge HTML to logs/database/evidence.
- Do not start a second backend or worker; restart only `com.academic-submission-agent.worker` with `launchctl kickstart` for real acceptance.
- Preserve unrelated uncommitted registration changes; do not commit unless the user explicitly requests it.

## Review Focus

- A 401/403 robots response must fail closed when robots enforcement is on, while disabling robots must still resolve and reject private IPs; test both in Task 1.
- Redirects must update `CurlOpt.RESOLVE`, retain the same Session cookies, and never forward POST credentials; test in Task 1.
- Streaming responses larger than 2 MB must close the response before raising, including multi-chunk bodies; test in Task 1.
- A generic 403 gets one headless attempt, while an unresolved CAPTCHA produces no snapshot/evidence and no browser loop; test in Tasks 2 and 3.
- Cancellation or lease loss raised by a human-wait callback must escape Playwright error translation and close the browser; test in Tasks 2 and 3.

---

### Task 1: Safe curl_cffi Transport and Explicit Robots Policy

**Files:**
- Modify: `backend/requirements.txt`
- Modify: `backend/app/crawlers/url_security.py`
- Test: `backend/tests/test_url_security.py`

**Interfaces:**
- Consumes: existing `ResolvedUrl`, `FetchResult`, `UrlSecurityPolicy`, `UrlSecurityError`.
- Produces: `SafeHttpClient(..., respect_robots: bool = True, session=None)` and `SafeHttpClient.close() -> None`; existing `get()` and `post_json()` signatures remain compatible.

- [x] **Step 1: Add failing transport and robots tests**

Add mocked Session tests that avoid public DNS/network:

```python
from unittest.mock import Mock
from app.crawlers.url_security import ResolvedUrl, SafeHttpClient, UrlSecurityError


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
```

Extend the local fixture tests with `SafeHttpClient(allow_local_http=True, respect_robots=False)` successfully retrieving `/private`, while the default still raises. Add a test that `respect_robots=False` does not bypass `policy.resolve()` rejection of `http://127.0.0.1`.

- [x] **Step 2: Run tests and confirm the new interface fails**

Run: `cd backend && ../.venv/bin/python -m pytest tests/test_url_security.py -q`
Expected: FAIL because `curl_cffi`, `session`, and `respect_robots` are absent.

- [x] **Step 3: Install and pin the dependency**

Add `curl_cffi==0.17.0` to `backend/requirements.txt`, then run:

```bash
./.venv/bin/python -m pip install -r backend/requirements.txt
```

- [x] **Step 4: Implement the minimal transport**

Use a fixed browser profile and a separate session lock:

```python
from curl_cffi.const import CurlOpt
from curl_cffi.requests import RequestsError, Session

CHROME_PROFILE = "chrome136"
CHROME_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/136.0.0.0 Safari/537.36",
    "Sec-Ch-Ua": '"Chromium";v="136", "Google Chrome";v="136", "Not.A/Brand";v="99"',
    "Sec-Ch-Ua-Mobile": "?0",
    "Sec-Ch-Ua-Platform": '"macOS"',
    "Accept": "text/html,application/xhtml+xml,application/json,text/plain;q=0.9,*/*;q=0.8",
}
```

Initialize `self.session = session or Session(impersonate=CHROME_PROFILE)`, `self.respect_robots`, and `self._session_lock`. Make `assert_allowed()` return only after `policy.resolve()` when robots enforcement is disabled. In `_get_once()`, throttle, then set `CurlOpt.RESOLVE` and execute the request under the same lock:

```python
address = f"[{resolved.ip_addresses[0]}]" if ":" in resolved.ip_addresses[0] else resolved.ip_addresses[0]
with self._session_lock:
    self.session.curl.setopt(CurlOpt.RESOLVE, [f"{resolved.host}:{resolved.port}:{address}"])
    response = self.session.request(
        method,
        resolved.url,
        headers={**CHROME_HEADERS, **(extra_headers or {})},
        data=payload,
        timeout=self.timeout,
        allow_redirects=False,
        verify=True,
        stream=True,
    )
```

Accumulate decoded chunks through `response.iter_content(chunk_size=65536)`, close as soon as `max_bytes` is exceeded, preserve current Content-Type/charset checks, translate `RequestsError`/`OSError` to `UrlSecurityError`, and always close the response. Keep manual redirects in `get()` and POST redirect rejection unchanged. Add `close()` delegating to `self.session.close()`.

- [x] **Step 5: Run focused tests and regression tests**

Run: `cd backend && ../.venv/bin/python -m pytest tests/test_url_security.py tests/test_discovery_providers.py -q`
Expected: PASS, including allowed redirects, robots-specific Allow precedence, POST credentials, rate limiting, and size limits.

### Task 2: Secure Playwright Fallback and Headed Human Continuation

**Files:**
- Modify: `backend/app/crawlers/browser.py`
- Modify: `backend/app/crawlers/html_parser.py`
- Test: `backend/tests/test_browser_security.py`
- Test: `backend/tests/test_html_discovery.py`

**Interfaces:**
- Consumes: `SafeHttpClient` from Task 1 and `parse_page()`.
- Produces: `PlaywrightBrowserClient(http_client=None, interactive=False, challenge_timeout_seconds=600, challenge_poll_seconds=2.0)` and `get(url, *, interactive=None, wait_callback=None) -> FetchResult`.

- [x] **Step 1: Add failing browser tests**

Extend `FakePage` with response tracking and configurable HTML. Test that launch args contain only the approved host mapping and not `MAP * 0.0.0.0`:

```python
assert any("MAP example.com 93.184.216.34" in arg for arg in arguments)
assert all("MAP * 0.0.0.0" not in arg for arg in arguments)
assert "--no-proxy-server" in arguments
```

Add these cases:
- injected `http_client` is the object used by `assert_allowed()`;
- `interactive=True` launches with `headless=False`;
- HTML sequence `["Are you a robot? CAPTCHA", "<title>Real Journal</title>"]` invokes `wait_callback`, returns the real page, and closes the browser;
- a persistent challenge at a fake-clock deadline raises `UrlSecurityError` containing `人机验证` and closes the browser;
- an exception raised by `wait_callback` propagates unchanged and closes the browser.

Add `"are you a robot"` to the parser CAPTCHA test fixtures.

- [x] **Step 2: Run tests to verify failure**

Run: `cd backend && ../.venv/bin/python -m pytest tests/test_browser_security.py tests/test_html_discovery.py -q`
Expected: FAIL on the new constructor/method parameters, DNS argument, and CAPTCHA marker.

- [x] **Step 3: Implement shared policy and bounded interactive waiting**

Inject the HTTP client instead of constructing an independent default:

```python
self.http_client = http_client or SafeHttpClient()
self.interactive = interactive
self.challenge_timeout_seconds = challenge_timeout_seconds
self.challenge_poll_seconds = challenge_poll_seconds
```

Launch with `headless=not effective_interactive` and `--host-resolver-rules=MAP {pinned_host} {pinned_ip}` only. Retain same-host route guards and final-host validation. Track the last main-frame document response so challenge navigation updates the returned HTTP status.

Use a monotonic deadline around interactive challenge polling:

```python
started = time.monotonic()
while effective_interactive and parse_page(page.content(), page.url).has_captcha:
    elapsed = time.monotonic() - started
    if elapsed >= self.challenge_timeout_seconds:
        raise UrlSecurityError("人机验证等待超时，请手动访问目标网站")
    if wait_callback is not None:
        wait_callback(elapsed)
    page.wait_for_timeout(self.challenge_poll_seconds * 1000)
```

If the callback raises, preserve that exact exception while the existing `finally` closes the browser; translate only Playwright/browser failures to `UrlSecurityError`. Add `are you a robot` to `parse_page()` CAPTCHA markers.

- [x] **Step 4: Run browser and parser tests**

Run: `cd backend && ../.venv/bin/python -m pytest tests/test_browser_security.py tests/test_html_discovery.py -q`
Expected: PASS with no public-network access.

### Task 3: Discovery Pipeline Fallback, Configuration, and Lease Renewal

**Files:**
- Modify: `backend/app/core/config.py`
- Modify: `backend/app/services/network_identification.py`
- Test: `backend/tests/test_network_identification_pipeline.py`
- Test: `backend/tests/test_discovery_worker.py`

**Interfaces:**
- Consumes: Task 1 `respect_robots`; Task 2 `interactive` and `wait_callback`.
- Produces: settings `discovery_respect_robots`, `discovery_interactive_browser`, `discovery_challenge_timeout_seconds`, `discovery_challenge_poll_seconds`; service fallback returns only non-challenge pages for snapshots/evidence.

- [x] **Step 1: Add failing service tests**

Add a `FakeBrowser` supporting `get(url, **kwargs)` and response queues. Cover:
- HTTP 403 followed by browser 200 creates a verified journal and calls the browser once;
- persistent CAPTCHA with interactive mode disabled raises a non-retryable page failure, writes no `JournalSourceSnapshot`, and adds no `OFFICIAL_SITE` evidence;
- CAPTCHA followed by interactive real HTML passes `interactive=True`, returns verified content, and saves only the final content hash/text;
- the wait callback sets stage `WAITING_HUMAN` and renews `lease_expires_at`;
- `TaskCancelled` and `TaskLeaseLost` from the callback propagate to `DiscoveryWorker`, producing cancellation or lease-loss behavior rather than a successful candidate.

Use this fallback predicate in the tests' expected sequence:

```python
needs_browser = (
    result.status in {401, 403}
    or page.has_captcha
    or (needs_javascript and result.status == 200)
)
```

- [x] **Step 2: Run service tests to verify failure**

Run: `cd backend && ../.venv/bin/python -m pytest tests/test_network_identification_pipeline.py tests/test_discovery_worker.py -q`
Expected: FAIL because 403/CAPTCHA currently do not trigger the required fallback and settings do not exist.

- [x] **Step 3: Add settings and construct shared clients**

Add:

```python
discovery_respect_robots: bool = True
discovery_interactive_browser: bool = False
discovery_challenge_timeout_seconds: int = Field(default=600, ge=1, le=3600)
discovery_challenge_poll_seconds: float = Field(default=2.0, gt=0, le=30)
```

Construct `SafeHttpClient(respect_robots=settings.discovery_respect_robots)` and inject it into `PlaywrightBrowserClient` along with the interactive settings. Emit one warning-level policy audit log when robots enforcement is disabled, without environment values or secrets.

- [x] **Step 4: Implement one headless and at most one headed fallback**

After each HTTP/browser fetch, parse the page. Invoke the headless browser for JavaScript-required pages, 401/403, or CAPTCHA. If the resulting page still has CAPTCHA and interactive mode is enabled, invoke `browser_client.get(url, interactive=True, wait_callback=callback)` once. If CAPTCHA remains, raise `UrlSecurityError("目标网站需要人机验证，请使用官方页面手动访问")` before creating any snapshot/evidence.

Throttle lease checkpoints to the first wait and then at most once per `max(1, min(30, lease_seconds // 3))` seconds:

```python
self._checkpoint(task, "WAITING_HUMAN", task.progress, warnings=warnings)
```

Pass `warnings` into `_fetch_page()` from homepage, guidelines, and portal call sites. Do not catch `TaskCancelled` or `TaskLeaseLost` as page errors.

- [x] **Step 5: Run discovery regressions**

Run: `cd backend && ../.venv/bin/python -m pytest tests/test_network_identification_pipeline.py tests/test_discovery_worker.py tests/test_network_identification_api.py -q`
Expected: PASS; existing provider contracts, checkpoints, candidate confirmation, and retry semantics remain compatible.

### Task 4: Operator Configuration and WAITING_HUMAN UI

**Files:**
- Modify: `.env.example`
- Modify: `docs/network-discovery.md`
- Modify: `frontend/src/views/journals/JournalIdentificationPanel.vue`
- Test: `frontend/src/views/journals/JournalIdentificationPanel.test.ts`

**Interfaces:**
- Consumes: Task 3 stage `WAITING_HUMAN` and environment settings.

- [x] **Step 1: Add a failing frontend stage test**

Mock a processing task with `stage: 'WAITING_HUMAN'` and assert:

```typescript
expect(wrapper.get('[data-test="task-stage"]').text()).toContain('请在打开的 Chrome 中完成人机验证')
```

- [x] **Step 2: Run the focused frontend test**

Run: `cd frontend && npm test -- --run src/views/journals/JournalIdentificationPanel.test.ts`
Expected: FAIL because the stage currently renders as raw `WAITING_HUMAN`.

- [x] **Step 3: Add UI text and operator documentation**

Add the stage label `WAITING_HUMAN: '请在打开的 Chrome 中完成人机验证'`. Document these example settings without changing committed defaults:

```dotenv
DISCOVERY_RESPECT_ROBOTS=true
DISCOVERY_INTERACTIVE_BROWSER=false
DISCOVERY_CHALLENGE_TIMEOUT_SECONDS=600
DISCOVERY_CHALLENGE_POLL_SECONDS=2
```

Explain that local ScienceDirect acceptance requires explicitly setting robots enforcement to `false` and interactive browser to `true`, that other URL security remains active, that the operator must solve CAPTCHA personally, and that unresolved challenges never become journal evidence.

- [x] **Step 4: Run frontend tests**

Run: `cd frontend && npm test -- --run src/views/journals/JournalIdentificationPanel.test.ts`
Expected: PASS.

### Task 5: Full Verification and Real ScienceDirect Acceptance

**Files:**
- Modify only if verification exposes a reproducible defect in the files above; otherwise no new files.

- [x] **Step 1: Run backend and project gates**

Run:

```bash
cd backend && ../.venv/bin/python -m pytest tests/test_url_security.py tests/test_browser_security.py tests/test_html_discovery.py tests/test_network_identification_pipeline.py tests/test_discovery_worker.py -q
bash scripts/verify.sh
```

Expected: PASS with no skipped real acceptance represented as automated coverage.

- [x] **Step 2: Configure and restart only the existing discovery worker**

Set local untracked `.env` values `DISCOVERY_RESPECT_ROBOTS=false`, `DISCOVERY_INTERACTIVE_BROWSER=true`, and `DISCOVERY_CHALLENGE_TIMEOUT_SECONDS=600` without printing secrets. Restart:

```bash
launchctl kickstart -k "gui/$(id -u)/com.academic-submission-agent.worker"
launchctl list | rg academic
```

Expected: one existing discovery worker restarts; no new uvicorn/worker process is launched.

- [x] **Step 3: Submit the real journal and complete CAPTCHA manually**

Identify `Accident Analysis and Prevention` using `https://www.sciencedirect.com/journal/accident-analysis-and-prevention`. When Chrome opens, the operator completes the visible challenge. Verify the final page title/ISSN/publisher and inspect saved snapshots to confirm no CAPTCHA HTML/text or secrets were saved.

Expected outcomes are reported faithfully: verified real content only if the operator completes the challenge and product parsing succeeds; otherwise record the exact remaining HTTP/browser/parser failure without calling the feature fixed.

Also identify `Acta Geodaetica et Geophysica` and verify `https://link.springer.com/journal/40328` returns parseable real content rather than `cookies_not_supported`, with its author-guide and Springer Nature submission/login links discovered through the product pipeline. Confirm the Playwright launch no longer produces `ERR_CONNECTION_REFUSED` from the removed wildcard DNS mapping.

- [x] **Step 4: Restore desired local policy and report evidence**

Restore the prior local robots/interactive settings if requested by the operator, restart the same worker once, and report test commands, real HTTP/browser outcome, task status, and any uncompleted acceptance item.
