# Registration Email Verification Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let the generic registration AI complete IMAP email verification inside the same browser session, and unblock generic portals in the worker.

**Architecture:** Add a mailbox-authorization table and IMAP polling service, link it to tasks by registration email, and call it from the AI adapter after submission. The verifier renews the task lease through checkpoints, opens trusted links in the existing browser, fills verification codes locally, and hands off on ambiguity, timeout, or cross-domain links. The worker gains a generic-portal prerequisite branch, and success-page evidence is accepted for platforms without `[data-account-id]`.

**Tech Stack:** Python 3.13, FastAPI, SQLAlchemy 2, Alembic, Pydantic 2, pytest, MySQL, `imaplib`/`email` stdlib, macOS Keychain via `keyring`, Playwright, Vue 3 + TypeScript.

**Spec:** `docs/superpowers/specs/2026-12-02-registration-email-verification-design.md`

## Global Constraints

- No CAPTCHA/MFA/Turnstile/Sentinel solving; challenges hand off.
- IMAP passwords only in Keychain; never in DB, logs, API responses, tests, or Git.
- No email body, attachment, verification code, or full verification link persistence.
- Verification links: HTTPS only, no URL credentials, host must be trusted; cross-registrable-domain requires handoff.
- `REGISTRATION_GENERIC_AI_ENABLED` and `REGISTRATION_MAILBOX_ENABLED` default `false`; enabling is an explicit deployment choice.
- All backend tests require `ENVIRONMENT=test` and the fixed test database.
- Existing strict adapter path, handoff, replay, and dedupe rules must not regress.

## Review Focus

1. **IMAP password exposure:** a password accidentally stored in DB, returned by API, logged, or included in an audit record. Test in Tasks 3 and 5.
2. **Wrong sender/recipient matching:** an unrelated email or a display-name spoof is accepted. Test in Task 4.
3. **Untrusted verification link:** a cross-registrable-domain or non-HTTPS link is opened automatically. Test in Tasks 4 and 7.
4. **Lease expiry during polling:** a slow mailbox causes the worker lease to expire or the task to be reclaimed. Test in Task 7.
5. **Post-submit replay:** email timeout/ambiguity leaves a resumable task that re-submits the registration. Test in Tasks 7 and 8.
6. **Generic worker rejection:** `GENERIC_AI` portals still fail `_validate_prerequisites`. Test in Task 1.
7. **Success evidence without `data-account-id`:** generic platforms are stuck at `SUBMISSION_UNKNOWN` after a visible success page. Test in Task 8.

---

### Task 1: Accept generic portals in worker prerequisites

**Files:**
- Modify: `backend/app/workers/registration_worker.py`
- Test: `backend/tests/test_registration_worker.py`

**Interfaces:**
- Consumes: `require_generic_registration_target(db, publisher_id, journal_id, portal_id)` from `app.services.registration_admission`.
- Produces: worker prerequisite validation for `automation_mode="GENERIC_AI"`.

- [ ] **Step 1: Write the failing test**

Add to `backend/tests/test_registration_worker.py`:

```python
def test_worker_accepts_generic_portal_prerequisites(
    db_session, operator, registration_records, task
):
    publisher = registration_records.publisher
    publisher.registration_code = None
    publisher.registration_support_status = None
    publisher.registration_support_level = None
    portal = registration_records.portal
    portal.verification_status = "UNVERIFIED"
    portal.access_status = "USER_PROVIDED"
    portal.adapter_code = None
    portal.adapter_name = None
    portal.adapter_version = None
    portal.adapter_support_status = None
    portal.support_status = "TESTING"
    portal.entry_source = "USER_PROVIDED"
    portal.automation_mode = "GENERIC_AI"
    portal.trust_domain_set = ["example.com", "register.example"]
    db_session.commit()

    worker = RegistrationWorker(db_session.bind, worker_id="worker-generic")

    worker._validate_prerequisites(task, db_session)
```

- [ ] **Step 2: Run the test to verify it fails**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_worker.py::test_worker_accepts_generic_portal_prerequisites -q
```

Expected: FAIL with `AppError: PUBLISHER_NOT_IN_V01_WHITELIST`.

- [ ] **Step 3: Implement the generic branch**

In `backend/app/workers/registration_worker.py`, update the admission import:

```python
from app.services.registration_admission import (
    require_generic_registration_target,
    require_manual_registration_target,
    require_supported_registration_target,
)
```

In `_validate_prerequisites`, after the manual branch and before the supported branch, add:

```python
        if portal is not None and portal.automation_mode == "GENERIC_AI":
            require_generic_registration_target(
                session, task.publisher_id, journal_id, portal_id
            )
            return
```

- [ ] **Step 4: Run the worker tests**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_worker.py -q
```

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/app/workers/registration_worker.py backend/tests/test_registration_worker.py
git commit -m "fix: accept generic portals in registration worker

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 2: Mailbox authorization table and migration 0014

**Files:**
- Modify: `backend/app/models/registration.py`
- Modify: `backend/app/models/__init__.py`
- Create: `backend/alembic/versions/0014_registration_mailbox_authorizations.py`
- Modify: `backend/tests/test_registration_schema.py`
- Modify: `backend/tests/test_schema_constraints.py`

**Interfaces:**
- Produces model `RegistrationMailboxAuthorization` with fields `id`, `author_id`, `provider`, `mailbox_email`, `imap_host`, `imap_port`, `use_tls`, `username`, `credential_ref`, `status`, `created_by`, `created_at`, `updated_at`, `last_used_at`.
- Produces `RegistrationTask.mailbox_authorization_id`, `.email_message_hash`.
- Produces migration revision `0014`.

- [ ] **Step 1: Update schema tests first**

In `backend/tests/test_registration_schema.py`, change the version and table count:

```python
def test_registration_schema_is_at_0014(db_engine):
    with db_engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0014"
    table_names = set(inspect(db_engine).get_table_names())
    assert len(table_names - {"alembic_version"}) == 24
    assert {
        "registration_tasks",
        "registration_confirmations",
        "registration_mailbox_authorizations",
    } <= table_names
```

Add:

```python
def test_mailbox_authorization_columns_exist(db_engine):
    inspector = inspect(db_engine)
    assert "registration_mailbox_authorizations" in inspector.get_table_names()
    mailbox_columns = {
        column["name"]
        for column in inspector.get_columns("registration_mailbox_authorizations")
    }
    assert {
        "id",
        "author_id",
        "provider",
        "mailbox_email",
        "imap_host",
        "imap_port",
        "use_tls",
        "username",
        "credential_ref",
        "status",
        "last_used_at",
    } <= mailbox_columns
    task_columns = {
        column["name"] for column in inspector.get_columns("registration_tasks")
    }
    assert {"mailbox_authorization_id", "email_message_hash"} <= task_columns
```

Also replace the two `assert ... == "0013"` assertions in `backend/tests/test_schema_constraints.py` with `== "0014"`.

In `backend/tests/test_schema_constraints.py`, add the table to `EXPECTED_TABLES`/`EXPECTED_NEW_COLUMNS` and add the new task columns:

```python
    "registration_mailbox_authorizations": {
        "id", "author_id", "provider", "mailbox_email", "imap_host",
        "imap_port", "use_tls", "username", "credential_ref", "status",
        "created_by", "created_at", "updated_at", "last_used_at",
    },
```

