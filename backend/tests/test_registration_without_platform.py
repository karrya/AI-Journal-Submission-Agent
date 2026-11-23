from test_registration_api import (
    approved_input as approved_input_fixture,
    registration_records as registration_records_fixture,
)

from app.models import JournalSubmissionPortal, RegistrationTask
from app.workers.registration_worker import RegistrationWorker

registration_records = registration_records_fixture
approved_input = approved_input_fixture


def test_platform_is_optional_and_existing_supported_portal_is_auto_matched(
    client, db_session, operator_context, approved_input, registration_records
):
    payload = dict(approved_input)
    payload.pop("platform_code")

    response = client.post("/api/v1/registration/tasks", json=payload)

    assert response.status_code == 202, response.text
    assert response.json()["platform_code"] == "TEST_PLATFORM"
    task = db_session.get(RegistrationTask, response.json()["id"])
    assert task.portal_id == registration_records.portal.id
    assert task.adapter_code == "TEST_ADAPTER"


def test_no_portal_uses_journal_manual_url_without_external_action(
    client, db_session, db_engine, operator_context, approved_input, registration_records
):
    payload = dict(approved_input)
    payload.pop("platform_code")
    db_session.delete(registration_records.portal)
    registration_records.journal.submission_url = "https://wiley.atyponrex.com/journal/APEC"
    db_session.commit()

    response = client.post("/api/v1/registration/tasks", json=payload)

    assert response.status_code == 202, response.text
    task = db_session.get(RegistrationTask, response.json()["id"])
    assert task.platform_code == "UNKNOWN"
    portal = db_session.get(JournalSubmissionPortal, task.portal_id)
    assert portal.final_url == "https://wiley.atyponrex.com/journal/APEC"
    assert portal.access_status == "MANUAL_REVIEW"
    assert portal.adapter_code is None
    assert task.last_external_action is None

    worker = RegistrationWorker(db_engine, worker_id="worker-manual-only")
    assert worker.run_once() is True
    db_session.rollback()
    task = db_session.get(RegistrationTask, task.id)
    assert task.task_status == "NEEDS_MANUAL_REVIEW"
    assert task.current_step == "HANDOFF_MANUAL_REVIEW"
    assert task.last_external_action is None

    handoff = client.get(f"/api/v1/registration/tasks/{task.id}/handoff")
    assert handoff.status_code == 200, handoff.text
    assert handoff.json()["manual_url"] == "https://wiley.atyponrex.com/journal/APEC"
    assert handoff.json()["resumable"] is False
