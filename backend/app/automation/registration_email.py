import email
import hashlib
import imaplib
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.header import decode_header
from email.utils import getaddresses, parsedate_to_datetime
from urllib.parse import urlsplit

from app.automation.registration_contracts import (
    RegistrationAutomationError,
    RegistrationData,
)
from app.automation.trust_domains import host_allowed
from app.core.errors import AppError

_VERIFICATION_KEYWORDS = (
    "verify", "verification", "confirm", "activate", "registration", "验证", "激活"
)
_VERIFICATION_URL_TOKENS = ("verify", "confirm", "activate", "registration", "validate")
_URL_PATTERN = re.compile(r"https?://[^\s\"'<>]+")
_CODE_PATTERN = re.compile(r"\b\d{4,8}\b")


@dataclass(frozen=True)
class MailboxAuthorizationConfig:
    mailbox_email: str
    imap_host: str
    imap_port: int
    use_tls: bool
    username: str
    credential_ref: str


@dataclass(frozen=True)
class MailboxMessage:
    message_id: str
    message_id_hash: str
    from_address: str
    to_addresses: tuple[str, ...]
    subject: str
    body_text: str
    body_html: str
    received_at: datetime


@dataclass(frozen=True)
class VerificationArtifact:
    kind: str
    value: str


def _decode_header(value: str | None) -> str:
    if not value:
        return ""
    parts = []
    for chunk, charset in decode_header(value):
        if isinstance(chunk, bytes):
            try:
                parts.append(chunk.decode(charset or "utf-8", errors="replace"))
            except LookupError:
                parts.append(chunk.decode("utf-8", errors="replace"))
        else:
            parts.append(chunk)
    return "".join(parts)


def _payload_bytes(part: email.message.Message) -> bytes:
    payload = part.get_payload(decode=True)
    return payload if isinstance(payload, bytes) else b""


def _decode_payload(part: email.message.Message) -> str:
    payload = _payload_bytes(part)
    charset = part.get_content_charset() or "utf-8"
    try:
        return payload.decode(charset, errors="replace")
    except LookupError:
        return payload.decode("utf-8", errors="replace")


def _body_parts(message: email.message.Message) -> tuple[str, str]:
    text = ""
    html = ""
    if message.is_multipart():
        for part in message.walk():
            content_type = part.get_content_type()
            if content_type == "text/plain":
                text += _decode_payload(part)
            elif content_type == "text/html":
                html += _decode_payload(part)
    else:
        text = _decode_payload(message)
    return text, html


def parse_message(raw: bytes) -> MailboxMessage:
    message = email.message_from_bytes(raw)
    subject = _decode_header(message.get("Subject"))
    from_address = getaddresses([message.get("From", "")])[0][1].casefold()
    to_addresses = tuple(
        address.casefold() for _, address in getaddresses(message.get_all("To", []))
    )
    body_text, body_html = _body_parts(message)
    date_header = message.get("Date")
    if not date_header:
        raise ValueError("missing Date header")
    try:
        received_at = parsedate_to_datetime(date_header)
    except (TypeError, ValueError):
        raise ValueError("invalid Date header") from None
    if received_at is None:
        raise ValueError("invalid Date header")
    if received_at.tzinfo is not None:
        received_at = received_at.astimezone(timezone.utc).replace(tzinfo=None)
    message_id = message.get("Message-ID") or (
        f"{from_address}|{subject}|{received_at.isoformat()}"
    )
    return MailboxMessage(
        message_id=message_id,
        message_id_hash=hashlib.sha256(message_id.encode("utf-8")).hexdigest(),
        from_address=from_address,
        to_addresses=to_addresses,
        subject=subject,
        body_text=body_text,
        body_html=body_html,
        received_at=received_at,
    )


def parse_message_safely(raw: bytes) -> MailboxMessage | None:
    try:
        return parse_message(raw)
    except (LookupError, TypeError, ValueError):
        return None


def match_message(
    message: MailboxMessage,
    *,
    login_name: str,
    sender_domains: tuple[str, ...],
    since: datetime,
) -> bool:
    normalized_login = login_name.strip().casefold()
    if not any(normalized_login in address for address in message.to_addresses):
        return False
    sender_domain = message.from_address.rpartition("@")[2]
    if not sender_domain or not host_allowed(sender_domain, sender_domains):
        return False
    if message.received_at < since:
        return False
    text = f"{message.subject}\n{message.body_text}\n{message.body_html}".casefold()
    return any(keyword in text for keyword in _VERIFICATION_KEYWORDS)


def extract_verification(
    message: MailboxMessage, *, trust_domains: tuple[str, ...]
) -> VerificationArtifact | None:
    text = f"{message.body_text}\n{message.body_html}"
    candidates = []
    for raw_url in _URL_PATTERN.findall(text):
        url = raw_url.rstrip(".,);]")
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or parsed.username is not None
            or parsed.password is not None
        ):
            continue
        host = (parsed.hostname or "").casefold().rstrip(".")
        if not host_allowed(host, trust_domains):
            continue
        candidates.append(url)
    preferred = [
        url for url in candidates
        if any(token in url.casefold() for token in _VERIFICATION_URL_TOKENS)
    ]
    chosen = preferred or candidates
    unique = tuple(dict.fromkeys(chosen))
    if len(unique) == 1:
        return VerificationArtifact("LINK", unique[0])
    if len(unique) > 1:
        return None
    codes = tuple(dict.fromkeys(_CODE_PATTERN.findall(text)))
    if len(codes) == 1:
        return VerificationArtifact("CODE", codes[0])
    return None