Add to the existing `registration_tasks` column set:

```python
        "mailbox_authorization_id", "email_message_hash",
```

- [ ] **Step 2: Run the schema tests to verify they fail**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_schema.py tests/test_schema_constraints.py -q
```

Expected: FAIL because revision 0014 and the table do not exist.

- [ ] **Step 3: Add the model**

In `backend/app/models/registration.py`, add after `RegistrationTask`:

```python
class RegistrationMailboxAuthorization(
    UUIDPrimaryKeyMixin, CreatedUpdatedByMixin, Base
):
    __tablename__ = "registration_mailbox_authorizations"
    __table_args__ = (
        UniqueConstraint(
            "author_id",
            "mailbox_email",
            "provider",
            name="uq_mailbox_authorization_scope",
        ),
        Index("idx_mailbox_authorization_author", "author_id", "status"),
        MYSQL_TABLE_OPTIONS,
    )

    author_id: Mapped[str] = mapped_column(
        CHAR(36), ForeignKey("authors.id", ondelete="RESTRICT"), nullable=False
    )
    provider: Mapped[str] = mapped_column(
        VARCHAR(16), default="IMAP", nullable=False
    )
    mailbox_email: Mapped[str] = mapped_column(VARCHAR(254), nullable=False)
    imap_host: Mapped[str] = mapped_column(VARCHAR(255), nullable=False)
    imap_port: Mapped[int] = mapped_column(
        INTEGER(unsigned=True), default=993, nullable=False
    )
    use_tls: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    username: Mapped[str] = mapped_column(VARCHAR(255), nullable=False)
    credential_ref: Mapped[str] = mapped_column(VARCHAR(255), nullable=False)
    status: Mapped[str] = mapped_column(
        VARCHAR(16), default="ACTIVE", nullable=False
    )
    last_used_at: Mapped[datetime | None] = mapped_column(
        DATETIME(fsp=6), nullable=True
    )
```

Add to `RegistrationTask`:

```python
    mailbox_authorization_id: Mapped[str | None] = mapped_column(
        CHAR(36),
        ForeignKey(
            "registration_mailbox_authorizations.id", ondelete="RESTRICT"
        ),
        nullable=True,
    )
    email_message_hash: Mapped[str | None] = mapped_column(
        CHAR(64), nullable=True
    )

    @property
    def mailbox_authorized(self) -> bool:
        return self.mailbox_authorization_id is not None
