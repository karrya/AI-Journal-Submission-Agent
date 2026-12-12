import json
from hashlib import sha256
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from app.automation.browser import AutomationBrowser
from app.automation.network_policy import BrowserNetworkPolicy, BrowserSecurityError
from app.services.credentials import SessionCipher


@pytest.fixture
def minimal_pdf() -> Path:
    return Path(__file__).parent / "fixtures" / "minimal.pdf"


def login(browser: AutomationBrowser, em_server, *, drifted: bool = False) -> None:
    suffix = "-drift" if drifted else ""
    browser.goto(em_server.url)
    browser.fill(f"#username{suffix}", "author@example.test")
    browser.fill(f"#password{suffix}", "test-password")
    browser.click(f"#login{suffix}")


def upload_document(browser: AutomationBrowser, em_server, minimal_pdf: Path) -> None:
    login(browser, em_server)
    browser.set_input_files("#main-document", minimal_pdf)
    browser.click("#upload")


def test_browser_aborts_unapproved_host(em_server):
    policy = BrowserNetworkPolicy(
        allowed_hosts=(em_server.host,), allow_loopback=True, environment="test"
    )
    with AutomationBrowser(policy, headless=True) as browser:
        with pytest.raises(BrowserSecurityError):
            browser.goto("https://unapproved.example/submit")


def test_browser_fills_uploads_and_captures_png(em_server, minimal_pdf):
    with AutomationBrowser(em_server.policy, headless=True) as browser:
        browser.goto(em_server.url)
        browser.fill("#username", "author@example.test")
        browser.fill("#password", "test-password")
        browser.click("#login")
        browser.set_input_files("#main-document", minimal_pdf)
        image = browser.screenshot()
        assert image.startswith(b"\x89PNG\r\n\x1a\n")


@pytest.mark.parametrize("scheme", ["http", "ftp"])
def test_policy_requires_https_for_public_hosts(scheme):
    policy = BrowserNetworkPolicy(allowed_hosts=("example.com",))
    with pytest.raises(BrowserSecurityError, match="HTTPS"):
        policy.validate(f"{scheme}://example.com/submit")


@pytest.mark.parametrize(
    "host",
    ["127.0.0.1", "10.0.0.8", "192.168.1.8", "169.254.1.8", "192.0.2.1", "::1"],
)
def test_policy_rejects_loopback_private_link_local_and_reserved_addresses(host):
    policy = BrowserNetworkPolicy(allowed_hosts=(host,))
    separator_host = f"[{host}]" if ":" in host else host
    with pytest.raises(BrowserSecurityError, match="address"):
        policy.validate(f"https://{separator_host}/submit")


@pytest.mark.parametrize("environment", ["development", "production"])
def test_loopback_exception_is_rejected_outside_tests(environment):
    with pytest.raises(BrowserSecurityError, match="test"):
        BrowserNetworkPolicy(
            allowed_hosts=("127.0.0.1",),
            allow_loopback=True,
            environment=environment,
        )


def test_policy_fails_unknown_names_before_network_connections(em_server):
    rules = em_server.policy.chromium_resolver_rules()
    assert f"MAP {em_server.host} 127.0.0.1" in rules
    assert rules.endswith("MAP * ~NOTFOUND")


def test_browser_aborts_redirect_to_unapproved_host(em_server):
    with AutomationBrowser(em_server.policy, headless=True) as browser:
        with pytest.raises(BrowserSecurityError, match="unapproved.example"):
            browser.goto(f"{em_server.origin}/redirect/unapproved")


def test_browser_aborts_unapproved_subresource(em_server):
    with AutomationBrowser(em_server.policy, headless=True) as browser:
        with pytest.raises(BrowserSecurityError, match="unapproved.example"):
            browser.goto(f"{em_server.origin}/subresource")


def test_storage_state_is_encrypted_and_restorable(
    em_server, caplog, monkeypatch, tmp_path
):
    monkeypatch.chdir(tmp_path)
    cipher = SessionCipher(Fernet.generate_key())
    with AutomationBrowser(em_server.policy, headless=True) as browser:
        login(browser, em_server)
        encrypted = browser.storage_state(cipher)
        assert isinstance(encrypted, bytes)
        assert b'"cookies"' not in encrypted
        assert b"em-test-session" not in encrypted
        assert not (tmp_path / "storage_state.json").exists()
        assert "em-test-session" not in caplog.text
        assert "test-password" not in caplog.text

    with AutomationBrowser(em_server.policy, headless=True) as browser:
        assert browser.storage_state(cipher, encrypted) is None
        browser.goto(f"{em_server.origin}/submission/new")
        assert browser.text("#account") == "author@example.test"
        body = browser.text("body")
        assert '"cookies"' not in body
        assert json.dumps({"cookies": []}) not in body


def test_browser_rejects_missing_upload(em_server, tmp_path):
    with AutomationBrowser(em_server.policy, headless=True) as browser:
        with pytest.raises(BrowserSecurityError, match="upload"):
            browser.set_input_files("#main-document", tmp_path / "missing.pdf")


def test_browser_rejects_symlink_upload(em_server, tmp_path, minimal_pdf):
    link = tmp_path / "linked.pdf"
    link.symlink_to(minimal_pdf)
    with AutomationBrowser(em_server.policy, headless=True) as browser:
        with pytest.raises(BrowserSecurityError, match="upload"):
            browser.set_input_files("#main-document", link)


def test_simulator_upload_submit_and_receipt(em_server, minimal_pdf):
    expected_hash = sha256(minimal_pdf.read_bytes()).hexdigest()
    with AutomationBrowser(em_server.policy, headless=True) as browser:
        upload_document(browser, em_server, minimal_pdf)
        assert browser.text("#upload-sha256") == expected_hash
        assert em_server.app.state.upload_hashes["EM-0001"] == expected_hash
        browser.click("#submit")
        assert browser.text("#receipt-id") == "EM-0001"
        assert browser.text("#receipt-status") == "SUBMITTED"


def test_simulator_injects_captcha(em_server):
    em_server.configure(captcha=True)
    with AutomationBrowser(em_server.policy, headless=True) as browser:
        browser.goto(em_server.url)
        assert browser.text("#captcha-challenge") == "TEST-CAPTCHA"
        browser.fill("#username", "author@example.test")
        browser.fill("#password", "test-password")
        browser.fill("#captcha", "TEST-CAPTCHA")
        browser.click("#login")
        assert browser.text("#account") == "author@example.test"


def test_simulator_injects_dom_drift(em_server):
    em_server.configure(dom_drift=True)
    with AutomationBrowser(em_server.policy, headless=True) as browser:
        login(browser, em_server, drifted=True)
        assert browser.text("#dom-version") == "drift"
        browser.set_input_files(
            "#main-document-drift", Path(__file__).parent / "fixtures" / "minimal.pdf"
        )


def test_simulator_injects_submit_timeout(em_server, minimal_pdf):
    with AutomationBrowser(em_server.policy, headless=True, timeout_ms=500) as browser:
        upload_document(browser, em_server, minimal_pdf)
        em_server.configure(submit_timeout_seconds=1.0)
        with pytest.raises(PlaywrightTimeoutError):
            browser.click("#submit")


def test_simulator_can_withhold_receipt(em_server, minimal_pdf):
    em_server.configure(receipt_available=False)
    with AutomationBrowser(em_server.policy, headless=True) as browser:
        upload_document(browser, em_server, minimal_pdf)
        browser.click("#submit")
        assert browser.text("#receipt-pending") == "Receipt pending"