class ImapMailboxClient:
    def __init__(self, *, timeout: float = 15.0):
        self.timeout = timeout

    def _connect(self, config: MailboxAuthorizationConfig, password: str):
        client: imaplib.IMAP4
        if config.use_tls:
            client = imaplib.IMAP4_SSL(
                config.imap_host, config.imap_port, timeout=self.timeout
            )
        else:
            client = imaplib.IMAP4(
                config.imap_host, config.imap_port, timeout=self.timeout
            )
        client.login(config.username, password)
        return client

    def test_connection(
        self, config: MailboxAuthorizationConfig, password: str
    ) -> None:
        client = self._connect(config, password)
        try:
            client.select("INBOX", readonly=True)
        finally:
            client.logout()

    def fetch_messages(
        self,
        config: MailboxAuthorizationConfig,
        password: str,
        *,
        since: datetime,
        limit: int = 50,
    ) -> list[MailboxMessage]:
        client = self._connect(config, password)
        try:
            client.select("INBOX", readonly=True)
            typ, data = client.uid(
                "search", None, f'SINCE {since.strftime("%d-%b-%Y")}'
            )
            if typ != "OK" or not data or not data[0]:
                return []
            uids = data[0].split()[-limit:]
            messages = []
            for uid in uids:
                typ, payload = client.uid("fetch", uid, "(RFC822)")
                if typ != "OK" or not payload or not isinstance(payload[0], tuple):
                    continue
                parsed = parse_message_safely(payload[0][1])
                if parsed is not None:
                    messages.append(parsed)
            return messages
        finally:
            client.logout()


class EmailVerificationService:
    def __init__(
        self,
        *,
        imap_client,
        credential_store,
        clock=time.monotonic,
        sleeper=time.sleep,
    ):
        self.imap_client = imap_client
        self.credential_store = credential_store
        self.clock = clock
        self.sleeper = sleeper

    def verify(
        self,
        *,
        data: RegistrationData,
        browser,
        checkpoint,
        timeout_seconds: int = 180,
        poll_seconds: float = 5.0,
        lease_renew_seconds: float = 30.0,
    ) -> str:
        mailbox = data.mailbox
        if mailbox is None or data.task_started_at is None:
            return "EMAIL_NOT_AUTHORIZED"
        password = self.credential_store.get(mailbox.credential_ref)
        if password is None:
            return "EMAIL_NOT_AUTHORIZED"
        since = data.task_started_at - timedelta(minutes=5)
        started = self.clock()
        last_renew = started
        while self.clock() - started < timeout_seconds:
            if (
                data.mailbox_revalidate is not None
                and not data.mailbox_revalidate()
            ):
                return "EMAIL_NOT_AUTHORIZED"
            if self.clock() - last_renew >= lease_renew_seconds:
                try:
                    checkpoint({"current_step": "VERIFYING_EMAIL"})
                except AppError:
                    return "EMAIL_NOT_AUTHORIZED"
                last_renew = self.clock()
            try:
                messages = self.imap_client.fetch_messages(
                    mailbox, password, since=since
                )
            except (imaplib.IMAP4.error, OSError):
                return "EMAIL_CONFIG_ERROR"
            for message in messages:
                if message.message_id_hash == data.email_message_hash:
                    continue
                if not match_message(
                    message,
                    login_name=data.login_name,
                    sender_domains=tuple(data.trust_domains),
                    since=since,
                ):
                    continue
                artifact = extract_verification(
                    message, trust_domains=tuple(data.trust_domains)
                )
                if data.mailbox_on_read is not None:
                    data.mailbox_on_read(
                        message.message_id_hash,
                        message.from_address.rpartition("@")[2],
                        artifact.kind if artifact is not None else "AMBIGUOUS",
                    )
                if artifact is None:
                    return "EMAIL_AMBIGUOUS"
                try:
                    checkpoint(
                        {
                            "current_step": "VERIFYING_EMAIL",
                            "email_message_hash": message.message_id_hash,
                        }
                    )
                except AppError:
                    return "EMAIL_NOT_AUTHORIZED"
                if artifact.kind == "LINK":
                    try:
                        browser.open(artifact.value)
                    except RegistrationAutomationError as exc:
                        if exc.code == "TRUST_EXPANSION_REQUIRED":
                            return "TRUST_EXPANSION_REQUIRED"
                        return "EMAIL_AMBIGUOUS"
                else:
                    return self._fill_code(browser, artifact.value)
                return "VERIFIED"
            self.sleeper(poll_seconds)
        return "EMAIL_TIMEOUT"

    @staticmethod
    def _fill_code(browser, code: str) -> str:
        observation = browser.observe_structured()
        candidates = [
            control
            for control in observation.controls
            if any(
                token in control.label.casefold()
                for token in ("verification code", "code", "otp", "验证码")
            )
            and (control.input_type or "").lower() in {"", "text", "tel", "number"}
        ]
        if len(candidates) != 1:
            return "EMAIL_AMBIGUOUS"
        browser.fill([candidates[0].label], code)
        return "VERIFIED"
