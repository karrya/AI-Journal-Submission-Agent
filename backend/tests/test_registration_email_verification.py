import hashlib
import imaplib
from dataclasses import replace
from datetime import datetime

from app.automation.registration_contracts import RegistrationData
from app.core.errors import AppError
from app.automation.registration_email import (
    EmailVerificationService,
    MailboxAuthorizationConfig,
    MailboxMessage,
    VerificationArtifact,
    code_fingerprint,
    extract_verification,
    match_message,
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


def test_match_requires_exact_recipient_not_substring():
    candidate = replace(
        message(),
        to_addresses=("someone+synthetic-registration@example.com",),
    )

    assert not match_message(
        candidate,
        login_name="synthetic-registration",
        sender_domains=("editorialmanager",),
        since=datetime(2026, 12, 1, 15, 0),
    )


def test_extract_prefers_verification_link_and_rejects_unsubscribe():
    candidate = replace(
        message(),
        body_text=(
            "Unsubscribe https://www.editorialmanager.com/unsubscribe?x=1\n"
            "Verify https://www.editorialmanager.com/verify?code=1"
        ),
    )

    artifact = extract_verification(
        candidate,
        trust_domains=("editorialmanager.com",),
    )

    assert artifact == VerificationArtifact(
        "LINK", "https://www.editorialmanager.com/verify?code=1"
    )


def test_extract_reads_html_href_links():
    candidate = replace(
        message(),
        body_text="Activate your account",
        body_html=(
            '<a href="https://www.editorialmanager.com/activate?token=1">'
            "Activate</a>"
        ),
    )

    artifact = extract_verification(
        candidate,
        trust_domains=("editorialmanager.com",),
    )

    assert artifact == VerificationArtifact(
        "LINK", "https://www.editorialmanager.com/activate?token=1"
    )


def test_code_fingerprint_uses_task_secret_and_is_not_plain_sha256():
    first = code_fingerprint("classified-secret", "123456")
    second = code_fingerprint("other-secret", "123456")

    assert len(first) == 64
    assert first != second
    assert first != hashlib.sha256(b"123456").hexdigest()


class SegmentedBrowser(FakeBrowser):
    def __init__(self):
        super().__init__()
        self.otp_digits = []

    def observe_structured(self):
        return type(
            "Observation",
            (),
            {
                "controls": [
                    type(
                        "Control",
                        (),
                        {
                            "label": "Verification code",
                            "input_type": "text",
                            "maxlength": 1,
                            "autocomplete": "",
                            "frame_path": "",
                        },
                    )()
                    for _ in range(6)
                ]
            },
        )()

    def fill_otp(self, labels, code, frame_path=""):
        self.otp_digits = list(code)


def test_verifier_skips_processed_messages():
    clock = FakeClock()
    imap = FakeImap([message()])
    browser = FakeBrowser()
    service = EmailVerificationService(
        imap_client=imap,
        credential_store=FakeStore(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )
    data_with_checkpoint = replace(
        data(),
        checkpoint={
            "schema_version": 1,
            "phase": "SUBMITTED",
            "submitted_at": "2026-12-01T15:58:00+00:00",
            "processed_message_hashes": ["hash-1"],
        },
    )

    outcome = service.verify(
        data=data_with_checkpoint,
        browser=browser,
        checkpoint=lambda value: None,
        timeout_seconds=2,
    )

    assert outcome == "EMAIL_TIMEOUT"
    assert browser.filled is None


def test_verifier_skips_used_code_fingerprints():
    clock = FakeClock()
    imap = FakeImap([message(body="Your verification code is 123456")])
    browser = FakeBrowser()
    service = EmailVerificationService(
        imap_client=imap,
        credential_store=FakeStore(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )
    data_with_checkpoint = replace(
        data(),
        checkpoint={
            "schema_version": 1,
            "phase": "SUBMITTED",
            "submitted_at": "2026-12-01T15:58:00+00:00",
            "used_code_hashes": [
                code_fingerprint("classified-secret", "123456")
            ],
        },
    )

    outcome = service.verify(
        data=data_with_checkpoint,
        browser=browser,
        checkpoint=lambda value: None,
        timeout_seconds=2,
    )

    assert outcome == "EMAIL_TIMEOUT"
    assert browser.filled is None


def test_verifier_returns_ambiguous_when_otp_inputs_cannot_be_filled():
    class AmbiguousBrowser(SegmentedBrowser):
        def observe_structured(self):
            return type(
                "Observation",
                (),
                {
                    "controls": [
                        type(
                            "Control",
                            (),
                            {
                                "label": "Verification code",
                                "input_type": "text",
                                "maxlength": None,
                                "autocomplete": "",
                                "frame_path": "",
                            },
                        )()
                        for _ in range(2)
                    ]
                },
            )()

    clock = FakeClock()
    imap = FakeImap([message(body="Your verification code is 123456")])
    service = EmailVerificationService(
        imap_client=imap,
        credential_store=FakeStore(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )

    outcome = service.verify(
        data=data(),
        browser=AmbiguousBrowser(),
        checkpoint=lambda value: None,
        timeout_seconds=10,
    )

    assert outcome == "EMAIL_AMBIGUOUS"


def test_verifier_fills_segmented_code_in_order():
    clock = FakeClock()
    imap = FakeImap([message(body="Your verification code is 123456")])
    browser = SegmentedBrowser()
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
        timeout_seconds=10,
    )

    assert outcome == "VERIFIED"
    assert browser.otp_digits == ["1", "2", "3", "4", "5", "6"]
    assert checkpoints[-1]["used_code_hashes"]
    assert "123456" not in str(checkpoints)
