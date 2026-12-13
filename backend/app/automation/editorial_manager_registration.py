"""Fail-closed Editorial Manager registration with explicit final confirmation."""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy import select, update

from app.automation.browser import AutomationBrowser
from app.automation.editorial_manager_config import EditorialManagerAdapterConfig
from app.automation.handoff import HandoffCoordinator, HandoffRequest, LocalHandoffCoordinator
from app.automation.network_policy import BrowserNetworkPolicy
from app.core.errors import AppError
from app.models import (
    Author,
    JournalAccount,
    JournalSubmissionPortal,
    RegistrationConfirmation,
    RegistrationTask,
    SubmissionTask,
    utc_now,
)
from app.services.credentials import (
    CredentialStore,
    CredentialStoreError,
    EncryptedSessionStore,
    MacOSKeychainCredentialStore,
)
from app.workers.registration_worker import (
    RegistrationExecutionError,
    RegistrationExecutionResult,
)


_ACCOUNT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,254}$")
_CHALLENGES = frozenset({"captcha", "mfa", "email_verification"})


def registration_confirmation_summary(task: RegistrationTask) -> dict[str, Any]:
    """Bind confirmation to stable, non-secret registration material."""
    return {
        "task_id": task.id,
        "author_id": task.author_id,
        "portal_id": task.portal_id,
        "journal_account_id": task.journal_account_id,
        "adapter_code": task.adapter_code,
        "adapter_version": task.adapter_version,
        **({"form_snapshot": task.form_snapshot} if task.form_snapshot is not None else {}),
    }


