from __future__ import annotations

import html
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.automation.browser import AutomationBrowser
from app.automation.editorial_manager_registration import (
    EditorialManagerRegistrationExecutor,
)
from app.automation.handoff import LocalHandoffCoordinator
from app.core.errors import AppError
from app.models import JournalAccount, RegistrationTask, utc_now
from app.services.credentials import DEFAULT_KEYCHAIN_SERVICE, EncryptedSessionStore
from app.services.registration import RegistrationService
from app.workers.registration_worker import RegistrationWorker
from test_editorial_manager_adapter import adapter_config


REGISTRATION_CONFIG = {
    "path": "/registration/register",
    "receipt_path": "/registration/receipt/{account_id}",
    "selectors": {
        "challenges": "#registration-challenges",
        "display_name": "#registration-name",
        "login_name": "#registration-email",
        "password": "#registration-password",
        "submit": "#registration-submit",
        "account_id": "#registration-account-id",
        "status": "#registration-status",
    },
}


def registration_config() -> dict:
    return {
        **adapter_config(),
        "login_path": "/login",
        "new_submission_path": "/submission/new",
        "dom_version": "stable",
        "account_not_found_value": "ACCOUNT_NOT_FOUND",
        "selectors": {
            **adapter_config()["selectors"],
            "username": "#username",
            "password": "#password",
            "login": "#login",
        },
        "registration": {
            **REGISTRATION_CONFIG,
            "selectors": dict(REGISTRATION_CONFIG["selectors"]),
        },
    }


def install_registration_pages(em_server) -> None:
    """Install the registration contract only on this test's local application."""
    app = em_server.app
    if getattr(app.state, "registration_pages_installed", False):
        return
    app.state.registration_pages_installed = True
    app.state.registration_submit_count = 0
    app.state.registration_challenge = None
    app.state.registration_receipt_available = True
    app.state.registration_accounts = {}

    @app.get("/registration/register", response_class=HTMLResponse)
    async def registration_form():
        challenges = (
            [app.state.registration_challenge]
            if app.state.registration_challenge is not None
            else []
        )
        body = (
            f'<div id="registration-challenges">{html.escape(json.dumps(challenges))}</div>'
            '<form method="post" action="/registration/register">'
            '<input id="registration-name" name="display_name" type="text">'
            '<input id="registration-email" name="login_name" type="email">'
            '<input id="registration-password" name="password" type="password">'
            '<button id="registration-submit" type="submit">Register</button>'
            "</form>"
        )
        return HTMLResponse(f"<!doctype html><html><body>{body}</body></html>")

    @app.post("/registration/register", response_class=HTMLResponse)
    async def register(request: Request):
        app.state.registration_submit_count += 1
        if not app.state.registration_receipt_available:
            return HTMLResponse(
                '<div id="registration-pending">Registration result pending</div>',
                status_code=202,
            )
        account_id = f"EM-ACCOUNT-{len(app.state.registration_accounts) + 1:04d}"
        app.state.registration_accounts[account_id] = {
            "login_name": (await request.form()).get("login_name")
        }
        token = f"registration-session-{account_id}"
        app.state.sessions[token] = app.state.registration_accounts[account_id][
            "login_name"
        ]
        response = RedirectResponse(
            f"/registration/receipt/{account_id}", status_code=303
        )
        response.set_cookie(
            "em-test-session", token, httponly=True, secure=False, samesite="strict"
        )
        return response

    @app.get("/registration/receipt/{account_id}", response_class=HTMLResponse)
    async def registration_receipt(account_id: str):
        if account_id not in app.state.registration_accounts:
            return HTMLResponse("Unknown account", status_code=404)
        return HTMLResponse(
            "<!doctype html><html><body>"
            f'<div id="registration-account-id">{account_id}</div>'
            '<div id="registration-status">REGISTERED</div>'
            "</body></html>"
        )


class FakeHandoff:
    def __init__(self):
        self.opened = []
        self.completed = []

    def open(self, request, browser=None):
        self.opened.append(request)

    def complete(self, handoff_id):
        self.completed.append(handoff_id)


@pytest.fixture
def em_registration(
    db_session,
    operator,
    submission_records,
    journal_account,
    grant_factory,
    fake_keyring,
    em_server,
    test_storage_root,
    enable_submission_automation,
):
    install_registration_pages(em_server)
    journal_account.status = "pending_verification"
    journal_account.login_name = "new-author@example.test"
    journal_account.normalized_login_name = "new-author@example.test"
    fake_keyring.set_password(
        DEFAULT_KEYCHAIN_SERVICE,
        journal_account.credential_ref,
        "test-password",
    )
    grant = grant_factory(
        user=operator,
        author=submission_records.author,
        permissions=["account:register", "credential:use"],
        valid_from=datetime.now(UTC) - timedelta(minutes=5),
        valid_to=datetime.now(UTC) + timedelta(hours=1),
    )
    portal = submission_records.portal
    portal.final_url = em_server.url
    portal.normalized_host = em_server.host
    portal.adapter_allowed_domains = [em_server.host]
    portal.adapter_capability_config = registration_config()
    task = RegistrationTask(
        author_id=submission_records.author.id,
        publisher_id=submission_records.publisher.id,
        journal_id=submission_records.journal.id,
        portal_id=portal.id,
        journal_account_id=journal_account.id,
        authorization_id=grant.id,
        platform_code="EDITORIAL_MANAGER",
        adapter_code="EDITORIAL_MANAGER",
        adapter_version="1.0.0",
        task_status="PENDING",
        idempotency_key=f"em-registration-{uuid4()}",
        created_by=operator.id,
        available_at=utc_now(),
    )
    db_session.add(task)
    db_session.commit()
    handoff = FakeHandoff()

    def browser_factory(policy):
        return AutomationBrowser(policy, headless=True, timeout_ms=1_000)

    executor = EditorialManagerRegistrationExecutor(
        browser_factory,
        allow_loopback=True,
        handoff=handoff,
        storage_root=test_storage_root,
    )
    return SimpleNamespace(
        task=task,
        account=journal_account,
        portal=portal,
        server=em_server,
        executor=executor,
        handoff=handoff,
        grant=grant,
    )


