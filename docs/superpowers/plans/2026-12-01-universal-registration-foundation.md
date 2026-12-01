# Universal Registration Foundation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let the registration worker admit and execute non-whitelist journals through a hardened real-Chrome browser and the constrained generic AI adapter, without weakening URL, robots, secret, or handoff boundaries.

**Architecture:** Extend the existing admission → preflight → visible-browser → adapter/AI → checkpoint pipeline. Add a generic admission path keyed by `automation_mode=GENERIC_AI`, derive an explicit trust-domain set from the entry URL, harden the Playwright context, and expand the AI observation/action contracts. No database tables are added in this plan; mailbox verification and deterministic platform adapters are follow-up plans.

**Tech Stack:** Python 3.13, FastAPI, SQLAlchemy 2, Alembic, Pydantic 2, pytest, MySQL, Playwright (system Chrome), curl_cffi, publicsuffix2.

**Spec:** `docs/superpowers/specs/2026-12-01-universal-registration-automation-design.md`

## Global Constraints

- Do not implement, call, or design CAPTCHA, MFA, Turnstile, reCAPTCHA, hCaptcha, or Sentinel solving/bypass. Challenges always hand off.
- `REGISTRATION_RESPECT_ROBOTS` is fixed `true`. A `false` value must reject execution, not skip robots.
- No proxy pools, IP rotation, bulk registration, or ban-evasion mechanisms. A single explicit `REGISTRATION_PROXY_URL` is allowed.
- No HTTP form submission. HTTP is read-only preflight only.
- Do not store passwords, tokens, cookies, verification codes, email bodies, or full verification links in the database, logs, tests, or Git.
- Every registration task still requires a valid author authorization, a confirmed registration email snapshot, and the existing idempotency/dedupe rules.
- Public HTTPS only, standard port 443, no URL credentials, public IP, DNS pinning, and per-hop redirect validation remain enforced.
- All backend tests require `ENVIRONMENT=test` and the fixed test database.
- New feature flags default off; `REGISTRATION_GENERIC_AI_ENABLED=false` must leave existing behavior unchanged.

## Review Focus

1. **User-provided entry URL on a different registrable domain than the journal official site:** the derived trust set must include the provided host explicitly, the creation must be audited, and the AI must not navigate outside it. Tested in Tasks 8 and 9.
2. **Dangerous label containing a safe word (e.g. "Delete draft and continue"):** intent validation must reject dangerous actions by denylist, not rely only on an allowlist of labels. Tested in Task 5.
3. **Sensitive values appearing in labels, errors, headings, or URLs:** observation and redaction must never leak email, name, phone, ORCID, or secret values. Tested in Task 6.
4. **Cross-registrable-domain authentication redirect:** it must produce a trust-expansion handoff, never silently continue to a new domain. Tested in Tasks 5 and 8.
5. **robots disallow, non-public IP, or non-443 port:** the task must hand off or reject, never fall back to an unrestricted browser path. Tested in Tasks 8 and 10.

---

### Task 1: Trust-domain utility

**Files:**
- Modify: `backend/requirements.txt`
- Create: `backend/app/automation/trust_domains.py`
- Test: `backend/tests/test_registration_trust_domains.py`

**Interfaces:**
- Produces: `normalize_host(host: str) -> str`, `registrable_domain(host: str) -> str`, `derive_trust_domains(*urls: str) -> tuple[str, ...]`, `host_allowed(host: str, trust_domains: tuple[str, ...]) -> bool`.

- [ ] **Step 1: Write the failing test**

```python
from app.automation.trust_domains import (
    derive_trust_domains,
    host_allowed,
    registrable_domain,
)


def test_registrable_domain_handles_multi_part_suffixes():
    assert registrable_domain("register.example.com") == "example.com"
    assert registrable_domain("register.example.co.uk") == "example.co.uk"
    assert registrable_domain("localhost") == "localhost"


def test_derive_trust_domains_keeps_hosts_and_registrable_domains():
    domains = derive_trust_domains(
        "https://register.example.com/start",
        "https://journal.example.co.uk/about",
    )
    assert domains == (
        "example.co.uk",
        "example.com",
        "journal.example.co.uk",
        "register.example.com",
    )


def test_host_allowed_rejects_lookalike_suffix():
    assert host_allowed("auth.example.com", ("example.com",)) is True
    assert host_allowed("example.com.evil.net", ("example.com",)) is False
```

- [ ] **Step 2: Run the test to verify it fails**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_trust_domains.py -q
```

Expected: FAIL with `ModuleNotFoundError: No module named 'app.automation.trust_domains'`.

- [ ] **Step 3: Add the dependency and minimal implementation**

Append to `backend/requirements.txt`:

```text
publicsuffix2==2.20191221
```

Create `backend/app/automation/trust_domains.py`:

```python
from urllib.parse import urlsplit

from publicsuffix2 import get_sld


def normalize_host(host: str) -> str:
    return (host or "").strip().lower().rstrip(".")


def registrable_domain(host: str) -> str:
    normalized = normalize_host(host)
    if not normalized:
        return ""
    return get_sld(normalized) or normalized


def derive_trust_domains(*urls: str) -> tuple[str, ...]:
    domains: set[str] = set()
    for url in urls:
        if not url:
            continue
        parsed = urlsplit(url)
        host = normalize_host(parsed.hostname or "")
        if not host:
            continue
        domains.add(host)
        registrable = registrable_domain(host)
        if registrable:
            domains.add(registrable)
    return tuple(sorted(domains))


def host_allowed(host: str, trust_domains: tuple[str, ...]) -> bool:
    normalized = normalize_host(host)
    if not normalized:
        return False
    allowed = {normalize_host(item) for item in trust_domains}
    return normalized in allowed or registrable_domain(normalized) in allowed
```

- [ ] **Step 4: Install the dependency and run the test**

Run:

```bash
cd backend
../.venv/bin/python -m pip install -r requirements.txt
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_trust_domains.py -q
```

Expected: `3 passed`.

- [ ] **Step 5: Commit**

```bash
git add backend/requirements.txt backend/app/automation/trust_domains.py backend/tests/test_registration_trust_domains.py
git commit -m "feat: add registration trust-domain utility

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 2: Persistence fields and migration 0013

**Files:**
- Modify: `backend/app/models/discovery.py`
- Modify: `backend/app/models/registration.py`
- Create: `backend/alembic/versions/0013_universal_registration_fields.py`
- Modify: `backend/tests/test_registration_schema.py`

**Interfaces:**
- Produces model attributes: `JournalSubmissionPortal.entry_source`, `.automation_mode`, `.trust_domain_set`, `.trust_basis`; `RegistrationTask.entry_source`, `.trust_domain_set`, `.channel_mode`, `.channel_plan`.

- [ ] **Step 1: Update the schema test first**

In `backend/tests/test_registration_schema.py`, rename and update the version assertion:

```python
def test_registration_schema_is_at_0013(db_engine):
    with db_engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0013"
    table_names = set(inspect(db_engine).get_table_names())
    assert len(table_names - {"alembic_version"}) == 23
    assert {"registration_tasks", "registration_confirmations"} <= table_names
```

Add this test:

```python
def test_generic_registration_columns_exist(db_engine):
    inspector = inspect(db_engine)
    portal_columns = {
        column["name"]
        for column in inspector.get_columns("journal_submission_portals")
    }
    assert {
        "entry_source",
        "automation_mode",
        "trust_domain_set",
        "trust_basis",
    } <= portal_columns
    task_columns = {
        column["name"] for column in inspector.get_columns("registration_tasks")
    }
    assert {
        "entry_source",
        "trust_domain_set",
        "channel_mode",
        "channel_plan",
    } <= task_columns
```

- [ ] **Step 2: Run the schema tests to verify they fail**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_schema.py -q
```

Expected: FAIL because the migration is still `0012` and the columns do not exist.

- [ ] **Step 3: Add model fields**

In `backend/app/models/discovery.py`, add to `JournalSubmissionPortal` after `disabled_reason`:

```python
    entry_source: Mapped[str | None] = mapped_column(
        VARCHAR(32), default="DISCOVERED", nullable=True
    )
    automation_mode: Mapped[str | None] = mapped_column(
        VARCHAR(32), default="ADAPTER", nullable=True
    )
    trust_domain_set: Mapped[list | None] = mapped_column(JSON, nullable=True)
    trust_basis: Mapped[str | None] = mapped_column(VARCHAR(64), nullable=True)
```

In `backend/app/models/registration.py`, add `JSON` to the SQLAlchemy imports:

```python
from sqlalchemy import (
    CHAR,
    JSON,
    TEXT,
    VARCHAR,
    Boolean,
    Computed,
    ForeignKey,
    Index,
    UniqueConstraint,
)
```

Add to `RegistrationTask` after `external_evidence_ref`:

```python
    entry_source: Mapped[str | None] = mapped_column(VARCHAR(32), nullable=True)
    trust_domain_set: Mapped[list | None] = mapped_column(JSON, nullable=True)
    channel_mode: Mapped[str | None] = mapped_column(VARCHAR(32), nullable=True)
    channel_plan: Mapped[dict | None] = mapped_column(JSON, nullable=True)
```

- [ ] **Step 4: Create migration 0013**

Create `backend/alembic/versions/0013_universal_registration_fields.py`:

```python
"""Add generic registration automation fields.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-01
"""

