import hashlib
from uuid import uuid4

import pytest
from sqlalchemy import select
from test_registration_api import registration_records as registration_records_fixture

from app.models import OperationLog, RegistrationTask
from app.schemas.registration import RegistrationTaskCreate
from app.services.registration import RegistrationService

registration_records = registration_records_fixture


@pytest.fixture
def handoff_task(db_session, operator, registration_records):
    task = RegistrationService(db_session, operator, "handoff-fixture").create_task(
        RegistrationTaskCreate(
            author_id=registration_records.author.id,
            publisher_id=registration_records.publisher.id,
            journal_id=registration_records.journal.id,
            authorization_id=registration_records.grant.id,
            registration_email_id=registration_records.registration_email.id,
            confirm_registration_email=True,
            platform_code="TEST_PLATFORM",
            idempotency_key="registration-handoff-test",
        )
    )
    task.task_status = "NEEDS_MANUAL_REVIEW"
    task.current_step = "HANDOFF_CAPTCHA"
    task.browser_handoff_id = str(uuid4())
    db_session.commit()
    return task


def test_handoff_and_resume_keep_task_identity(client, operator_context, handoff_task):
    shown = client.get(f"/api/v1/registration/tasks/{handoff_task.id}/handoff")

    assert shown.status_code == 200, shown.text
    assert shown.json()["manual_url"] == "https://register.example/register"
    assert shown.json()["browser_handoff_id"] == handoff_task.browser_handoff_id
    assert shown.json()["resumable"] is True

    resumed = client.post(f"/api/v1/registration/tasks/{handoff_task.id}/resume")

    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["id"] == handoff_task.id
    assert resumed.json()["task_status"] == "PENDING"
    assert "secret" not in resumed.text


def test_resume_requires_csrf_and_rejects_terminal_task(client, db_session, operator_context, handoff_task):
    denied = client.post(
        f"/api/v1/registration/tasks/{handoff_task.id}/resume",
        headers={"X-CSRF-Token": "wrong"},
    )
    assert denied.status_code == 403

    handoff_task.task_status = "REGISTERED"
    db_session.commit()
    terminal = client.post(f"/api/v1/registration/tasks/{handoff_task.id}/resume")
    assert terminal.status_code == 409
    assert client.get(f"/api/v1/registration/tasks/{uuid4()}/handoff").status_code == 404


def test_handoff_sanitizes_url_and_does_not_resume_robots(
    client, db_session, operator_context, handoff_task
):
    from app.models import JournalSubmissionPortal

    handoff_task.current_step = "HANDOFF_ROBOTS"
    portal = db_session.get(JournalSubmissionPortal, handoff_task.portal_id)
    portal.final_url = "https://register.example/register?token=classified-link"
    db_session.commit()

    response = client.get(f"/api/v1/registration/tasks/{handoff_task.id}/handoff")

    assert response.status_code == 200, response.text
    assert response.json()["manual_url"] == "https://register.example/register"
    assert response.json()["resumable"] is False
    assert response.json()["reason"] == "目标站点禁止自动访问，请使用官方人工页面"
    assert "classified-link" not in response.text
    resumed = client.post(f"/api/v1/registration/tasks/{handoff_task.id}/resume")
    assert resumed.status_code == 409


