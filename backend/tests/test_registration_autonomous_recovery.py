from datetime import timedelta

from playwright.sync_api import sync_playwright

from app.automation.registration_adapters import LabelFormRegistrationAdapter
from app.automation.registration_browser import VisibleRegistrationBrowser
from app.automation.registration_challenge import RegistrationChallengeWaiter
from app.automation.registration_completion import RegistrationCompletionService
from app.automation.registration_contracts import RegistrationData
from app.automation.registration_email import (
    EmailVerificationService,
    MailboxAuthorizationConfig,
    MailboxMessage,
)
from app.models import utc_now


class FakeImap:
    def __init__(self, messages):
        self.messages = messages

    def fetch_messages(self, config, password, *, since, limit=50):
        return list(self.messages)


class FakeStore:
    def get(self, reference):
        return "synthetic-password"


HTML = """<!doctype html><html><body>
<form id="form">
  <label>First Name <input name="first"></label>
  <label>Last Name <input name="last"></label>
  <label>Email <input name="email"></label>
  <label>Password <input name="password" type="password"></label>
  <label>Confirm Password <input name="confirm" type="password"></label>
  <button type="submit">Register</button>
</form>
<script>
document.getElementById('form').addEventListener('submit', (event) => {
  event.preventDefault();
  document.body.innerHTML =
    '<div class="g-recaptcha" data-sitekey="synthetic"></div>';
  setTimeout(() => {
    document.body.innerHTML =
      '<h1>Verify your email</h1>' +
      '<label>Verification code <input id="otp" maxlength="6"></label>' +
      '<button type="button" id="verify">Verify</button>';
    const otp = document.getElementById('otp');
    otp.addEventListener('input', () => {
      if (otp.value.length === 6) {
        document.body.innerHTML =
          '<div data-account-id="e2e-account-1">Registration complete</div>';
      }
    });
  }, 200);
});
</script>
</body></html>"""


def test_local_registration_completes_challenge_email_and_evidence():
    manager = sync_playwright().start()
    chrome = manager.chromium.launch(headless=True, channel="chrome")
    page = chrome.new_page()
    page.route(
        "https://register.example/**",
        lambda route: route.fulfill(
            status=200, content_type="text/html", body=HTML
        ),
    )
    browser = VisibleRegistrationBrowser(
        allowed_hosts=("register.example",),
        headless=True,
        min_action_delay=0,
        max_action_delay=0,
    )
    browser._playwright = manager
    browser._browser = chrome
    browser._page = page
    now = utc_now()
    message = MailboxMessage(
        message_id="<e2e@register.example>",
        message_id_hash="e2e-hash-1",
        from_address="no-reply@register.example",
        to_addresses=("synthetic-login",),
        subject="Verify your registration",
        body_text="Your verification code is 123456",
        body_html="",
        received_at=now + timedelta(seconds=1),
    )
    verifier = EmailVerificationService(
        imap_client=FakeImap([message]),
        credential_store=FakeStore(),
    )
    completion = RegistrationCompletionService(
        email_verifier=verifier,
        challenge_waiter=RegistrationChallengeWaiter(
            poll_seconds=0.05, timeout_seconds=5
        ),
    )
    data = RegistrationData(
        task_id="task-e2e",
        login_name="synthetic-login",
        secret="classified-secret",
        profile={"given_name": "Ada", "family_name": "Lovelace"},
        portal_url="https://register.example/start",
        allowed_hosts=("register.example",),
        adapter_code="LABEL_FORM",
        adapter_version="1.0.0",
        trust_domains=("register.example",),
        mailbox=MailboxAuthorizationConfig(
            mailbox_email="synthetic-login",
            imap_host="imap.example.com",
            imap_port=993,
            use_tls=True,
            username="synthetic-login",
            credential_ref="mailbox:e2e",
        ),
        task_started_at=now,
    )
    checkpoints = []

    try:
        result = LabelFormRegistrationAdapter(completion=completion).execute(
            data, browser, checkpoints.append
        )
        assert result.status == "REGISTERED", (
            result.status,
            result.checkpoint,
            checkpoints,
        )
        assert result.checkpoint["external_evidence_ref"] == "e2e-account-1"
        assert any(
            item.get("current_step") == "WAITING_CAPTCHA"
            for item in checkpoints
        )
        assert any(
            item.get("email_verified") is True for item in checkpoints
        )
        assert any(
            item.get("phase") == "COMPLETED" for item in checkpoints
        )
        assert "classified-secret" not in str(checkpoints)
        assert "123456" not in str(checkpoints)
    finally:
        browser.close()