import json

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "journal_submission_portals",
        sa.Column("entry_source", sa.String(32), nullable=True),
    )
    op.add_column(
        "journal_submission_portals",
        sa.Column("automation_mode", sa.String(32), nullable=True),
    )
    op.add_column(
        "journal_submission_portals",
        sa.Column("trust_domain_set", sa.JSON(), nullable=True),
    )
    op.add_column(
        "journal_submission_portals",
        sa.Column("trust_basis", sa.String(64), nullable=True),
    )
    op.execute(
        "UPDATE journal_submission_portals SET "
        "entry_source = 'DISCOVERED', "
        "automation_mode = CASE "
        "WHEN access_status = 'MANUAL_REVIEW' THEN 'MANUAL_ONLY' "
        "ELSE 'ADAPTER' END, "
        "trust_basis = 'OFFICIAL_SITE'"
    )

    connection = op.get_bind()
    rows = connection.execute(
        sa.text(
            "SELECT id, normalized_host, adapter_allowed_domains "
            "FROM journal_submission_portals"
        )
    ).mappings()
    for row in rows:
        domains: set[str] = set()
        if row["normalized_host"]:
            domains.add(str(row["normalized_host"]).lower().rstrip("."))
        raw = row["adapter_allowed_domains"]
        if raw:
            values = json.loads(raw) if isinstance(raw, str) else raw
            for domain in values:
                if domain:
                    domains.add(str(domain).lower().rstrip("."))
        connection.execute(
            sa.text(
                "UPDATE journal_submission_portals "
                "SET trust_domain_set = :domains WHERE id = :portal_id"
            ),
            {"domains": json.dumps(sorted(domains)), "portal_id": row["id"]},
        )

    op.add_column(
        "registration_tasks",
        sa.Column("entry_source", sa.String(32), nullable=True),
    )
    op.add_column(
        "registration_tasks",
        sa.Column("trust_domain_set", sa.JSON(), nullable=True),
    )
    op.add_column(
        "registration_tasks",
        sa.Column("channel_mode", sa.String(32), nullable=True),
    )
    op.add_column(
        "registration_tasks",
        sa.Column("channel_plan", sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("registration_tasks", "channel_plan")
    op.drop_column("registration_tasks", "channel_mode")
    op.drop_column("registration_tasks", "trust_domain_set")
    op.drop_column("registration_tasks", "entry_source")
    op.drop_column("journal_submission_portals", "trust_basis")
    op.drop_column("journal_submission_portals", "trust_domain_set")
    op.drop_column("journal_submission_portals", "automation_mode")
    op.drop_column("journal_submission_portals", "entry_source")
```

- [ ] **Step 5: Run the migration and schema tests**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_schema.py -q
```

Expected: PASS, including the new column test and 23 application tables.

- [ ] **Step 6: Commit**

```bash
git add backend/app/models/discovery.py backend/app/models/registration.py backend/alembic/versions/0013_universal_registration_fields.py backend/tests/test_registration_schema.py
git commit -m "feat: add generic registration persistence fields

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 3: Safe configuration flags

**Files:**
- Modify: `backend/app/core/config.py`
- Modify: `.env.example`
- Test: `backend/tests/test_registration_config.py`

**Interfaces:**
- Produces settings: `registration_generic_ai_enabled`, `registration_respect_robots`, `registration_trust_expansion_requires_approval`, `registration_browser_locale`, `registration_browser_timezone`, `registration_proxy_url`.

- [ ] **Step 1: Write the failing test**

Create `backend/tests/test_registration_config.py`:

```python
from app.core.config import Settings


def test_generic_registration_flags_default_safe(monkeypatch):
    for key in (
        "REGISTRATION_GENERIC_AI_ENABLED",
        "REGISTRATION_RESPECT_ROBOTS",
        "REGISTRATION_TRUST_EXPANSION_REQUIRES_APPROVAL",
        "REGISTRATION_BROWSER_LOCALE",
        "REGISTRATION_BROWSER_TIMEZONE",
        "REGISTRATION_PROXY_URL",
    ):
        monkeypatch.delenv(key, raising=False)
    settings = Settings(_env_file=None)
    assert settings.registration_generic_ai_enabled is False
    assert settings.registration_respect_robots is True
    assert settings.registration_trust_expansion_requires_approval is True
    assert settings.registration_browser_locale == "en-US"
    assert settings.registration_browser_timezone is None
    assert settings.registration_proxy_url is None
```

- [ ] **Step 2: Run the test to verify it fails**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_config.py -q
```

Expected: FAIL with `AttributeError`.

- [ ] **Step 3: Add settings**

Add to `Settings` in `backend/app/core/config.py` after the discovery settings:

```python
    registration_generic_ai_enabled: bool = False
    registration_respect_robots: bool = True
    registration_trust_expansion_requires_approval: bool = True
    registration_browser_locale: str = "en-US"
    registration_browser_timezone: str | None = None
    registration_proxy_url: str | None = None
```

Append to `.env.example`:

```text
REGISTRATION_GENERIC_AI_ENABLED=false
REGISTRATION_RESPECT_ROBOTS=true
REGISTRATION_TRUST_EXPANSION_REQUIRES_APPROVAL=true
REGISTRATION_BROWSER_LOCALE=en-US
REGISTRATION_BROWSER_TIMEZONE=
REGISTRATION_PROXY_URL=
```

- [ ] **Step 4: Run the test to verify it passes**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_config.py -q
```

Expected: `1 passed`.

- [ ] **Step 5: Commit**

```bash
git add backend/app/core/config.py .env.example backend/tests/test_registration_config.py
git commit -m "feat: add safe generic registration settings

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 4: Expand the AI action schema

**Files:**
- Modify: `backend/app/automation/registration_actions.py`
- Modify: `backend/tests/test_registration_policy.py`

**Interfaces:**
- Produces: `SelectAction`, `CheckAction`, `WaitAction`; expanded `FillAction.field_key`; optional `ClickAction.intent`; expanded `HandoffAction.reason`.

- [ ] **Step 1: Update the tests first**

In `backend/tests/test_registration_policy.py`, change the unapproved-field test to keep only truly unknown keys:

```python
@pytest.mark.parametrize("field_key", ["arbitrary", "ssn", "credit_card"])
def test_action_schema_rejects_unapproved_field_keys(field_key):
    with pytest.raises(ValidationError):
        RegistrationAction.validate_python(
            {"kind": "fill", "field_key": field_key, "labels": ["Field"]}
        )
```

Add these tests:

```python
def test_fill_action_accepts_generic_field_keys():
    for field_key in (
        "display_name",
        "orcid",
        "confirm_secret",
        "phone_country_code",
        "phone_number",
        "institution_name",
        "department",
        "position_title",
        "city",
        "postal_code",
        "country_code",
        "title",
        "preferred_name",
    ):
        action = RegistrationAction.validate_python(
            {"kind": "fill", "field_key": field_key, "labels": ["Field"]}
        )
        assert isinstance(action, FillAction)
        assert action.field_key == field_key


def test_select_action_requires_an_option():
    action = RegistrationAction.validate_python(
        {
            "kind": "select",
            "field_key": "country_code",
            "option": "United Kingdom",
            "labels": ["Country"],
        }
    )
    assert action.kind == "select"
    assert action.option == "United Kingdom"


def test_check_action_accepts_only_terms_intent():
    action = RegistrationAction.validate_python(
        {"kind": "check", "intent": "accept_terms", "labels": ["I agree"]}
    )
    assert action.kind == "check"
    with pytest.raises(ValidationError):
        RegistrationAction.validate_python(
            {"kind": "check", "intent": "subscribe", "labels": ["Newsletter"]}
        )


def test_wait_action_is_bounded():
    assert RegistrationAction.validate_python(
        {"kind": "wait", "max_seconds": 5}
    ).max_seconds == 5
    with pytest.raises(ValidationError):
        RegistrationAction.validate_python({"kind": "wait", "max_seconds": 0})
    with pytest.raises(ValidationError):
        RegistrationAction.validate_python({"kind": "wait", "max_seconds": 31})


def test_click_intent_is_whitelisted():
    action = RegistrationAction.validate_python(
        {"kind": "click", "intent": "verify", "labels": ["Verify email"]}
    )
    assert action.intent == "verify"
    with pytest.raises(ValidationError):
        RegistrationAction.validate_python(
            {"kind": "click", "intent": "delete_account", "labels": ["Delete"]}
        )
```

Extend the handoff reasons parametrization:

```python
@pytest.mark.parametrize(
    "reason",
    [
        "DATA_INCOMPLETE",
        "FORM_CHANGED",
        "CAPTCHA",
        "MFA",
        "SUBMISSION_UNKNOWN",
        "TERMS_NOT_AUTHORIZED",
        "EMAIL_AMBIGUOUS",
        "TRUST_EXPANSION_REQUIRED",
        "ROBOTS",
    ],
)
def test_handoff_action_accepts_only_known_reasons(reason):
    action = RegistrationAction.validate_python({"kind": "handoff", "reason": reason})
    assert isinstance(action, HandoffAction)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_policy.py -q
```

Expected: FAIL because the new action kinds, field keys, intents, and handoff reasons are not defined.

- [ ] **Step 3: Implement the expanded schema**

Replace `backend/app/automation/registration_actions.py` with:

```python
from typing import Literal

from pydantic import Field, TypeAdapter

from app.schemas.common import InputModel

FieldKey = Literal[
    "given_name",
    "middle_name",
    "family_name",
    "display_name",
    "orcid",
    "login_name",
    "secret",
    "confirm_secret",
    "phone_country_code",
    "phone_number",
    "institution_name",
    "department",
    "position_title",
    "city",
    "postal_code",
    "country_code",
    "title",
    "preferred_name",
]

ClickIntent = Literal[
    "next",
    "continue",
    "back",
    "previous",
    "register",
    "create_account",
    "sign_up",
    "sign_in",
    "verify",
    "resend",
    "accept_terms",
    "finish",
]


class OpenAction(InputModel):
    kind: Literal["open"]
    url: str = Field(max_length=2048)


class FillAction(InputModel):
    kind: Literal["fill"]
    field_key: FieldKey
    labels: tuple[str, ...] = Field(min_length=1, max_length=8)


class SelectAction(InputModel):
    kind: Literal["select"]
    field_key: FieldKey
    option: str = Field(min_length=1, max_length=200)
    labels: tuple[str, ...] = Field(min_length=1, max_length=8)


class CheckAction(InputModel):
    kind: Literal["check"]
    intent: Literal["accept_terms"]
    labels: tuple[str, ...] = Field(min_length=1, max_length=8)


class ClickAction(InputModel):
    kind: Literal["click"]
    intent: ClickIntent | None = None
    labels: tuple[str, ...] = Field(min_length=1, max_length=8)


class WaitAction(InputModel):
    kind: Literal["wait"]
    max_seconds: int = Field(ge=1, le=30)


class FinishAction(InputModel):
    kind: Literal["finish"]
    success_marker: str = Field(min_length=2, max_length=200)


class HandoffAction(InputModel):
    kind: Literal["handoff"]
    reason: Literal[
        "DATA_INCOMPLETE",
        "FORM_CHANGED",
        "CAPTCHA",
        "MFA",
        "SUBMISSION_UNKNOWN",
        "TERMS_NOT_AUTHORIZED",
        "EMAIL_AMBIGUOUS",
        "TRUST_EXPANSION_REQUIRED",
        "ROBOTS",
    ]


_ACTION_ADAPTER: TypeAdapter = TypeAdapter(
    OpenAction
    | FillAction
    | SelectAction
    | CheckAction
    | ClickAction
    | WaitAction
    | FinishAction
    | HandoffAction
)


class _RegistrationActionTypeAdapter:
    @staticmethod
    def model_validate(value):
        return _ACTION_ADAPTER.validate_python(value)

    @staticmethod
    def validate_python(value):
        return _ACTION_ADAPTER.validate_python(value)


RegistrationAction = _RegistrationActionTypeAdapter()
```

- [ ] **Step 4: Run the tests to verify they pass**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_policy.py -q
```

Expected: PASS for the schema tests. Policy tests for new intents may still fail until Task 5.

- [ ] **Step 5: Commit**

```bash
git add backend/app/automation/registration_actions.py backend/tests/test_registration_policy.py
git commit -m "feat: expand registration AI action schema

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 5: Enforce the expanded action policy

**Files:**
- Modify: `backend/app/automation/registration_policy.py`
- Modify: `backend/tests/test_registration_policy.py`

**Interfaces:**
- Consumes: `host_allowed` from Task 1; new action classes from Task 4.
- Produces: `ActionContext.trust_domains`, `ActionContext.terms_authorized`; intent validation; dangerous-label denylist.

- [ ] **Step 1: Add failing policy tests**

Add to `backend/tests/test_registration_policy.py`:

```python
def test_policy_allows_subdomain_of_generic_trust_domain():
    action = OpenAction(kind="open", url="https://auth.example.com/register")
    context = ActionContext(
        allowed_hosts=("register.example.com",),
        filled_keys=frozenset(),
        trust_domains=("example.com",),
    )
    assert RegistrationActionPolicy().validate(action, context) is action


def test_policy_rejects_cross_registrable_domain_even_with_intent():
    action = ClickAction(kind="click", intent="register", labels=("Register",))
    context = ActionContext(
        allowed_hosts=("register.example.com",),
        filled_keys=frozenset(),
        trust_domains=("example.com",),
    )
    assert RegistrationActionPolicy().validate(action, context) is action

    evil = OpenAction(kind="open", url="https://evil.example.net/register")
    with pytest.raises(RegistrationAutomationError) as caught:
        RegistrationActionPolicy().validate(evil, context)
    assert caught.value.code == "PLATFORM_DOMAIN_NOT_ALLOWED"


def test_policy_rejects_dangerous_label_even_with_safe_intent():
    action = ClickAction(
        kind="click", intent="continue", labels=("Delete draft and continue",)
    )
    with pytest.raises(RegistrationAutomationError) as caught:
        RegistrationActionPolicy().validate(action, action_context())
    assert caught.value.code == "AI_ACTION_NOT_ALLOWED"


def test_policy_requires_terms_authorization_for_terms_checkbox():
    check = CheckAction(
        kind="check", intent="accept_terms", labels=("I agree to the terms",)
    )
    with pytest.raises(RegistrationAutomationError) as caught:
        RegistrationActionPolicy().validate(check, action_context())
    assert caught.value.code == "AI_ACTION_NOT_ALLOWED"

    assert (
        RegistrationActionPolicy().validate(
            check, action_context(terms_authorized=True)
        )
        is check
    )


def test_policy_requires_terms_authorization_for_terms_click():
    action = ClickAction(
        kind="click", intent="accept_terms", labels=("Accept and continue",)
    )
    with pytest.raises(RegistrationAutomationError):
        RegistrationActionPolicy().validate(action, action_context())
    assert (
        RegistrationActionPolicy().validate(
            action, action_context(terms_authorized=True)
        )
        is action
    )


def test_policy_accepts_explicit_verify_and_resend_intents():
    for intent, label in (("verify", "Verify email"), ("resend", "Resend email")):
        action = ClickAction(kind="click", intent=intent, labels=(label,))
        assert (
            RegistrationActionPolicy().validate(action, action_context()) is action
        )
```

- [ ] **Step 2: Run the tests to verify they fail**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_policy.py -q
```

Expected: FAIL for the new policy behaviors.

- [ ] **Step 3: Implement the policy changes**

Replace `backend/app/automation/registration_policy.py` with:

```python
from dataclasses import dataclass
from urllib.parse import urlsplit

from app.automation.registration_actions import (
    CheckAction,
    ClickAction,
    OpenAction,
)
from app.automation.registration_contracts import RegistrationAutomationError
from app.automation.trust_domains import host_allowed


@dataclass(frozen=True)
class ActionContext:
    allowed_hosts: tuple[str, ...]
    filled_keys: frozenset[str]
    step_count: int = 0
    recent_actions: tuple[str, ...] = ()
    trust_domains: tuple[str, ...] = ()
    terms_authorized: bool = False


class RegistrationActionPolicy:
    navigation_labels = frozenset(
        {"next", "back", "continue", "previous", "sign in", "verify email", "resend email"}
    )
    registration_labels = frozenset({"register", "create account", "sign up"})
    allowed_intents = frozenset(
        {
            "next",
            "continue",
            "back",
            "previous",
            "register",
            "create_account",
            "sign_up",
            "sign_in",
            "verify",
            "resend",
            "accept_terms",
            "finish",
        }
    )
    dangerous_label_tokens = frozenset(
        {
            "pay",
            "purchase",
            "subscribe",
            "delete",
            "remove account",
            "cancel account",
            "submit manuscript",
            "change password",
            "authorize third party",
        }
    )

    def __init__(self, *, max_steps: int = 12):
        self.max_steps = max_steps

    def validate(self, action, context):
        if context.step_count >= self.max_steps:
            raise RegistrationAutomationError("AI_STEP_LIMIT", "AI 注册步骤超过上限")
        fingerprint = f"{action.kind}:{':'.join(getattr(action, 'labels', ()))}"
        recent = (*context.recent_actions[-2:], fingerprint)
        if len(recent) == 3 and len(set(recent)) == 1:
            raise RegistrationAutomationError("AI_ACTION_LOOP", "AI 注册动作循环")
        if isinstance(action, OpenAction):
            self._validate_https_host(
                action.url, context.trust_domains, context.allowed_hosts
            )
        if isinstance(action, (ClickAction, CheckAction)):
            self._validate_labels(action.labels)
        if isinstance(action, ClickAction):
            self._validate_click(action, context)
        if isinstance(action, CheckAction) and not context.terms_authorized:
            raise RegistrationAutomationError(
                "AI_ACTION_NOT_ALLOWED", "条款同意缺少显式授权"
            )
        return action

    def _validate_https_host(self, url, trust_domains, allowed_hosts):
        try:
            parsed = urlsplit(url)
            host = (parsed.hostname or "").lower().rstrip(".")
            port = parsed.port
            has_credentials = parsed.username is not None or parsed.password is not None
        except ValueError:
            raise RegistrationAutomationError(
                "PLATFORM_DOMAIN_NOT_ALLOWED", "目标入口 URL 或端口不受信任"
            ) from None
        normalized_allowed_hosts = {
            str(allowed_host).lower().rstrip(".") for allowed_host in allowed_hosts
        }
        allowed = (
            host_allowed(host, trust_domains)
            if trust_domains
            else host in normalized_allowed_hosts
        )
        if (
            parsed.scheme.lower() != "https"
            or port not in {None, 443}
            or not host
            or has_credentials
            or not allowed
        ):
            raise RegistrationAutomationError(
                "PLATFORM_DOMAIN_NOT_ALLOWED", "目标域名不在适配器白名单"
            )

    def _validate_labels(self, labels):
        for label in labels:
            normalized_label = " ".join(label.split()).casefold()
            if any(
                token in normalized_label for token in self.dangerous_label_tokens
            ):
                raise RegistrationAutomationError(
                    "AI_ACTION_NOT_ALLOWED", "AI 不能执行付款、删除、投稿或改密动作"
                )

    def _validate_click(self, action, context):
        if action.intent is not None:
            if action.intent not in self.allowed_intents:
                raise RegistrationAutomationError(
                    "AI_ACTION_NOT_ALLOWED", "AI 动作 not allowed"
                )
            if action.intent == "accept_terms" and not context.terms_authorized:
                raise RegistrationAutomationError(
                    "AI_ACTION_NOT_ALLOWED", "条款同意缺少显式授权"
                )
            return
        allowed_labels = self.navigation_labels | self.registration_labels
        for label in action.labels:
            normalized_label = " ".join(label.split()).casefold()
            if normalized_label not in allowed_labels:
                raise RegistrationAutomationError(
                    "AI_ACTION_NOT_ALLOWED", "AI 只能点击导航或注册按钮"
                )
```

- [ ] **Step 4: Run the policy tests**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_policy.py tests/test_registration_ai.py -q
```

Expected: PASS. If `test_registration_ai.py` fails because its fake model omits `intent`, the legacy fallback in `_validate_click` handles it; no test change is expected.

- [ ] **Step 5: Commit**

```bash
git add backend/app/automation/registration_policy.py backend/tests/test_registration_policy.py
git commit -m "feat: enforce expanded registration action policy

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 6: Structured, redacted observation

**Files:**
- Create: `backend/app/automation/registration_observation.py`
- Modify: `backend/app/automation/registration_browser.py`
- Test: `backend/tests/test_registration_observation.py`

**Interfaces:**
- Produces: `ObservedControl`, `ObservedButton`, `ObservationSignals`, `RegistrationObservation`, `sanitize_url`, `detect_signals`; `VisibleRegistrationBrowser.observe_structured()`.
- Preserves: `VisibleRegistrationBrowser.observe()` returning the legacy dict for `AIRegistrationAdapter`.

- [ ] **Step 1: Write the failing test**

Create `backend/tests/test_registration_observation.py`:

```python
from app.automation.registration_browser import VisibleRegistrationBrowser
from app.automation.registration_observation import detect_signals, sanitize_url


class FakeFrame:
    name = ""
    url = "https://register.example.com/start"

    def evaluate(self, script):
        return {
            "controls": [
                {
                    "role": "input",
                    "label": "Email ada@example.com",
                    "input_type": "email",
                    "required": True,
                    "options": [],
                    "disabled": False,
                }
            ],
            "buttons": [
                {"label": "Next", "role": "button", "enabled": True}
            ],
            "errors": ["Ada Lovelace is already registered"],
            "heading": "Create account",
        }


class FakePage:
    url = "https://register.example.com/start?token=abc123#fragment"
    main_frame = FakeFrame()
    frames = [FakeFrame()]

    def title(self):
        return "Register"


def test_observe_structured_redacts_sensitive_values_and_url():
    browser = VisibleRegistrationBrowser(allowed_hosts=("register.example.com",))
    browser._page = FakePage()

    observation = browser.observe_structured(
        sensitive_values=("ada@example.com", "Ada Lovelace")
    )

    assert observation.url == "https://register.example.com/start"
    assert "[REDACTED]" in observation.controls[0].label
    assert "[REDACTED]" in observation.errors[0]
    assert "ada@example.com" not in observation.model_dump_json()
    assert "Ada Lovelace" not in observation.model_dump_json()
    assert observation.buttons[0].label == "Next"


def test_detect_signals_recognizes_challenge_and_email_prompts():
    signals = detect_signals(
        "Please complete the CAPTCHA to continue",
        controls=(),
        buttons=(),
    )
    assert signals.captcha is True

    email_signals = detect_signals(
        "Check your email to verify your registration",
        controls=(),
        buttons=(),
    )
    assert email_signals.email_verification is True


def test_sanitize_url_strips_query_and_fragment():
    assert (
        sanitize_url("https://register.example.com/start?token=abc123#fragment")
        == "https://register.example.com/start"
    )
```

- [ ] **Step 2: Run the test to verify it fails**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_observation.py -q
```

Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Create the observation module**

Create `backend/app/automation/registration_observation.py`:

```python
import re
from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel, Field


class ObservedControl(BaseModel):
    role: str = Field(default="input", max_length=32)
    label: str = Field(default="", max_length=200)
    input_type: str | None = Field(default=None, max_length=32)
    required: bool = False
    options: tuple[str, ...] = ()
    disabled: bool = False
    frame_path: str = Field(default="", max_length=500)


class ObservedButton(BaseModel):
    label: str = Field(default="", max_length=200)
    role: str = Field(default="button", max_length=32)
    enabled: bool = True
    frame_path: str = Field(default="", max_length=500)


class ObservationSignals(BaseModel):
    captcha: bool = False
    mfa: bool = False
    email_verification: bool = False
    consent_required: bool = False


class RegistrationObservation(BaseModel):
    url: str = Field(max_length=2048)
    title: str = Field(default="", max_length=300)
    step_index: int = 0
    heading: str = Field(default="", max_length=500)
    controls: tuple[ObservedControl, ...] = ()
    buttons: tuple[ObservedButton, ...] = ()
    errors: tuple[str, ...] = ()
    signals: ObservationSignals = Field(default_factory=ObservationSignals)


_CAPTCHA_MARKERS = (
    "captcha",
    "recaptcha",
    "hcaptcha",
    "turnstile",
    "verify you are human",
    "are you a robot",
    "人机验证",
)
_MFA_MARKERS = (
    "mfa",
    "2fa",
    "two-factor",
    "multi-factor",
    "one-time code",
    "多因素",
)
_EMAIL_MARKERS = (
    "check your email",
    "verify your email",
    "confirmation email",
    "verification email",
    "查收邮件",
    "验证邮箱",
)
_CONSENT_MARKERS = (
    "i agree",
    "terms of service",
    "privacy policy",
    "同意",
    "条款",
)


def sanitize_url(url: str) -> str:
    parsed = urlsplit(url)
    path = re.sub(r"[0-9a-fA-F]{16,}", "[REDACTED]", parsed.path or "/")
    return urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))


def detect_signals(
    *texts: str,
    controls=(),
    buttons=(),
) -> ObservationSignals:
    text = " ".join(str(item) for item in texts).lower()
    labels = " ".join(
        [control.label for control in controls]
        + [button.label for button in buttons]
    ).lower()
    haystack = f"{text} {labels}"
    return ObservationSignals(
        captcha=any(marker in haystack for marker in _CAPTCHA_MARKERS),
        mfa=any(marker in haystack for marker in _MFA_MARKERS),
        email_verification=any(marker in haystack for marker in _EMAIL_MARKERS),
        consent_required=any(marker in haystack for marker in _CONSENT_MARKERS),
    )
```

- [ ] **Step 4: Add structured observation to the browser**

In `backend/app/automation/registration_browser.py`, replace `_OBSERVE_SCRIPT` with:

```python
_OBSERVE_SCRIPT = """() => {
  const normalize = (value) => (value || '').replace(/\\s+/g, ' ').trim();
  const textOf = (element) => normalize(
    element.innerText || element.value || element.getAttribute('aria-label') || element.name || ''
  );
  const controls = Array.from(document.querySelectorAll('input, select, textarea'))
    .map((element) => {
      const labels = element.labels && element.labels.length
        ? Array.from(element.labels).map((label) => label.innerText).join(' ')
        : (element.getAttribute('aria-label') || element.name || '');
      return {
        role: element.getAttribute('role') || element.tagName.toLowerCase(),
        label: normalize(labels),
        input_type: element.getAttribute('type') || '',
        required: Boolean(element.required),
        options: element.tagName.toLowerCase() === 'select'
          ? Array.from(element.options).map((option) => normalize(option.innerText))
          : [],
        disabled: Boolean(element.disabled),
      };
    });
  const buttons = Array.from(
    document.querySelectorAll('button, input[type=submit], input[type=button], a[role=button]')
  ).map((element) => ({
    label: textOf(element),
    role: element.getAttribute('role') || 'button',
    enabled: !element.disabled,
  }));
  const errors = Array.from(
    document.querySelectorAll('[role=alert], .error, .alert, [aria-live=assertive]')
  ).map((element) => normalize(element.innerText));
  const headings = Array.from(document.querySelectorAll('h1, h2'))
    .map((element) => normalize(element.innerText))
    .filter(Boolean)
    .slice(0, 3);
  return {controls, buttons, errors, heading: headings.join(' ')};
}"""
```

Add this import at the top:

```python
from app.automation.registration_observation import (
    ObservedButton,
    ObservedControl,
    RegistrationObservation,
    detect_signals,
    sanitize_url,
)
```

Add the method before `observe`:

```python
    def observe_structured(self, *, sensitive_values=()):
        if self._page is None:
            raise RegistrationAutomationError(
                "BROWSER_NOT_OPENED", "浏览器尚未打开"
            )
        self._assert_allowed(self._page.url)
        controls = []
        buttons = []
        errors = []
        headings = []
        for frame in self._page.frames:
            frame_path = "" if frame == self._page.main_frame else (frame.name or frame.url)
            try:
                raw = frame.evaluate(_OBSERVE_SCRIPT)
            except Exception:
                continue
            headings.append(str(raw.get("heading", "")))
            controls.extend(
                ObservedControl(
                    role=str(item.get("role", "input")),
                    label=_redact(item.get("label", ""), sensitive_values),
                    input_type=item.get("input_type") or None,
                    required=bool(item.get("required")),
                    options=tuple(
                        _redact(option, sensitive_values)
                        for option in item.get("options", [])
                    )[:50],
                    disabled=bool(item.get("disabled")),
                    frame_path=frame_path[:500],
                )
                for item in raw.get("controls", [])[:50]
            )
            buttons.extend(
                ObservedButton(
                    label=_redact(item.get("label", ""), sensitive_values),
                    role=str(item.get("role", "button")),
                    enabled=bool(item.get("enabled", True)),
                    frame_path=frame_path[:500],
                )
                for item in raw.get("buttons", [])[:50]
            )
            errors.extend(
                _redact(item, sensitive_values) for item in raw.get("errors", [])[:20]
            )
        heading = " ".join(item for item in headings if item)
        return RegistrationObservation(
            url=sanitize_url(self._page.url),
            title=_redact(self._page.title(), sensitive_values)[:300],
            heading=_redact(heading, sensitive_values)[:500],
            controls=tuple(controls),
            buttons=tuple(buttons),
            errors=tuple(errors),
            signals=detect_signals(heading, *errors, controls=controls, buttons=buttons),
        )
```

Replace the body of `observe` with:

```python
    def observe(self, *, sensitive_values=()):
        observation = self.observe_structured(sensitive_values=sensitive_values)
        return {
            "url": observation.url,
            "controls": [
                {"label": item.label, "required": item.required}
                for item in observation.controls[:50]
            ],
            "buttons": [item.label for item in observation.buttons[:50]],
            "errors": list(observation.errors[:20]),
        }
```

- [ ] **Step 5: Run the tests**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_observation.py tests/test_registration_browser_adapter.py tests/test_registration_ai.py -q
```

Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add backend/app/automation/registration_observation.py backend/app/automation/registration_browser.py backend/tests/test_registration_observation.py
git commit -m "feat: add redacted structured browser observation

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 7: Harden the real-Chrome environment

**Files:**
- Modify: `backend/app/automation/registration_browser.py`
- Modify: `backend/tests/test_registration_browser_adapter.py`
- Create: `backend/tests/test_registration_browser_hardening.py`

**Interfaces:**
- Produces constructor parameters: `locale`, `timezone_id`, `min_action_delay`, `max_action_delay`.
- Produces launch args and context options used by all browser registration.

- [ ] **Step 1: Write the failing test**

Create `backend/tests/test_registration_browser_hardening.py`:

```python
from app.automation.registration_browser import VisibleRegistrationBrowser


class FakePage:
    def route(self, pattern, handler):
        pass


class FakeContext:
    def __init__(self):
        self.init_script = ""
        self.options = {}

    def add_init_script(self, script):
        self.init_script = script

    def new_page(self):
        return FakePage()


class FakeBrowser:
    def __init__(self):
        self.context = FakeContext()

    def new_context(self, **kwargs):
        self.context.options = kwargs
        return self.context


class FakeChromium:
    def __init__(self):
        self.launches = []
        self.browser = FakeBrowser()

    def launch(self, **kwargs):
        self.launches.append(kwargs)
        return self.browser


class FakePlaywright:
    def __init__(self):
        self.chromium = FakeChromium()


class FakeManager:
    def __init__(self):
        self.playwright = FakePlaywright()

    def start(self):
        return self.playwright


def test_browser_disables_automation_flags_and_sets_context(monkeypatch):
    manager = FakeManager()
    monkeypatch.setattr(
        "app.automation.registration_browser.sync_playwright",
        lambda: manager,
    )
    browser = VisibleRegistrationBrowser(
        allowed_hosts=("register.example.com",),
        min_action_delay=0,
        max_action_delay=0,
    )
    browser._start()

    launch = manager.playwright.chromium.launches[0]
    assert launch["headless"] is False
    assert launch["channel"] == "chrome"
    assert "--disable-blink-features=AutomationControlled" in launch["args"]
    assert "--no-sandbox" not in launch["args"]
    assert manager.playwright.chromium.browser.context.options["locale"] == "en-US"
    assert manager.playwright.chromium.browser.context.options["viewport"] == {
        "width": 1280,
        "height": 800,
    }
    assert "navigator.webdriver" in manager.playwright.chromium.browser.context.init_script


def test_browser_allows_subdomain_of_generic_trust_domain():
    browser = VisibleRegistrationBrowser(
        allowed_hosts=("register.example.com",),
        trust_domains=("example.com",),
        min_action_delay=0,
        max_action_delay=0,
    )
    browser._assert_allowed("https://auth.example.com/register")
```

- [ ] **Step 2: Run the test to verify it fails**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_browser_hardening.py -q
```

Expected: FAIL because `_start()` uses `new_page()` directly and has no hardening options.

- [ ] **Step 3: Implement hardening**

In `backend/app/automation/registration_browser.py`, add imports:

```python
import random
import time

from app.automation.trust_domains import host_allowed
```

Update the constructor:

```python
    def __init__(
        self,
        *,
        allowed_hosts=(),
        trust_domains=(),
        headless=False,
        url_checker=None,
        locale="en-US",
        timezone_id=None,
        min_action_delay=0.4,
        max_action_delay=1.2,
    ):
        self.allowed_hosts = {host.lower().rstrip(".") for host in allowed_hosts}
        self.trust_domains = tuple(
            host.lower().rstrip(".") for host in trust_domains
        )
        self.headless = headless
        self.url_checker = url_checker
        self.locale = locale
        self.timezone_id = timezone_id
        self.min_action_delay = max(0.0, float(min_action_delay))
        self.max_action_delay = max(self.min_action_delay, float(max_action_delay))
        self.stage = ""
        self._playwright = None
        self._browser = None
        self._context = None
        self._page = None
        self._pre_click_text = ""
```

Update `_assert_allowed` to honor the generic trust set:

```python
    def _assert_allowed(self, url):
        parsed = urlsplit(url)
        host = (parsed.hostname or "").lower().rstrip(".")
        host_ok = (
            host_allowed(host, self.trust_domains)
            if self.trust_domains
            else host in self.allowed_hosts
        )
        if (
            parsed.scheme.lower() != "https"
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port not in {None, 443}
            or not host_ok
        ):
            raise RegistrationAutomationError(
                "PLATFORM_DOMAIN_NOT_ALLOWED", "目标域名不在适配器白名单"
            )
```

Replace `_start()` with:

```python
    def _start(self):
        if self._page is not None:
            return
        self._playwright = sync_playwright().start()
        args = [
            "--disable-blink-features=AutomationControlled",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows",
        ]
        launch_kwargs = {"headless": self.headless, "args": args}
        channel = os.environ.get("PLAYWRIGHT_CHROMIUM_CHANNEL", "chrome")
        try:
            self._browser = self._playwright.chromium.launch(
                channel=channel, **launch_kwargs
            )
        except Exception:
            self._browser = self._playwright.chromium.launch(**launch_kwargs)
        self._context = self._browser.new_context(
            accept_downloads=False,
            ignore_https_errors=False,
            java_script_enabled=True,
            locale=self.locale,
            timezone_id=self.timezone_id,
            viewport={"width": 1280, "height": 800},
            device_scale_factor=1,
        )
        self._context.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
        )
        self._page = self._context.new_page()
        self._page.route("**/*", self._guard_request)
```

Add the pacing helper and call it from `fill` and `click`:

```python
    def _pause(self):
        if self.max_action_delay <= 0:
            return
        time.sleep(random.uniform(self.min_action_delay, self.max_action_delay))
```

Add `self._pause()` as the first statement inside `fill()` and `click()`.

Update `close()`:

```python
    def close(self):
        if self._context is not None:
            self._context.close()
        if self._browser is not None:
            self._browser.close()
        if self._playwright is not None:
            self._playwright.stop()
        self._context = None
        self._browser = None
        self._playwright = None
        self._page = None
```

- [ ] **Step 4: Update the existing launch assertion**

In `backend/tests/test_registration_browser_adapter.py`, replace `test_browser_uses_configured_chrome_channel` with:

```python
def test_browser_uses_configured_chrome_channel(monkeypatch):
    monkeypatch.setenv("PLAYWRIGHT_CHROMIUM_CHANNEL", "chrome")
    launches = []

    class FakeContext:
        def add_init_script(self, script):
            pass

        def new_page(self):
            return FakePage()

    class FakeBrowser:
        def new_context(self, **kwargs):
            return FakeContext()

    class FakePage:
        def route(self, pattern, handler):
            pass

    class FakeChromium:
        def launch(self, **kwargs):
            launches.append(kwargs)
            return FakeBrowser()

    class FakePlaywright:
        chromium = FakeChromium()

    class FakePlaywrightManager:
        def start(self):
            return FakePlaywright()

    monkeypatch.setattr(
        "app.automation.registration_browser.sync_playwright",
        lambda: FakePlaywrightManager(),
    )
    browser = VisibleRegistrationBrowser(
        allowed_hosts=("register.example",),
        min_action_delay=0,
        max_action_delay=0,
    )
    browser._start()

    assert launches[0]["channel"] == "chrome"
    assert launches[0]["headless"] is False
    assert "--disable-blink-features=AutomationControlled" in launches[0]["args"]
```

- [ ] **Step 5: Run the browser tests**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_browser_hardening.py tests/test_registration_browser_adapter.py tests/test_registration_observation.py -q
```

Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add backend/app/automation/registration_browser.py backend/tests/test_registration_browser_adapter.py backend/tests/test_registration_browser_hardening.py
git commit -m "feat: harden registration browser environment

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 8: Generic admission for non-whitelist targets

**Files:**
- Modify: `backend/app/services/registration_admission.py`
- Modify: `backend/tests/test_registration_admission.py`

**Interfaces:**
- Produces: `require_generic_registration_target(db, publisher_id, journal_id, portal_id) -> AdmissionResult`.
- Keeps: `require_supported_registration_target` unchanged.

- [ ] **Step 1: Write the failing tests**

Add to `backend/tests/test_registration_admission.py`:

```python
from app.services.registration_admission import require_generic_registration_target


@pytest.fixture
def generic_portal(db_session, journal):
    record = JournalSubmissionPortal(
        journal_id=journal.id,
        original_url="https://register.example.com/start",
        final_url="https://register.example.com/start",
        redirect_chain=[],
        verification_status="UNVERIFIED",
        access_status="USER_PROVIDED",
        platform_code="UNKNOWN",
        confidence=0.0,
        evidence_summary=[],
        normalized_host="register.example.com",
        adapter_allowed_domains=[],
        support_status="TESTING",
        entry_source="USER_PROVIDED",
        automation_mode="GENERIC_AI",
        trust_domain_set=["example.com", "register.example.com"],
        trust_basis="USER_PROVIDED",
    )
    db_session.add(record)
    db_session.commit()
    return record


def test_generic_target_accepts_non_whitelist_publisher(
    db_session, publisher, journal, generic_portal
):
    result = require_generic_registration_target(
        db_session, publisher.id, journal.id, generic_portal.id
    )
    assert result.publisher is publisher
    assert result.journal is journal
    assert result.portal is generic_portal


def test_generic_target_rejects_manual_only_portal(
    db_session, publisher, journal, generic_portal
):
    generic_portal.automation_mode = "MANUAL_ONLY"
    db_session.commit()
    with pytest.raises(AppError) as caught:
        require_generic_registration_target(
            db_session, publisher.id, journal.id, generic_portal.id
        )
    assert caught.value.code == "GENERIC_AUTOMATION_NOT_ALLOWED"


def test_generic_target_rejects_empty_trust_domains(
    db_session, publisher, journal, generic_portal
):
    generic_portal.trust_domain_set = []
    db_session.commit()
    with pytest.raises(AppError) as caught:
        require_generic_registration_target(
            db_session, publisher.id, journal.id, generic_portal.id
        )
    assert caught.value.code == "PLATFORM_DOMAIN_NOT_ALLOWED"


def test_generic_target_rejects_host_outside_trust_domains(
    db_session, publisher, journal, generic_portal
):
    generic_portal.final_url = "https://outside.example.net/start"
    generic_portal.normalized_host = "outside.example.net"
    db_session.commit()
    with pytest.raises(AppError) as caught:
        require_generic_registration_target(
            db_session, publisher.id, journal.id, generic_portal.id
        )
    assert caught.value.code == "PLATFORM_DOMAIN_NOT_ALLOWED"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_admission.py -q
```

Expected: FAIL with `ImportError`.

- [ ] **Step 3: Implement generic admission**

Add this import at the top of `backend/app/services/registration_admission.py`:

```python
from app.automation.trust_domains import host_allowed
```

Add the function after `require_supported_registration_target`:

```python
def require_generic_registration_target(
    db: Session,
    publisher_id: str,
    journal_id: str,
    portal_id: str,
) -> AdmissionResult:
    publisher = db.get(Publisher, publisher_id)
    if publisher is None or publisher.deleted_at is not None:
        raise AppError(403, "PUBLISHER_NOT_SUPPORTED", "出版社不存在或已删除")
    journal = db.get(Journal, journal_id)
    if journal is None or journal.deleted_at is not None:
        raise AppError(404, "RESOURCE_NOT_FOUND", "期刊不存在")
    if journal.publisher_id != publisher_id:
        raise AppError(409, "JOURNAL_PUBLISHER_MISMATCH", "期刊与出版社归属不一致")
    portal = db.get(JournalSubmissionPortal, portal_id)
    if portal is None or portal.journal_id != journal_id:
        raise AppError(404, "JOURNAL_ENDPOINT_NOT_FOUND", "期刊入口不存在")
    if portal.automation_mode != "GENERIC_AI":
        raise AppError(
            409, "GENERIC_AUTOMATION_NOT_ALLOWED", "该入口未开放通用自动化"
        )
    if portal.support_status not in {"SUPPORTED", "TESTING"}:
        raise AppError(409, "JOURNAL_ENDPOINT_NOT_SUPPORTED", "期刊入口尚未开放")
    if portal.disabled_reason:
        raise AppError(409, "JOURNAL_ENDPOINT_DISABLED", "期刊入口已停用")
    host = _portal_host(portal)
    if (portal.normalized_host or "").lower().rstrip(".") != host:
        raise AppError(403, "PLATFORM_DOMAIN_NOT_ALLOWED", "期刊入口主机名不一致")
    trust_domains = tuple(portal.trust_domain_set or ())
    if not trust_domains or not host_allowed(host, trust_domains):
        raise AppError(403, "PLATFORM_DOMAIN_NOT_ALLOWED", "目标域名不在受信域内")
    return AdmissionResult(publisher=publisher, journal=journal, portal=portal)
```

- [ ] **Step 4: Run the admission tests**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_admission.py -q
```

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/app/services/registration_admission.py backend/tests/test_registration_admission.py
git commit -m "feat: admit generic non-whitelist registration targets

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 9: Task creation for generic and user-provided entries

**Files:**
- Modify: `backend/app/schemas/registration.py`
- Modify: `backend/app/services/registration.py`
- Modify: `backend/tests/test_registration_service.py`
- Modify: `backend/tests/test_registration_api.py`

**Interfaces:**
- Consumes: `require_generic_registration_target` from Task 8; `derive_trust_domains` from Task 1.
- Produces: `RegistrationTaskCreate.entry_url`, `.entry_source`; `RegistrationTaskResponse.entry_source`, `.channel_mode`, `.trust_domain_set`; user-provided portal creation.

- [ ] **Step 1: Write the failing service test**

Add to `backend/tests/test_registration_service.py`:

```python
def test_generic_non_whitelist_portal_creates_task(
    db_session, registration_records, approved_input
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

    task = RegistrationService(
        db_session, registration_records.user
    ).create_task(approved_input)

    assert task.entry_source == "USER_PROVIDED"
    assert task.channel_mode == "GENERIC_AI"
    assert task.trust_domain_set == ["example.com", "register.example"]


def test_user_provided_entry_url_creates_generic_portal(
    db_session, registration_records
):
    payload = RegistrationTaskCreate(
        author_id=registration_records.author.id,
        publisher_id=registration_records.publisher.id,
        journal_id=registration_records.journal.id,
        authorization_id=registration_records.grant.id,
        registration_email_id=registration_records.registration_email.id,
        confirm_registration_email=True,
        entry_url="https://outside.example.net/register",
        entry_source="USER_PROVIDED",
        idempotency_key="idem-user-provided-entry-123",
    )

    task = RegistrationService(
        db_session, registration_records.user
    ).create_task(payload)

    portal = db_session.get(JournalSubmissionPortal, task.portal_id)
    assert portal.entry_source == "USER_PROVIDED"
    assert portal.automation_mode == "GENERIC_AI"
    assert "outside.example.net" in portal.trust_domain_set
    assert task.channel_mode == "GENERIC_AI"


def test_user_provided_entry_url_rejects_non_https(
    db_session, registration_records
):
    payload = RegistrationTaskCreate(
        author_id=registration_records.author.id,
        publisher_id=registration_records.publisher.id,
        journal_id=registration_records.journal.id,
        authorization_id=registration_records.grant.id,
        registration_email_id=registration_records.registration_email.id,
        confirm_registration_email=True,
        entry_url="http://outside.example.net/register",
        entry_source="USER_PROVIDED",
        idempotency_key="idem-user-provided-entry-456",
    )

    with pytest.raises(AppError) as caught:
        RegistrationService(db_session, registration_records.user).create_task(payload)
    assert caught.value.status_code == 422
```

- [ ] **Step 2: Run the service tests to verify they fail**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_service.py -q
```

Expected: FAIL because the schema rejects `entry_url`/`entry_source`.

- [ ] **Step 3: Extend the schema**

In `backend/app/schemas/registration.py`, add `model_validator` to the imports:

```python
from pydantic import Field, model_validator
```

Replace `RegistrationTaskCreate` with:

```python
class RegistrationTaskCreate(InputModel):
    author_id: UUID
    publisher_id: UUID
    journal_id: UUID
    authorization_id: UUID
    registration_email_id: UUID = Field(title="注册邮箱 ID")
    confirm_registration_email: Literal[True] = Field(title="确认使用所选注册邮箱")
    platform_code: str | None = Field(default=None, max_length=64)
    entry_url: str | None = Field(default=None, max_length=2048)
    entry_source: Literal["DISCOVERED", "USER_PROVIDED"] | None = None
    idempotency_key: str = Field(min_length=16, max_length=128)

    @model_validator(mode="after")
    def validate_entry_source(self):
        if self.entry_source == "USER_PROVIDED" and not self.entry_url:
            raise ValueError("USER_PROVIDED 必须提供 entry_url")
        if self.entry_url and self.entry_source not in {None, "USER_PROVIDED"}:
            raise ValueError("entry_url 只能与 USER_PROVIDED 一起使用")
        return self
```

Replace `RegistrationTaskResponse` with:

```python
class RegistrationTaskResponse(OutputModel):
    id: UUID
    author_id: UUID
    publisher_id: UUID
    journal_id: UUID
    platform_code: str
    task_status: str
    current_step: str | None
    retryable: bool
    created_at: datetime
    entry_source: str | None = None
    channel_mode: str | None = None
    trust_domain_set: list[str] | None = None
```

- [ ] **Step 4: Extend the service**

In `backend/app/services/registration.py`, update imports:

```python
from app.automation.trust_domains import derive_trust_domains
from app.services.registration_admission import (
    AdmissionResult,
    require_generic_registration_target,
    require_manual_registration_target,
    require_supported_registration_target,
)
```

Update `_matches_input`:

```python
        expected = {
            "author_id": str(payload.author_id),
            "publisher_id": str(payload.publisher_id),
            "journal_id": str(payload.journal_id),
            "authorization_id": str(payload.authorization_id),
            "registration_email_id": str(payload.registration_email_id),
            "platform_code": payload.platform_code,
            "entry_url": payload.entry_url,
            "entry_source": payload.entry_source,
        }
```

Update `_reuse_existing`:

```python
        if portal.access_status == "MANUAL_REVIEW":
            require_manual_registration_target(
                self.db, task.publisher_id, journal_id, portal_id
            )
            return task
        if portal.automation_mode == "GENERIC_AI":
            require_generic_registration_target(
                self.db, task.publisher_id, journal_id, portal_id
            )
            return task
        require_supported_registration_target(
            self.db,
            task.publisher_id,
            journal_id,
            portal_id,
            task.platform_code,
        )
        return task
```

Replace `_admit_new_target` with:

```python
    def _admit_new_target(
        self, payload: RegistrationTaskCreate
    ) -> AdmissionResult:
        if payload.entry_url:
            return self._user_provided_target(payload)
        portal_ids = list(
            self.db.scalars(
                select(JournalSubmissionPortal.id)
                .where(
                    JournalSubmissionPortal.journal_id == str(payload.journal_id),
                    *(
                        [JournalSubmissionPortal.platform_code == payload.platform_code]
                        if payload.platform_code is not None
                        else []
                    ),
                )
                .order_by(
                    JournalSubmissionPortal.created_at.desc(),
                    JournalSubmissionPortal.id.asc(),
                )
                .with_for_update()
            )
        )
        first_error: AppError | None = None
        for portal_id in portal_ids:
            portal = self.db.get(JournalSubmissionPortal, portal_id)
            if portal is None:
                continue
            try:
                return require_supported_registration_target(
                    self.db,
                    str(payload.publisher_id),
                    str(payload.journal_id),
                    portal_id,
                    payload.platform_code or portal.platform_code,
                )
            except AppError as exc:
                if first_error is None:
                    first_error = exc
        for portal_id in portal_ids:
            portal = self.db.get(JournalSubmissionPortal, portal_id)
            if portal is None or portal.automation_mode != "GENERIC_AI":
                continue
            try:
                return require_generic_registration_target(
                    self.db,
                    str(payload.publisher_id),
                    str(payload.journal_id),
                    portal_id,
                )
            except AppError as exc:
                if first_error is None:
                    first_error = exc
        if payload.platform_code is not None:
            if first_error is not None:
                raise first_error
            raise AppError(404, "JOURNAL_ENDPOINT_NOT_FOUND", "期刊入口不存在")
        return self._manual_target(payload, portal_ids)
```

Add `_user_provided_target` before `_manual_target`:

```python
    def _user_provided_target(
        self, payload: RegistrationTaskCreate
    ) -> AdmissionResult:
        journal = self.db.get(Journal, str(payload.journal_id))
        if journal is None or journal.deleted_at is not None:
            raise AppError(404, "RESOURCE_NOT_FOUND", "期刊不存在")
        url = (payload.entry_url or "").strip()
        try:
            parsed = urlsplit(url)
            host = (parsed.hostname or "").lower().rstrip(".")
            port = parsed.port
        except ValueError:
            raise AppError(422, "VALIDATION_ERROR", "注册入口 URL 无效") from None
        if (
            parsed.scheme.lower() != "https"
            or not host
            or port not in {None, 443}
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise AppError(422, "VALIDATION_ERROR", "注册入口 URL 无效")
        portal = self.db.scalar(
            select(JournalSubmissionPortal)
            .where(
                JournalSubmissionPortal.journal_id == journal.id,
                JournalSubmissionPortal.final_url == url,
            )
            .with_for_update()
        )
        if portal is None:
            trust_domains = derive_trust_domains(
                url, journal.submission_url or ""
            )
            portal = JournalSubmissionPortal(
                id=str(uuid4()),
                journal_id=journal.id,
                original_url=url,
                final_url=url,
                redirect_chain=[],
                verification_status="UNVERIFIED",
                access_status="USER_PROVIDED",
                platform_code="UNKNOWN",
                confidence=0.0,
                evidence_summary=[],
                normalized_host=host,
                adapter_allowed_domains=[],
                support_status="TESTING",
                entry_source="USER_PROVIDED",
                automation_mode="GENERIC_AI",
                trust_domain_set=list(trust_domains),
                trust_basis="USER_PROVIDED",
                created_by=self.user.id,
            )
            self.db.add(portal)
            self.db.flush()
        elif portal.automation_mode != "GENERIC_AI":
            raise AppError(
                409, "GENERIC_AUTOMATION_NOT_ALLOWED", "该入口未开放通用自动化"
            )
        self.audit.record(
            actor_user_id=self.user.id,
            actor_type="user",
            category="business",
            action="registration.portal.user_provided",
            target_type="journal_submission_portal",
            target_id=portal.id,
            author_id=str(payload.author_id),
            request_id=self.request_id,
            result="success",
            after={
                "entry_source": "USER_PROVIDED",
                "trust_domain_set": list(portal.trust_domain_set or []),
            },
            allowed_fields={"entry_source", "trust_domain_set"},
        )
        return require_generic_registration_target(
            self.db, str(payload.publisher_id), journal.id, portal.id
        )
```

Add `entry_source` and `channel_mode` to `_AUDIT_FIELDS`, and include them in the task-creation audit `after` dictionary:

```python
                after={
                    "task_status": task.task_status,
                    "reused": reused,
                    "entry_source": task.entry_source,
                    "channel_mode": task.channel_mode,
                },
```

In `_manual_target`, set the new portal fields when creating the manual portal:

```python
                entry_source="MANUAL",
                automation_mode="MANUAL_ONLY",
                trust_domain_set=[host],
                trust_basis="USER_PROVIDED",
```

Update `_create_task` task construction with the new fields. Compute the mode before constructing the task:

```python
        mode = admission.portal.automation_mode or "ADAPTER"
        channel_mode = (
            "GENERIC_AI"
            if mode == "GENERIC_AI"
            else "MANUAL_ONLY"
            if mode == "MANUAL_ONLY"
            else "ADAPTER"
        )
        task = RegistrationTask(
```

Then add these keyword arguments to the existing `RegistrationTask(...)` call:

```python
            entry_source=(
                admission.portal.entry_source
                or payload.entry_source
                or "DISCOVERED"
            ),
            trust_domain_set=list(admission.portal.trust_domain_set or []),
            channel_mode=channel_mode,
            channel_plan={
                "mode": channel_mode,
                "entry_source": admission.portal.entry_source,
                "preflight": None,
            },
```

- [ ] **Step 5: Run the service tests**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_service.py tests/test_registration_api.py -q
```

Expected: PASS for the new tests. If an existing test asserts exact task fields, update it to include the new response fields.

- [ ] **Step 6: Add the API test**

Add to `backend/tests/test_registration_api.py` a test using the existing authenticated-client fixtures:

```python
def test_create_task_with_user_provided_entry_url(
    client, operator_context, registration_records
):
    response = client.post(
        "/api/v1/registration/tasks",
        json={
            "author_id": registration_records.author.id,
            "publisher_id": registration_records.publisher.id,
            "journal_id": registration_records.journal.id,
            "authorization_id": registration_records.grant.id,
            "registration_email_id": registration_records.registration_email.id,
            "confirm_registration_email": True,
            "entry_url": "https://outside.example.net/register",
            "entry_source": "USER_PROVIDED",
            "idempotency_key": "idem-api-user-provided-123",
        },
    )

    assert response.status_code == 202, response.text
    body = response.json()
    assert body["entry_source"] == "USER_PROVIDED"
    assert body["channel_mode"] == "GENERIC_AI"
    assert "outside.example.net" in body["trust_domain_set"]
```

`operator_context` is the existing fixture that authenticates the client and supplies CSRF, so no extra headers are required.

- [ ] **Step 7: Run the API tests and regenerate OpenAPI**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_api.py -q
cd ..
env PYTHONPATH=backend .venv/bin/python scripts/export_openapi.py
```

Expected: tests PASS; `docs/api/v0.1-openapi.json` updates deterministically.

- [ ] **Step 8: Commit**

```bash
git add backend/app/schemas/registration.py backend/app/services/registration.py backend/tests/test_registration_service.py backend/tests/test_registration_api.py docs/api/v0.1-openapi.json
git commit -m "feat: create generic and user-provided registration tasks

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 10: Route generic portals to the AI adapter

**Files:**
- Modify: `backend/app/automation/registration_preflight.py`
- Modify: `backend/app/automation/registration_data.py`
- Modify: `backend/app/workers/run_registration_worker.py`
- Modify: `backend/tests/test_registration_automation_preflight.py`

**Interfaces:**
- Consumes: `REGISTRATION_GENERIC_AI_ENABLED`; generic portal fields from Task 2.
- Produces: `RegistrationPreflight(generic_ai_enabled=...)` selecting the AI adapter for `automation_mode=GENERIC_AI`; `RegistrationData.allowed_hosts` falling back to `portal.trust_domain_set`.

- [ ] **Step 1: Write the failing preflight test**

Add to `backend/tests/test_registration_automation_preflight.py`:

```python
class FakeChecker:
    def assert_allowed(self, url):
        return None


class FakeAI:
    def execute(self, data, browser, checkpoint):
        raise AssertionError("not executed in this test")

    def resume(self, data, browser, checkpoint):
        raise AssertionError("not executed in this test")


def test_generic_portal_uses_ai_adapter_when_enabled():
    portal = SimpleNamespace(
        final_url="https://register.example.com/start",
        normalized_host="register.example.com",
        adapter_allowed_domains=[],
        adapter_code=None,
        adapter_version=None,
        adapter_support_status=None,
        automation_mode="GENERIC_AI",
        support_status="TESTING",
        trust_domain_set=["example.com"],
    )
    ai = FakeAI()
    preflight = RegistrationPreflight(
        adapters=RegistrationAdapterRegistry(),
        url_checker=FakeChecker(),
        ai_adapter=ai,
        ai_enabled=False,
        generic_ai_enabled=True,
    )

    assert preflight.evaluate(portal) is ai


def test_generic_portal_is_rejected_when_generic_ai_disabled():
    portal = SimpleNamespace(
        final_url="https://register.example.com/start",
        normalized_host="register.example.com",
        adapter_allowed_domains=[],
        adapter_code=None,
        adapter_version=None,
        adapter_support_status=None,
        automation_mode="GENERIC_AI",
        support_status="TESTING",
        trust_domain_set=["example.com"],
    )
    preflight = RegistrationPreflight(
        adapters=RegistrationAdapterRegistry(),
        url_checker=FakeChecker(),
        ai_adapter=FakeAI(),
        ai_enabled=False,
        generic_ai_enabled=False,
    )

    with pytest.raises(RegistrationAutomationError) as caught:
        preflight.evaluate(portal)
    assert caught.value.code == "GENERIC_AI_DISABLED"
```

The existing test module already imports `SimpleNamespace`, `pytest`, and `RegistrationAutomationError`; no import change is needed.

- [ ] **Step 2: Run the test to verify it fails**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_automation_preflight.py -q
```

Expected: FAIL because `generic_ai_enabled` is not accepted.

- [ ] **Step 3: Implement preflight routing**

Update `RegistrationPreflight.__init__`:

```python
    def __init__(
        self,
        *,
        adapters,
        url_checker,
        ai_adapter=None,
        ai_enabled=False,
        generic_ai_enabled=False,
    ):
        self.adapters = adapters
        self.url_checker = url_checker
        self.ai_adapter = ai_adapter
        self.ai_enabled = ai_enabled
        self.generic_ai_enabled = generic_ai_enabled
```

Add this import at the top of `backend/app/automation/registration_preflight.py`:

```python
from app.automation.trust_domains import host_allowed
```

Replace the whole `evaluate` method with:

```python
    def evaluate(self, portal, publisher_code: str | None = None):
        if getattr(portal, "automation_mode", None) == "GENERIC_AI":
            if not self.generic_ai_enabled or self.ai_adapter is None:
                raise RegistrationAutomationError(
                    "GENERIC_AI_DISABLED", "通用 AI 注册未启用"
                )
            adapter = self.ai_adapter
        else:
            ai_adapter = (
                self.ai_adapter
                if self.ai_enabled and portal.support_status == "SUPPORTED"
                else None
            )
            adapter = self.adapters.get_or_ai(
                portal.adapter_code,
                portal.adapter_version,
                publisher_code=publisher_code,
                ai_adapter=ai_adapter,
            )
        try:
            parsed = urlsplit(portal.final_url)
            host = (parsed.hostname or "").lower().rstrip(".")
            port = parsed.port
        except ValueError:
            raise RegistrationAutomationError(
                "PLATFORM_DOMAIN_NOT_ALLOWED", "目标入口 URL 或端口不受信任"
            ) from None
        trust_domains = tuple(getattr(portal, "trust_domain_set", None) or ())
        allowed_hosts = {
            str(domain).lower().rstrip(".")
            for domain in (portal.adapter_allowed_domains or [])
        }
        host_ok = (
            host_allowed(host, trust_domains)
            if trust_domains
            else host in allowed_hosts
        )
        if (
            parsed.scheme.lower() != "https"
            or port not in {None, 443}
            or not host
            or host != (portal.normalized_host or "").lower().rstrip(".")
            or not host_ok
        ):
            raise RegistrationAutomationError(
                "PLATFORM_DOMAIN_NOT_ALLOWED", "目标域名不在适配器白名单"
            )
        try:
            self.url_checker.assert_allowed(portal.final_url)
        except UrlSecurityError:
            return registration_handoff("HANDOFF_ROBOTS", portal.final_url)
        return adapter
```

`getattr` is required because existing adapter tests construct lightweight portal namespaces without the new field.

- [ ] **Step 4: Make data loading and the browser use the generic trust set**

In `backend/app/automation/registration_contracts.py`, add `trust_domains` to `RegistrationData`:

```python
@dataclass(frozen=True)
class RegistrationData:
    task_id: str
    login_name: str
    secret: str
    profile: dict[str, Any]
    portal_url: str
    allowed_hosts: tuple[str, ...]
    adapter_code: str
    adapter_version: str
    checkpoint: dict[str, str] = field(default_factory=dict)
    publisher_code: str = ""
    trust_domains: tuple[str, ...] = ()
```

`trust_domains` is appended after the existing defaulted fields so the dataclass field ordering stays valid.

In `backend/app/automation/registration_data.py`, set both fields:

```python
            allowed_hosts=tuple(portal.adapter_allowed_domains or []),
            trust_domains=tuple(portal.trust_domain_set or []),
            adapter_code=portal.adapter_code or "",
            adapter_version=portal.adapter_version or "",
```

In `backend/app/automation/registration_executor.py`, pass the generic trust set to the browser factory:

```python
                browser = self.browser_factory(
                    allowed_hosts=data.allowed_hosts,
                    trust_domains=data.trust_domains,
                    headless=False,
                    url_checker=self.url_checker,
                )
```

- [ ] **Step 5: Wire the worker flag**

In `backend/app/workers/run_registration_worker.py`, create the AI adapter when either flag is enabled, pass it to preflight, and only pass it to the executor when the existing adapter AI fallback flag is on:

```python
    ai_adapter = None
    if (
        settings.ai_registration_enabled
        or settings.registration_generic_ai_enabled
    ) and settings.kimi_api_key:
        ai_adapter = AIRegistrationAdapter(
            model=RegistrationModelClient(),
            max_steps=settings.ai_registration_max_steps,
            timeout_seconds=settings.ai_registration_timeout_seconds,
        )
    automation_executor = RegistrationAutomationExecutor(
        preflight=RegistrationPreflight(
            adapters=registry,
            url_checker=url_checker,
            ai_adapter=ai_adapter,
            ai_enabled=settings.ai_registration_enabled,
            generic_ai_enabled=settings.registration_generic_ai_enabled,
        ),
        provider=RegistrationDataProvider(),
        adapters=registry,
        url_checker=url_checker,
        ai_adapter=(
            ai_adapter if settings.ai_registration_enabled else None
        ),
    )
```

- [ ] **Step 6: Run the preflight and AI tests**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_automation_preflight.py tests/test_registration_ai.py tests/test_registration_browser_adapter.py -q
```

Expected: PASS.

- [ ] **Step 7: Run the full registration suite and gate**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest \
  tests/test_registration_admission.py \
  tests/test_registration_service.py \
  tests/test_registration_worker.py \
  tests/test_registration_api.py \
  tests/test_registration_policy.py \
  tests/test_registration_ai.py \
  tests/test_registration_browser_adapter.py \
  tests/test_registration_observation.py \
  tests/test_registration_browser_hardening.py \
  tests/test_registration_trust_domains.py \
  tests/test_registration_config.py \
  tests/test_registration_schema.py -q
cd ..
bash scripts/verify.sh
```

Expected: all tests pass and the full gate succeeds.

- [ ] **Step 8: Commit**

```bash
git add backend/app/automation/registration_preflight.py backend/app/automation/registration_data.py backend/app/workers/run_registration_worker.py backend/tests/test_registration_automation_preflight.py backend/tests/test_registration_ai.py
git commit -m "feat: route generic portals through the AI adapter

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 11: Execute generic actions in the AI adapter

**Files:**
- Modify: `backend/app/automation/registration_browser.py`
- Modify: `backend/app/automation/registration_ai.py`
- Modify: `backend/app/automation/registration_data.py`
- Modify: `backend/app/automation/registration_model.py`
- Modify: `backend/tests/test_registration_ai.py`
- Modify: `backend/tests/test_registration_safety_regressions.py`

**Interfaces:**
- Consumes: `SelectAction`, `CheckAction`, `WaitAction` from Task 4; `RegistrationObservation` from Task 6.
- Produces: `VisibleRegistrationBrowser.select(labels, option)`, `.check(labels)`, `.wait(max_seconds)`; AI adapter execution for `select` and `wait`; safe `HANDOFF_DATA_INCOMPLETE` for missing local values; `check` remains policy-blocked until the terms authorization plan.

- [ ] **Step 1: Add the failing AI adapter tests**

Add to `backend/tests/test_registration_ai.py`:

```python
def test_ai_executes_select_and_wait():
    model = RecordingModel(
        actions=[
            {
                "kind": "select",
                "field_key": "country_code",
                "option": "United Kingdom",
                "labels": ["Country"],
            },
            {"kind": "wait", "max_seconds": 1},
            {"kind": "handoff", "reason": "FORM_CHANGED"},
        ]
    )
    browser = SafetyBrowser()
    data = replace(
        registration_data(),
        profile={"given_name": "Ada", "family_name": "Lovelace", "country_code": "GB"},
    )

    result = AIRegistrationAdapter(model=model).execute(
        data, browser, lambda value: None
    )

    assert "select:Country" in browser.events
    assert "wait" in browser.events
    assert result.status == "NEEDS_MANUAL_REVIEW"


def test_ai_hands_off_when_local_field_value_is_missing():
    model = RecordingModel(
        actions=[
            {
                "kind": "fill",
                "field_key": "family_name",
                "labels": ["Family name"],
            }
        ]
    )
    browser = SafetyBrowser()
    data = replace(registration_data(), profile={"given_name": "Ada"})

    result = AIRegistrationAdapter(model=model).execute(
        data, browser, lambda value: None
    )

    assert result.status == "NEEDS_MANUAL_REVIEW"
    assert result.checkpoint["current_step"] == "HANDOFF_DATA_INCOMPLETE"
    assert browser.filled == []


def test_ai_cannot_check_terms_without_authorization():
    model = RecordingModel(
        actions=[
            {
                "kind": "check",
                "intent": "accept_terms",
                "labels": ["I agree"],
            }
        ]
    )
    browser = SafetyBrowser()

    result = AIRegistrationAdapter(model=model).execute(
        registration_data(), browser, lambda value: None
    )

    assert result.status == "NEEDS_MANUAL_REVIEW"
    assert result.checkpoint["current_step"] == "HANDOFF_AI_ACTION_REJECTED"
    assert not any(event.startswith("check") for event in browser.events)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_ai.py -q
```

Expected: FAIL because `SafetyBrowser` has no `select`/`wait` methods and the AI adapter does not handle the new actions.

- [ ] **Step 3: Add the browser action methods**

In `backend/app/automation/registration_browser.py`, add after `fill`:

```python
    def select(self, labels, option):
        self._pause()
        self._assert_allowed(self._page.url)
        for label in labels:
            field = self._page.get_by_label(label, exact=False)
            if field.count():
                field.first.select_option(label=option)
                return
        raise RegistrationAutomationError("FORM_FIELD_NOT_FOUND", labels[0])

    def check(self, labels):
        self._pause()
        self._assert_allowed(self._page.url)
        for label in labels:
            field = self._page.get_by_label(label, exact=False)
            if field.count():
                field.first.check()
                return
        raise RegistrationAutomationError("FORM_FIELD_NOT_FOUND", labels[0])

    def wait(self, max_seconds):
        self._assert_allowed(self._page.url)
        self._page.wait_for_timeout(min(int(max_seconds), 30) * 1000)
```

- [ ] **Step 4: Add the fake browser methods**

In `backend/tests/test_registration_safety_regressions.py`, add to `SafetyBrowser` after `fill`:

```python
    def select(self, labels, option):
        self.filled.append((labels[0], option))
        self.events.append(f"select:{labels[0]}")

    def check(self, labels):
        self.events.append(f"check:{labels[0]}")

    def wait(self, max_seconds):
        self.events.append("wait")
```

- [ ] **Step 5: Extend the AI adapter**

In `backend/app/automation/registration_ai.py`, update the action imports:

```python
from app.automation.registration_actions import (
    CheckAction,
    ClickAction,
    FillAction,
    FinishAction,
    HandoffAction,
    OpenAction,
    SelectAction,
    WaitAction,
    RegistrationAction,
)
```

Replace the `values` and `sensitive_values` block with:

```python
        values = {
            "given_name": data.profile.get("given_name", ""),
            "middle_name": data.profile.get("middle_name", ""),
            "family_name": data.profile.get("family_name", ""),
            "display_name": data.profile.get("display_name", ""),
            "orcid": data.profile.get("orcid", ""),
            "login_name": data.login_name,
            "secret": data.secret,
            "confirm_secret": data.secret,
            "phone_country_code": data.profile.get("phone_country_code", ""),
            "phone_number": data.profile.get("phone_number", ""),
            "institution_name": data.profile.get("institution_name", ""),
            "department": data.profile.get("department", ""),
            "position_title": data.profile.get("position_title", ""),
            "city": data.profile.get("city", ""),
            "postal_code": data.profile.get("postal_code", ""),
            "country_code": data.profile.get("country_code", ""),
            "title": data.profile.get("title", ""),
            "preferred_name": data.profile.get("preferred_name", ""),
        }
        sensitive_values = tuple(
            value
            for value in (
                data.login_name,
                data.secret,
                data.profile.get("given_name", ""),
                data.profile.get("middle_name", ""),
                data.profile.get("family_name", ""),
                data.profile.get("display_name", ""),
                data.profile.get("orcid", ""),
                data.profile.get("phone_number", ""),
                data.profile.get("institution_name", ""),
            )
            if value
        )
```

Replace the action execution block with:

```python
            if isinstance(action, OpenAction):
                browser.open(action.url)
            elif isinstance(action, FillAction):
                value = values.get(action.field_key, "")
                if not value:
                    if action.field_key in {
                        "given_name",
                        "family_name",
                        "login_name",
                        "secret",
                        "confirm_secret",
                    }:
                        return registration_handoff(
                            "HANDOFF_DATA_INCOMPLETE", data.portal_url
                        )
                    continue
                browser.fill(action.labels, value)
                filled.add(action.field_key)
            elif isinstance(action, SelectAction):
                if not values.get(action.field_key, ""):
                    return registration_handoff(
                        "HANDOFF_DATA_INCOMPLETE", data.portal_url
                    )
                browser.select(action.labels, action.option)
                filled.add(action.field_key)
            elif isinstance(action, CheckAction):
                browser.check(action.labels)
            elif isinstance(action, WaitAction):
                browser.wait(action.max_seconds)
            elif isinstance(action, ClickAction):
                external = self._is_registration_click(
                    action.labels, action.intent
                ) or bool(filled & {"login_name", "secret"})
                if external:
                    checkpoint(
                        {
                            "current_step": "SUBMITTING_REGISTRATION",
                            "last_external_action": "SUBMITTING",
                        }
                    )
                    browser.stage = "SUBMITTING_REGISTRATION"
                    browser.click(action.labels)
                    browser.stage = "SUBMITTED_PENDING_RESULT"
                    submitted = True
                else:
                    browser.click(action.labels)
```

Pass the generic trust set into the policy context:

```python
                self.policy.validate(
                    action,
                    ActionContext(
                        allowed_hosts=data.allowed_hosts,
                        trust_domains=data.trust_domains,
                        filled_keys=frozenset(filled),
                        step_count=step_count,
                        recent_actions=recent,
                    ),
                )
```

Leave `terms_authorized` at its default `False`; `CheckAction` is rejected by the policy until the terms authorization plan adds the flag.

Update `_is_registration_click` to treat explicit registration intents as external actions:

```python
    def _is_registration_click(self, labels, intent=None):
        if intent in {"register", "create_account", "sign_up"}:
            return True
        return any(
            " ".join(label.split()).casefold() in self.policy.registration_labels
            for label in labels
        )
```

- [ ] **Step 6: Add phone fields to registration data**

In `backend/app/automation/registration_data.py`, import the institution models:

```python
from app.models import (
    Author,
    AuthorEmail,
    AuthorInstitution,
    Institution,
    Journal,
    JournalSubmissionPortal,
    Publisher,
)
```

After the author/portal lookup, load the author's preferred institution:

```python
        institution_link = session.scalar(
            select(AuthorInstitution)
            .where(
                AuthorInstitution.author_id == author.id,
                AuthorInstitution.deleted_at.is_(None),
            )
            .order_by(
                AuthorInstitution.is_current.desc(),
                AuthorInstitution.display_order.asc(),
                AuthorInstitution.created_at.asc(),
            )
            .limit(1)
        )
        institution = (
            session.get(Institution, institution_link.institution_id)
            if institution_link is not None
            else None
        )
```

Add these keys to the `profile` dictionary:

```python
                "phone_country_code": author.phone_country_code or "",
                "phone_number": author.phone_number or "",
                "institution_name": institution.name if institution else "",
                "department": (
                    institution_link.department if institution_link else ""
                )
                or "",
                "position_title": (
                    institution_link.position_title if institution_link else ""
                )
                or "",
                "city": institution.city if institution else "",
                "postal_code": institution.postal_code if institution else "",
                "country_code": institution.country_code if institution else "",
```

If the author has no current institution, these values are empty and the AI adapter returns `HANDOFF_DATA_INCOMPLETE` rather than fabricating a value.

- [ ] **Step 7: Update the model instructions**

Replace `ACTION_INSTRUCTIONS` in `backend/app/automation/registration_model.py` with:

```python
ACTION_INSTRUCTIONS = """你是期刊注册页面的操作代理。只返回 JSON 对象，不要返回解释。
允许的动作：
- {"kind":"open","url":"https://..."}
- {"kind":"fill","field_key":"given_name|middle_name|family_name|display_name|orcid|login_name|secret|confirm_secret|phone_country_code|phone_number|institution_name|department|position_title|city|postal_code|country_code|title|preferred_name","labels":["页面标签"]}
- {"kind":"select","field_key":"country_code","option":"选项标签","labels":["页面标签"]}
- {"kind":"click","intent":"next|continue|back|previous|register|create_account|sign_up|sign_in|verify|resend|finish","labels":["页面标签"]}
- {"kind":"wait","max_seconds":1}
- {"kind":"finish","success_marker":"注册成功后才出现的文本"}
- {"kind":"handoff","reason":"DATA_INCOMPLETE|FORM_CHANGED|CAPTCHA|MFA|SUBMISSION_UNKNOWN|TERMS_NOT_AUTHORIZED|EMAIL_AMBIGUOUS|TRUST_EXPANSION_REQUIRED|ROBOTS"}
不要提供字段值、脚本或选择器。不要点击投稿、删除、购买或订阅类按钮。不要勾选条款；遇到条款时返回 handoff，reason 使用 TERMS_NOT_AUTHORIZED。"""
```

- [ ] **Step 8: Run the AI and browser tests**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_ai.py tests/test_registration_browser_adapter.py tests/test_registration_safety_regressions.py -q
```

Expected: PASS.

- [ ] **Step 9: Run the full registration suite and gate**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest \
  tests/test_registration_admission.py \
  tests/test_registration_service.py \
  tests/test_registration_worker.py \
  tests/test_registration_api.py \
  tests/test_registration_policy.py \
  tests/test_registration_ai.py \
  tests/test_registration_browser_adapter.py \
  tests/test_registration_observation.py \
  tests/test_registration_browser_hardening.py \
  tests/test_registration_trust_domains.py \
  tests/test_registration_config.py \
  tests/test_registration_schema.py \
  tests/test_registration_safety_regressions.py -q
cd ..
bash scripts/verify.sh
```

Expected: all tests pass and the full gate succeeds.

- [ ] **Step 10: Commit**

```bash
git add backend/app/automation/registration_browser.py backend/app/automation/registration_ai.py backend/app/automation/registration_data.py backend/app/automation/registration_model.py backend/tests/test_registration_ai.py backend/tests/test_registration_safety_regressions.py
git commit -m "feat: execute generic registration actions in the AI adapter

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

## Follow-up plans (not part of this plan)

The spec's remaining phases get their own plans so each delivers working software:

- **Mailbox verification plan:** IMAP/Graph authorization, matching, link/code extraction, same-session navigation, new `WAITING_EMAIL → VERIFYING_EMAIL` transition, evidence rules.
- **Terms authorization plan:** `registration_terms_authorizations`, terms URL hashing, consent handoff, frontend authorization flow.
- **Deterministic adapters plan:** high-frequency platform adapters and adapter-vs-AI selection tests.
- **Catalog and frontend plan:** expose non-whitelist publishers/journals, entry URL input, trust-domain display, generic task status.
- **Real-platform acceptance plan:** read-only probes, controlled test account, coverage metrics by publisher group.

## Self-Review

- **Spec coverage:** trust domains, generic admission, browser hardening, observation/action contracts, AI routing, generic action execution, API/response fields, migration, config, tests. Mailbox/terms/adapters/real-platform acceptance are explicitly deferred to follow-up plans.
- **Placeholder scan:** no `TBD`, `TODO`, or “implement later” in tasks. Follow-up plans are scope boundaries, not placeholders.
- **Type consistency:** `entry_source`, `automation_mode`, `trust_domain_set`, `channel_mode`, `channel_plan`, `ActionContext.trust_domains`, `ActionContext.terms_authorized`, `generic_ai_enabled`, and the `select`/`check`/`wait` interfaces are used with the same names across tasks.
- **Review Focus:** every listed failure mode has a test in its owning task (Tasks 5, 6, 8, 9, 10, 11).