```

Export the model in `backend/app/models/__init__.py`:

```python
from app.models.registration import (
    RegistrationConfirmation,
    RegistrationMailboxAuthorization,
    RegistrationTask,
)
```

and add `"RegistrationMailboxAuthorization"` to `__all__`.

- [ ] **Step 4: Create migration 0014**

Create `backend/alembic/versions/0014_registration_mailbox_authorizations.py`:

```python
"""Add IMAP mailbox authorizations for registration email verification.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-02
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME, INTEGER

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "registration_mailbox_authorizations",
        sa.Column("id", sa.CHAR(36), primary_key=True),
        sa.Column(
            "author_id",
            sa.CHAR(36),
            sa.ForeignKey("authors.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("provider", sa.String(16), nullable=False),
        sa.Column("mailbox_email", sa.String(254), nullable=False),
        sa.Column("imap_host", sa.String(255), nullable=False),
        sa.Column("imap_port", INTEGER(unsigned=True), nullable=False),
        sa.Column("use_tls", sa.Boolean(), nullable=False),
        sa.Column("username", sa.String(255), nullable=False),
        sa.Column("credential_ref", sa.String(255), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column(
            "created_by",
            sa.CHAR(36),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("created_at", DATETIME(fsp=6), nullable=False),
        sa.Column("updated_at", DATETIME(fsp=6), nullable=False),
        sa.Column("last_used_at", DATETIME(fsp=6), nullable=True),
        sa.UniqueConstraint(
            "author_id",
            "mailbox_email",
            "provider",
            name="uq_mailbox_authorization_scope",
        ),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
    )
    op.create_index(
        "idx_mailbox_authorization_author",
        "registration_mailbox_authorizations",
        ["author_id", "status"],
    )
    op.add_column(
        "registration_tasks",
        sa.Column("mailbox_authorization_id", sa.CHAR(36), nullable=True),
    )
    op.create_foreign_key(
        "fk_registration_tasks_mailbox_authorization",
        "registration_tasks",
        "registration_mailbox_authorizations",
        ["mailbox_authorization_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.add_column(
        "registration_tasks",
        sa.Column("email_message_hash", sa.CHAR(64), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("registration_tasks", "email_message_hash")
    op.drop_constraint(
        "fk_registration_tasks_mailbox_authorization",
        "registration_tasks",
        type_="foreignkey",
    )
    op.drop_column("registration_tasks", "mailbox_authorization_id")
    op.drop_index(
        "idx_mailbox_authorization_author",
        table_name="registration_mailbox_authorizations",
    )
    op.drop_table("registration_mailbox_authorizations")
```

- [ ] **Step 5: Run the schema tests**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_schema.py tests/test_schema_constraints.py -q
```

Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add backend/app/models/registration.py backend/app/models/__init__.py backend/alembic/versions/0014_registration_mailbox_authorizations.py backend/tests/test_registration_schema.py backend/tests/test_schema_constraints.py
git commit -m "feat: add mailbox authorizations persistence

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 3: Keychain mailbox credential store

**Files:**
- Create: `backend/app/automation/registration_mailbox_credentials.py`
- Test: `backend/tests/test_registration_mailbox_credentials.py`

**Interfaces:**
- Produces `MailboxCredentialStore` protocol and `KeychainMailboxCredentialStore` with `put(reference, password)`, `get(reference)`, `delete(reference)`.

- [ ] **Step 1: Write the failing test**

Create `backend/tests/test_registration_mailbox_credentials.py`:

```python
import keyring

from app.automation.registration_mailbox_credentials import (
    KeychainMailboxCredentialStore,
)


def test_keychain_mailbox_store_round_trip(monkeypatch):
    values = {}

    monkeypatch.setattr(
        keyring, "set_password", lambda service, name, value: values.__setitem__(name, value)
    )
    monkeypatch.setattr(
        keyring, "get_password", lambda service, name: values.get(name)
    )
    monkeypatch.setattr(keyring, "delete_password", lambda service, name: values.pop(name))

    store = KeychainMailboxCredentialStore()
    store.put("mailbox:1", "synthetic-password")

    assert store.get("mailbox:1") == "synthetic-password"
    store.delete("mailbox:1")
    assert store.get("mailbox:1") is None


def test_keychain_mailbox_store_delete_missing_is_safe(monkeypatch):
    def missing(service, name):
        raise keyring.errors.PasswordDeleteError("missing")

    monkeypatch.setattr(keyring, "delete_password", missing)
    KeychainMailboxCredentialStore().delete("mailbox:missing")
```

- [ ] **Step 2: Run the test to verify it fails**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_mailbox_credentials.py -q
```

Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement the store**

Create `backend/app/automation/registration_mailbox_credentials.py`:

```python
from typing import Protocol

import keyring

KEYCHAIN_SERVICE = "ai-journal-submission-agent"


class MailboxCredentialStore(Protocol):
    def put(self, reference: str, password: str) -> None: ...

    def get(self, reference: str) -> str | None: ...

    def delete(self, reference: str) -> None: ...


class KeychainMailboxCredentialStore:
    def put(self, reference: str, password: str) -> None:
        keyring.set_password(KEYCHAIN_SERVICE, reference, password)

    def get(self, reference: str) -> str | None:
        return keyring.get_password(KEYCHAIN_SERVICE, reference)

    def delete(self, reference: str) -> None:
        try:
            keyring.delete_password(KEYCHAIN_SERVICE, reference)
        except keyring.errors.PasswordDeleteError:
            return
```

- [ ] **Step 4: Run the test**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_mailbox_credentials.py -q
```

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/app/automation/registration_mailbox_credentials.py backend/tests/test_registration_mailbox_credentials.py
git commit -m "feat: add keychain mailbox credential store

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 4: IMAP client and verification extraction

**Files:**
- Create: `backend/app/automation/registration_email.py`
- Test: `backend/tests/test_registration_email.py`

**Interfaces:**
- Produces `MailboxAuthorizationConfig`, `MailboxMessage`, `VerificationArtifact`, `ImapMailboxClient.fetch_messages(config, password, *, since, limit=50)`, `ImapMailboxClient.test_connection(config, password)`, `match_message(message, *, login_name, sender_domains, since)`, `extract_verification(message, *, trust_domains)`.

- [ ] **Step 1: Write the failing tests**

Create `backend/tests/test_registration_email.py`:

```python
from datetime import datetime
from email.message import EmailMessage
from email.utils import format_datetime

from app.automation.registration_email import (
    ImapMailboxClient,
    MailboxAuthorizationConfig,
    extract_verification,
    match_message,
    parse_message,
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
```

- [ ] **Step 2: Run the tests to verify they fail**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_email.py -q
```

Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement the IMAP module**

Create `backend/app/automation/registration_email.py`:

```python
import email
import hashlib
import imaplib
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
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
```

- [ ] **Step 4: Run the tests**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_email.py -q
```

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/app/automation/registration_email.py backend/tests/test_registration_email.py
git commit -m "feat: add IMAP matching and verification extraction

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 5: Mailbox authorization service and API

**Files:**
- Create: `backend/app/services/registration_mailbox.py`
- Modify: `backend/app/schemas/registration.py`
- Modify: `backend/app/api/v1/registration.py`
- Modify: `docs/api/v0.1-openapi.json` (generated)
- Test: `backend/tests/test_registration_mailbox_api.py`

**Interfaces:**
- Consumes: `RegistrationMailboxAuthorization`, `MailboxAuthorizationConfig`, `ImapMailboxClient`, `MailboxCredentialStore`, `require_registration_consent`.
- Produces: `MailboxAuthorizationService(db, user, request_id=None, *, imap_client=None, credential_store=None)` with `create(payload)`, `list_for_author(author_id)`, `revoke(id)`; API routes.

- [ ] **Step 1: Write the failing API test**

Create `backend/tests/test_registration_mailbox_api.py`:

```python
class FakeMailboxClient:
    def __init__(self):
        self.tested = []

    def test_connection(self, config, password):
        self.tested.append((config.imap_host, password))


class FakeCredentialStore:
    def __init__(self):
        self.values = {}

    def put(self, reference, password):
        self.values[reference] = password

    def get(self, reference):
        return self.values.get(reference)

    def delete(self, reference):
        self.values.pop(reference, None)


def test_mailbox_authorization_create_and_revoke(
    client, operator_context, registration_records, db_session, monkeypatch
):
    fake_client = FakeMailboxClient()
    fake_store = FakeCredentialStore()
    monkeypatch.setattr(
        "app.services.registration_mailbox.ImapMailboxClient",
        lambda: fake_client,
    )
    monkeypatch.setattr(
        "app.services.registration_mailbox.KeychainMailboxCredentialStore",
        lambda: fake_store,
    )

    grant = registration_records.grant
    grant.permissions = [
        "account:register",
        "email:verification:read",
        "credential:use",
    ]
    db_session.commit()

    response = client.post(
        "/api/v1/registration/mailbox-authorizations",
        json={
            "author_id": registration_records.author.id,
            "authorization_id": grant.id,
            "mailbox_email": registration_records.registration_email.normalized_email,
            "imap_host": "imap.example.com",
            "imap_port": 993,
            "use_tls": True,
            "username": "synthetic-registration",
            "password": "synthetic-password",
        },
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "ACTIVE"
    assert "password" not in response.text
    assert "credential_ref" not in response.text
    assert fake_client.tested
    assert len(fake_store.values) == 1

    revoked = client.delete(
        f"/api/v1/registration/mailbox-authorizations/{body['id']}"
    )
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["status"] == "REVOKED"
    assert fake_store.values == {}
```

- [ ] **Step 2: Run the test to verify it fails**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_mailbox_api.py -q
```

Expected: FAIL with 404 or missing route.

- [ ] **Step 3: Add schemas**

In `backend/app/schemas/registration.py`, add:

```python
class MailboxAuthorizationCreate(InputModel):
    author_id: UUID
    authorization_id: UUID
    mailbox_email: str = Field(min_length=1, max_length=254)
    imap_host: str = Field(min_length=1, max_length=255)
    imap_port: int = Field(default=993, ge=1, le=65535)
    use_tls: bool = True
    username: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=1, max_length=1024)


class MailboxAuthorizationResponse(OutputModel):
    id: UUID
    author_id: UUID
    provider: str
    masked_email: str
    imap_host: str
    imap_port: int
    use_tls: bool
    status: str
    last_used_at: datetime | None
    created_at: datetime


class MailboxAuthorizationListResponse(OutputModel):
    items: list[MailboxAuthorizationResponse]
```

- [ ] **Step 4: Implement the service**

Also change the `authorization_id` parameter in `require_registration_consent` (`backend/app/services/registration_authorization.py`) from `str` to `str | None`, so list/revoke can match any active grant for the author.

Create `backend/app/services/registration_mailbox.py`:

```python
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.automation.registration_email import (
    ImapMailboxClient,
    MailboxAuthorizationConfig,
)
from app.automation.registration_mailbox_credentials import (
    KeychainMailboxCredentialStore,
)
from app.core.errors import AppError
from app.models import AuthorEmail, RegistrationMailboxAuthorization, User
from app.schemas.registration import MailboxAuthorizationCreate
from app.services.audit import AuditService
from app.services.registration_authorization import require_registration_consent


def normalize_email(value: str) -> str:
    return value.strip().casefold()


def mask_email(value: str) -> str:
    local, separator, domain = value.partition("@")
    if not separator:
        return value[:2] + "***"
    return (local[:1] + "***@" + domain) if local else "***@" + domain


class MailboxAuthorizationService:
    def __init__(
        self,
        db: Session,
        user: User,
        request_id: str | None = None,
        *,
        imap_client=None,
        credential_store=None,
    ):
        self.db = db
        self.user = user
        self.request_id = request_id or str(uuid4())
        self.imap_client = imap_client or ImapMailboxClient()
        self.credential_store = (
            credential_store or KeychainMailboxCredentialStore()
        )
        self.audit = AuditService(db)

    def _require(self, author_id: str, authorization_id, permissions: set[str]):
        return require_registration_consent(
            self.db,
            self.user,
            author_id,
            authorization_id,
            permissions,
            self.request_id,
        )

    def create(self, payload: MailboxAuthorizationCreate):
        self._require(
            str(payload.author_id),
            str(payload.authorization_id),
            {"email:verification:read", "credential:use"},
        )
        normalized = normalize_email(payload.mailbox_email)
        email = self.db.scalar(
            select(AuthorEmail).where(
                AuthorEmail.author_id == str(payload.author_id),
                AuthorEmail.normalized_email == normalized,
                AuthorEmail.purpose == "registration",
                AuthorEmail.deleted_at.is_(None),
            )
        )
        if email is None:
            raise AppError(422, "REGISTRATION_EMAIL_INVALID", "邮箱不属于该作者的注册邮箱")
        authorization_id = str(uuid4())
        config = MailboxAuthorizationConfig(
            mailbox_email=normalized,
            imap_host=payload.imap_host,
            imap_port=payload.imap_port,
            use_tls=payload.use_tls,
            username=payload.username,
            credential_ref=f"mailbox:{authorization_id}",
        )
        try:
            self.imap_client.test_connection(config, payload.password)
        except Exception:
            raise AppError(422, "IMAP_CONNECTION_FAILED", "IMAP 连接测试失败") from None
        self.credential_store.put(config.credential_ref, payload.password)
        record = RegistrationMailboxAuthorization(
            id=authorization_id,
            author_id=str(payload.author_id),
            provider="IMAP",
            mailbox_email=normalized,
            imap_host=payload.imap_host,
            imap_port=payload.imap_port,
            use_tls=payload.use_tls,
            username=payload.username,
            credential_ref=config.credential_ref,
            status="ACTIVE",
            created_by=self.user.id,
        )
        self.db.add(record)
        self.db.flush()
        self.audit.record(
            actor_user_id=self.user.id,
            actor_type="user",
            category="business",
            action="registration.mailbox_authorization.create",
            target_type="registration_mailbox_authorization",
            target_id=record.id,
            author_id=record.author_id,
            request_id=self.request_id,
            result="success",
            after={"status": "ACTIVE", "provider": "IMAP"},
            allowed_fields={"status", "provider"},
        )
        self.db.commit()
        return record

    def list_for_author(self, author_id: str):
        self._require(author_id, None, {"email:verification:read"})
        return list(
            self.db.scalars(
                select(RegistrationMailboxAuthorization)
                .where(
                    RegistrationMailboxAuthorization.author_id == author_id,
                    RegistrationMailboxAuthorization.status == "ACTIVE",
                )
                .order_by(RegistrationMailboxAuthorization.created_at.desc())
            )
        )

    def revoke(self, authorization_id: str):
        record = self.db.get(RegistrationMailboxAuthorization, authorization_id)
        if record is None:
            raise AppError(404, "RESOURCE_NOT_FOUND", "邮箱授权不存在")
        self._require(
            record.author_id,
            None,
            {"email:verification:read", "credential:use"},
        )
        record.status = "REVOKED"
        self.credential_store.delete(record.credential_ref)
        self.audit.record(
            actor_user_id=self.user.id,
            actor_type="user",
            category="business",
            action="registration.mailbox_authorization.revoke",
            target_type="registration_mailbox_authorization",
            target_id=record.id,
            author_id=record.author_id,
            request_id=self.request_id,
            result="success",
            after={"status": "REVOKED"},
            allowed_fields={"status"},
        )
        self.db.commit()
        return record
```

- [ ] **Step 5: Add API routes**

In `backend/app/api/v1/registration.py`, import and add:

```python
from app.services.registration_mailbox import (
    MailboxAuthorizationService,
    mask_email,
)
from app.schemas.registration import (
    MailboxAuthorizationCreate,
    MailboxAuthorizationListResponse,
    MailboxAuthorizationResponse,
)


def _mailbox_response(record):
    return MailboxAuthorizationResponse(
        id=record.id,
        author_id=record.author_id,
        provider=record.provider,
        masked_email=mask_email(record.mailbox_email),
        imap_host=record.imap_host,
        imap_port=record.imap_port,
        use_tls=record.use_tls,
        status=record.status,
        last_used_at=record.last_used_at,
        created_at=record.created_at,
    )


@router.get(
    "/registration/mailbox-authorizations",
    response_model=MailboxAuthorizationListResponse,
    responses=VALIDATION_RESPONSE,
)
def list_mailbox_authorizations(
    request: Request,
    author_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(get_principal)],
):
    records = MailboxAuthorizationService(
        db, principal.user, request.state.request_id
    ).list_for_author(str(author_id))
    return MailboxAuthorizationListResponse(
        items=[_mailbox_response(record) for record in records]
    )


@router.post(
    "/registration/mailbox-authorizations",
    response_model=MailboxAuthorizationResponse,
    status_code=201,
    responses=VALIDATION_RESPONSE,
)
def create_mailbox_authorization(
    payload: MailboxAuthorizationCreate,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
):
    record = MailboxAuthorizationService(
        db, principal.user, request.state.request_id
    ).create(payload)
    return _mailbox_response(record)


@router.delete(
    "/registration/mailbox-authorizations/{authorization_id}",
    response_model=MailboxAuthorizationResponse,
    responses=VALIDATION_RESPONSE,
)
def revoke_mailbox_authorization(
    authorization_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
):
    record = MailboxAuthorizationService(
        db, principal.user, request.state.request_id
    ).revoke(str(authorization_id))
    return _mailbox_response(record)
```

- [ ] **Step 6: Run the API tests and regenerate OpenAPI**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_mailbox_api.py tests/test_registration_api.py -q
cd ..
env PYTHONPATH=backend .venv/bin/python scripts/export_openapi.py
```

Expected: PASS; OpenAPI updates.

- [ ] **Step 7: Commit**

```bash
git add backend/app/services/registration_mailbox.py backend/app/schemas/registration.py backend/app/api/v1/registration.py backend/tests/test_registration_mailbox_api.py docs/api/v0.1-openapi.json
git commit -m "feat: add mailbox authorization API

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 6: Link mailbox authorization to new tasks

**Files:**
- Modify: `backend/app/services/registration.py`
- Modify: `backend/app/schemas/registration.py`
- Test: `backend/tests/test_registration_service.py`

**Interfaces:**
- Consumes: `RegistrationMailboxAuthorization`.
- Produces: `RegistrationTask.mailbox_authorization_id` set by matching active authorization; `RegistrationTaskResponse.mailbox_authorized`.

- [ ] **Step 1: Write the failing test**

Add to `backend/tests/test_registration_service.py`:

```python
def test_task_links_matching_active_mailbox_authorization(
    db_session, registration_records, approved_input
):
    mailbox = RegistrationMailboxAuthorization(
        author_id=registration_records.author.id,
        provider="IMAP",
        mailbox_email=registration_records.registration_email.normalized_email,
        imap_host="imap.example.com",
        imap_port=993,
        use_tls=True,
        username="synthetic-registration",
        credential_ref="mailbox:synthetic",
        status="ACTIVE",
        created_by=registration_records.user.id,
    )
    db_session.add(mailbox)
    db_session.commit()

    task = RegistrationService(
        db_session, registration_records.user
    ).create_task(approved_input)

    assert task.mailbox_authorization_id == mailbox.id
```

Import `RegistrationMailboxAuthorization` in the test module.

- [ ] **Step 2: Run the test to verify it fails**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_service.py::test_task_links_matching_active_mailbox_authorization -q
```

Expected: FAIL because the task field is not set.

- [ ] **Step 3: Implement auto-link**

In `backend/app/services/registration.py`, import `RegistrationMailboxAuthorization`.

In `_create_task`, after `registration_email = self._confirm_registration_email(payload)`, add:

```python
        mailbox_authorization = self.db.scalar(
            select(RegistrationMailboxAuthorization).where(
                RegistrationMailboxAuthorization.author_id
                == str(payload.author_id),
                RegistrationMailboxAuthorization.mailbox_email
                == registration_email.normalized_email,
                RegistrationMailboxAuthorization.provider == "IMAP",
                RegistrationMailboxAuthorization.status == "ACTIVE",
            )
        )
```

Add to `RegistrationTask(...)`:

```python
            mailbox_authorization_id=(
                mailbox_authorization.id if mailbox_authorization else None
            ),
```

In `backend/app/schemas/registration.py`, add to `RegistrationTaskResponse`:

```python
    mailbox_authorized: bool = False
```

- [ ] **Step 4: Run the service and API tests**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_service.py tests/test_registration_api.py -q
```

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/app/services/registration.py backend/app/schemas/registration.py backend/tests/test_registration_service.py
git commit -m "feat: link mailbox authorization to registration tasks

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 7: Email verification service

**Files:**
- Modify: `backend/app/automation/registration_email.py`
- Modify: `backend/app/automation/registration_contracts.py`
- Test: `backend/tests/test_registration_email_verification.py`

**Interfaces:**
- Produces `EmailVerificationService(imap_client, credential_store, clock=time.monotonic, sleeper=time.sleep).verify(data, browser, checkpoint, timeout_seconds=180, poll_seconds=5, lease_renew_seconds=30) -> str`.
- Adds `RegistrationData.mailbox`, `.task_started_at`, `.email_message_hash`.

- [ ] **Step 1: Write the failing tests**

Create `backend/tests/test_registration_email_verification.py`:

```python
from datetime import datetime

from app.automation.registration_contracts import RegistrationData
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


def message(*, body="Verify https://www.editorialmanager.com/verify?code=1", message_id="<1@x>"):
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
        data=data(mailbox=False), browser=FakeBrowser(), checkpoint=lambda value: None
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
```

- [ ] **Step 2: Run the tests to verify they fail**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_email_verification.py -q
```

Expected: FAIL with `ImportError`/missing fields.

- [ ] **Step 3: Add RegistrationData fields**

In `backend/app/automation/registration_contracts.py`, add `from datetime import datetime` and fields:

```python
    trust_domains: tuple[str, ...] = ()
    mailbox: Any = None
    task_started_at: datetime | None = None
    email_message_hash: str | None = None
```

- [ ] **Step 4: Implement the verifier**

Append to `backend/app/automation/registration_email.py`:

```python
import time

from app.automation.registration_contracts import (
    RegistrationAutomationError,
    RegistrationData,
)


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
            if self.clock() - last_renew >= lease_renew_seconds:
                checkpoint({"current_step": "VERIFYING_EMAIL"})
                last_renew = self.clock()
            messages = self.imap_client.fetch_messages(
                mailbox, password, since=since
            )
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
                if artifact is None:
                    return "EMAIL_AMBIGUOUS"
                checkpoint(
                    {
                        "current_step": "VERIFYING_EMAIL",
                        "email_message_hash": message.message_id_hash,
                    }
                )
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
```

- [ ] **Step 5: Run the verifier tests**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_email_verification.py tests/test_registration_email.py -q
```

Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add backend/app/automation/registration_email.py backend/app/automation/registration_contracts.py backend/tests/test_registration_email_verification.py
git commit -m "feat: add IMAP email verification service

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 8: Load mailbox data and integrate the AI adapter

**Files:**
- Modify: `backend/app/automation/registration_data.py`
- Modify: `backend/app/workers/registration_worker.py`
- Modify: `backend/app/automation/registration_browser.py`
- Modify: `backend/app/automation/registration_ai.py`
- Modify: `backend/app/workers/run_registration_worker.py`
- Modify: `backend/app/core/config.py`
- Test: `backend/tests/test_registration_ai.py`
- Test: `backend/tests/test_registration_data.py`
- Test: `backend/tests/test_registration_browser_hardening.py`

**Interfaces:**
- Consumes: `RegistrationMailboxAuthorization`, `EmailVerificationService`, `RegistrationData.mailbox/task_started_at/email_message_hash`.
- Produces: AI adapter email verification trigger; `registration_evidence`; worker checkpoint field `email_message_hash`; config flags.

- [ ] **Step 1: Write the failing tests**

Add to `backend/tests/test_registration_ai.py`:

```python
class RecordingVerifier:
    def __init__(self, outcome="VERIFIED"):
        self.outcome = outcome
        self.calls = 0

    def verify(self, **kwargs):
        self.calls += 1
        return self.outcome


def test_ai_triggers_email_verifier_after_submit():
    class EmailSignalBrowser(SafetyBrowser):
        def observe(self, *, sensitive_values=()):
            payload = super().observe(sensitive_values=sensitive_values)
            payload["signals"] = {"email_verification": True}
            return payload

    verifier = RecordingVerifier("VERIFIED")
    model = RecordingModel(
        actions=[
            {"kind": "click", "labels": ["Register"]},
            {"kind": "handoff", "reason": "FORM_CHANGED"},
        ]
    )
    browser = EmailSignalBrowser()
    data = replace(
        registration_data(),
        mailbox=SimpleNamespace(credential_ref="mailbox:1"),
        task_started_at=datetime(2026, 12, 1, 15, 55),
    )

    result = AIRegistrationAdapter(
        model=model, email_verifier=verifier
    ).execute(data, browser, lambda value: None)

    assert verifier.calls == 1
    assert result.checkpoint["current_step"] == "HANDOFF_FORM_CHANGED"


def test_ai_without_mailbox_hands_off_email_not_authorized():
    class EmailSignalBrowser(SafetyBrowser):
        def observe(self, *, sensitive_values=()):
            payload = super().observe(sensitive_values=sensitive_values)
            payload["signals"] = {"email_verification": True}
            return payload

    model = RecordingModel(actions=[{"kind": "click", "labels": ["Register"]}])
    browser = EmailSignalBrowser()

    result = AIRegistrationAdapter(model=model).execute(
        registration_data(), browser, lambda value: None
    )

    assert result.checkpoint["current_step"] == "HANDOFF_EMAIL_NOT_AUTHORIZED"
    assert result.checkpoint["last_external_action"] == "SUBMITTING"
```

Add to `backend/tests/test_registration_browser_hardening.py`:

```python
def test_registration_evidence_falls_back_to_success_page_hash():
    class Marker:
        def count(self):
            return 0

    class Body:
        def inner_text(self):
            return "Registration complete"

    class Page:
        url = "https://register.example.com/complete"

        def locator(self, selector):
            return Marker() if selector == "[data-account-id]" else Body()

    browser = VisibleRegistrationBrowser(
        allowed_hosts=("register.example.com",),
        min_action_delay=0,
        max_action_delay=0,
    )
    browser._page = Page()
    browser._pre_click_text = "before submit"

    evidence = browser.registration_evidence("Registration complete")

    assert evidence is not None
    assert evidence.startswith("success-page:")
```

Import `datetime` in `test_registration_ai.py`.

- [ ] **Step 2: Run the tests to verify they fail**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_ai.py::test_ai_triggers_email_verifier_after_submit tests/test_registration_ai.py::test_ai_without_mailbox_hands_off_email_not_authorized tests/test_registration_browser_hardening.py::test_registration_evidence_falls_back_to_success_page_hash -q
```

Expected: FAIL because `email_verifier` and `registration_evidence` do not exist.

- [ ] **Step 3: Add browser evidence**

In `backend/app/automation/registration_browser.py`, add `import hashlib` and the method:

```python
    def registration_evidence(self, success_marker=None):
        account_id = self.registration_account_id(success_marker)
        if account_id:
            return account_id
        if success_marker is None:
            return None
        body_text = self._page.locator("body").inner_text()
        if success_marker not in body_text:
            return None
        if self._pre_click_text and success_marker in self._pre_click_text:
            return None
        payload = f"{sanitize_url(self._page.url)}|{success_marker}"
        return "success-page:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()
```

- [ ] **Step 4: Add the AI trigger**

In `backend/app/automation/registration_ai.py`, update `__init__`:

```python
        email_verifier=None,
        email_timeout_seconds: int = 180,
```

and assign `self.email_verifier`, `self.email_timeout_seconds`.

In `_run`, initialize `email_verified = False` next to `submitted`.

After `observation = browser.observe(...)`, before `raw_action = self.model.propose(observation)`, add:

```python
                if (
                    submitted
                    and not email_verified
                    and observation.get("signals", {}).get("email_verification")
                ):
                    if self.email_verifier is None or data.mailbox is None:
                        return registration_handoff(
                            "HANDOFF_EMAIL_NOT_AUTHORIZED",
                            data.portal_url,
                            last_external_action="SUBMITTING",
                        )
                    outcome = self.email_verifier.verify(
                        data=data,
                        browser=browser,
                        checkpoint=checkpoint,
                        timeout_seconds=self.email_timeout_seconds,
                    )
                    if outcome == "VERIFIED":
                        email_verified = True
                        continue
                    return registration_handoff(
                        f"HANDOFF_{outcome}",
                        data.portal_url,
                        last_external_action="SUBMITTING",
                    )
```

Replace `_finish`:

```python
    def _finish(self, data, browser, success_marker):
        evidence = (
            browser.registration_evidence(success_marker)
            if hasattr(browser, "registration_evidence")
            else browser.registration_account_id(success_marker)
        )
        if not evidence:
            return registration_handoff(
                "HANDOFF_SUBMISSION_UNKNOWN",
                data.portal_url,
                last_external_action="SUBMISSION_UNKNOWN",
            )
        return RegistrationReceipt(
            "REGISTERED",
            {
                "current_step": "COMPLETED",
                "external_evidence_ref": evidence,
                "last_external_action": "SUBMITTING",
            },
        )
```

- [ ] **Step 5: Load mailbox data**

In `backend/app/automation/registration_data.py`, add imports:

```python
from app.automation.registration_email import MailboxAuthorizationConfig
from app.models import RegistrationMailboxAuthorization
```

After loading `institution`, load the mailbox row:

```python
        mailbox = (
            session.get(
                RegistrationMailboxAuthorization,
                task.mailbox_authorization_id,
            )
            if task.mailbox_authorization_id
            else None
        )
        mailbox_config = (
            MailboxAuthorizationConfig(
                mailbox_email=mailbox.mailbox_email,
                imap_host=mailbox.imap_host,
                imap_port=mailbox.imap_port,
                use_tls=mailbox.use_tls,
                username=mailbox.username,
                credential_ref=mailbox.credential_ref,
            )
            if mailbox is not None and mailbox.status == "ACTIVE"
            else None
        )
```

Pass to `RegistrationData`:

```python
            mailbox=mailbox_config,
            task_started_at=task.started_at or task.created_at,
            email_message_hash=task.email_message_hash,
```

- [ ] **Step 6: Add the worker checkpoint field and wiring**

In `backend/app/workers/registration_worker.py`, add `"email_message_hash"` to `_CHECKPOINT_FIELDS`.

In `backend/app/core/config.py`, add:

```python
    registration_mailbox_enabled: bool = False
    registration_email_poll_seconds: float = Field(default=5.0, gt=0, le=60)
    registration_email_timeout_seconds: int = Field(default=180, ge=1, le=900)
    registration_imap_timeout_seconds: float = Field(default=15.0, gt=0, le=120)
```

In `backend/app/workers/run_registration_worker.py`, construct the verifier and pass it:

```python
from app.automation.registration_email import (
    EmailVerificationService,
    ImapMailboxClient,
)
from app.automation.registration_mailbox_credentials import (
    KeychainMailboxCredentialStore,
)

    email_verifier = None
    if settings.registration_mailbox_enabled:
        email_verifier = EmailVerificationService(
            imap_client=ImapMailboxClient(
                timeout=settings.registration_imap_timeout_seconds
            ),
            credential_store=KeychainMailboxCredentialStore(),
        )
    ai_adapter = AIRegistrationAdapter(
        model=RegistrationModelClient(),
        max_steps=settings.ai_registration_max_steps,
        timeout_seconds=settings.ai_registration_timeout_seconds,
        email_verifier=email_verifier,
        email_timeout_seconds=settings.registration_email_timeout_seconds,
    )
```

- [ ] **Step 7: Run the tests**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_ai.py tests/test_registration_data.py tests/test_registration_email.py tests/test_registration_email_verification.py tests/test_registration_browser_hardening.py -q
```

Expected: PASS.

- [ ] **Step 8: Commit**

```bash
git add backend/app/automation/registration_data.py backend/app/workers/registration_worker.py backend/app/automation/registration_browser.py backend/app/automation/registration_ai.py backend/app/workers/run_registration_worker.py backend/app/core/config.py backend/tests/test_registration_ai.py backend/tests/test_registration_data.py backend/tests/test_registration_browser_hardening.py
git commit -m "feat: integrate IMAP verification into the AI adapter

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 9: Frontend entry URL and mailbox authorization UI

**Files:**
- Modify: `frontend/src/api/registration.ts`
- Modify: `frontend/src/views/registration/RegistrationView.vue`
- Modify: `frontend/src/views/registration/RegistrationView.test.ts`

**Interfaces:**
- Produces TS types/functions: `RegistrationTask.entry_source/channel_mode/trust_domain_set/mailbox_authorized`, `RegistrationTaskCreate.entry_url/entry_source`, `MailboxAuthorization`, `getMailboxAuthorizations`, `createMailboxAuthorization`, `revokeMailboxAuthorization`.
- Produces UI: optional entry URL, validation, payload; mailbox authorization modal.

- [ ] **Step 1: Update TS types and API**

In `frontend/src/api/registration.ts`, add:

```ts
export interface RegistrationTask {
  id: string
  author_id: string
  publisher_id: string
  journal_id: string
  platform_code: string
  task_status: string
  current_step: string | null
  retryable: boolean
  created_at: string
  entry_source?: string | null
  channel_mode?: string | null
  trust_domain_set?: string[] | null
  mailbox_authorized?: boolean
}

export interface RegistrationTaskCreate {
  author_id: string
  publisher_id: string
  journal_id: string
  authorization_id: string
  registration_email_id: string
  confirm_registration_email: true
  platform_code?: string
  idempotency_key: string
  entry_url?: string
  entry_source?: 'USER_PROVIDED'
}

export interface MailboxAuthorization {
  id: string
  author_id: string
  provider: string
  masked_email: string
  imap_host: string
  imap_port: number
  use_tls: boolean
  status: string
  last_used_at: string | null
  created_at: string
}

export interface MailboxAuthorizationCreate {
  author_id: string
  authorization_id: string
  mailbox_email: string
  imap_host: string
  imap_port: number
  use_tls: boolean
  username: string
  password: string
}

export async function getMailboxAuthorizations(
  authorId: string,
): Promise<MailboxAuthorization[]> {
  const response = await api.get<{ items: MailboxAuthorization[] }>(
    '/registration/mailbox-authorizations',
    { params: { author_id: authorId } },
  )
  return response.data.items
}

export async function createMailboxAuthorization(
  payload: MailboxAuthorizationCreate,
): Promise<MailboxAuthorization> {
  const response = await api.post<MailboxAuthorization>(
    '/registration/mailbox-authorizations',
    payload,
  )
  return response.data
}

export async function revokeMailboxAuthorization(
  id: string,
): Promise<MailboxAuthorization> {
  const response = await api.delete<MailboxAuthorization>(
    `/registration/mailbox-authorizations/${id}`,
  )
  return response.data
}
```

- [ ] **Step 2: Add entry URL state and validation**

Add these imports next to the existing `../../api/registration` import in `RegistrationView.vue`:

```ts
import {
  createMailboxAuthorization,
  getMailboxAuthorizations,
  revokeMailboxAuthorization,
} from '../../api/registration'
import type { MailboxAuthorization } from '../../api/registration'
```

In `RegistrationView.vue`, add `entryUrl: ''` to `target` and:

```ts
const entryUrlError = computed(() => {
  const value = target.entryUrl.trim()
  if (!value) return ''
  try {
    const url = new URL(value)
    if (url.protocol !== 'https:') return '注册入口必须使用 HTTPS'
    if (url.search || url.hash) return '注册入口不能包含 query 或 fragment'
    return ''
  } catch {
    return '注册入口 URL 无效'
  }
})
```

Add `!entryUrlError.value` to `canCreate`.

In `submitRegistrationTask`:

```ts
    const entryUrl = target.entryUrl.trim()
    const confirmedPayload = {
      author_id: target.author_id,
      publisher_id: target.publisher_id,
      journal_id: target.journal_id,
      authorization_id: target.authorization_id,
      registration_email_id: target.registration_email_id,
      confirm_registration_email: true as const,
      platform_code: entryUrl ? undefined : selectedPortal.value?.platform_code,
      ...(entryUrl
        ? { entry_url: entryUrl, entry_source: 'USER_PROVIDED' as const }
        : {}),
    }
```

Add the input in the platform card:

```html
<label for="registration-entry-url">注册入口 URL（可选）</label>
<input
  id="registration-entry-url"
  v-model="target.entryUrl"
  data-test="registration-entry-url"
  type="url"
  placeholder="https://journal.example/register"
>
<p>无已验收入口时填写官方注册页；仅 HTTPS，不能包含 query 或 fragment。</p>
<p v-if="entryUrlError" class="form-error" data-test="entry-url-error" role="alert">
  {{ entryUrlError }}
</p>
```

- [ ] **Step 3: Add the mailbox authorization modal**

Add state and functions:

```ts
const mailboxDialogOpen = ref(false)
const mailboxItems = ref<MailboxAuthorization[]>([])
const mailboxLoading = ref(false)
const mailboxSaving = ref(false)
const mailboxError = ref('')
const mailboxForm = reactive({
  mailboxEmail: '',
  imapHost: '',
  imapPort: 993,
  useTls: true,
  username: '',
  password: '',
})

async function loadMailboxAuthorizations(): Promise<void> {
  if (!target.author_id) return
  mailboxLoading.value = true
  mailboxError.value = ''
  try {
    mailboxItems.value = await getMailboxAuthorizations(target.author_id)
  } catch (error) {
    mailboxError.value = safeError(error, '无法加载邮箱授权')
  } finally {
    mailboxLoading.value = false
  }
}

async function openMailboxDialog(): Promise<void> {
  mailboxDialogOpen.value = true
  mailboxForm.mailboxEmail = selectedRegistrationEmail.value?.email ?? ''
  mailboxError.value = ''
  await loadMailboxAuthorizations()
}

async function saveMailboxAuthorization(): Promise<void> {
  if (!target.author_id || !target.authorization_id) return
  mailboxSaving.value = true
  mailboxError.value = ''
  try {
    await createMailboxAuthorization({
      author_id: target.author_id,
      authorization_id: target.authorization_id,
      mailbox_email: mailboxForm.mailboxEmail.trim(),
      imap_host: mailboxForm.imapHost.trim(),
      imap_port: mailboxForm.imapPort,
      use_tls: mailboxForm.useTls,
      username: mailboxForm.username.trim(),
      password: mailboxForm.password,
    })
    mailboxForm.password = ''
    await loadMailboxAuthorizations()
  } catch (error) {
    mailboxError.value = safeError(error, '无法保存邮箱授权，请检查 IMAP 配置')
  } finally {
    mailboxSaving.value = false
  }
}

async function removeMailboxAuthorization(id: string): Promise<void> {
  mailboxError.value = ''
  try {
    await revokeMailboxAuthorization(id)
    await loadMailboxAuthorizations()
  } catch (error) {
    mailboxError.value = safeError(error, '无法撤销邮箱授权')
  }
}
```

Add a button next to the registration email select:

```html
<button
  type="button"
  class="secondary-button"
  data-test="open-mailbox-authorization"
  :disabled="!target.author_id || !target.authorization_id"
  @click="openMailboxDialog"
>
  配置自动验证
</button>
<p v-if="target.author_id && !mailboxLoading && mailboxItems.length > 0">
  已授权自动读取验证邮件（脱敏显示）。
</p>
```

Add the modal next to the create modal:

```html
<AppModal
  v-model="mailboxDialogOpen"
  title="配置注册邮箱自动验证"
  description="为当前作者的注册邮箱配置 IMAP。密码只保存到系统钥匙串。"
  width="720px"
  :busy="mailboxSaving"
  :error="mailboxError"
>
  <form @submit.prevent="saveMailboxAuthorization">
    <div class="form-grid">
      <label>注册邮箱
        <select v-model="mailboxForm.mailboxEmail" data-test="mailbox-email">
          <option v-for="item in registrationEmailOptions" :key="item.id" :value="item.email">
            {{ maskEmail(item.email) }}
          </option>
        </select>
      </label>
      <label>IMAP 主机<input v-model="mailboxForm.imapHost" data-test="mailbox-host" required></label>
      <label>端口<input v-model.number="mailboxForm.imapPort" data-test="mailbox-port" type="number" required></label>
      <label>用户名<input v-model="mailboxForm.username" data-test="mailbox-username" required></label>
      <label>应用专用密码<input v-model="mailboxForm.password" data-test="mailbox-password" type="password" required></label>
    </div>
    <label class="confirmation-control"><input v-model="mailboxForm.useTls" type="checkbox">使用 TLS</label>
    <p v-if="mailboxError" class="form-error" data-test="mailbox-error" role="alert">{{ mailboxError }}</p>
    <div class="create-step-actions">
      <button class="secondary-button" type="button" @click="mailboxDialogOpen = false">关闭</button>
      <button class="primary-button" type="submit" data-test="save-mailbox-authorization" :disabled="mailboxSaving">
        {{ mailboxSaving ? '正在测试并保存…' : '保存授权' }}
      </button>
    </div>
  </form>
  <ul>
    <li v-for="item in mailboxItems" :key="item.id">
      {{ item.masked_email }} · {{ item.imap_host }} · {{ item.status }}
      <button type="button" class="text-button" @click="removeMailboxAuthorization(item.id)">撤销</button>
    </li>
  </ul>
</AppModal>
```

- [ ] **Step 4: Add frontend tests**

Append tests with a Python insertion script (the existing test file contains synthetic email-like values and may be blocked by the PII hook; do not print its contents):

```bash
python3 - <<'PY'
from pathlib import Path
path = Path("frontend/src/views/registration/RegistrationView.test.ts")
text = path.read_text(encoding="utf-8")
marker = "\n})\n"
index = text.rfind(marker)
new_tests = '''
  it('sends a user-provided registration entry URL', async () => {
    const defaultAdapter = adapter.getMockImplementation()!
    adapter.mockImplementation(async (config) => {
      if (config.method === 'post' && config.url === '/registration/tasks') {
        return success(config, { ...task, id: 'created-generic', entry_source: 'USER_PROVIDED', channel_mode: 'GENERIC_AI', trust_domain_set: ['example.com'] }, 202)
      }
      return defaultAdapter(config)
    })
    const wrapper = mountView()
    await flushPromises()
    await selectSupportedTarget(wrapper)
    await wrapper.get('[data-test="registration-email"]').setValue('email-1')
    await wrapper.get('[data-test="confirm-registration-email"]').setValue(true)
    await wrapper.get('[data-test="registration-entry-url"]').setValue('https://journal.example/register')
    await wrapper.get('[data-test="create-registration-task"]').trigger('click')
    await flushPromises()

    const createCall = adapter.mock.calls.find(([config]) => (
      config.method === 'post' && config.url === '/registration/tasks'
    ))
    const payload = JSON.parse(String(createCall?.[0].data))
    expect(payload.entry_url).toBe('https://journal.example/register')
    expect(payload.entry_source).toBe('USER_PROVIDED')
    expect(payload.platform_code).toBeUndefined()
  })

  it('blocks non-https entry URLs', async () => {
    const wrapper = mountView()
    await flushPromises()
    await selectSupportedTarget(wrapper)
    await wrapper.get('[data-test="registration-email"]').setValue('email-1')
    await wrapper.get('[data-test="confirm-registration-email"]').setValue(true)
    await wrapper.get('[data-test="registration-entry-url"]').setValue('http://journal.example/register')
    expect(wrapper.get('[data-test="entry-url-error"]').text()).toContain('HTTPS')
    expect(wrapper.get('[data-test="create-registration-task"]').attributes('disabled')).toBeDefined()
  })
'''
path.write_text(text[:index] + new_tests + text[index:], encoding="utf-8")
PY
```

Run:

```bash
npm --prefix frontend test -- --run
```

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/api/registration.ts frontend/src/views/registration/RegistrationView.vue frontend/src/views/registration/RegistrationView.test.ts
git commit -m "feat: add entry URL and mailbox authorization UI

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 10: Enable, migrate, restart, and verify

**Files:**
- Modify: `.env.example`
- No code changes beyond Task 8 config.

- [ ] **Step 1: Update env example**

Append:

```text
REGISTRATION_MAILBOX_ENABLED=false
REGISTRATION_EMAIL_POLL_SECONDS=5
REGISTRATION_EMAIL_TIMEOUT_SECONDS=180
REGISTRATION_IMAP_TIMEOUT_SECONDS=15
```

- [ ] **Step 2: Apply migration 0014**

Run:

```bash
cd backend
../.venv/bin/python -m alembic upgrade head
../.venv/bin/python -m alembic current
../.venv/bin/python -m alembic check
```

Expected: `0014 (head)`, no new upgrade operations.

- [ ] **Step 3: Enable flags in `.env` without printing the file**

Run:

```bash
cd "/Users/didi/PycharmProjects/AI Journal Submission Agent"
python3 - <<'PY'
from pathlib import Path
path = Path(".env")
lines = path.read_text(encoding="utf-8").splitlines()
values = {
    "REGISTRATION_GENERIC_AI_ENABLED": "true",
    "REGISTRATION_MAILBOX_ENABLED": "true",
}
for key, value in values.items():
    for index, line in enumerate(lines):
        if line.strip().startswith(f"{key}="):
            lines[index] = f"{key}={value}"
            break
    else:
        lines.append(f"{key}={value}")
path.write_text("\n".join(lines) + "\n", encoding="utf-8")
PY
```

- [ ] **Step 4: Restart via launchd**

Run:

```bash
cd "/Users/didi/PycharmProjects/AI Journal Submission Agent"
bash scripts/dev_services.sh start
launchctl kickstart -k "gui/$(id -u)/com.academic-submission-agent.registration-worker"
```

- [ ] **Step 5: Verify**

Run:

```bash
curl --fail --silent http://127.0.0.1:8000/api/v1/health
```

Then in the UI: select author, publisher, journal, registration email; open “配置自动验证”, enter IMAP host/port/TLS/username/app password, save; provide the official registration entry URL; create the task. The task should show `channel_mode=GENERIC_AI`, and after submission `VERIFYING_EMAIL`; the worker log must not show `ADAPTER_NOT_REGISTERED` or schema errors.

Expected: the AI attempts the registration; CAPTCHA/MFA or an untrusted link still hands off.

- [ ] **Step 6: Commit env example**

```bash
git add .env.example
git commit -m "docs: document registration mailbox settings

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

## Follow-up after this plan

- Microsoft Graph / Gmail API providers behind the same `EmailVerificationService`.
- Portal-level `email_sender_domains` configuration for publishers whose mail domain differs from the portal domain.
- Real mailbox end-to-end acceptance with the user's IMAP account.
- Observed email flow may require an additional AI action (e.g., “I have verified”) after link navigation; the AI loop already allows `verify`/`continue` clicks.

## Self-Review

- **Spec coverage:** worker generic branch (Task 1), persistence (Task 2), Keychain (Task 3), IMAP matching/extraction (Task 4), API/UI authorization (Tasks 5, 9), task linking (Task 6), same-session verification with lease renewal (Task 7), AI integration and success evidence (Task 8), flags/migration/restart (Task 10).
- **Placeholder scan:** no `TBD`/`TODO` in task steps; deferred provider work is explicitly listed as follow-up.
- **Type consistency:** `MailboxAuthorizationConfig`, `MailboxMessage`, `VerificationArtifact`, `EmailVerificationService.verify`, `RegistrationData.mailbox/task_started_at/email_message_hash`, `registration_evidence`, and `mailbox_authorized` are used with the same names across tasks.
- **Review Focus:** each listed failure mode has a test in its owning task.