def registration_confirmation_summary_hash(task: RegistrationTask) -> str:
    encoded = json.dumps(
        registration_confirmation_summary(task),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class EditorialManagerRegistrationExecutor:
    def __init__(
        self,
        browser_factory,
        *,
        allow_loopback: bool = False,
        handoff: HandoffCoordinator | None = None,
        credential_store: CredentialStore | None = None,
        session_store: EncryptedSessionStore | None = None,
        storage_root: str | Path | None = None,
    ):
        self.browser_factory = browser_factory
        self.allow_loopback = allow_loopback
        self.storage_root = Path(storage_root) if storage_root is not None else None
        self.credentials = credential_store or MacOSKeychainCredentialStore(
            storage_root=storage_root
        )
        self.sessions = session_store or EncryptedSessionStore(
            self.credentials, storage_root=storage_root
        )
        self.handoff = handoff or LocalHandoffCoordinator(
            self.storage_root / "handoffs" if self.storage_root else None
        )

    @staticmethod
    def _error(
        code: str = "REGISTRATION_CONTRACT_ERROR", *, retryable: bool = False
    ) -> RegistrationExecutionError:
        return RegistrationExecutionError(
            "Editorial Manager registration contract or prerequisites do not match",
            retryable=retryable,
            code=code,
        )

    @staticmethod
    def _receipt_unavailable() -> RegistrationExecutionError:
        return RegistrationExecutionError(
            "Editorial Manager registration did not return a clear account receipt",
            retryable=True,
            code="REGISTRATION_RECEIPT_UNAVAILABLE",
        )

    def _evidence(self, task_id: str, kind: str, content: bytes) -> str:
        root = self.storage_root or self.sessions.root
        directory = root / "registration" / task_id
        directory.mkdir(parents=True, mode=0o700, exist_ok=True)
        os.chmod(directory, 0o700)
        path = directory / f"{kind}-{uuid4()}.png"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        descriptor = os.open(path, flags, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        return path.relative_to(root).as_posix()

    @staticmethod
    def _origin(portal: JournalSubmissionPortal) -> str:
        parsed = urlsplit(portal.final_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise EditorialManagerRegistrationExecutor._error()
        return f"{parsed.scheme}://{parsed.netloc}"

    @staticmethod
    def _assert_url(browser: AutomationBrowser, expected: str) -> None:
        current = getattr(getattr(browser, "_page", None), "url", None)
        if not isinstance(current, str):
            raise EditorialManagerRegistrationExecutor._error()
        actual_parts = urlsplit(current)
        expected_parts = urlsplit(expected)
        actual_port = actual_parts.port or (443 if actual_parts.scheme == "https" else 80)
        expected_port = expected_parts.port or (
            443 if expected_parts.scheme == "https" else 80
        )
        if (
            actual_parts.scheme != expected_parts.scheme
            or actual_parts.hostname != expected_parts.hostname
            or actual_port != expected_port
            or actual_parts.path != expected_parts.path
            or actual_parts.query != expected_parts.query
            or actual_parts.fragment != expected_parts.fragment
            or actual_parts.username is not None
            or actual_parts.password is not None
        ):
            raise EditorialManagerRegistrationExecutor._error()

    @staticmethod
    def _consumed_confirmation(task: RegistrationTask, session) -> bool:
        return (
            session.scalar(
                select(RegistrationConfirmation.id)
                .where(
                    RegistrationConfirmation.task_id == task.id,
                    RegistrationConfirmation.action_type == "SUBMIT_REGISTRATION",
                    RegistrationConfirmation.summary_hash
                    == registration_confirmation_summary_hash(task),
                    RegistrationConfirmation.requested_by == task.created_by,
                    RegistrationConfirmation.consumed_at.is_not(None),
                )
                .limit(1)
            )
            is not None
        )

    @staticmethod
    def _commit_external_marker(task: RegistrationTask, session) -> None:
        now = utc_now()
        result = session.execute(
            update(RegistrationTask)
            .where(
                RegistrationTask.id == task.id,
                RegistrationTask.task_status == "PROCESSING",
                RegistrationTask.worker_id == task.worker_id,
                RegistrationTask.cancel_requested.is_(False),
                RegistrationTask.lease_expires_at > now,
                RegistrationTask.last_external_action.is_(None),
            )
            .values(
                last_external_action="SUBMIT",
                current_step="SUBMITTING",
                last_activity_at=now,
                last_heartbeat_at=now,
            )
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            session.rollback()
            raise EditorialManagerRegistrationExecutor._error("REGISTRATION_LEASE_LOST")
        session.commit()
        task.last_external_action = "SUBMIT"
        task.current_step = "SUBMITTING"

    @staticmethod
    def _assert_click_allowed(task: RegistrationTask, session) -> None:
        allowed = session.scalar(
            select(RegistrationTask.id).where(
                RegistrationTask.id == task.id,
                RegistrationTask.task_status == "PROCESSING",
                RegistrationTask.worker_id == task.worker_id,
                RegistrationTask.cancel_requested.is_(False),
                RegistrationTask.lease_expires_at > utc_now(),
                RegistrationTask.last_external_action == "SUBMIT",
            )
        )
        if allowed is None:
            raise EditorialManagerRegistrationExecutor._error("REGISTRATION_LEASE_LOST")

    @staticmethod
    def _resume_linked_submission(
        task: RegistrationTask, account: JournalAccount, session
    ) -> None:
        linked = session.scalar(
            select(SubmissionTask)
            .where(SubmissionTask.registration_task_id == task.id)
            .with_for_update()
        )
        if linked is None:
            if task.submission_id is not None:
                raise EditorialManagerRegistrationExecutor._error()
            return
        if (
            task.submission_id != linked.submission_id
            or linked.journal_account_id != account.id
            or linked.task_status != "NEEDS_MANUAL_ACTION"
            or linked.last_external_action is not None
        ):
            raise EditorialManagerRegistrationExecutor._error()
        now = utc_now()
        linked.task_status = "PENDING"
        linked.current_step = "REGISTRATION_COMPLETED"
        linked.available_at = now
        linked.last_activity_at = now
        linked.completed_at = None
        linked.error_code = None
        linked.error_message = None

    def _activate_account(
        self,
        task: RegistrationTask,
        account: JournalAccount,
        session,
        browser: AutomationBrowser,
        *,
        current_step: str,
    ) -> RegistrationExecutionResult:
        evidence_ref = self._evidence(
            task.id, "registration-account-verified", browser.screenshot()
        )
        context = getattr(browser, "_context", None)
        state = context.storage_state() if context is not None else None
        if not isinstance(state, dict):
            raise self._receipt_unavailable()
        session_ref = self.sessions.save(account.id, state)
        now = utc_now()
        account.session_ref = session_ref
        account.status = "active"
        account.last_login_at = now
        account.last_verified_at = now
        self._resume_linked_submission(task, account, session)
        return RegistrationExecutionResult(
            "REGISTERED",
            checkpoint={
                "current_step": current_step,
                "external_evidence_ref": evidence_ref,
                "browser_handoff_id": None,
            },
        )

    def _probe_existing_account(
        self,
        task: RegistrationTask,
        account: JournalAccount,
        config: EditorialManagerAdapterConfig,
        secret: str,
        browser: AutomationBrowser,
        origin: str,
        session,
    ) -> RegistrationExecutionResult | None:
        login_url = f"{origin}{config.login_path}"
        browser.goto(login_url)
        self._assert_url(browser, login_url)
        browser.fill(config.selectors["username"], account.login_name)
        browser.fill(config.selectors["password"], secret)
        browser.click(config.selectors["login"])
        current_url = getattr(getattr(browser, "_page", None), "url", "")
        if current_url != login_url:
            self._assert_url(browser, f"{origin}{config.new_submission_path}")
            if browser.text(config.selectors["dom_version"]).strip() != config.dom_version:
                raise self._error()
            verified_name = browser.text(config.selectors["account"]).strip()
            if verified_name.casefold() != account.login_name.casefold():
                raise self._error()
            return self._activate_account(
                task,
                account,
                session,
                browser,
                current_step="EXISTING_ACCOUNT_VERIFIED",
            )

        error_code = None
        if "login_error" in config.selectors:
            try:
                error_code = browser.text(config.selectors["login_error"]).strip()
            except Exception:
                error_code = None
        if error_code == config.account_not_found_value and error_code is not None:
            return None
        if error_code == config.invalid_credential_value and error_code is not None:
            return RegistrationExecutionResult(
                "NEEDS_MANUAL_ACTION",
                checkpoint={"current_step": "ACCOUNT_LOGIN_FAILED"},
            )
        raise self._error()

    def execute(self, task: RegistrationTask, session) -> RegistrationExecutionResult:
        browser = None
        try:
            if (
                task.platform_code != "EDITORIAL_MANAGER"
                or task.adapter_code != "EDITORIAL_MANAGER"
                or task.journal_account_id is None
            ):
                raise self._error("ADAPTER_UNSUPPORTED")
            account = session.get(JournalAccount, task.journal_account_id)
            portal = session.get(JournalSubmissionPortal, task.portal_id)
            author = session.get(Author, task.author_id)
            if (
                account is None
                or portal is None
                or author is None
                or account.author_id != task.author_id
                or account.portal_id != task.portal_id
                or account.status != "pending_verification"
                or portal.adapter_code != task.adapter_code
                or portal.adapter_version != task.adapter_version
            ):
                raise self._error("REGISTRATION_PREREQUISITE_INVALID")
            try:
                config = EditorialManagerAdapterConfig.model_validate(
                    portal.adapter_capability_config or {}
                )
            except ValidationError:
                raise self._error() from None
            registration = config.registration
            if registration is None:
                raise self._error()
            secret = self.credentials.get(account.credential_ref)
            if secret is None:
                raise self._error("CREDENTIAL_UNAVAILABLE")

            policy = BrowserNetworkPolicy(
                allowed_hosts=tuple(portal.adapter_allowed_domains or []),
                allow_loopback=self.allow_loopback,
                environment=os.environ.get("ENVIRONMENT", "development"),
            )
            origin = self._origin(portal)
            registration_url = f"{origin}{registration.path}"
            browser = self.browser_factory(policy)
            restored_state = (
                self.handoff.take_session(task.browser_handoff_id)
                if task.browser_handoff_id
                else None
            )
            with browser as controlled:
                if restored_state is not None:
                    controlled._new_context(storage_state=restored_state)
                    task.browser_handoff_id = None
                existing_result = self._probe_existing_account(
                    task, account, config, secret, controlled, origin, session
                )
                if existing_result is not None:
                    return existing_result
                controlled.goto(registration_url)
                self._assert_url(controlled, registration_url)
                try:
                    challenges = json.loads(
                        controlled.text(registration.selectors["challenges"])
                    )
                except (json.JSONDecodeError, TypeError):
                    raise self._error() from None
                if (
                    not isinstance(challenges, list)
                    or len(set(challenges)) != len(challenges)
                    or any(item not in _CHALLENGES for item in challenges)
                ):
                    raise self._error()
                if challenges:
                    request = HandoffRequest(
                        id=str(uuid4()),
                        task_id=task.id,
                        reason=challenges[0],
                        expires_at=datetime.now(UTC) + timedelta(minutes=30),
                        portal_url=registration_url,
                        allowed_hosts=tuple(portal.adapter_allowed_domains or []),
                    )
                    self.handoff.open(request, browser=controlled)
                    return RegistrationExecutionResult(
                        "NEEDS_MANUAL_ACTION",
                        checkpoint={
                            "current_step": f"HANDOFF_{challenges[0].upper()}",
                            "browser_handoff_id": request.id,
                        },
                    )

                controlled.fill(
                    registration.selectors["display_name"], author.display_name
                )
                controlled.fill(
                    registration.selectors["login_name"], account.login_name
                )
                controlled.fill(registration.selectors["password"], secret)
                previous = task.form_snapshot or {}
                form_changed = (
                    previous.get("display_name") != author.display_name
                    or previous.get("login_name") != account.login_name
                    or not previous.get("evidence_sha256")
                    or not task.external_evidence_ref
                )
                evidence_ref: str | None
                if form_changed:
                    evidence_content = controlled.screenshot()
                    evidence_ref = self._evidence(
                        task.id,
                        "before-registration-submit",
                        evidence_content,
                    )
                    task.form_snapshot = {
                        "display_name": author.display_name,
                        "login_name": account.login_name,
                        "evidence_sha256": hashlib.sha256(evidence_content).hexdigest(),
                    }
                    task.external_evidence_ref = evidence_ref
                else:
                    evidence_ref = task.external_evidence_ref
                if not self._consumed_confirmation(task, session):
                    return RegistrationExecutionResult(
                        "READY_TO_SUBMIT",
                        checkpoint={
                            "current_step": "WAITING_SUBMISSION_CONFIRMATION",
                            "external_evidence_ref": evidence_ref,
                            "form_snapshot": task.form_snapshot,
                            "browser_handoff_id": None,
                        },
                    )

                # This committed marker makes every later exception non-replayable.
                self._commit_external_marker(task, session)
                self._assert_click_allowed(task, session)
                controlled.click(registration.selectors["submit"])
                try:
                    account_id = controlled.text(
                        registration.selectors["account_id"]
                    ).strip()
                    status = controlled.text(registration.selectors["status"]).strip()
                except Exception:
                    raise self._receipt_unavailable() from None
                if not _ACCOUNT_ID.fullmatch(account_id) or status != "REGISTERED":
                    raise self._receipt_unavailable()
                receipt_path = registration.receipt_path.format(
                    account_id=quote(account_id, safe="")
                )
                self._assert_url(controlled, f"{origin}{receipt_path}")
                return self._activate_account(
                    task, account, session, controlled, current_step="COMPLETED"
                )
        except (RegistrationExecutionError, AppError):
            raise
        except CredentialStoreError:
            raise self._error("CREDENTIAL_UNAVAILABLE") from None
        except Exception as exc:
            raise self._error() from exc
        finally:
            if browser is not None and getattr(browser, "_context", None) is not None:
                try:
                    browser.__exit__(None, None, None)
                except Exception:
                    pass
