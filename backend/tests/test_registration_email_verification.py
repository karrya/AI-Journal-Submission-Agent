import imaplib
from dataclasses import replace
from datetime import datetime

from app.automation.registration_contracts import RegistrationData
from app.core.errors import AppError
from app.automation.registration_email import (
    EmailVerificationService,
    MailboxAuthorizationConfig,
    MailboxMessage,
)


class FakeClock:
    def __init__(self):
        self.value = 0.0

    def __call__(self):
        return self.value


class FakeSleeper:
    def __init__(self, clock):
        self.clock = clock
        self.calls = 0

    def __call__(self, seconds):
        self.calls += 1
        self.clock.value += seconds


class FakeImap:
    def __init__(self, messages):
        self.messages = messages
        self.calls = 0

    def fetch_messages(self, config, password, *, since, limit=50):
        self.calls += 1
        return list(self.messages)


class FakeStore:
    def __init__(self, password="synthetic-password"):
        self.password = password

    def get(self, reference):
        return self.password


class FakeBrowser:
    def __init__(self):
        self.opened = []
        self.filled = None

    def open(self, url):
        self.opened.append(url)

    def observe_structured(self):
        return type(
            "Observation",
            (),
            {
                "controls": [
                    type(
                        "Control",
                        (),
                        {"label": "Verification code", "input_type": "text"},
                    )()
                ]
            },
        )()

    def fill(self, labels, value, frame_path=""):
        self.filled = (labels, value)


def message(
    *,
    body="Verify https://www.editorialmanager.com/verify?code=1",
    message_id="<1@x>",
):
    return MailboxMessage(
        message_id=message_id,
        message_id_hash="hash-1",
        from_address="no-reply@editorialmanager",
        to_addresses=("synthetic-registration",),
        subject="Verify your registration",
        body_text=body,
        body_html="",
        received_at=datetime(2026, 12, 1, 16, 0),
    )


def data(*, mailbox=True, email_message_hash=None):
    return RegistrationData(
        task_id="task-1",
        login_name="synthetic-registration",
        secret="classified-secret",
        profile={"given_name": "Ada", "family_name": "Lovelace"},
        portal_url="https://www.editorialmanager.com/agge",
        allowed_hosts=("www.editorialmanager.com",),
        adapter_code="",
        adapter_version="",
        trust_domains=(
            "editorialmanager",
            "editorialmanager.com",
            "www.editorialmanager.com",
        ),
        mailbox=(
            MailboxAuthorizationConfig(
                mailbox_email="synthetic-registration",
                imap_host="imap.example.com",
                imap_port=993,
                use_tls=True,
                username="synthetic-registration",
                credential_ref="mailbox:1",
            )
            if mailbox
            else None
        ),
        task_started_at=datetime(2026, 12, 1, 15, 55),
        email_message_hash=email_message_hash,
    )


def test_verifier_opens_trusted_link_and_renews_lease():
    clock = FakeClock()
    imap = FakeImap([message()])
    browser = FakeBrowser()
    checkpoints = []
    service = EmailVerificationService(
        imap_client=imap,
        credential_store=FakeStore(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )

    outcome = service.verify(
        data=data(),
        browser=browser,
        checkpoint=checkpoints.append,
        timeout_seconds=60,
        poll_seconds=5,
        lease_renew_seconds=30,
    )

    assert outcome == "VERIFIED"
    assert browser.opened == ["https://www.editorialmanager.com/verify?code=1"]
    assert checkpoints[0]["current_step"] == "VERIFYING_EMAIL"


def test_verifier_fills_unique_code_locally():
    clock = FakeClock()
    imap = FakeImap([message(body="Your verification code is 482913")])
    browser = FakeBrowser()
    service = EmailVerificationService(
        imap_client=imap,
        credential_store=FakeStore(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )

    outcome = service.verify(
        data=data(), browser=browser, checkpoint=lambda value: None
    )

    assert outcome == "VERIFIED"
    assert browser.filled == (["Verification code"], "482913")


def test_verifier_returns_not_authorized_without_mailbox():
    service = EmailVerificationService(
        imap_client=FakeImap([]),
        credential_store=FakeStore(),
        clock=FakeClock(),
        sleeper=lambda seconds: None,
    )

    assert service.verify(
        data=data(mailbox=False),
        browser=FakeBrowser(),
        checkpoint=lambda value: None,
    ) == "EMAIL_NOT_AUTHORIZED"


def test_verifier_returns_config_error_on_imap_failure():
    class FailingImap:
        def fetch_messages(self, config, password, *, since, limit=50):
            raise imaplib.IMAP4.error("boom")

    service = EmailVerificationService(
        imap_client=FailingImap(),
        credential_store=FakeStore(),
        clock=FakeClock(),
        sleeper=lambda seconds: None,
    )

    assert service.verify(
        data=data(), browser=FakeBrowser(), checkpoint=lambda value: None
    ) == "EMAIL_CONFIG_ERROR"


def test_verifier_stops_when_mailbox_revoked():
    service = EmailVerificationService(
        imap_client=FakeImap([message()]),
        credential_store=FakeStore(),
        clock=FakeClock(),
        sleeper=lambda seconds: None,
    )

    assert service.verify(
        data=replace(data(), mailbox_revalidate=lambda: False),
        browser=FakeBrowser(),
        checkpoint=lambda value: None,
    ) == "EMAIL_NOT_AUTHORIZED"


def test_verifier_records_mailbox_read():
    reads = []
    service = EmailVerificationService(
        imap_client=FakeImap([message()]),
        credential_store=FakeStore(),
        clock=FakeClock(),
        sleeper=lambda seconds: None,
    )

    outcome = service.verify(
        data=replace(data(), mailbox_on_read=lambda *args: reads.append(args)),
        browser=FakeBrowser(),
        checkpoint=lambda value: None,
    )

    assert outcome == "VERIFIED"
    assert reads == [("hash-1", "editorialmanager", "LINK")]


def test_verifier_stops_when_grant_revoked_on_checkpoint():
    def revoked(payload):
        raise AppError(403, "AUTHORIZATION_INVALID", "revoked")

    service = EmailVerificationService(
        imap_client=FakeImap([message()]),
        credential_store=FakeStore(),
        clock=FakeClock(),
        sleeper=lambda seconds: None,
    )

    assert service.verify(
        data=data(), browser=FakeBrowser(), checkpoint=revoked
    ) == "EMAIL_NOT_AUTHORIZED"


def test_verifier_times_out_without_messages():
    clock = FakeClock()
    service = EmailVerificationService(
        imap_client=FakeImap([]),
        credential_store=FakeStore(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )

    assert service.verify(
        data=data(),
        browser=FakeBrowser(),
        checkpoint=lambda value: None,
        timeout_seconds=10,
        poll_seconds=5,
        lease_renew_seconds=30,
    ) == "EMAIL_TIMEOUT"