def run_registration_worker(db_engine, scenario):
    worker = RegistrationWorker(
        db_engine,
        worker_id=f"worker-{uuid4()}",
        executor=scenario.executor.execute,
        retry_base_seconds=0,
        retry_jitter_ratio=0,
    )
    assert worker.run_once() is True
    return worker


def confirm_registration(db_session, operator, task_id):
    service = RegistrationService(db_session, operator, "test-registration-confirmation")
    challenge = service.create_confirmation_challenge(task_id)
    return service.confirm_submission(
        task_id,
        confirmation_id=challenge.id,
        token=challenge.token,
        summary_hash=challenge.summary_hash,
    )


@pytest.mark.parametrize("challenge", ["captcha", "mfa", "email_verification"])
def test_registration_challenges_pause_without_external_submission(
    db_session, em_registration, challenge
):
    scenario = em_registration
    scenario.server.app.state.registration_challenge = challenge

    result = scenario.executor.execute(scenario.task, db_session)

    assert result.status == "NEEDS_MANUAL_ACTION"
    assert result.checkpoint["browser_handoff_id"]
    assert scenario.handoff.opened[0].reason == challenge
    assert scenario.server.app.state.registration_submit_count == 0
    assert scenario.task.last_external_action is None


def test_registration_requires_consumed_confirmation_then_saves_encrypted_session(
    db_session, db_engine, operator, em_registration, test_storage_root, fake_keyring
):
    scenario = em_registration

    run_registration_worker(db_engine, scenario)
    db_session.expire_all()
    ready = db_session.get(RegistrationTask, scenario.task.id)
    assert ready.task_status == "READY_TO_SUBMIT"
    assert ready.external_evidence_ref
    assert scenario.server.app.state.registration_submit_count == 0

    confirm_registration(db_session, operator, scenario.task.id)
    run_registration_worker(db_engine, scenario)

    db_session.expire_all()
    completed = db_session.get(RegistrationTask, scenario.task.id)
    account = db_session.get(JournalAccount, scenario.account.id)
    assert completed.task_status == "REGISTERED"
    assert completed.last_external_action == "SUBMIT"
    assert account.status == "active"
    assert account.last_verified_at is not None
    assert account.session_ref is not None
    store = EncryptedSessionStore(
        credential_store=scenario.executor.credentials,
        storage_root=test_storage_root,
    )
    assert store.has_live_session(account.id, account.session_ref)
    assert store.open(account.id, account.session_ref)["cookies"]
    assert scenario.server.app.state.registration_submit_count == 1


def test_registration_unknown_result_cannot_be_replayed(
    db_session, db_engine, operator, em_registration
):
    scenario = em_registration
    worker = run_registration_worker(db_engine, scenario)
    db_session.expire_all()
    confirm_registration(db_session, operator, scenario.task.id)
    scenario.server.app.state.registration_receipt_available = False

    worker.run_once()

    db_session.expire_all()
    unknown = db_session.get(RegistrationTask, scenario.task.id)
    assert unknown.task_status == "SUBMISSION_UNKNOWN"
    assert unknown.retryable is False
    assert unknown.last_external_action == "SUBMIT"
    assert scenario.server.app.state.registration_submit_count == 1
    assert worker.run_once() is False
    with pytest.raises(AppError) as caught:
        RegistrationService(db_session, operator, "test-unknown-retry").retry_task(
            scenario.task.id
        )
    assert caught.value.status_code == 409
    assert scenario.server.app.state.registration_submit_count == 1


def test_registration_handoff_expires_and_remote_open_is_rejected(
    db_session, client, operator_context, operator, em_registration, tmp_path
):
    now = [datetime.now(UTC)]
    opened = []
    coordinator = LocalHandoffCoordinator(
        tmp_path / "handoffs",
        open_browser=opened.append,
        now=lambda: now[0],
    )
    task = db_session.get(RegistrationTask, em_registration.task.id)
    task.task_status = "NEEDS_MANUAL_ACTION"
    db_session.commit()
    service = RegistrationService(db_session, operator, "test-handoff-expiry")
    service.open_local_handoff(task.id, "captcha", coordinator=coordinator)
    now[0] += timedelta(hours=1)

    with pytest.raises(AppError) as caught:
        service.resume_task(task.id, coordinator=coordinator)
    assert caught.value.code == "HANDOFF_EXPIRED"
    assert len(opened) == 1

    remote = client.post(
        f"/api/v1/registration/tasks/{task.id}/handoff",
        json={"reason": "captcha"},
    )
    assert remote.status_code == 409, remote.text
    assert remote.json()["code"] == "HANDOFF_LOCAL_ONLY"
