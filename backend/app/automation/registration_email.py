import email
import hashlib
import imaplib
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from email.header import decode_header
from email.utils import getaddresses, parsedate_to_datetime
from urllib.parse import urlsplit

from app.automation.trust_domains import host_allowed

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
            parts.append(chunk.decode(charset or "utf-8", errors="replace"))
        else:
            parts.append(chunk)
    return "".join(parts)


def _body_parts(message: email.message.Message) -> tuple[str, str]:
    text = ""
    html = ""
    if message.is_multipart():
        for part in message.walk():
            content_type = part.get_content_type()
            if content_type == "text/plain":
                text += part.get_payload(decode=True).decode(
                    part.get_content_charset() or "utf-8", errors="replace"
                )
            elif content_type == "text/html":
                html += part.get_payload(decode=True).decode(
                    part.get_content_charset() or "utf-8", errors="replace"
                )
    else:
        payload = message.get_payload(decode=True) or b""
        text = payload.decode(
            message.get_content_charset() or "utf-8", errors="replace"
        )
    return text, html


def parse_message(raw: bytes) -> MailboxMessage:
    message = email.message_from_bytes(raw)
    subject = _decode_header(message.get("Subject"))
    from_address = getaddresses([message.get("From", "")])[0][1].casefold()
    to_addresses = tuple(
        address.casefold() for _, address in getaddresses(message.get_all("To", []))
    )
    body_text, body_html = _body_parts(message)
    received_at = parsedate_to_datetime(message.get("Date"))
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
                messages.append(parse_message(payload[0][1]))
            return messages
        finally:
            client.logout()
