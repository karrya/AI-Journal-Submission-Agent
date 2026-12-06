# Registration Autonomous Recovery Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make visible-browser registration fill ordinary forms, wait through CAPTCHA/login/MFA without a popup, finish email verification automatically, and recover submitted tasks without ever replaying registration.

**Architecture:** Persist a bounded, non-secret automation checkpoint on `registration_tasks`; share one post-submit completion service between the deterministic adapter and the AI adapter; add a non-modal challenge waiter; harden IMAP matching and OTP filling; allow the worker to re-claim only an explicitly resumed, post-submit task whose browser handoff and checkpoint are both valid.

**Tech Stack:** Python 3.13, FastAPI, SQLAlchemy 2, Alembic, Pydantic 2, pytest, MySQL, Playwright, `imaplib`/`email` stdlib, Vue 3 + TypeScript.

**Spec:** `docs/superpowers/specs/2026-12-06-registration-autonomous-recovery-design.md`

## Global Constraints

- Never solve or bypass CAPTCHA, image challenges, sliders, login, MFA, or platform risk controls. Detect, bring the browser to front, wait, and continue only after the page clears the challenge.
- Never write passwords, email bodies, full verification links, cookies, localStorage, screenshots, DOM dumps, or OTP plaintext into `automation_checkpoint`, logs, audit records, API responses, or tests.
- `automation_checkpoint` accepts only `schema_version`, `phase`, `submitted_at`, `email_verified`, `processed_message_hashes`, `used_code_hashes`, `pre_submit_recovery_count`, `post_submit_continue_count`. Lists hold at most 20 items; counters are capped at 2.
- Pre-submit recovery is limited to 2 attempts. After registration submission, only observation, email verification, and at most 2 explicit verify/confirm/continue clicks are allowed. No refresh, no re-open of the registration URL, no re-fill, no second registration submit.
- Challenge polling: `REGISTRATION_CHALLENGE_POLL_SECONDS` default 2, renew every 30 seconds, `REGISTRATION_CHALLENGE_TIMEOUT_SECONDS` default 1800.
- `REGISTRATION_EMAIL_POLL_SECONDS` default 5 must be passed into the real mailbox polling call.
- Email `To` matching is exact after normalization. Verification links must be HTTPS, credential-free, and on an existing trusted domain. No new domain may be auto-approved.
- `REGISTRATION_GENERIC_AI_ENABLED` and `REGISTRATION_MAILBOX_ENABLED` remain `false` by default. `REGISTRATION_RESPECT_ROBOTS=false` remains fatal for the worker.
- All backend tests require `ENVIRONMENT=test` and the isolated `academic_submission_agent_test` database. Do not run real publisher registration without a user-provided target and explicit authorization.
- Keep existing strict-adapter, handoff, replay, dedupe, audit, CSRF, and authorization behavior intact.

## Review Focus

1. **Post-submit replay:** a resumed task that already clicked Register re-opens the portal or clicks Register again. Pinned by Task 5 tests.
2. **Invisible challenge widget:** a CAPTCHA/hCaptcha/Turnstile iframe has no body text and the AI is called anyway. Pinned by Task 2 tests.
3. **OTP reuse or leakage:** a stale/duplicate code is accepted, or a low-entropy unsalted hash is stored. Pinned by Task 3 tests.
4. **Unknown/retry task without a browser handoff:** the handoff API asserts and crashes, or the frontend cannot open manual confirmation. Pinned by Task 6 tests.
5. **Checkpoint corruption or secret capture:** arbitrary JSON or a password enters the checkpoint and survives a worker restart. Pinned by Task 1 tests.

---

### Task 1: Persist a bounded automation checkpoint

**Files:**
- Create: `backend/app/automation/registration_checkpoint.py`
- Create: `backend/alembic/versions/0015_registration_automation_checkpoint.py`
- Modify: `backend/app/models/registration.py`
- Modify: `backend/app/automation/registration_contracts.py`
- Modify: `backend/app/automation/registration_data.py`
- Modify: `backend/app/workers/registration_worker.py`
- Modify: `backend/tests/test_registration_schema.py`
- Modify: `backend/tests/test_registration_data.py`
- Modify: `backend/tests/test_registration_worker.py`
- Create: `backend/tests/test_registration_checkpoint.py`

**Interfaces:**
- Produces: `AutomationCheckpoint` Pydantic model, `AUTOMATION_CHECKPOINT_FIELDS`, `merge_automation_checkpoint(current: dict | None, update: dict | None) -> dict[str, Any]`, `load_automation_checkpoint(value: dict | None) -> AutomationCheckpoint`, `checkpoint_submitted_at(checkpoint: dict | None) -> datetime | None`.
- Produces: `RegistrationData.checkpoint: dict[str, Any]` combining the JSON column with `current_step`, `last_external_action`, `external_evidence_ref`, `browser_handoff_id`, and `email_message_hash` projections.
- Produces: `RegistrationTask.automation_checkpoint: dict | None`.
- Consumes: existing `RegistrationWorker.save_checkpoint` ownership/lease update.

- [ ] **Step 1: Write the failing checkpoint unit tests**

Create `backend/tests/test_registration_checkpoint.py`:

```python
import json
from datetime import datetime

from app.automation.registration_checkpoint import (
    checkpoint_submitted_at,
    load_automation_checkpoint,
    merge_automation_checkpoint,
)


def test_merge_keeps_only_allowlisted_non_secret_fields():
    merged = merge_automation_checkpoint(
        None,
        {
            "phase": "SUBMITTED",
            "submitted_at": "2026-12-06T03:00:00+00:00",
            "email_verified": True,
            "password": "classified-secret",
            "cookie": "session=classified",
            "current_step": "SUBMITTING_REGISTRATION",
        },
    )

    assert merged["phase"] == "SUBMITTED"
    assert merged["email_verified"] is True
    assert "current_step" not in merged
    assert "classified" not in json.dumps(merged)


def test_merge_bounds_lists_and_counters():
    merged = merge_automation_checkpoint(
        {
            "processed_message_hashes": [f"old-{index}" for index in range(25)],
            "post_submit_continue_count": 9,
        },
        {
            "used_code_hashes": [f"code-{index}" for index in range(30)],
            "pre_submit_recovery_count": 9,
        },
    )

    assert merged["processed_message_hashes"] == [
        f"old-{index}" for index in range(5, 25)
    ]
    assert merged["used_code_hashes"] == [
        f"code-{index}" for index in range(10, 30)
    ]
    assert merged["post_submit_continue_count"] == 2
    assert merged["pre_submit_recovery_count"] == 2


def test_legacy_null_checkpoint_loads_as_form_phase():
    checkpoint = load_automation_checkpoint(None)

    assert checkpoint.phase == "FORM"
    assert checkpoint.email_verified is False
    assert checkpoint.submitted_at is None


def test_submitted_at_is_parsed_as_naive_utc():
    assert checkpoint_submitted_at(
        {"submitted_at": "2026-12-06T03:00:00+00:00"}
    ) == datetime(2026, 12, 6, 3, 0)
```

- [ ] **Step 2: Run the unit tests to verify they fail**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_checkpoint.py -q
```

Expected: FAIL with `ModuleNotFoundError: No module named 'app.automation.registration_checkpoint'`.

- [ ] **Step 3: Implement the checkpoint module**

Create `backend/app/automation/registration_checkpoint.py`:

```python
"""Bounded, non-secret automation checkpoints for registration tasks."""

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

CHECKPOINT_SCHEMA_VERSION = 1
MAX_LIST_ITEMS = 20
MAX_COUNTER = 2
_LIST_FIELDS = ("processed_message_hashes", "used_code_hashes")
_COUNTER_FIELDS = ("pre_submit_recovery_count", "post_submit_continue_count")


class AutomationCheckpoint(BaseModel):
    schema_version: Literal[1] = CHECKPOINT_SCHEMA_VERSION
    phase: Literal["FORM", "SUBMITTED", "EMAIL_VERIFIED", "COMPLETED"] = "FORM"
    submitted_at: str | None = Field(default=None, max_length=40)
    email_verified: bool = False
    processed_message_hashes: list[str] = Field(
        default_factory=list, max_length=MAX_LIST_ITEMS
    )
    used_code_hashes: list[str] = Field(
        default_factory=list, max_length=MAX_LIST_ITEMS
    )
    pre_submit_recovery_count: int = Field(default=0, ge=0, le=MAX_COUNTER)
    post_submit_continue_count: int = Field(default=0, ge=0, le=MAX_COUNTER)


AUTOMATION_CHECKPOINT_FIELDS = frozenset(AutomationCheckpoint.model_fields)


