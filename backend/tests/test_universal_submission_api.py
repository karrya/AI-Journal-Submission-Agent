import pytest

from app.core.config import get_settings
from test_universal_submission_start import (
    grant_start_permissions,
    prepare_material,
)


@pytest.fixture(autouse=True)
def enable_universal_ai(monkeypatch):
    monkeypatch.setenv("SUBMISSION_AI_AUTOMATION_ENABLED", "true")


def start_request(client, records, *, key="api-universal-start-0001"):
    return client.post(
        f"/api/v1/manuscripts/{records.manuscript.id}/ai-submissions",
        json={"journal_id": records.journal.id, "idempotency_key": key},
    )


def prepare_api_material(db_session, records, version_file_factory):
    return prepare_material(db_session, records, version_file_factory)


def test_ai_start_route_creates_universal_task(
    client,
    db_session,
    operator_context,
    operator,
    submission_records,
    verified_submission_accounts,
    grant_factory,
    version_file_factory,
):
    grant_start_permissions(grant_factory, operator, submission_records.author)
    version, _ = prepare_api_material(db_session, submission_records, version_file_factory)

    response = start_request(client, submission_records)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["adapter_code"] == "UNIVERSAL_AI"
    assert body["adapter_version"] == "1.0.0"
    assert body["manuscript_version_id"] == version.id
    assert body["submission_id"]


def test_ai_start_route_requires_csrf(
    client,
    db_session,
    operator_context,
    operator,
    submission_records,
    verified_submission_accounts,
    grant_factory,
    version_file_factory,
):
    grant_start_permissions(grant_factory, operator, submission_records.author)
    prepare_api_material(db_session, submission_records, version_file_factory)
    client.headers.pop("X-CSRF-Token")

    response = start_request(client, submission_records)

    assert response.status_code == 403
    assert response.json()["code"] == "SECURITY_CHECK_FAILED"


def test_ai_start_route_reports_disabled_feature(
    client,
    db_session,
    operator_context,
    operator,
    submission_records,
    verified_submission_accounts,
    grant_factory,
    version_file_factory,
    monkeypatch,
):
    grant_start_permissions(grant_factory, operator, submission_records.author)
    prepare_api_material(db_session, submission_records, version_file_factory)
    monkeypatch.setattr(get_settings(), "submission_ai_automation_enabled", False)

    response = start_request(client, submission_records)

    assert response.status_code == 409
    assert response.json()["code"] == "SUBMISSION_AI_DISABLED"


def test_ai_start_route_requires_authorization(
    client,
    db_session,
    operator_context,
    submission_records,
    verified_submission_accounts,
    version_file_factory,
):
    prepare_api_material(db_session, submission_records, version_file_factory)

    response = start_request(client, submission_records)

    assert response.status_code == 403
    assert response.json()["code"] == "PERMISSION_DENIED"
