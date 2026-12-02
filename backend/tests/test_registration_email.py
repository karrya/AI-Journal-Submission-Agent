from datetime import datetime
from email.message import EmailMessage
from email.utils import format_datetime

from app.automation.registration_email import (
    ImapMailboxClient,
    MailboxAuthorizationConfig,
    extract_verification,
    match_message,
    parse_message,
    parse_message_safely,
)


def build_message(
    *,
    to="synthetic-registration",
    from_address="no-reply@editorialmanager",
    subject="Verify your registration",
    body="Please verify https://www.editorialmanager.com/verify?code=abc",
    date=None,
):
    message = EmailMessage()
    message["From"] = from_address
    message["To"] = to
    message["Subject"] = subject
    message["Message-ID"] = "<synthetic-message@editorialmanager>"
    message["Date"] = format_datetime(date or datetime(2026, 12, 1, 16, 0, 0))
    message.set_content(body)
    return message


def test_match_message_requires_recipient_sender_and_time():
    parsed = parse_message(build_message().as_bytes())
    since = datetime(2026, 12, 1, 15, 55, 0)

    assert match_message(
        parsed,
        login_name="synthetic-registration",
        sender_domains=("editorialmanager",),
        since=since,
    )
    assert not match_message(
        parsed,
        login_name="other-registration",
        sender_domains=("editorialmanager",),
        since=since,
    )
    assert not match_message(
        parsed,
        login_name="synthetic-registration",
        sender_domains=("elsevier",),
        since=since,
    )
    assert not match_message(
        parsed,
        login_name="synthetic-registration",
        sender_domains=("editorialmanager",),
        since=datetime(2026, 12, 1, 16, 1, 0),
    )


def test_extract_verification_prefers_trusted_link():
    parsed = parse_message(build_message().as_bytes())
    artifact = extract_verification(
        parsed, trust_domains=("editorialmanager.com",)
    )
    assert artifact is not None
    assert artifact.kind == "LINK"
    assert artifact.value.startswith("https://www.editorialmanager.com/")


def test_extract_verification_rejects_untrusted_link():
    parsed = parse_message(
        build_message(body="Verify at https://evil.example.net/verify").as_bytes()
    )
    assert extract_verification(
        parsed, trust_domains=("editorialmanager.com",)
    ) is None


def test_extract_verification_returns_unique_code():
    parsed = parse_message(
        build_message(body="Your verification code is 482913").as_bytes()
    )
    artifact = extract_verification(
        parsed, trust_domains=("editorialmanager.com",)
    )
    assert artifact is not None
    assert artifact.kind == "CODE"
    assert artifact.value == "482913"


def test_imap_client_uses_read_only_login(monkeypatch):
    calls = []

    class FakeImap:
        def __init__(self, host, port, timeout):
            calls.append(("connect", host, port, timeout))

        def login(self, username, password):
            calls.append(("login", username))

        def select(self, mailbox, readonly=False):
            calls.append(("select", mailbox, readonly))

        def logout(self):
            calls.append(("logout",))

    monkeypatch.setattr(
        "app.automation.registration_email.imaplib.IMAP4_SSL", FakeImap
    )
    config = MailboxAuthorizationConfig(
        mailbox_email="synthetic-registration",
        imap_host="imap.example.com",
        imap_port=993,
        use_tls=True,
        username="synthetic-registration",
        credential_ref="mailbox:1",
    )

    ImapMailboxClient().test_connection(config, "synthetic-password")

    assert ("select", "INBOX", True) in calls
    assert ("logout",) in calls


def test_parse_message_safely_skips_missing_date():
    message = build_message()
    del message["Date"]

    assert parse_message_safely(message.as_bytes()) is None


def test_extract_verification_rejects_non_https_link():
    parsed = parse_message(
        build_message(body="Verify at http://www.editorialmanager.com/verify").as_bytes()
    )

    assert extract_verification(
        parsed, trust_domains=("editorialmanager.com",)
    ) is None


def test_match_message_rejects_display_name_spoof():
    parsed = parse_message(
        build_message(
            from_address='"trusted@editorialmanager" <evil@example.net>'
        ).as_bytes()
    )

    assert not match_message(
        parsed,
        login_name="synthetic-registration",
        sender_domains=("editorialmanager",),
        since=datetime(2026, 12, 1, 15, 55, 0),
    )