def _bounded_items(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    items = [str(item)[:64] for item in value if item]
    return list(dict.fromkeys(items))[-MAX_LIST_ITEMS:]


def _bounded_counter(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return max(0, min(value, MAX_COUNTER))


def merge_automation_checkpoint(
    current: dict[str, Any] | None,
    update: dict[str, Any] | None,
) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for source in (current, update):
        if not isinstance(source, dict):
            continue
        merged.update(
            {
                key: value
                for key, value in source.items()
                if key in AUTOMATION_CHECKPOINT_FIELDS
            }
        )
    for field in _LIST_FIELDS:
        if field in merged:
            merged[field] = _bounded_items(merged[field])
    for field in _COUNTER_FIELDS:
        if field in merged:
            merged[field] = _bounded_counter(merged[field])
    if isinstance(merged.get("submitted_at"), datetime):
        merged["submitted_at"] = merged["submitted_at"].isoformat()
    if isinstance(merged.get("submitted_at"), str):
        merged["submitted_at"] = merged["submitted_at"][:40]
    try:
        checkpoint = AutomationCheckpoint.model_validate(merged)
    except ValidationError:
        checkpoint = AutomationCheckpoint()
    return checkpoint.model_dump(mode="json")


def load_automation_checkpoint(value: dict[str, Any] | None) -> AutomationCheckpoint:
    if not isinstance(value, dict):
        return AutomationCheckpoint()
    try:
        return AutomationCheckpoint.model_validate(
            {
                key: value[key]
                for key in value
                if key in AUTOMATION_CHECKPOINT_FIELDS
            }
        )
    except ValidationError:
        return AutomationCheckpoint()


def checkpoint_submitted_at(checkpoint: dict[str, Any] | None) -> datetime | None:
    raw = (checkpoint or {}).get("submitted_at")
    if not isinstance(raw, str) or not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed
```

- [ ] **Step 4: Run the unit tests to verify they pass**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_checkpoint.py -q
```

Expected: PASS.

- [ ] **Step 5: Add the failing worker and provider tests**

Append to `backend/tests/test_registration_worker.py`:

```python
def test_worker_persists_bounded_automation_checkpoint(db_engine, db_session, task):
    worker = RegistrationWorker(db_engine, worker_id="worker-checkpoint")
    assert worker.claim_next() == task.id

    worker.save_checkpoint(
        task.id,
        {
            "current_step": "SUBMITTING_REGISTRATION",
            "last_external_action": "SUBMITTING",
            "phase": "SUBMITTED",
            "submitted_at": "2026-12-06T03:00:00+00:00",
            "email_verified": False,
            "processed_message_hashes": ["hash-1"],
            "password": "classified-secret",
        },
    )

    stored = refresh_task(db_session, task.id)
    assert stored.automation_checkpoint["phase"] == "SUBMITTED"
    assert stored.automation_checkpoint["processed_message_hashes"] == ["hash-1"]
    assert "classified-secret" not in str(stored.automation_checkpoint)
    assert stored.current_step == "SUBMITTING_REGISTRATION"
    assert stored.last_external_action == "SUBMITTING"
```

Append to `backend/tests/test_registration_data.py`:

```python
def test_loads_automation_checkpoint_with_projections(db_session):
    task = build_task(db_session)
    task.automation_checkpoint = {
        "schema_version": 1,
        "phase": "SUBMITTED",
        "submitted_at": "2026-12-06T03:00:00+00:00",
        "email_verified": True,
        "processed_message_hashes": ["hash-1"],
    }
    task.current_step = "SUBMITTED_PENDING_RESULT"
    task.last_external_action = "SUBMITTING"
    task.browser_handoff_id = "handoff-1"
    db_session.commit()

    data = RegistrationDataProvider(store=FakeCredentialStore()).load(task, db_session)

    assert data.checkpoint["phase"] == "SUBMITTED"
    assert data.checkpoint["email_verified"] is True
    assert data.checkpoint["current_step"] == "SUBMITTED_PENDING_RESULT"
    assert data.checkpoint["last_external_action"] == "SUBMITTING"
    assert data.checkpoint["browser_handoff_id"] == "handoff-1"
    assert "classified" not in str(data.checkpoint)
```

- [ ] **Step 6: Run the new tests to verify they fail**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest \
  tests/test_registration_worker.py::test_worker_persists_bounded_automation_checkpoint \
  tests/test_registration_data.py::test_loads_automation_checkpoint_with_projections -q
```

Expected: FAIL because `RegistrationTask` has no `automation_checkpoint` attribute.

- [ ] **Step 7: Add the model column and migration 0015**

In `backend/app/models/registration.py`, after `browser_handoff_id`:

```python
    automation_checkpoint: Mapped[dict | None] = mapped_column(JSON, nullable=True)
```

Create `backend/alembic/versions/0015_registration_automation_checkpoint.py`:

```python
"""Add a non-secret automation checkpoint to registration tasks.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-06
"""

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "registration_tasks",
        sa.Column("automation_checkpoint", sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("registration_tasks", "automation_checkpoint")
```

- [ ] **Step 8: Merge checkpoints in the worker**

In `backend/app/workers/registration_worker.py`, add the import:

```python
from app.automation.registration_checkpoint import (
    AUTOMATION_CHECKPOINT_FIELDS,
    merge_automation_checkpoint,
)
```

Replace `_checkpoint_values` with:

```python
    def _checkpoint_values(self, task: RegistrationTask, checkpoint: dict) -> dict:
        values = {
            key: value
            for key, value in checkpoint.items()
            if key in _CHECKPOINT_FIELDS
        }
        if any(key in checkpoint for key in AUTOMATION_CHECKPOINT_FIELDS):
            merged = merge_automation_checkpoint(
                task.automation_checkpoint, checkpoint
            )
            task.automation_checkpoint = merged
            values["automation_checkpoint"] = merged
        return values
```

In `_save_checkpoint`, change the call to:

```python
                **self._checkpoint_values(task, checkpoint),
```

In `execute_claimed`, after `result = executor(task, session)` and before the final update, refresh the task so the persisted checkpoint is not stale:

```python
                session.refresh(task)
```

Then change the final update call to:

```python
                        **self._checkpoint_values(task, result.checkpoint),
```

- [ ] **Step 9: Load the checkpoint and projections in the data provider**

In `backend/app/automation/registration_contracts.py`, change:

```python
    checkpoint: dict[str, Any] = field(default_factory=dict)
```

In `backend/app/automation/registration_data.py`, add:

```python
from app.automation.registration_checkpoint import merge_automation_checkpoint
```

Before the `return RegistrationData(` call, add:

```python
        checkpoint = merge_automation_checkpoint(task.automation_checkpoint, {})
        for field in (
            "current_step",
            "last_external_action",
            "external_evidence_ref",
            "browser_handoff_id",
            "email_message_hash",
        ):
            value = getattr(task, field)
            if value is not None:
                checkpoint[field] = value
```

Pass `checkpoint=checkpoint` in the `RegistrationData(...)` constructor.

- [ ] **Step 10: Update the schema contract test**

In `backend/tests/test_registration_schema.py`, rename `test_registration_schema_is_at_0014` to `test_registration_schema_is_at_0015`, change the expected version to `"0015"`, and add:

```python
def test_automation_checkpoint_column_exists(db_engine):
    columns = {
        column["name"]
        for column in inspect(db_engine).get_columns("registration_tasks")
    }
    assert "automation_checkpoint" in columns
```

- [ ] **Step 11: Run the affected tests**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest \
  tests/test_registration_checkpoint.py \
  tests/test_registration_data.py \
  tests/test_registration_worker.py \
  tests/test_registration_schema.py -q
```

Expected: PASS.

- [ ] **Step 12: Commit**

```bash
git add \
  backend/app/automation/registration_checkpoint.py \
  backend/alembic/versions/0015_registration_automation_checkpoint.py \
  backend/app/models/registration.py \
  backend/app/automation/registration_contracts.py \
  backend/app/automation/registration_data.py \
  backend/app/workers/registration_worker.py \
  backend/tests/test_registration_checkpoint.py \
  backend/tests/test_registration_schema.py \
  backend/tests/test_registration_data.py \
  backend/tests/test_registration_worker.py
git commit -m "feat: persist registration automation checkpoints

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 2: Wait for challenges without a modal handoff

**Files:**
- Create: `backend/app/automation/registration_challenge.py`
- Modify: `backend/app/automation/registration_browser.py`
- Modify: `backend/app/automation/registration_observation.py`
- Create: `backend/tests/test_registration_challenge.py`
- Modify: `backend/tests/test_registration_browser_hardening.py`

**Interfaces:**
- Produces: `RegistrationChallengeWaiter(poll_seconds=2.0, timeout_seconds=1800, renew_seconds=30.0, clock=time.monotonic, sleeper=time.sleep)`, `.detect(browser, prefer_email=True) -> str | None`, `.wait(browser, checkpoint, kind) -> ChallengeWaitResult(kind, outcome)` where outcome is `CLEARED`, `TIMEOUT`, or `BROWSER_CLOSED`.
- Produces: `VisibleRegistrationBrowser.bring_to_front()`, `.is_closed() -> bool`, `.challenge_kind(prefer_email=False) -> str | None` returning `CAPTCHA`, `LOGIN`, `MFA`, or `None`.
- Produces: `ObservedControl.maxlength: int | None`, `.autocomplete: str | None`, `.input_mode: str | None`.

- [ ] **Step 1: Write the failing waiter unit tests**

Create `backend/tests/test_registration_challenge.py`:

```python
from app.automation.registration_challenge import RegistrationChallengeWaiter


class FakeClock:
    def __init__(self):
        self.value = 0.0

    def __call__(self):
        return self.value


class FakeSleeper:
    def __init__(self, clock):
        self.clock = clock

    def __call__(self, seconds):
        self.clock.value += seconds


class FakeChallengeBrowser:
    def __init__(self, kinds, *, closes_after=None):
        self.kinds = list(kinds)
        self.closes_after = closes_after
        self.calls = 0
        self.front_calls = 0

    def bring_to_front(self):
        self.front_calls += 1

    def challenge_kind(self, *, prefer_email=True):
        self.calls += 1
        if not self.kinds:
            return None
        return self.kinds.pop(0)

    def is_closed(self):
        return self.closes_after is not None and self.calls >= self.closes_after


def test_waiter_brings_browser_forward_and_clears_without_modal_handoff():
    clock = FakeClock()
    browser = FakeChallengeBrowser(["CAPTCHA", "CAPTCHA", None])
    checkpoints = []
    waiter = RegistrationChallengeWaiter(
        poll_seconds=2, timeout_seconds=10, clock=clock, sleeper=FakeSleeper(clock)
    )

    result = waiter.wait(browser=browser, checkpoint=checkpoints.append, kind="CAPTCHA")

    assert result.outcome == "CLEARED"
    assert browser.front_calls == 1
    assert checkpoints[0]["current_step"] == "WAITING_CAPTCHA"


def test_waiter_returns_timeout_without_clicking_or_reloading():
    clock = FakeClock()
    browser = FakeChallengeBrowser(["CAPTCHA"] * 20)
    waiter = RegistrationChallengeWaiter(
        poll_seconds=2, timeout_seconds=5, clock=clock, sleeper=FakeSleeper(clock)
    )

    result = waiter.wait(
        browser=browser, checkpoint=lambda value: None, kind="CAPTCHA"
    )

    assert result.outcome == "TIMEOUT"
    assert browser.calls < 5


def test_waiter_stops_when_browser_closes():
    clock = FakeClock()
    browser = FakeChallengeBrowser(["CAPTCHA", "CAPTCHA"], closes_after=1)
    waiter = RegistrationChallengeWaiter(
        poll_seconds=2, timeout_seconds=10, clock=clock, sleeper=FakeSleeper(clock)
    )

    result = waiter.wait(
        browser=browser, checkpoint=lambda value: None, kind="CAPTCHA"
    )

    assert result.outcome == "BROWSER_CLOSED"
```

- [ ] **Step 2: Run the waiter tests to verify they fail**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_challenge.py -q
```

Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Add browser challenge detection and control attributes**

In `backend/app/automation/registration_observation.py`, extend `ObservedControl`:

```python
class ObservedControl(BaseModel):
    role: str = Field(default="input", max_length=32)
    label: str = Field(default="", max_length=200)
    input_type: str | None = Field(default=None, max_length=32)
    required: bool = False
    options: tuple[str, ...] = ()
    disabled: bool = False
    frame_path: str = Field(default="", max_length=500)
    maxlength: int | None = None
    autocomplete: str | None = Field(default=None, max_length=64)
    input_mode: str | None = Field(default=None, max_length=32)
```

In `backend/app/automation/registration_browser.py`, add the challenge script near `_OBSERVE_SCRIPT`:

```python
_CHALLENGE_SCRIPT = """() => {
  const text = ((document.body && document.body.innerText) || '').toLowerCase();
  const heading = Array.from(document.querySelectorAll('h1, h2'))
    .map((element) => ((element.innerText || '').toLowerCase())).join(' ');
  const title = (document.title || '').toLowerCase();
  const url = (location.href || '').toLowerCase();
  const widget = Boolean(document.querySelector(
    'iframe[src*="recaptcha"], iframe[src*="hcaptcha"], .g-recaptcha, .h-captcha, ' +
    '#cf-turnstile, [data-sitekey]'
  ));
  const captcha = widget || /captcha|recaptcha|hcaptcha|turnstile|verify you are human|are you a robot|人机验证/.test(text);
  const email = /check your email|verify your email|confirmation email|verification email|查收邮件|验证邮箱/.test(text);
  const mfa = !email && /mfa|2fa|two-factor|multi-factor|authenticator|one-time code|verification code|多因素/.test(text);
  const password = document.querySelectorAll('input[type=password]').length > 0;
  const signIn = /sign in|log in|login|登录/.test(`${title} ${heading} ${url}`);
  const register = /register|sign up|create account|注册/.test(`${title} ${heading}`);
  return {captcha, mfa, email, login: password && signIn && !register};
}"""
```

In `_OBSERVE_SCRIPT`, add to each control object:

```javascript
        maxlength: element.getAttribute('maxlength') || '',
        autocomplete: element.getAttribute('autocomplete') || '',
        input_mode: element.getAttribute('inputmode') || '',
```

In `observe_structured`, add to the `ObservedControl(...)` mapping:

```python
                    maxlength=(
                        int(item["maxlength"])
                        if str(item.get("maxlength", "")).isdigit()
                        else None
                    ),
                    autocomplete=item.get("autocomplete") or None,
                    input_mode=item.get("input_mode") or None,
```

Replace `intervention_for` with:

```python
    def bring_to_front(self):
        if self._page is not None:
            self._page.bring_to_front()

    def is_closed(self):
        return self._page is not None and self._page.is_closed()

    def challenge_kind(self, *, prefer_email=False):
        if self._page is None:
            return None
        try:
            raw = self._page.evaluate(_CHALLENGE_SCRIPT)
        except Exception:
            raw = None
        if isinstance(raw, dict):
            if raw.get("captcha"):
                return "CAPTCHA"
            if raw.get("login"):
                return "LOGIN"
            if raw.get("mfa") and not (prefer_email and raw.get("email")):
                return "MFA"
            return None
        text = self._page.locator("body").inner_text().lower()
        if "captcha" in text:
            return "CAPTCHA"
        strong_mfa = ("mfa", "2fa", "multi-factor", "authenticator", "多因素")
        if any(marker in text for marker in strong_mfa):
            return "MFA"
        email_otp = ("verification code", "one-time code", "验证码")
        if not prefer_email and any(marker in text for marker in email_otp):
            return "MFA"
        return None

    def intervention_for(self, *, prefer_email=False):
        return self.challenge_kind(prefer_email=prefer_email)
```

- [ ] **Step 4: Implement the challenge waiter**

Create `backend/app/automation/registration_challenge.py`:

```python
"""Non-modal challenge detection and waiting for visible browsers."""

import time
from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class ChallengeWaitResult:
    kind: str
    outcome: str


class RegistrationChallengeWaiter:
    def __init__(
        self,
        *,
        poll_seconds: float = 2.0,
        timeout_seconds: int = 1800,
        renew_seconds: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
    ):
        self.poll_seconds = poll_seconds
        self.timeout_seconds = timeout_seconds
        self.renew_seconds = renew_seconds
        self.clock = clock
        self.sleeper = sleeper

    @staticmethod
    def detect(browser, *, prefer_email: bool = True) -> str | None:
        challenge = getattr(browser, "challenge_kind", None)
        if callable(challenge):
            kind = challenge(prefer_email=prefer_email)
            if kind:
                return kind
        intervention = getattr(browser, "intervention_for", None)
        if callable(intervention):
            kind = intervention(prefer_email=prefer_email)
            if kind:
                return kind
        return getattr(browser, "intervene_on", None)

    def wait(self, *, browser, checkpoint, kind: str) -> ChallengeWaitResult:
        front = getattr(browser, "bring_to_front", None)
        if callable(front):
            front()
        checkpoint({"current_step": f"WAITING_{kind}"})
        started = self.clock()
        last_renew = started
        while self.clock() - started < self.timeout_seconds:
            self.sleeper(self.poll_seconds)
            if self.clock() - last_renew >= self.renew_seconds:
                checkpoint({"current_step": f"WAITING_{kind}"})
                last_renew = self.clock()
            closed = getattr(browser, "is_closed", None)
            if callable(closed) and closed():
                return ChallengeWaitResult(kind, "BROWSER_CLOSED")
            if self.detect(browser) is None:
                return ChallengeWaitResult(kind, "CLEARED")
        return ChallengeWaitResult(kind, "TIMEOUT")
```

- [ ] **Step 5: Run the waiter tests**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_challenge.py -q
```

Expected: PASS.

- [ ] **Step 6: Add browser detection regression tests**

Append to `backend/tests/test_registration_browser_hardening.py`:

```python
def test_email_otp_phrasing_is_not_mfa_when_prefer_email():
    class Body:
        def inner_text(self):
            return "Enter the verification code sent to your email"

    class Page:
        def locator(self, selector):
            return Body()

    browser = VisibleRegistrationBrowser(
        allowed_hosts=("register.example.com",),
        min_action_delay=0,
        max_action_delay=0,
    )
    browser._page = Page()

    assert browser.challenge_kind(prefer_email=True) is None
    assert browser.challenge_kind(prefer_email=False) == "MFA"


def test_captcha_widget_is_detected_without_body_text():
    from playwright.sync_api import sync_playwright

    manager = sync_playwright().start()
    chrome = manager.chromium.launch(headless=True, channel="chrome")
    page = chrome.new_page()
    page.route(
        "https://register.example/**",
        lambda route: route.fulfill(
            status=200,
            content_type="text/html",
            body=(
                '<html><body><div class="g-recaptcha" '
                'data-sitekey="synthetic"></div></body></html>'
            ),
        ),
    )
    browser = VisibleRegistrationBrowser(
        allowed_hosts=("register.example",), headless=True
    )
    browser._playwright = manager
    browser._browser = chrome
    browser._page = page
    try:
        page.goto("https://register.example/register")
        assert browser.challenge_kind() == "CAPTCHA"
        page.set_content(
            "<html><body><h1>Sign in</h1><input type='password'></body></html>"
        )
        assert browser.challenge_kind() == "LOGIN"
        page.set_content(
            "<html><body><h1>Create account</h1><a>Sign in</a>"
            "<input type='password'></body></html>"
        )
        assert browser.challenge_kind() is None
    finally:
        browser.close()
```

Remove the old duplicate `test_email_otp_phrasing_is_not_mfa_when_prefer_email` body that calls `intervention_for` and replace it with the version above (keep one definition).

- [ ] **Step 7: Run the browser tests**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest \
  tests/test_registration_challenge.py \
  tests/test_registration_browser_hardening.py \
  tests/test_registration_observation.py -q
```

Expected: PASS.

- [ ] **Step 8: Commit**

```bash
git add \
  backend/app/automation/registration_challenge.py \
  backend/app/automation/registration_browser.py \
  backend/app/automation/registration_observation.py \
  backend/tests/test_registration_challenge.py \
  backend/tests/test_registration_browser_hardening.py
git commit -m "feat: wait for registration challenges without modal handoff

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 3: Harden email matching, link extraction, and OTP handling

**Files:**
- Modify: `backend/app/automation/registration_email.py`
- Modify: `backend/app/automation/registration_browser.py`
- Modify: `backend/app/automation/registration_data.py`
- Modify: `backend/tests/test_registration_email_verification.py`
- Modify: `backend/tests/test_registration_browser_adapter.py`

**Interfaces:**
- Produces: `code_fingerprint(secret: str, code: str) -> str` (HMAC-SHA256 hex).
- Produces: `VisibleRegistrationBrowser.fill_otp(labels, code, frame_path="")`.
- Consumes: `checkpoint_submitted_at`, `load_automation_checkpoint`, `merge_automation_checkpoint` from Task 1.
- `EmailVerificationService.verify(..., poll_seconds: float = 5.0)` uses the checkpoint time anchor, processed message hashes, used code hashes, newest message first, and all matching candidates.

- [ ] **Step 1: Write the failing matching and extraction tests**

Append to `backend/tests/test_registration_email_verification.py`:

```python
from app.automation.registration_email import (
    VerificationArtifact,
    code_fingerprint,
    extract_verification,
    match_message,
)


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
```

Add `import hashlib` at the top of the test file.

- [ ] **Step 2: Write the failing verifier dedupe and segmented OTP tests**

Append to `backend/tests/test_registration_email_verification.py`:

```python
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
```

- [ ] **Step 3: Run the email tests to verify they fail**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_email_verification.py -q
```

Expected: FAIL because `code_fingerprint` does not exist, exact matching is not enforced, and OTP hashes are not recorded.

- [ ] **Step 4: Implement exact matching and stronger extraction**

In `backend/app/automation/registration_email.py`, add imports:

```python
import hmac
from app.automation.registration_checkpoint import (
    checkpoint_submitted_at,
    load_automation_checkpoint,
)
```

Add constants:

```python
_HTML_HREF_PATTERN = re.compile(r'href=["\']([^"\']+)["\']', re.IGNORECASE)
_EXCLUDED_URL_TOKENS = (
    "unsubscribe",
    "preference",
    "privacy",
    "terms",
    "logo",
    "tracking",
)
```

Add:

```python
def code_fingerprint(secret: str, code: str) -> str:
    return hmac.new(
        secret.encode("utf-8"), code.encode("utf-8"), hashlib.sha256
    ).hexdigest()
```

Replace `match_message`'s recipient check with:

```python
    normalized_login = login_name.strip().casefold()
    recipients = {
        address.strip().casefold() for address in message.to_addresses
    }
    if normalized_login not in recipients:
        return False
```

Replace the URL candidate loop in `extract_verification` with:

```python
    raw_links = _URL_PATTERN.findall(text)
    raw_links.extend(_HTML_HREF_PATTERN.findall(message.body_html))
    candidates = []
    for raw_url in raw_links:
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
        lowered = url.casefold()
        if any(token in lowered for token in _EXCLUDED_URL_TOKENS):
            continue
        candidates.append(url)
```

- [ ] **Step 5: Implement verifier checkpoint dedupe and OTP hashing**

In `verify`, replace the time anchor:

```python
        since = (
            checkpoint_submitted_at(data.checkpoint)
            or data.task_started_at
        ) - timedelta(minutes=5)
        stored = load_automation_checkpoint(data.checkpoint)
        processed_hashes = set(stored.processed_message_hashes)
        used_code_hashes = set(stored.used_code_hashes)
```

Replace the message loop setup with newest-first and all-candidate behavior:

```python
            matched_without_artifact = False
            for message in sorted(
                messages, key=lambda item: item.received_at, reverse=True
            ):
                if message.message_id_hash in processed_hashes:
                    continue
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
                    matched_without_artifact = True
                    continue
                code_hash = (
                    code_fingerprint(data.secret, artifact.value)
                    if artifact.kind == "CODE"
                    else None
                )
                if code_hash is not None and code_hash in used_code_hashes:
                    continue
                if data.mailbox_on_read is not None:
                    data.mailbox_on_read(
                        message.message_id_hash,
                        message.from_address.rpartition("@")[2],
                        artifact.kind,
                    )
                if artifact.kind == "LINK":
                    try:
                        browser.open(artifact.value)
                    except RegistrationAutomationError as exc:
                        if exc.code == "TRUST_EXPANSION_REQUIRED":
                            return "TRUST_EXPANSION_REQUIRED"
                        continue
                    outcome = "VERIFIED"
                else:
                    outcome = self._fill_code(browser, artifact.value)
                    if outcome != "VERIFIED":
                        continue
                checkpoint(
                    {
                        "current_step": "VERIFYING_EMAIL",
                        "email_message_hash": message.message_id_hash,
                        "processed_message_hashes": [
                            *stored.processed_message_hashes,
                            message.message_id_hash,
                        ],
                        "used_code_hashes": [
                            *stored.used_code_hashes,
                            *([code_hash] if code_hash else []),
                        ],
                        "email_verified": True,
                        "phase": "EMAIL_VERIFIED",
                    }
                )
                return outcome
            if matched_without_artifact:
                return "EMAIL_AMBIGUOUS"
```

Replace the IMAP exception block with:

```python
            try:
                messages = self.imap_client.fetch_messages(
                    mailbox, password, since=since
                )
                consecutive_errors = 0
            except imaplib.IMAP4.error as exc:
                lowered = str(exc).lower()
                if any(token in lowered for token in ("auth", "login", "credential")):
                    return "EMAIL_CONFIG_ERROR"
                consecutive_errors = getattr(self, "_consecutive_errors", 0) + 1
                self._consecutive_errors = consecutive_errors
                if consecutive_errors >= 3:
                    return "EMAIL_CONFIG_ERROR"
                self.sleeper(
                    min(poll_seconds * (2**consecutive_errors), 30)
                )
                continue
            except OSError:
                consecutive_errors = getattr(self, "_consecutive_errors", 0) + 1
                self._consecutive_errors = consecutive_errors
                if consecutive_errors >= 3:
                    return "EMAIL_CONFIG_ERROR"
                self.sleeper(
                    min(poll_seconds * (2**consecutive_errors), 30)
                )
                continue
```

Initialize `self._consecutive_errors = 0` at the start of `verify`. Replace `_fill_code` with:

```python
    @staticmethod
    def _fill_code(browser, code: str) -> str:
        observation = browser.observe_structured()
        controls = list(getattr(observation, "controls", ()))
        candidates = [
            control
            for control in controls
            if (
                any(
                    token in control.label.casefold()
                    for token in ("verification code", "code", "otp", "验证码")
                )
                or (
                    getattr(control, "autocomplete", None) or ""
                ).casefold() == "one-time-code"
            )
            and (getattr(control, "input_type", None) or "").lower()
            in {"", "text", "tel", "number"}
        ]
        if not candidates:
            return "EMAIL_AMBIGUOUS"
        if len(candidates) == 1:
            browser.fill([candidates[0].label], code)
        else:
            labels = {control.label for control in candidates}
            frames = {
                getattr(control, "frame_path", "") for control in candidates
            }
            total_length = sum(
                getattr(control, "maxlength", None) or 1
                for control in candidates
            )
            fill_otp = getattr(browser, "fill_otp", None)
            if (
                len(labels) != 1
                or len(frames) != 1
                or total_length != len(code)
                or not callable(fill_otp)
            ):
                return "EMAIL_AMBIGUOUS"
            fill_otp(
                [candidates[0].label],
                code,
                frame_path=candidates[0].frame_path,
            )
        wait = getattr(browser, "wait", None)
        if callable(wait):
            wait(2)
            observation = browser.observe_structured()
        buttons = [
            button
            for button in getattr(observation, "buttons", ())
            if button.enabled
            and " ".join(button.label.split()).casefold()
            in {"verify", "confirm", "continue", "验证", "确认", "继续"}
        ]
        if len(buttons) == 1:
            browser.click(
                [buttons[0].label], frame_path=buttons[0].frame_path
            )
        elif len(buttons) > 1:
            return "EMAIL_AMBIGUOUS"
        return "VERIFIED"
```

- [ ] **Step 6: Add the segmented OTP browser method**

In `backend/app/automation/registration_browser.py`, add:

```python
    def fill_otp(self, labels, code, frame_path=""):
        self._pause()
        self._assert_allowed(self._page.url)
        target = self._frame(frame_path)
        for label in labels:
            fields = target.get_by_label(label, exact=False)
            if fields.count() == len(code):
                for index, digit in enumerate(code):
                    fields.nth(index).fill(digit)
                return
        raise RegistrationAutomationError(
            "EMAIL_AMBIGUOUS", "验证码输入框不唯一"
        )
```

Update `FakeVisibleBrowser` in `backend/tests/test_registration_browser_adapter.py` with:

```python
    def wait(self, max_seconds):
        pass

    def fill_otp(self, labels, code, frame_path=""):
        self.actions.append(("fill_otp", labels, code))
```

- [ ] **Step 7: Run the email and browser tests**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest \
  tests/test_registration_email_verification.py \
  tests/test_registration_browser_adapter.py -q
```

Expected: PASS.

- [ ] **Step 8: Commit**

```bash
git add \
  backend/app/automation/registration_email.py \
  backend/app/automation/registration_browser.py \
  backend/app/automation/registration_data.py \
  backend/tests/test_registration_email_verification.py \
  backend/tests/test_registration_browser_adapter.py
git commit -m "feat: harden registration email verification

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 4: Add the shared post-submit completion service

**Files:**
- Create: `backend/app/automation/registration_completion.py`
- Modify: `backend/app/automation/registration_adapters.py`
- Modify: `backend/app/automation/registration_ai.py`
- Modify: `backend/app/automation/registration_contracts.py`
- Modify: `backend/tests/test_registration_browser_adapter.py`
- Modify: `backend/tests/test_registration_ai.py`
- Create: `backend/tests/test_registration_completion.py`

**Interfaces:**
- Produces: `CompletionState(submitted: bool, email_verified: bool, post_submit_continue_count: int)`, `CompletionResult(state, receipt: RegistrationReceipt | None, waited: bool)`.
- Produces: `RegistrationCompletionService(email_verifier=None, email_timeout_seconds=180, challenge_waiter=None)` with `.restore(data, browser) -> CompletionState` and `.step(data, browser, checkpoint, state, success_marker=None) -> CompletionResult`.
- Produces: `run_completion(service, data, browser, checkpoint, state, success_marker=None, max_steps=6) -> RegistrationReceipt`.
- Consumes: Task 2 waiter and Task 3 email verifier.
- `AIRegistrationAdapter(..., completion=None)` and `LabelFormRegistrationAdapter(mapping=None, completion=None)` default to a real completion service.

- [ ] **Step 1: Write the failing completion tests**

Create `backend/tests/test_registration_completion.py`:

```python
from types import SimpleNamespace

from app.automation.registration_challenge import RegistrationChallengeWaiter
from app.automation.registration_completion import (
    CompletionState,
    RegistrationCompletionService,
    run_completion,
)
from app.automation.registration_contracts import RegistrationData, RegistrationReceipt


class FakeObservation:
    def __init__(self, *, email=False, buttons=()):
        self.signals = SimpleNamespace(
            email_verification=email, captcha=False, mfa=False, consent_required=False
        )
        self.buttons = tuple(
            SimpleNamespace(label=label, enabled=True, frame_path="")
            for label in buttons
        )
        self.controls = ()


class FakeBrowser:
    def __init__(self, *, account_id=None, email=False, buttons=(), challenge=None):
        self.stage = ""
        self.account_id = account_id
        self.email = email
        self.buttons = buttons
        self.challenge = challenge
        self.clicks = []
        self.front_calls = 0
        self.waits = 0

    def bring_to_front(self):
        self.front_calls += 1

    def is_closed(self):
        return False

    def challenge_kind(self, *, prefer_email=True):
        kind = self.challenge
        self.challenge = None
        return kind

    def observe_structured(self, *, sensitive_values=()):
        return FakeObservation(email=self.email, buttons=self.buttons)

    def registration_account_id(self, success_marker=None):
        return self.account_id

    def registration_evidence(self, success_marker=None):
        return self.account_id

    def click(self, labels, frame_path=""):
        self.clicks.append(labels[0])

    def wait(self, seconds):
        self.waits += 1


def data(**checkpoint):
    return RegistrationData(
        task_id="task-1",
        login_name="synthetic-login",
        secret="classified-secret",
        profile={"given_name": "Ada", "family_name": "Lovelace"},
        portal_url="https://register.example/start",
        allowed_hosts=("register.example",),
        adapter_code="TEST",
        adapter_version="1.0.0",
        checkpoint=checkpoint,
    )


class Verifier:
    def __init__(self, outcome="VERIFIED"):
        self.outcome = outcome
        self.calls = 0

    def verify(self, **kwargs):
        self.calls += 1
        return self.outcome


def test_restore_sets_submitted_stage_from_checkpoint():
    browser = FakeBrowser()
    state = RegistrationCompletionService().restore(
        data=data(
            phase="SUBMITTED",
            submitted_at="2026-12-06T03:00:00+00:00",
        ),
        browser=browser,
    )

    assert state.submitted is True
    assert browser.stage == "SUBMITTED_PENDING_RESULT"


def test_step_waits_for_challenge_and_then_returns_evidence():
    clicks = []
    browser = FakeBrowser(account_id="account-1", challenge="CAPTCHA")
    service = RegistrationCompletionService(
        challenge_waiter=RegistrationChallengeWaiter(
            poll_seconds=0,
            timeout_seconds=1,
            clock=lambda: 0,
            sleeper=lambda seconds: None,
        )
    )
    state = CompletionState(submitted=True)

    with_challenge = service.step(
        data=data(phase="SUBMITTED"),
        browser=browser,
        checkpoint=clicks.append,
        state=state,
    )
    after_clear = service.step(
        data=data(phase="SUBMITTED"),
        browser=browser,
        checkpoint=clicks.append,
        state=with_challenge.state,
    )

    assert browser.front_calls == 1
    assert clicks[0]["current_step"] == "WAITING_CAPTCHA"
    assert after_clear.receipt.status == "REGISTERED"
    assert after_clear.receipt.checkpoint["external_evidence_ref"] == "account-1"
    assert after_clear.state.submitted is True


def test_step_verifies_email_before_accepting_evidence():
    verifier = Verifier("VERIFIED")
    browser = FakeBrowser(account_id="account-1", email=True)
    service = RegistrationCompletionService(email_verifier=verifier)
    state = CompletionState(submitted=True)
    checkpoints = []

    result = service.step(
        data=data(phase="SUBMITTED", submitted_at="2026-12-06T03:00:00+00:00"),
        browser=browser,
        checkpoint=checkpoints.append,
        state=state,
    )

    assert verifier.calls == 1
    assert result.state.email_verified is True
    assert result.receipt is None
    assert checkpoints[-1]["phase"] == "EMAIL_VERIFIED"


def test_step_never_clicks_more_than_two_post_submit_controls():
    browser = FakeBrowser(account_id=None, buttons=("Verify",))
    service = RegistrationCompletionService()
    checkpoints = []
    state = CompletionState(submitted=True)
    for _ in range(4):
        result = service.step(
            data=data(phase="SUBMITTED"),
            browser=browser,
            checkpoint=checkpoints.append,
            state=state,
        )
        state = result.state

    assert browser.clicks == ["Verify", "Verify"]
    assert state.post_submit_continue_count == 2


def test_run_completion_returns_unknown_without_evidence_or_action():
    browser = FakeBrowser(account_id=None)
    receipt = run_completion(
        service=RegistrationCompletionService(),
        data=data(phase="SUBMITTED"),
        browser=browser,
        checkpoint=lambda value: None,
        state=CompletionState(submitted=True),
        max_steps=2,
    )

    assert isinstance(receipt, RegistrationReceipt)
    assert receipt.status == "NEEDS_MANUAL_REVIEW"
    assert receipt.checkpoint["current_step"] == "HANDOFF_SUBMISSION_UNKNOWN"
```

- [ ] **Step 2: Run the completion tests to verify they fail**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_completion.py -q
```

Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement the completion service**

Create `backend/app/automation/registration_completion.py`:

```python
"""Shared, replay-safe post-submission coordination for registration adapters."""

from dataclasses import dataclass, replace
from types import SimpleNamespace
from typing import Any, Callable

from app.automation.registration_challenge import RegistrationChallengeWaiter
from app.automation.registration_checkpoint import (
    checkpoint_submitted_at,
    load_automation_checkpoint,
    merge_automation_checkpoint,
)
from app.automation.registration_contracts import (
    RegistrationData,
    RegistrationReceipt,
    registration_handoff,
)

_CONTINUE_LABELS = frozenset(
    {"verify", "confirm", "continue", "验证", "确认", "继续"}
)


@dataclass(frozen=True)
class CompletionState:
    submitted: bool = False
    email_verified: bool = False
    post_submit_continue_count: int = 0


@dataclass(frozen=True)
class CompletionResult:
    state: CompletionState
    receipt: RegistrationReceipt | None = None
    waited: bool = False


def _state_from_checkpoint(checkpoint: dict[str, Any]) -> CompletionState:
    stored = load_automation_checkpoint(checkpoint)
    submitted = stored.phase in {"SUBMITTED", "EMAIL_VERIFIED", "COMPLETED"} or (
        checkpoint.get("last_external_action") == "SUBMITTING"
    )
    return CompletionState(
        submitted=submitted,
        email_verified=stored.email_verified,
        post_submit_continue_count=stored.post_submit_continue_count,
    )


def _observe(browser, data: RegistrationData):
    structured = getattr(browser, "observe_structured", None)
    if callable(structured):
        return structured(
            sensitive_values=(data.login_name, data.secret)
        )
    raw = browser.observe(sensitive_values=(data.login_name, data.secret))
    signals = raw.get("signals") or {}
    if isinstance(signals, dict):
        signals = SimpleNamespace(**signals)
    return SimpleNamespace(
        signals=signals,
        controls=tuple(
            SimpleNamespace(
                label=item.get("label", ""),
                input_type=item.get("input_type"),
                maxlength=None,
                autocomplete=None,
                frame_path=item.get("frame_path", ""),
            )
            for item in raw.get("controls", ())
        ),
        buttons=tuple(
            SimpleNamespace(
                label=label, enabled=True, frame_path=""
            )
            for label in raw.get("buttons", ())
        ),
    )


class RegistrationCompletionService:
    def __init__(
        self,
        *,
        email_verifier=None,
        email_timeout_seconds: int = 180,
        challenge_waiter: RegistrationChallengeWaiter | None = None,
    ):
        self.email_verifier = email_verifier
        self.email_timeout_seconds = email_timeout_seconds
        self.challenge_waiter = challenge_waiter or RegistrationChallengeWaiter()

    def restore(self, *, data: RegistrationData, browser) -> CompletionState:
        state = _state_from_checkpoint(data.checkpoint)
        if state.submitted and getattr(browser, "stage", "") in {"", "OPENED"}:
            browser.stage = "SUBMITTED_PENDING_RESULT"
        return state

    def step(
        self,
        *,
        data: RegistrationData,
        browser,
        checkpoint: Callable[[dict[str, Any]], None],
        state: CompletionState,
        success_marker: str | None = None,
    ) -> CompletionResult:
        kind = self.challenge_waiter.detect(browser)
        if kind is not None:
            wait = self.challenge_waiter.wait(
                browser=browser, checkpoint=checkpoint, kind=kind
            )
            if wait.outcome == "CLEARED":
                return CompletionResult(state, waited=True)
            return CompletionResult(
                state,
                registration_handoff(
                    f"HANDOFF_{kind}",
                    data.portal_url,
                    last_external_action="SUBMITTING",
                ),
                waited=True,
            )

        observation = _observe(browser, data)
        if not state.email_verified and observation.signals.email_verification:
            if self.email_verifier is None or data.mailbox is None:
                return CompletionResult(
                    state,
                    registration_handoff(
                        "HANDOFF_EMAIL_NOT_AUTHORIZED",
                        data.portal_url,
                        last_external_action="SUBMITTING",
                    ),
                )
            submitted_at = checkpoint_submitted_at(data.checkpoint)
            enriched = replace(
                data,
                checkpoint=merge_automation_checkpoint(
                    data.checkpoint,
                    {
                        "phase": "SUBMITTED",
                        "submitted_at": submitted_at,
                        "email_verified": state.email_verified,
                    },
                ),
            )
            outcome = self.email_verifier.verify(
                data=enriched,
                browser=browser,
                checkpoint=checkpoint,
                timeout_seconds=self.email_timeout_seconds,
            )
            if outcome != "VERIFIED":
                return CompletionResult(
                    state,
                    registration_handoff(
                        f"HANDOFF_{outcome}",
                        data.portal_url,
                        last_external_action="SUBMITTING",
                    ),
                    waited=True,
                )
            state = replace(state, email_verified=True)
            checkpoint(
                {
                    "phase": "EMAIL_VERIFIED",
                    "email_verified": True,
                    "submitted_at": data.checkpoint.get("submitted_at"),
                }
            )
            return CompletionResult(state, waited=True)

        evidence_method = getattr(browser, "registration_evidence", None)
        if callable(evidence_method):
            evidence = evidence_method(success_marker)
        else:
            evidence = browser.registration_account_id(success_marker)
        if evidence:
            checkpoint(
                {
                    "current_step": "COMPLETED",
                    "external_evidence_ref": evidence,
                    "phase": "COMPLETED",
                    "email_verified": state.email_verified,
                }
            )
            return CompletionResult(
                state,
                RegistrationReceipt(
                    "REGISTERED",
                    {
                        "current_step": "COMPLETED",
                        "external_evidence_ref": evidence,
                        "last_external_action": "SUBMITTING",
                    },
                ),
            )

        buttons = [
            button
            for button in observation.buttons
            if button.enabled
            and " ".join(button.label.split()).casefold()
            in _CONTINUE_LABELS
        ]
        if len(buttons) == 1 and state.post_submit_continue_count < 2:
            next_count = state.post_submit_continue_count + 1
            checkpoint(
                {
                    "current_step": "POST_SUBMIT_CONTINUE",
                    "post_submit_continue_count": next_count,
                    "phase": "SUBMITTED",
                }
            )
            browser.click(
                [buttons[0].label], frame_path=buttons[0].frame_path
            )
            return CompletionResult(
                replace(state, post_submit_continue_count=next_count)
            )
        return CompletionResult(state)


def run_completion(
    *,
    service: RegistrationCompletionService,
    data: RegistrationData,
    browser,
    checkpoint: Callable[[dict[str, Any]], None],
    state: CompletionState,
    success_marker: str | None = None,
    max_steps: int = 6,
) -> RegistrationReceipt:
    for _ in range(max_steps):
        result = service.step(
            data=data,
            browser=browser,
            checkpoint=checkpoint,
            state=state,
            success_marker=success_marker,
        )
        state = result.state
        if result.receipt is not None:
            return result.receipt
        wait = getattr(browser, "wait", None)
        if callable(wait):
            wait(1)
    return registration_handoff(
        "HANDOFF_SUBMISSION_UNKNOWN",
        data.portal_url,
        last_external_action="SUBMISSION_UNKNOWN",
    )
```

- [ ] **Step 4: Run the completion tests**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_completion.py -q
```

Expected: PASS.

- [ ] **Step 5: Integrate the completion service into the deterministic adapter**

Replace `backend/app/automation/registration_adapters.py` with:

```python
from datetime import datetime, timezone

from app.automation.registration_completion import (
    CompletionState,
    RegistrationCompletionService,
    run_completion,
)
from app.automation.registration_contracts import (
    RegistrationAutomationError,
    RegistrationFieldMapping,
    RegistrationReceipt,
    registration_handoff,
)


class LabelFormRegistrationAdapter:
    def __init__(
        self,
        *,
        mapping: RegistrationFieldMapping | None = None,
        completion: RegistrationCompletionService | None = None,
    ):
        self.mapping = mapping or RegistrationFieldMapping()
        self.completion = completion or RegistrationCompletionService()

    def execute(self, data, browser, checkpoint):
        state = self.completion.restore(data=data, browser=browser)
        if state.submitted:
            return run_completion(
                service=self.completion,
                data=data,
                browser=browser,
                checkpoint=checkpoint,
                state=state,
            )
        checkpoint({"current_step": "OPENING_PORTAL"})
        browser.open(data.portal_url)
        browser.stage = "OPENED"
        return self._continue(data, browser, checkpoint)

    def resume(self, data, browser, checkpoint):
        return self._continue(data, browser, checkpoint)

    def _continue(self, data, browser, checkpoint):
        state = self.completion.restore(data=data, browser=browser)
        if state.submitted or browser.stage == "SUBMITTED_PENDING_RESULT":
            return run_completion(
                service=self.completion,
                data=data,
                browser=browser,
                checkpoint=checkpoint,
                state=state,
            )
        challenge = self.completion.challenge_waiter.detect(browser)
        if challenge:
            wait = self.completion.challenge_waiter.wait(
                browser=browser, checkpoint=checkpoint, kind=challenge
            )
            if wait.outcome != "CLEARED":
                return self._intervene(data, browser, challenge)
        if browser.stage == "SUBMITTING_REGISTRATION":
            return self._unknown(data)

        try:
            checkpoint({"current_step": "FILLING_IDENTITY"})
            browser.fill(
                self.mapping.given_name_labels, data.profile["given_name"]
            )
            browser.fill(
                self.mapping.family_name_labels, data.profile["family_name"]
            )
            checkpoint({"current_step": "FILLING_ACCOUNT"})
            browser.fill(self.mapping.email_labels, data.login_name)
            browser.fill(self.mapping.password_labels, data.secret)
            browser.fill(self.mapping.confirm_password_labels, data.secret)
            browser.stage = "FORM_FILLED"
            submitted_at = (
                data.checkpoint.get("submitted_at")
                or datetime.now(timezone.utc).isoformat()
            )
            submission_checkpoint = {
                "current_step": "SUBMITTING_REGISTRATION",
                "last_external_action": "SUBMITTING",
                "phase": "SUBMITTED",
                "submitted_at": submitted_at,
                "email_verified": False,
            }
            checkpoint(submission_checkpoint)
            data.checkpoint.update(submission_checkpoint)
            browser.stage = "SUBMITTING_REGISTRATION"
            browser.click(self.mapping.register_labels)
            browser.stage = "SUBMITTED_PENDING_RESULT"
        except RegistrationAutomationError as exc:
            if exc.retryable:
                raise
            if browser.stage in {
                "SUBMITTING_REGISTRATION",
                "SUBMITTED_PENDING_RESULT",
            }:
                return self._unknown(data)
            return self._intervene(data, browser, "FORM_CHANGED")

        state = CompletionState(
            submitted=True,
            email_verified=False,
            post_submit_continue_count=0,
        )
        return run_completion(
            service=self.completion,
            data=data,
            browser=browser,
            checkpoint=checkpoint,
            state=state,
        )

    def _intervene(self, data, browser, kind, *, last_external_action=None):
        checkpoint = {"manual_url": data.portal_url}
        if last_external_action is not None:
            checkpoint["last_external_action"] = last_external_action
        return RegistrationReceipt(
            "NEEDS_MANUAL_REVIEW",
            browser.intervene(kind, checkpoint),
        )

    def _unknown(self, data):
        return registration_handoff(
            "HANDOFF_SUBMISSION_UNKNOWN",
            data.portal_url,
            last_external_action="SUBMISSION_UNKNOWN",
        )
```

- [ ] **Step 6: Extend the deterministic adapter test fake**

In `backend/tests/test_registration_browser_adapter.py`, add to `FakeVisibleBrowser.__init__`:

```python
        self.stage = ""
```

Add methods:

```python
    def observe_structured(self, *, sensitive_values=()):
        return type(
            "Observation",
            (),
            {
                "signals": type(
                    "Signals",
                    (),
                    {
                        "email_verification": False,
                        "captcha": False,
                        "mfa": False,
                        "consent_required": False,
                    },
                )(),
                "controls": (),
                "buttons": (),
            },
        )()

    def registration_evidence(self, success_marker=None):
        return self.registration_account_id(success_marker)

    def challenge_kind(self, *, prefer_email=True):
        return None

    def wait(self, max_seconds):
        pass
```

Update `test_visible_steps_and_intervention_keep_handoff` to force the pre-submit challenge without waiting: replace the adapter construction with:

```python
    from app.automation.registration_challenge import RegistrationChallengeWaiter

    adapter = LabelFormRegistrationAdapter(
        completion=RegistrationCompletionService(
            challenge_waiter=RegistrationChallengeWaiter(
                poll_seconds=0,
                timeout_seconds=0,
                clock=lambda: 0,
                sleeper=lambda seconds: None,
            )
        )
    )
```

and import `RegistrationCompletionService` at the top. The test then expects `HANDOFF_CAPTCHA`.

- [ ] **Step 7: Integrate completion and checkpoint restore into the AI adapter**

In `backend/app/automation/registration_ai.py`, add the import:

```python
from app.automation.registration_completion import (
    CompletionState,
    RegistrationCompletionService,
)
```

Change the constructor:

```python
    def __init__(
        self,
        *,
        model,
        policy=None,
        max_steps: int = 12,
        timeout_seconds: int = 120,
        email_verifier=None,
        email_timeout_seconds: int = 180,
        clock=None,
        completion: RegistrationCompletionService | None = None,
    ):
        self.model = model
        self.policy = policy or RegistrationActionPolicy(max_steps=max_steps)
        self.timeout_seconds = timeout_seconds
        self.email_verifier = email_verifier
        self.email_timeout_seconds = email_timeout_seconds
        self.clock = clock or time.monotonic
        self.completion = completion or RegistrationCompletionService(
            email_verifier=email_verifier,
            email_timeout_seconds=email_timeout_seconds,
        )
```

Replace `execute` and `resume` with:

```python
    def execute(self, data, browser, checkpoint):
        state = self.completion.restore(data=data, browser=browser)
        if state.submitted:
            return self._run_post_submit(data, browser, checkpoint, state)
        checkpoint({"current_step": "OPENING_PORTAL"})
        browser.open(data.portal_url)
        return self._run(data, browser, checkpoint)

    def resume(self, data, browser, checkpoint):
        state = self.completion.restore(data=data, browser=browser)
        if state.submitted:
            return self._run_post_submit(data, browser, checkpoint, state)
        return self._run(data, browser, checkpoint)

    def _run_post_submit(self, data, browser, checkpoint, state):
        started = getattr(self, "_post_submit_started", self.clock())
        invalid_actions = 0
        while True:
            if self.clock() - started >= self.timeout_seconds:
                return registration_handoff("HANDOFF_AI_TIMEOUT", data.portal_url)
            result = self.completion.step(
                data=data,
                browser=browser,
                checkpoint=checkpoint,
                state=state,
            )
            if result.waited:
                started = self.clock()
            state = result.state
            if result.receipt is not None:
                return result.receipt
            observation = browser.observe(
                sensitive_values=(data.login_name, data.secret)
            )
            raw_action = self.model.propose(observation)
            try:
                action = RegistrationAction.model_validate(raw_action)
            except ValidationError:
                invalid_actions += 1
                if invalid_actions > 2:
                    return registration_handoff(
                        "HANDOFF_AI_ACTION_REJECTED", data.portal_url
                    )
                continue
            if isinstance(action, FinishAction):
                final = self.completion.step(
                    data=data,
                    browser=browser,
                    checkpoint=checkpoint,
                    state=state,
                    success_marker=action.success_marker,
                )
                if final.receipt is not None:
                    return final.receipt
                return registration_handoff(
                    "HANDOFF_SUBMISSION_UNKNOWN",
                    data.portal_url,
                    last_external_action="SUBMISSION_UNKNOWN",
                )
            if (
                isinstance(action, ClickAction)
                and action.intent in {"verify", "continue"}
                and state.post_submit_continue_count < 2
            ):
                next_count = state.post_submit_continue_count + 1
                checkpoint(
                    {
                        "current_step": "POST_SUBMIT_CONTINUE",
                        "post_submit_continue_count": next_count,
                        "phase": "SUBMITTED",
                    }
                )
                state = CompletionState(
                    submitted=True,
                    email_verified=state.email_verified,
                    post_submit_continue_count=next_count,
                )
                self._click(browser, action.labels, action.frame_path)
                continue
            return registration_handoff(
                "HANDOFF_SUBMISSION_UNKNOWN",
                data.portal_url,
                last_external_action="SUBMISSION_UNKNOWN",
            )
```

Add `from datetime import datetime, timezone` to the imports.

In `_run`, after `started = self.clock()` add:

```python
        self._post_submit_started = started
        invalid_actions = 0
```

Replace the top submission guard in `_run`:

```python
        state = self.completion.restore(data=data, browser=browser)
        if state.submitted:
            return self._run_post_submit(data, browser, checkpoint, state)
```

Delete the now-unused `email_verified` and `post_submit_clicks` local variables from `_run`. Replace the per-iteration intervention block with:

```python
            waiter_kind = self.completion.challenge_waiter.detect(browser)
            if waiter_kind:
                wait = self.completion.challenge_waiter.wait(
                    browser=browser, checkpoint=checkpoint, kind=waiter_kind
                )
                started = self.clock()
                if wait.outcome != "CLEARED":
                    return registration_handoff(
                        f"HANDOFF_{waiter_kind}", data.portal_url
                    )
```

Replace the action-validation exception block with:

```python
            except RegistrationAutomationError as exc:
                if exc.retryable:
                    raise
                invalid_actions += 1
                if invalid_actions > 2:
                    return registration_handoff(
                        "HANDOFF_AI_ACTION_REJECTED", data.portal_url
                    )
                continue
            except ValidationError:
                invalid_actions += 1
                if invalid_actions > 2:
                    return registration_handoff(
                        "HANDOFF_AI_ACTION_REJECTED", data.portal_url
                    )
                continue
```

Remove these three blocks from `_run` entirely, because `_run_post_submit` now owns all post-submit work:

```python
            if isinstance(action, FinishAction):
                if not submitted:
                    return registration_handoff(
                        "HANDOFF_AI_ACTION_REJECTED", data.portal_url
                    )
                receipt = self._finish(data, browser, action.success_marker)
                if receipt.status == "REGISTERED" or not observation.get(
                    "signals", {}
                ).get("email_verification"):
                    return receipt
```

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
                    started = self.clock()
                    continue
                return registration_handoff(
                    f"HANDOFF_{outcome}",
                    data.portal_url,
                    last_external_action="SUBMITTING",
                )
```

```python
            if submitted:
                if (
                    isinstance(action, ClickAction)
                    and action.intent in {"verify", "continue"}
                    and post_submit_clicks < 2
                ):
                    post_submit_clicks += 1
                    self._click(browser, action.labels, action.frame_path)
                    continue
                return registration_handoff(
                    "HANDOFF_SUBMISSION_UNKNOWN",
                    data.portal_url,
                    last_external_action="SUBMISSION_UNKNOWN",
                )
```

In the registration-click branch, replace the checkpoint call with:

```python
                submitted_at = (
                    data.checkpoint.get("submitted_at")
                    or datetime.now(timezone.utc).isoformat()
                )
                submission_checkpoint = {
                    "current_step": "SUBMITTING_REGISTRATION",
                    "last_external_action": "SUBMITTING",
                    "phase": "SUBMITTED",
                    "submitted_at": submitted_at,
                    "email_verified": False,
                }
                checkpoint(submission_checkpoint)
                data.checkpoint.update(submission_checkpoint)
```

After the click, replace `submitted = True` with:

```python
                    return self._run_post_submit(
                        data,
                        browser,
                        checkpoint,
                        CompletionState(
                            submitted=True,
                            email_verified=False,
                            post_submit_continue_count=0,
                        ),
                    )
```

The existing `submitted` flag and the `if submitted:` branches are deleted from `_run` because post-submit work now lives in `_run_post_submit`.

- [ ] **Step 8: Update the AI tests for injected challenge timing**

In `backend/tests/test_registration_ai.py`, import:

```python
from app.automation.registration_challenge import RegistrationChallengeWaiter
```

In `test_ai_stops_before_model_call_on_browser_challenge`, construct:

```python
    result = AIRegistrationAdapter(
        model=model,
        completion=RegistrationCompletionService(
            challenge_waiter=RegistrationChallengeWaiter(
                poll_seconds=0, timeout_seconds=0
            )
        ),
    ).execute(registration_data(), browser, lambda value: None)
```

In `test_ai_post_click_captcha_keeps_submitting_marker`, construct the adapter with the same zero-timeout waiter.

In `test_ai_allows_post_submit_verify_click`, change the browser to require the finish marker before evidence appears:

```python
    browser = SafetyBrowser(
        account_id=None, success_markers={"Account created"}
    )
```

After the verify click, the next model action is `FinishAction`; `_run_post_submit` re-runs completion with that marker and accepts the evidence.

- [ ] **Step 9: Run the adapter and AI tests**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest \
  tests/test_registration_completion.py \
  tests/test_registration_browser_adapter.py \
  tests/test_registration_ai.py \
  tests/test_registration_safety_regressions.py -q
```

Expected: PASS.

- [ ] **Step 10: Commit**

```bash
git add \
  backend/app/automation/registration_completion.py \
  backend/app/automation/registration_adapters.py \
  backend/app/automation/registration_ai.py \
  backend/app/automation/registration_contracts.py \
  backend/tests/test_registration_completion.py \
  backend/tests/test_registration_browser_adapter.py \
  backend/tests/test_registration_ai.py
git commit -m "feat: add shared registration completion service

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 5: Re-claim and resume submitted tasks safely

**Files:**
- Modify: `backend/app/services/registration_workflow.py`
- Modify: `backend/app/workers/registration_worker.py`
- Modify: `backend/app/automation/registration_executor.py`
- Modify: `backend/tests/test_registration_worker.py`
- Modify: `backend/tests/test_registration_safety_regressions.py`

**Interfaces:**
- Consumes: `load_automation_checkpoint` from Task 1 and `RegistrationCompletionService.restore` from Task 4.
- Produces: `RegistrationWorkflowService._submission_resume_ready(task) -> bool` and a stricter `can_resume_handoff`.
- Produces: worker SQL claim branch for `PENDING` + `current_step="RESUMING"` + `last_external_action="SUBMITTING"` + non-null `browser_handoff_id`, revalidated against the checkpoint inside `execute_claimed`.
- Produces: executor stage restoration from the persisted checkpoint before `resume`.

- [ ] **Step 1: Write the failing workflow and worker tests**

Append to `backend/tests/test_registration_worker.py`:

```python
def test_worker_reclaims_explicitly_resumed_submitted_task(db_engine, db_session, task):
    task.task_status = "PENDING"
    task.current_step = "RESUMING"
    task.last_external_action = "SUBMITTING"
    task.browser_handoff_id = "handoff-1"
    task.automation_checkpoint = {
        "schema_version": 1,
        "phase": "SUBMITTED",
        "submitted_at": "2026-12-06T03:00:00+00:00",
        "email_verified": False,
    }
    db_session.commit()
    executed = []

    def execute(claimed, session):
        executed.append(claimed.id)
        return RegistrationExecutionResult(
            "REGISTERED",
            checkpoint={"external_evidence_ref": "resumed-account"},
        )

    worker = RegistrationWorker(
        db_engine, worker_id="worker-resumed", executor=execute
    )

    assert worker.run_once() is True
    assert executed == [task.id]
    completed = refresh_task(db_session, task.id)
    assert completed.task_status == "REGISTERED"
    assert completed.last_external_action == "SUBMITTING"


def test_worker_never_reclaims_submission_unknown(db_engine, db_session, task):
    task.task_status = "SUBMISSION_UNKNOWN"
    task.current_step = "RESUMING"
    task.last_external_action = "SUBMISSION_UNKNOWN"
    task.browser_handoff_id = "handoff-1"
    db_session.commit()
    executed = []

    worker = RegistrationWorker(
        db_engine,
        worker_id="worker-unknown",
        executor=lambda claimed, session: executed.append(claimed.id),
    )

    assert worker.run_once() is False
    assert executed == []
    assert refresh_task(db_session, task.id).task_status == "SUBMISSION_UNKNOWN"


def test_worker_does_not_reclaim_submitted_task_without_handoff(
    db_engine, db_session, task
):
    task.task_status = "PENDING"
    task.current_step = "RESUMING"
    task.last_external_action = "SUBMITTING"
    task.browser_handoff_id = None
    task.automation_checkpoint = {
        "schema_version": 1,
        "phase": "SUBMITTED",
        "submitted_at": "2026-12-06T03:00:00+00:00",
    }
    db_session.commit()

    worker = RegistrationWorker(
        db_engine,
        worker_id="worker-no-handoff",
        executor=lambda claimed, session: pytest.fail("must not execute"),
    )

    assert worker.run_once() is False


def test_claimed_submission_with_incomplete_checkpoint_becomes_unknown(
    db_engine, db_session, task
):
    task.task_status = "PENDING"
    task.current_step = "RESUMING"
    task.last_external_action = "SUBMITTING"
    task.browser_handoff_id = "handoff-1"
    task.automation_checkpoint = {"schema_version": 1, "phase": "FORM"}
    db_session.commit()

    worker = RegistrationWorker(
        db_engine,
        worker_id="worker-incomplete",
        executor=lambda claimed, session: pytest.fail("must not execute"),
    )

    assert worker.claim_next() == task.id
    worker.execute_claimed(task.id)

    recovered = refresh_task(db_session, task.id)
    assert recovered.task_status == "SUBMISSION_UNKNOWN"
    assert recovered.worker_id is None
    assert recovered.retryable is False
```

Append to `backend/tests/test_registration_safety_regressions.py`:

```python
def test_resume_rejects_submitted_task_without_checkpoint():
    task = RegistrationTask(
        task_status="NEEDS_MANUAL_REVIEW",
        current_step="HANDOFF_CAPTCHA",
        last_external_action="SUBMITTING",
        browser_handoff_id="handoff-1",
        automation_checkpoint=None,
    )

    with pytest.raises(AppError, match="人工接管"):
        RegistrationWorkflowService().resume_handoff(task, actor_id="user-1")
```

- [ ] **Step 2: Run the new tests to verify they fail**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest \
  tests/test_registration_worker.py::test_worker_reclaims_explicitly_resumed_submitted_task \
  tests/test_registration_worker.py::test_worker_never_reclaims_submission_unknown \
  tests/test_registration_worker.py::test_worker_does_not_reclaim_submitted_task_without_handoff \
  tests/test_registration_worker.py::test_claimed_submission_with_incomplete_checkpoint_becomes_unknown \
  tests/test_registration_safety_regressions.py::test_resume_rejects_submitted_task_without_checkpoint -q
```

Expected: FAIL: the worker excludes every `SUBMITTING` task, and `resume_handoff` currently accepts a submitted task with no checkpoint.

- [ ] **Step 3: Require a valid checkpoint before resuming a submitted task**

In `backend/app/services/registration_workflow.py`, add:

```python
from app.automation.registration_checkpoint import load_automation_checkpoint
```

Replace `can_resume_handoff` with:

```python
    @staticmethod
    def _submission_resume_ready(task: RegistrationTask) -> bool:
        checkpoint = load_automation_checkpoint(task.automation_checkpoint)
        return (
            bool(task.browser_handoff_id)
            and checkpoint.phase in {"SUBMITTED", "EMAIL_VERIFIED"}
            and checkpoint.submitted_at is not None
        )

    def can_resume_handoff(self, task: RegistrationTask) -> bool:
        nonresumable = {
            "HANDOFF_ROBOTS",
            "HANDOFF_ADAPTER_NOT_REGISTERED",
            "HANDOFF_DATA_INCOMPLETE",
            "HANDOFF_SESSION_EXPIRED",
            "HANDOFF_SUBMISSION_UNKNOWN",
            "HANDOFF_PREFLIGHT",
            "HANDOFF_MANUAL_REVIEW",
        }
        common = (
            task.task_status == "NEEDS_MANUAL_REVIEW"
            and (task.current_step or "").startswith("HANDOFF_")
            and task.current_step not in nonresumable
        )
        if not common:
            return False
        if task.last_external_action == "SUBMITTING":
            return self._submission_resume_ready(task)
        return task.last_external_action in {None, "SUBMITTING"}
```

- [ ] **Step 4: Allow only the explicit post-submit resume branch in the worker**

In `backend/app/workers/registration_worker.py`, add:

```python
from app.automation.registration_checkpoint import load_automation_checkpoint
```

Replace `_claimable` and the `claim_next` candidate predicate with one shared expression:

```python
    def _claim_filter(self, now):
        normal = and_(
            self._has_no_unknown_submission(),
            or_(
                and_(
                    RegistrationTask.task_status == "PENDING",
                    or_(
                        RegistrationTask.available_at.is_(None),
                        RegistrationTask.available_at <= now,
                    ),
                ),
                and_(
                    RegistrationTask.task_status == "PROCESSING",
                    RegistrationTask.lease_expires_at.is_not(None),
                    RegistrationTask.lease_expires_at < now,
                ),
            ),
        )
        explicit_submission_resume = and_(
            RegistrationTask.task_status == "PENDING",
            RegistrationTask.current_step == "RESUMING",
            RegistrationTask.last_external_action == "SUBMITTING",
            RegistrationTask.browser_handoff_id.is_not(None),
            or_(
                RegistrationTask.available_at.is_(None),
                RegistrationTask.available_at <= now,
            ),
        )
        return and_(
            RegistrationTask.cancel_requested.is_(False),
            or_(normal, explicit_submission_resume),
        )

    def _claimable(self, task_id, now):
        return and_(RegistrationTask.id == task_id, self._claim_filter(now))
```

In `claim_next`, replace the `.where(...)` argument with:

```python
                .where(self._claim_filter(now))
```

In `execute_claimed`, replace:

```python
                if task.last_external_action in _SUBMISSION_ACTIONS:
                    logger.warning(
                        "注册任务存在未知提交动作，停止自动重放 task_id=%s", task_id
                    )
                    return
```

with:

```python
                if task.last_external_action in _SUBMISSION_ACTIONS:
                    if not self._submission_resume_ready(task):
                        logger.warning(
                            "注册任务缺少安全恢复条件，停止自动重放 task_id=%s",
                            task_id,
                        )
                        self._save_failure(
                            task_id,
                            code="REGISTRATION_RECOVERY_NOT_ELIGIBLE",
                            message="提交后恢复缺少完整检查点或浏览器会话",
                            retryable=False,
                        )
                        return
```

Add the helper:

```python
    @staticmethod
    def _submission_resume_ready(task: RegistrationTask) -> bool:
        checkpoint = load_automation_checkpoint(task.automation_checkpoint)
        return (
            task.last_external_action == "SUBMITTING"
            and bool(task.browser_handoff_id)
            and checkpoint.phase in {"SUBMITTED", "EMAIL_VERIFIED"}
            and checkpoint.submitted_at is not None
        )
```

- [ ] **Step 5: Restore the browser stage from the checkpoint in the executor**

In `backend/app/automation/registration_executor.py`, add:

```python
from app.automation.registration_checkpoint import load_automation_checkpoint
```

In `execute`, before `if handoff_id in self._handoffs: browser = ...`, add:

```python
        checkpoint_state = load_automation_checkpoint(data.checkpoint)
        persisted_phase = checkpoint_state.phase
```

After the browser is selected and before `decision.resume(...)`, add:

```python
            if (
                handoff_id in self._handoffs
                and persisted_phase in {"SUBMITTED", "EMAIL_VERIFIED"}
                and getattr(browser, "stage", "") in {"", "OPENED"}
            ):
                browser.stage = "SUBMITTED_PENDING_RESULT"
```

- [ ] **Step 6: Add the executor no-open regression test**

Append to `backend/tests/test_registration_safety_regressions.py`:

```python
def test_submitted_resume_uses_existing_browser_without_opening_portal():
    from app.automation.registration_completion import (
        RegistrationCompletionService,
    )
    from app.automation.registration_challenge import RegistrationChallengeWaiter

    class ResumedBrowser(SafetyBrowser):
        def observe_structured(self, *, sensitive_values=()):
            return type(
                "Observation",
                (),
                {
                    "signals": type(
                        "Signals",
                        (),
                        {
                            "email_verification": False,
                            "captcha": False,
                            "mfa": False,
                            "consent_required": False,
                        },
                    )(),
                    "controls": (),
                    "buttons": (),
                },
            )()

    class ResumedAdapter(LabelFormRegistrationAdapter):
        def __init__(self):
            super().__init__(
                completion=RegistrationCompletionService(
                    challenge_waiter=RegistrationChallengeWaiter(
                        poll_seconds=0,
                        timeout_seconds=0,
                        clock=lambda: 0,
                        sleeper=lambda seconds: None,
                    )
                )
            )

    browser = ResumedBrowser(account_id="account-resumed")
    task = SimpleNamespace(
        id="task-resume",
        portal_id="portal-1",
        browser_handoff_id="handoff-1",
        automation_checkpoint={
            "schema_version": 1,
            "phase": "SUBMITTED",
            "submitted_at": "2026-12-06T03:00:00+00:00",
        },
    )
    data = replace(
        registration_data(),
        checkpoint=dict(task.automation_checkpoint),
    )
    provider = SimpleNamespace(load=lambda claimed, session: data)
    executor = RegistrationAutomationExecutor(
        preflight=SimpleNamespace(evaluate=lambda portal: ResumedAdapter()),
        provider=provider,
        adapters=SimpleNamespace(),
        browser_factory=lambda **kwargs: pytest.fail("must reuse handoff"),
    )
    executor._handoffs["handoff-1"] = (browser, ResumedAdapter())
    session = SimpleNamespace(
        get=lambda model, key: SimpleNamespace(
            final_url="https://register.example/start"
        )
    )

    result = executor.execute(task, session, lambda value: None)

    assert result.status == "REGISTERED"
    assert browser.open_calls == 0
    assert browser.submit_calls == 0
```

Add `from dataclasses import replace` to the imports at the top of `test_registration_safety_regressions.py`.

- [ ] **Step 7: Run the worker, workflow, and executor tests**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest \
  tests/test_registration_worker.py \
  tests/test_registration_safety_regressions.py \
  tests/test_registration_ai.py \
  tests/test_registration_handoff_api.py -q
```

Expected: PASS.

- [ ] **Step 8: Commit**

```bash
git add \
  backend/app/services/registration_workflow.py \
  backend/app/workers/registration_worker.py \
  backend/app/automation/registration_executor.py \
  backend/tests/test_registration_worker.py \
  backend/tests/test_registration_safety_regressions.py
git commit -m "fix: resume submitted registration tasks safely

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 6: Expose manual review for unknown and retry-exhausted tasks

**Files:**
- Modify: `backend/app/schemas/registration.py`
- Modify: `backend/app/services/registration.py`
- Modify: `backend/app/api/v1/registration.py`
- Modify: `backend/tests/test_registration_handoff_api.py`
- Modify: `frontend/src/api/registration.ts`
- Modify: `frontend/src/components/RegistrationHandoffDialog.vue`
- Modify: `frontend/src/views/registration/RegistrationView.vue`
- Modify: `frontend/src/views/registration/RegistrationHandoffFlow.test.ts`
- Modify: `frontend/src/components/RegistrationHandoffDialog.test.ts`
- Modify: `docs/api/v0.1-openapi.json`

**Interfaces:**
- Produces: `RegistrationHandoffResponse.browser_handoff_id: str | None`, `current_step: str`.
- Produces: `RegistrationService.get_handoff` accepting `SUBMISSION_UNKNOWN` and `NEEDS_MANUAL_REVIEW` with `current_step` in `HANDOFF_*`, `SUBMISSION_UNKNOWN`, or `RETRY_LIMIT_MANUAL_REVIEW`.
- Produces: frontend `needsHandoff(task)` and `openHandoff(taskId)`; challenge handoffs (`HANDOFF_CAPTCHA`, `HANDOFF_LOGIN`, `HANDOFF_MFA`) never auto-open the modal.

- [ ] **Step 1: Write the failing backend handoff tests**

Append to `backend/tests/test_registration_handoff_api.py`:

```python
def test_submission_unknown_handoff_is_queryable_without_browser_handoff_id(
    client, db_session, operator_context, handoff_task
):
    handoff_task.task_status = "SUBMISSION_UNKNOWN"
    handoff_task.current_step = "SUBMISSION_UNKNOWN"
    handoff_task.browser_handoff_id = None
    db_session.commit()

    response = client.get(f"/api/v1/registration/tasks/{handoff_task.id}/handoff")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["browser_handoff_id"] is None
    assert body["current_step"] == "SUBMISSION_UNKNOWN"
    assert body["resumable"] is False
    assert body["reason"] == "提交结果未知，请核查平台实际状态"


def test_retry_limit_handoff_is_queryable_for_manual_confirmation(
    client, db_session, operator_context, handoff_task
):
    handoff_task.task_status = "NEEDS_MANUAL_REVIEW"
    handoff_task.current_step = "RETRY_LIMIT_MANUAL_REVIEW"
    handoff_task.browser_handoff_id = None
    db_session.commit()

    response = client.get(f"/api/v1/registration/tasks/{handoff_task.id}/handoff")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["current_step"] == "RETRY_LIMIT_MANUAL_REVIEW"
    assert body["resumable"] is False
    assert "重试" in body["reason"]
```

- [ ] **Step 2: Run the backend tests to verify they fail**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest \
  tests/test_registration_handoff_api.py::test_submission_unknown_handoff_is_queryable_without_browser_handoff_id \
  tests/test_registration_handoff_api.py::test_retry_limit_handoff_is_queryable_for_manual_confirmation -q
```

Expected: FAIL with 404 or an assertion error on `browser_handoff_id`.

- [ ] **Step 3: Loosen the backend contract without losing safety**

In `backend/app/schemas/registration.py`, change:

```python
class RegistrationHandoffResponse(OutputModel):
    task_id: UUID
    reason: str
    manual_url: str
    browser_handoff_id: str | None
    current_step: str
    resumable: bool
```

In `backend/app/services/registration.py`, replace `get_handoff` with:

```python
    def get_handoff(
        self, task_id: str
    ) -> tuple[RegistrationTask, JournalSubmissionPortal]:
        task = self.get_task(task_id)
        step = task.current_step or ""
        step_allowed = (
            step.startswith("HANDOFF_")
            or step in {"SUBMISSION_UNKNOWN", "RETRY_LIMIT_MANUAL_REVIEW"}
        )
        status_allowed = task.task_status in {
            "NEEDS_MANUAL_REVIEW",
            "SUBMISSION_UNKNOWN",
        }
        if not step_allowed or not status_allowed:
            raise AppError(404, "RESOURCE_NOT_FOUND", "资源不存在")
        portal = self.db.get(JournalSubmissionPortal, task.portal_id)
        if portal is None:
            raise AppError(404, "RESOURCE_NOT_FOUND", "资源不存在")
        return task, portal
```

In `backend/app/api/v1/registration.py`, extend `_HANDOFF_REASONS`:

```python
    "HANDOFF_LOGIN": "需要完成平台登录",
    "HANDOFF_AI_TIMEOUT": "自动执行超时，请人工核查当前页面",
    "HANDOFF_EMAIL_NOT_AUTHORIZED": "未授权读取验证邮箱，请人工完成邮箱验证",
    "HANDOFF_EMAIL_TIMEOUT": "等待验证邮件超时，请人工核查邮箱",
    "HANDOFF_EMAIL_AMBIGUOUS": "验证邮件或验证码存在歧义，请人工确认",
    "HANDOFF_EMAIL_CONFIG_ERROR": "邮箱配置或网络异常，请检查后重试",
    "HANDOFF_TERMS_NOT_AUTHORIZED": "条款确认未授权，请人工核对",
    "HANDOFF_TRUST_EXPANSION_REQUIRED": "页面跳转到未受信域名，需要人工确认",
    "SUBMISSION_UNKNOWN": "提交结果未知，请核查平台实际状态",
    "RETRY_LIMIT_MANUAL_REVIEW": "自动重试已耗尽，请人工核查平台实际状态",
```

Replace the handoff endpoint body:

```python
    service = registration_service(db, principal, request)
    task, portal = service.get_handoff(str(task_id))
    step = task.current_step or "SUBMISSION_UNKNOWN"
    return RegistrationHandoffResponse(
        task_id=UUID(task.id),
        reason=_HANDOFF_REASONS.get(step, "需要人工接管"),
        manual_url=_safe_manual_url(portal.final_url),
        browser_handoff_id=task.browser_handoff_id,
        current_step=step,
        resumable=service.can_resume_handoff(task),
    )
```

- [ ] **Step 4: Regenerate the OpenAPI snapshot**

Run:

```bash
PYTHONPATH=backend .venv/bin/python scripts/export_openapi.py
```

Expected: `docs/api/v0.1-openapi.json` now shows `browser_handoff_id` as nullable.

- [ ] **Step 5: Run the backend handoff and OpenAPI tests**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest \
  tests/test_registration_handoff_api.py tests/test_openapi_generated.py -q
```

Expected: PASS.

- [ ] **Step 6: Write the failing frontend tests**

Replace the existing test in `frontend/src/views/registration/RegistrationHandoffFlow.test.ts` with these three tests (keep the file's existing imports and fixtures):

```typescript
const captchaHandoff = {
  task_id: 'task-1', reason: '需要完成验证码', manual_url: 'https://register.example/start',
  browser_handoff_id: 'handoff-1', current_step: 'HANDOFF_CAPTCHA', resumable: true,
}

const formChangedHandoff = {
  ...captchaHandoff,
  reason: '页面结构已变化，请人工核对后继续',
  current_step: 'HANDOFF_FORM_CHANGED',
}

it('does not auto-open the modal for a challenge handoff', async () => {
  vi.useFakeTimers()
  setActivePinia(createPinia())
  useAuthStore().setSession(operator, 'csrf')
  const currentTask = {
    ...handoffTask,
  }
  const adapter = vi.fn<AxiosAdapter>(async (config) => {
    if (config.url === '/registration/publishers') return success(config, { items: [] })
    if (config.url === '/registration/tasks') {
      return success(config, { items: [currentTask], page: 1, page_size: 20, total: 1 })
    }
    if (config.url === '/registration/tasks/task-1/handoff') {
      return success(config, captchaHandoff)
    }
    if (config.url === '/author-authorizations/options') {
      return success(config, { authors: [], users: [] })
    }
    throw new Error(`Unexpected request: ${config.method} ${config.url}`)
  })
  api.defaults.adapter = adapter
  const wrapper = mount(RegistrationView, {
    attachTo: document.body,
    global: { stubs: { teleport: true, transition: false } },
  })
  await flushPromises()
  await vi.advanceTimersByTimeAsync(2000)
  await flushPromises()

  expect(wrapper.find('[data-test="registration-handoff-dialog"]').exists()).toBe(false)
  expect(wrapper.find('[data-test="open-handoff-task-1"]').exists()).toBe(true)

  await wrapper.get('[data-test="open-handoff-task-1"]').trigger('click')
  await flushPromises()

  expect(wrapper.find('[data-test="registration-handoff-dialog"]').exists()).toBe(true)
  wrapper.unmount()
  vi.useRealTimers()
})

it('auto-opens a form-change handoff and resumes the same task', async () => {
  vi.useFakeTimers()
  setActivePinia(createPinia())
  useAuthStore().setSession(operator, 'csrf')
  let currentTask = { ...handoffTask, task_status: 'PENDING', current_step: 'PROCESSING' }
  const adapter = vi.fn<AxiosAdapter>(async (config) => {
    if (config.url === '/registration/publishers') return success(config, { items: [] })
    if (config.url === '/registration/tasks') {
      return success(config, { items: [currentTask], page: 1, page_size: 20, total: 1 })
    }
    if (config.url === '/registration/tasks/task-1/handoff') {
      return success(config, formChangedHandoff)
    }
    if (config.method === 'post' && config.url === '/registration/tasks/task-1/resume') {
      currentTask = { ...handoffTask, task_status: 'PENDING', current_step: 'RESUMING' }
      return success(config, currentTask)
    }
    if (config.url === '/author-authorizations/options') {
      return success(config, { authors: [], users: [] })
    }
    throw new Error(`Unexpected request: ${config.method} ${config.url}`)
  })
  api.defaults.adapter = adapter
  const wrapper = mount(RegistrationView, {
    attachTo: document.body,
    global: { stubs: { teleport: true, transition: false } },
  })
  await flushPromises()
  currentTask = { ...handoffTask }
  await vi.advanceTimersByTimeAsync(2000)
  await flushPromises()

  expect(wrapper.find('[data-test="registration-handoff-dialog"]').exists()).toBe(true)
  await wrapper.get('[data-test="resume-registration"]').trigger('click')
  await flushPromises()
  expect(wrapper.find('[data-test="registration-handoff-dialog"]').exists()).toBe(false)
  wrapper.unmount()
  vi.useRealTimers()
})

it('opens manual review for a submission-unknown task without a browser handoff', async () => {
  vi.useFakeTimers()
  setActivePinia(createPinia())
  useAuthStore().setSession(operator, 'csrf')
  const unknownTask = {
    ...handoffTask,
    task_status: 'SUBMISSION_UNKNOWN',
    current_step: 'SUBMISSION_UNKNOWN',
  }
  const unknownHandoff = {
    ...captchaHandoff,
    browser_handoff_id: null,
    current_step: 'SUBMISSION_UNKNOWN',
    resumable: false,
    reason: '提交结果未知，请核查平台实际状态',
  }
  const adapter = vi.fn<AxiosAdapter>(async (config) => {
    if (config.url === '/registration/publishers') return success(config, { items: [] })
    if (config.url === '/registration/tasks') {
      return success(config, { items: [unknownTask], page: 1, page_size: 20, total: 1 })
    }
    if (config.url === '/registration/tasks/task-1/handoff') {
      return success(config, unknownHandoff)
    }
    if (config.url === '/author-authorizations/options') {
      return success(config, { authors: [], users: [] })
    }
    throw new Error(`Unexpected request: ${config.method} ${config.url}`)
  })
  api.defaults.adapter = adapter
  const wrapper = mount(RegistrationView, {
    attachTo: document.body,
    global: { stubs: { teleport: true, transition: false } },
  })
  await flushPromises()
  await wrapper.get('[data-test="open-handoff-task-1"]').trigger('click')
  await flushPromises()

  expect(wrapper.find('[data-test="registration-handoff-dialog"]').exists()).toBe(true)
  expect(wrapper.find('[data-test="resume-registration"]').exists()).toBe(false)
  await wrapper.get('[data-test="manual-evidence"]').setValue('account-unknown-1')
  expect(
    wrapper.get('[data-test="confirm-manual-registration"]').attributes('disabled'),
  ).toBeUndefined()
  wrapper.unmount()
  vi.useRealTimers()
})
```

In `frontend/src/components/RegistrationHandoffDialog.test.ts`, add:

```typescript
it('hides resume when no browser handoff exists', async () => {
  const wrapper = mount(RegistrationHandoffDialog, {
    props: {
      handoff: {
        ...handoff,
        browser_handoff_id: null,
        current_step: 'SUBMISSION_UNKNOWN',
        resumable: false,
      },
    },
    global: { stubs: { teleport: true, transition: false } },
  })
  await flushPromises()

  expect(wrapper.find('[data-test="resume-registration"]').exists()).toBe(false)
  expect(wrapper.find('[data-test="confirm-manual-registration"]').exists()).toBe(true)
})
```

- [ ] **Step 7: Run the frontend tests to verify they fail**

Run:

```bash
npm --prefix frontend test -- RegistrationHandoffFlow.test.ts RegistrationHandoffDialog.test.ts
```

Expected: FAIL because `open-handoff-task-1` does not exist and challenge handoffs still auto-open.

- [ ] **Step 8: Implement the frontend contract and non-modal behavior**

In `frontend/src/api/registration.ts`, change:

```typescript
export interface RegistrationHandoff {
  task_id: string
  reason: string
  manual_url: string
  browser_handoff_id: string | null
  current_step: string
  resumable: boolean
}
```

In `frontend/src/views/registration/RegistrationView.vue`, add near `refreshHandoff`:

```typescript
const NON_MODAL_HANDOFF_STEPS = new Set([
  'HANDOFF_CAPTCHA',
  'HANDOFF_LOGIN',
  'HANDOFF_MFA',
])

function needsHandoff(task: RegistrationTask): boolean {
  const step = task.current_step ?? ''
  if (task.task_status === 'SUBMISSION_UNKNOWN') return true
  if (task.task_status !== 'NEEDS_MANUAL_REVIEW') return false
  return step.startsWith('HANDOFF_') || step === 'RETRY_LIMIT_MANUAL_REVIEW'
}

async function openHandoff(taskId: string): Promise<void> {
  const task = tasks.value.find((item) => item.id === taskId)
  if (!task || !needsHandoff(task)) return
  await refreshHandoff(task, { manual: true })
}
```

Replace `refreshHandoff` with:

```typescript
async function refreshHandoff(
  task = selectedTask.value,
  options: { manual?: boolean } = {},
): Promise<void> {
  if (!task || !needsHandoff(task)) {
    handoff.value = null
    handoffError.value = ''
    return
  }
  const step = task.current_step ?? ''
  const autoOpen = step.startsWith('HANDOFF_') && !NON_MODAL_HANDOFF_STEPS.has(step)
  if (!options.manual && !autoOpen) {
    handoff.value = null
    return
  }
  try {
    const response = await getRegistrationHandoff(task.id)
    const current = tasks.value.find((item) => item.id === task.id)
    if (current && needsHandoff(current)) {
      handoff.value = response
    }
  } catch {
    handoff.value = null
  }
}
```

In the task action row, add before the evidence button:

```html
              <button
                v-if="needsHandoff(item)"
                type="button"
                class="text-button"
                :data-test="`open-handoff-${item.id}`"
                @click="openHandoff(item.id)"
              >
                打开恢复入口
              </button>
```

In `watch(selectedTaskId, ...)`, change to:

```typescript
watch(selectedTaskId, () => { void refreshHandoff() }, { flush: 'post' })
```

- [ ] **Step 9: Run the frontend tests**

Run:

```bash
npm --prefix frontend test -- RegistrationHandoffFlow.test.ts RegistrationHandoffDialog.test.ts
```

Expected: PASS.

- [ ] **Step 10: Commit**

```bash
git add \
  backend/app/schemas/registration.py \
  backend/app/services/registration.py \
  backend/app/api/v1/registration.py \
  backend/tests/test_registration_handoff_api.py \
  frontend/src/api/registration.ts \
  frontend/src/components/RegistrationHandoffDialog.vue \
  frontend/src/views/registration/RegistrationView.vue \
  frontend/src/views/registration/RegistrationHandoffFlow.test.ts \
  frontend/src/components/RegistrationHandoffDialog.test.ts \
  docs/api/v0.1-openapi.json
git commit -m "fix: expose manual registration review for unknown results

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 7: Bound pre-submit recovery

**Files:**
- Modify: `backend/app/automation/registration_adapters.py`
- Modify: `backend/app/automation/registration_ai.py`
- Modify: `backend/tests/test_registration_browser_adapter.py`
- Modify: `backend/tests/test_registration_ai.py`

**Interfaces:**
- Consumes: `pre_submit_recovery_count` in `RegistrationData.checkpoint` and the merged checkpoint store from Task 1.
- Produces: at most two local recoveries after a non-retryable fill/select/check/click failure; the third failure keeps the existing safe handoff.

- [ ] **Step 1: Write the failing deterministic adapter recovery test**

In `backend/tests/test_registration_browser_adapter.py`, add a flaky browser:

```python
class FlakyFillBrowser(FakeVisibleBrowser):
    def __init__(self, *, failures=1):
        super().__init__()
        self.failures = failures
        self.fill_calls = 0

    def fill(self, labels, value):
        self.fill_calls += 1
        if self.fill_calls <= self.failures:
            raise RegistrationAutomationError(
                "FORM_FIELD_NOT_FOUND", labels[0]
            )
        super().fill(labels, value)
```

Add the test:

```python
def test_adapter_recovers_a_transient_form_failure_once():
    browser = FlakyFillBrowser(failures=1)
    checkpoints = []

    result = LabelFormRegistrationAdapter().execute(
        data(), browser, checkpoints.append
    )

    assert result.status == "REGISTERED"
    assert any(
        item.get("pre_submit_recovery_count") == 1
        for item in checkpoints
    )
    assert browser.submit_calls == 1
```

- [ ] **Step 2: Write the failing AI recovery and limit tests**

In `backend/tests/test_registration_ai.py`, add:

```python
class FlakyFillBrowser(SafetyBrowser):
    def __init__(self, *, failures=2):
        super().__init__(
            account_id="account-recovered",
            success_markers={"Account created"},
        )
        self.failures = failures
        self.fill_calls = 0

    def fill(self, labels, value, frame_path=""):
        self.fill_calls += 1
        if self.fill_calls <= self.failures:
            raise RegistrationAutomationError(
                "FORM_FIELD_NOT_FOUND", labels[0]
            )
        super().fill(labels, value, frame_path)


def test_ai_recovers_pre_submit_field_failure_twice():
    model = RecordingModel(
        actions=[
            {"kind": "fill", "field_key": "login_name", "labels": ["Email"]},
            {"kind": "fill", "field_key": "login_name", "labels": ["Email"]},
            {"kind": "fill", "field_key": "login_name", "labels": ["Email"]},
            {"kind": "click", "labels": ["Register"]},
            {"kind": "finish", "success_marker": "Account created"},
        ]
    )
    browser = FlakyFillBrowser(failures=2)
    checkpoints = []

    result = AIRegistrationAdapter(model=model).execute(
        registration_data(), browser, checkpoints.append
    )

    assert result.status == "REGISTERED"
    assert browser.fill_calls == 3
    assert any(
        item.get("pre_submit_recovery_count") == 2
        for item in checkpoints
    )


def test_ai_stops_after_two_pre_submit_recoveries():
    model = RecordingModel(
        actions=[
            {"kind": "fill", "field_key": "login_name", "labels": ["Email"]},
            {"kind": "fill", "field_key": "login_name", "labels": ["Email"]},
            {"kind": "fill", "field_key": "login_name", "labels": ["Email"]},
        ]
    )
    browser = FlakyFillBrowser(failures=3)

    result = AIRegistrationAdapter(model=model).execute(
        registration_data(), browser, lambda value: None
    )

    assert result.checkpoint["current_step"] == "HANDOFF_FORM_CHANGED"
    assert browser.submit_calls == 0
```

- [ ] **Step 3: Run the recovery tests to verify they fail**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest \
  tests/test_registration_browser_adapter.py::test_adapter_recovers_a_transient_form_failure_once \
  tests/test_registration_ai.py::test_ai_recovers_pre_submit_field_failure_twice \
  tests/test_registration_ai.py::test_ai_stops_after_two_pre_submit_recoveries -q
```

Expected: FAIL because both adapters hand off on the first non-retryable browser error.

- [ ] **Step 4: Add bounded recovery to the deterministic adapter**

In `backend/app/automation/registration_adapters.py`, replace the `except RegistrationAutomationError as exc:` block in `_continue` with:

```python
        except RegistrationAutomationError as exc:
            if exc.retryable:
                raise
            if browser.stage in {
                "SUBMITTING_REGISTRATION",
                "SUBMITTED_PENDING_RESULT",
            }:
                return self._unknown(data)
            recovery = (
                int(data.checkpoint.get("pre_submit_recovery_count", 0) or 0)
                + 1
            )
            if recovery > 2:
                return self._intervene(data, browser, "FORM_CHANGED")
            checkpoint(
                {
                    "current_step": "PRE_SUBMIT_RECOVERY",
                    "pre_submit_recovery_count": recovery,
                }
            )
            data.checkpoint["pre_submit_recovery_count"] = recovery
            wait = getattr(browser, "wait", None)
            if callable(wait):
                wait(1)
            return self._continue(data, browser, checkpoint)
```

- [ ] **Step 5: Add bounded recovery to the AI action dispatch**

In `backend/app/automation/registration_ai.py`, wrap the action dispatch block that starts with `if isinstance(action, OpenAction):` and ends with the final `else: self._click(browser, action.labels, action.frame_path)` in a `try:` block. Add this handler after the block:

```python
            except RegistrationAutomationError as exc:
                if exc.retryable:
                    raise
                if getattr(browser, "stage", "") in {
                    "SUBMITTING_REGISTRATION",
                    "SUBMITTED_PENDING_RESULT",
                }:
                    return registration_handoff(
                        "HANDOFF_SUBMISSION_UNKNOWN",
                        data.portal_url,
                        last_external_action="SUBMISSION_UNKNOWN",
                    )
                recovery = (
                    int(
                        data.checkpoint.get(
                            "pre_submit_recovery_count", 0
                        )
                        or 0
                    )
                    + 1
                )
                if recovery > 2:
                    return registration_handoff(
                        "HANDOFF_FORM_CHANGED", data.portal_url
                    )
                checkpoint(
                    {
                        "current_step": "PRE_SUBMIT_RECOVERY",
                        "pre_submit_recovery_count": recovery,
                    }
                )
                data.checkpoint["pre_submit_recovery_count"] = recovery
                browser.wait(1)
                continue
```

The existing registration-click branch already returns through `_run_post_submit`, so a click failure after the submit marker is still handled by the `browser.stage` check in the executor and never retried here.

- [ ] **Step 6: Run the recovery and regression tests**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest \
  tests/test_registration_browser_adapter.py \
  tests/test_registration_ai.py \
  tests/test_registration_safety_regressions.py -q
```

Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add \
  backend/app/automation/registration_adapters.py \
  backend/app/automation/registration_ai.py \
  backend/tests/test_registration_browser_adapter.py \
  backend/tests/test_registration_ai.py
git commit -m "fix: bound pre-submit registration recovery

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 8: Wire configuration, add the local end-to-end test, and run the full gate

**Files:**
- Modify: `backend/app/core/config.py`
- Modify: `backend/app/workers/run_registration_worker.py`
- Modify: `backend/tests/test_registration_config.py`
- Create: `backend/tests/test_registration_autonomous_recovery.py`
- Modify: `.env.example`
- Modify: `docs/operations.md`

**Interfaces:**
- Produces: `Settings.registration_challenge_poll_seconds` default `2.0`, `Settings.registration_challenge_timeout_seconds` default `1800`.
- Consumes: `RegistrationChallengeWaiter`, `EmailVerificationService`, `RegistrationCompletionService`, `LabelFormRegistrationAdapter`, `VisibleRegistrationBrowser`.
- Verification command: `bash scripts/verify.sh`.

- [ ] **Step 1: Write the failing configuration test**

Append to `backend/tests/test_registration_config.py`:

```python
def test_challenge_waiter_defaults(monkeypatch):
    monkeypatch.delenv("REGISTRATION_CHALLENGE_POLL_SECONDS", raising=False)
    monkeypatch.delenv("REGISTRATION_CHALLENGE_TIMEOUT_SECONDS", raising=False)
    settings = Settings(_env_file=None)

    assert settings.registration_challenge_poll_seconds == 2.0
    assert settings.registration_challenge_timeout_seconds == 1800
```

- [ ] **Step 2: Run the configuration test to verify it fails**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_config.py -q
```

Expected: FAIL with `AttributeError` on `registration_challenge_poll_seconds`.

- [ ] **Step 3: Add and wire the settings**

In `backend/app/core/config.py`, after `registration_email_timeout_seconds`:

```python
    registration_challenge_poll_seconds: float = Field(
        default=2.0, gt=0, le=30
    )
    registration_challenge_timeout_seconds: int = Field(
        default=1800, ge=1, le=3600
    )
```

In `backend/app/workers/run_registration_worker.py`, add imports:

```python
from app.automation.registration_challenge import RegistrationChallengeWaiter
from app.automation.registration_completion import RegistrationCompletionService
```

After creating `email_verifier`, add:

```python
    challenge_waiter = RegistrationChallengeWaiter(
        poll_seconds=settings.registration_challenge_poll_seconds,
        timeout_seconds=settings.registration_challenge_timeout_seconds,
    )
    completion = RegistrationCompletionService(
        email_verifier=email_verifier,
        email_timeout_seconds=settings.registration_email_timeout_seconds,
        challenge_waiter=challenge_waiter,
    )
```

In `backend/app/automation/registration_email.py`, add a constructor parameter:

```python
    def __init__(
        self,
        *,
        imap_client,
        credential_store,
        clock=time.monotonic,
        sleeper=time.sleep,
        poll_seconds: float = 5.0,
    ):
        self.imap_client = imap_client
        self.credential_store = credential_store
        self.clock = clock
        self.sleeper = sleeper
        self.poll_seconds = poll_seconds
```

Change `verify` to use it as the default:

```python
    def verify(
        self,
        *,
        data: RegistrationData,
        browser,
        checkpoint,
        timeout_seconds: int = 180,
        poll_seconds: float | None = None,
        lease_renew_seconds: float = 30.0,
    ) -> str:
        poll_seconds = self.poll_seconds if poll_seconds is None else poll_seconds
```

Pass `poll_seconds=settings.registration_email_poll_seconds` into the `EmailVerificationService(...)` constructor in `run_registration_worker.py`.

Change adapter registration:

```python
    registry.register(
        "LABEL_FORM",
        "1.0.0",
        LabelFormRegistrationAdapter(completion=completion),
    )
```

Change the AI adapter construction to pass `completion=completion`.

- [ ] **Step 4: Run the configuration test**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_config.py -q
```

Expected: PASS.

- [ ] **Step 5: Write the local end-to-end test**

Create `backend/tests/test_registration_autonomous_recovery.py`:

```python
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
```

- [ ] **Step 6: Run the end-to-end test**

Run:

```bash
cd backend
ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest \
  tests/test_registration_autonomous_recovery.py -q
```

Expected: PASS. If it fails because the verification code is filled before the page swaps to the OTP form, increase the challenge poll interval to `0.1` and keep the timeout at `5`.

- [ ] **Step 7: Document the new settings**

Add to `.env.example`:

```text
REGISTRATION_CHALLENGE_POLL_SECONDS=2
REGISTRATION_CHALLENGE_TIMEOUT_SECONDS=1800
```

In `docs/operations.md`, extend the registration worker paragraph (the paragraph starting `start` 会写入当前用户的 `~/Library/LaunchAgents`) with:

```text
注册 Worker 遇到 CAPTCHA、登录或 MFA 时会把可见浏览器置前并轮询等待，默认每 2 秒检查一次、最多等待 1800 秒；等待期间不刷新、不点击、不调用模型，挑战消失后自动继续。可通过 `REGISTRATION_CHALLENGE_POLL_SECONDS` 和 `REGISTRATION_CHALLENGE_TIMEOUT_SECONDS` 调整。
```

- [ ] **Step 8: Run the full verification gate**

Run:

```bash
bash scripts/verify.sh
```

Expected: PASS for Ruff, mypy, backend pytest with coverage, coverage threshold, OpenAPI validation and snapshot comparison, API contract tests, frontend unit tests, frontend coverage, and frontend build.

- [ ] **Step 9: Commit**

```bash
git add \
  backend/app/core/config.py \
  backend/app/workers/run_registration_worker.py \
  backend/tests/test_registration_config.py \
  backend/tests/test_registration_autonomous_recovery.py \
  .env.example \
  docs/operations.md
git commit -m "test: add registration autonomous recovery end-to-end

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

## Spec Coverage Check

- Section 4 checkpoint model, migration 0015, persistence, load, final writes: Task 1 and Task 5.
- Section 5.1 shared post-submit completion, deterministic and AI reuse: Task 4.
- Section 5.2 executor recovery and no re-open: Task 5.
- Section 5.3 worker safe claim and lease expiry: Task 5.
- Section 6 no-popup challenge waiter, detection, renew, timeout: Task 2 and Task 8 wiring.
- Section 7 email matching, link extraction, OTP, dedupe, polling: Task 3.
- Section 8 local retries and result protection: Task 4 counters, Task 5 replay guards, and Task 7 pre-submit recovery.
- Section 9 frontend non-modal behavior and manual review entry: Task 6.
- Section 10 configuration: Task 8.
- Section 11 tests and acceptance: Tasks 1-8, with the local end-to-end in Task 8.
- Section 12 non-goals: no solving, no proxy/fingerprint work, no HTTP registration channel, no new email providers.
- Section 13 definition of done: covered by Task 8's full gate and the no-replay tests in Tasks 4 and 5.

## Review Focus Check

1. Post-submit replay: `test_worker_reclaims_explicitly_resumed_submitted_task`, `test_worker_never_reclaims_submission_unknown`, `test_claimed_submission_with_incomplete_checkpoint_becomes_unknown`, and `test_submitted_resume_uses_existing_browser_without_opening_portal` (Task 5).
2. Invisible challenge widget: `test_captcha_widget_is_detected_without_body_text` (Task 2).
3. OTP reuse or leakage: `test_code_fingerprint_uses_task_secret_and_is_not_plain_sha256`, `test_verifier_skips_processed_messages`, `test_verifier_skips_used_code_fingerprints` (Task 3).
4. Unknown/retry task without a browser handoff: `test_submission_unknown_handoff_is_queryable_without_browser_handoff_id`, `test_retry_limit_handoff_is_queryable_for_manual_confirmation`, and the frontend manual-review test (Task 6).
5. Checkpoint corruption or secret capture: `test_merge_keeps_only_allowlisted_non_secret_fields`, `test_merge_bounds_lists_and_counters`, and `test_worker_persists_bounded_automation_checkpoint` (Task 1).