def test_operator_confirms_manual_registration_with_evidence(
    client, db_session, operator_context, handoff_task
):
    evidence = "account-123 / register@example.com"

    response = client.post(
        f"/api/v1/registration/tasks/{handoff_task.id}/manual-confirm",
        json={"evidence_ref": evidence},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["task_status"] == "REGISTERED"
    assert body["current_step"] == "COMPLETED"
    assert "register@example.com" not in response.text

    db_session.expire_all()
    stored = db_session.get(RegistrationTask, handoff_task.id)
    assert stored.external_evidence_ref == evidence
    assert stored.completed_at is not None
    assert stored.retryable is False
    assert stored.worker_id is None
    assert stored.lease_expires_at is None

    log = db_session.scalar(
        select(OperationLog).where(
            OperationLog.action == "registration.task.manual_confirm"
        )
    )
    assert log.result == "success"
    assert log.after_summary["task_status"] == "REGISTERED"
    assert log.after_summary["current_step"] == "COMPLETED"
    assert log.after_summary["evidence_recorded"] is True
    assert log.after_summary["evidence_sha256"] == hashlib.sha256(
        evidence.encode("utf-8")
    ).hexdigest()
    assert "register@example.com" not in str(log.after_summary)


def test_manual_registration_confirmation_accepts_submission_unknown(
    client, db_session, operator_context, handoff_task
):
    handoff_task.task_status = "SUBMISSION_UNKNOWN"
    handoff_task.current_step = "HANDOFF_SUBMISSION_UNKNOWN"
    handoff_task.last_external_action = "SUBMISSION_UNKNOWN"
    db_session.commit()

    response = client.post(
        f"/api/v1/registration/tasks/{handoff_task.id}/manual-confirm",
        json={"evidence_ref": "account-unknown-1"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["task_status"] == "REGISTERED"


def test_manual_registration_confirmation_requires_csrf_and_evidence(
    client, operator_context, handoff_task
):
    path = f"/api/v1/registration/tasks/{handoff_task.id}/manual-confirm"
    denied = client.post(
        path,
        json={"evidence_ref": "account-1"},
        headers={"X-CSRF-Token": "wrong"},
    )
    assert denied.status_code == 403

    assert client.post(path, json={}).status_code == 422
    assert client.post(path, json={"evidence_ref": "   "}).status_code == 422
    assert (
        client.post(path, json={"evidence_ref": "x" * 256}).status_code == 422
    )


def test_manual_registration_confirmation_rejects_read_only_role(
    client, reviewer, auth_context_factory, handoff_task
):
    auth_context_factory(reviewer)

    response = client.post(
        f"/api/v1/registration/tasks/{handoff_task.id}/manual-confirm",
        json={"evidence_ref": "account-1"},
    )

    assert response.status_code == 403


def test_submission_unknown_cancel_requires_reconcile_not_registered(
    client, db_session, operator_context, handoff_task
):
    handoff_task.task_status = "NEEDS_MANUAL_REVIEW"
    handoff_task.current_step = "HANDOFF_SUBMISSION_UNKNOWN"
    handoff_task.last_external_action = "SUBMISSION_UNKNOWN"
    handoff_task.automation_checkpoint = {"schema_version": 1, "phase": "SUBMITTED"}
    db_session.commit()

    blocked = client.post(f"/api/v1/registration/tasks/{handoff_task.id}/cancel")
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "PLATFORM_RECONCILIATION_REQUIRED"

    denied = client.post(
        f"/api/v1/registration/tasks/{handoff_task.id}/reconcile",
        json={"outcome": "not_registered"},
        headers={"X-CSRF-Token": "wrong"},
    )
    assert denied.status_code == 403

    reconciled = client.post(
        f"/api/v1/registration/tasks/{handoff_task.id}/reconcile",
        json={"outcome": "not_registered", "note": "平台登录失败，确认未注册"},
    )
    assert reconciled.status_code == 200, reconciled.text
    body = reconciled.json()
    assert body["task_status"] == "CANCELLED"
    assert body["current_step"] == "平台核查未注册，已取消"

    db_session.expire_all()
    stored = db_session.get(RegistrationTask, handoff_task.id)
    assert stored.last_external_action is None
    assert stored.browser_handoff_id is None
    assert stored.automation_checkpoint is None
    assert stored.completed_at is not None
    log = db_session.scalar(
        select(OperationLog).where(
            OperationLog.action == "registration.task.reconcile"
        )
    )
    assert log.result == "success"
    assert log.after_summary["reconciled_outcome"] == "not_registered"

    retried = client.post(f"/api/v1/registration/tasks/{handoff_task.id}/retry")
    assert retried.status_code == 200, retried.text
    assert retried.json()["task_status"] == "PENDING"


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


def test_task_response_flags_already_registered_account(
    client, db_session, operator_context, handoff_task
):
    handoff_task.task_status = "REGISTERED"
    handoff_task.current_step = "ALREADY_REGISTERED"
    db_session.commit()

    response = client.get(f"/api/v1/registration/tasks/{handoff_task.id}")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["already_registered"] is True
    assert body["task_status"] == "REGISTERED"


def test_manual_browser_endpoint_starts_autofill(
    client, db_session, operator_context, handoff_task, monkeypatch
):
    calls = []

    def fake_start(task_id, engine, *, mode="playwright"):
        calls.append((str(task_id), mode))
        return "STARTED"

    monkeypatch.setattr(
        "app.api.v1.registration.manual_browser_launcher.start", fake_start
    )

    response = client.post(
        f"/api/v1/registration/tasks/{handoff_task.id}/manual-browser"
    )

    assert response.status_code == 202, response.text
    assert response.json() == {"status": "STARTED"}
    assert calls == [(handoff_task.id, "playwright")]


def test_manual_browser_endpoint_supports_cdp_takeover(
    client, db_session, operator_context, handoff_task, monkeypatch
):
    calls = []

    def fake_start(task_id, engine, *, mode="playwright"):
        calls.append((str(task_id), mode))
        return "CDP_STARTED"

    monkeypatch.setattr(
        "app.api.v1.registration.manual_browser_launcher.start", fake_start
    )

    response = client.post(
        f"/api/v1/registration/tasks/{handoff_task.id}/manual-browser",
        params={"mode": "cdp"},
    )

    assert response.status_code == 202, response.text
    assert response.json() == {"status": "CDP_STARTED"}
    assert calls == [(handoff_task.id, "cdp")]


def test_manual_browser_endpoint_requires_csrf(
    client, operator_context, handoff_task
):
    response = client.post(
        f"/api/v1/registration/tasks/{handoff_task.id}/manual-browser",
        headers={"X-CSRF-Token": "wrong"},
    )

    assert response.status_code == 403


def test_manual_registration_confirmation_rejects_terminal_task(
    client, db_session, operator_context, handoff_task
):
    handoff_task.task_status = "REGISTERED"
    db_session.commit()

    response = client.post(
        f"/api/v1/registration/tasks/{handoff_task.id}/manual-confirm",
        json={"evidence_ref": "account-1"},
    )

    assert response.status_code == 409
    assert response.json()["code"] == "INVALID_TASK_STATE"


def test_retry_limit_with_open_browser_can_resume(
    client, db_session, operator_context, handoff_task
):
    handoff_task.task_status = "NEEDS_MANUAL_REVIEW"
    handoff_task.current_step = "RETRY_LIMIT_MANUAL_REVIEW"
    handoff_task.browser_handoff_id = str(uuid4())
    db_session.commit()

    response = client.get(f"/api/v1/registration/tasks/{handoff_task.id}/handoff")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["browser_handoff_id"] == handoff_task.browser_handoff_id
    assert body["resumable"] is True

    resumed = client.post(f"/api/v1/registration/tasks/{handoff_task.id}/resume")
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["task_status"] == "PENDING"
