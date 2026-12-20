from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.models import Author

pytestmark = pytest.mark.usefixtures("verified_submission_accounts")


def active_grant(grant_factory, *, user, author, permissions=None):
    now = datetime.now(UTC)
    return grant_factory(
        user=user,
        author=author,
        permissions=permissions
        or ["manuscript:read", "submission:read", "submission:manage"],
        valid_from=now - timedelta(minutes=5),
        valid_to=now + timedelta(hours=1),
    )


def submission_payload(records, **overrides):
    payload = {
        "author_id": records.author.id,
        "journal_id": records.journal.id,
        "portal_id": records.portal.id,
        "notes": "first target",
    }
    payload.update(overrides)
    return payload


def create_submission(client, records, **overrides):
    return client.post(
        f"/api/v1/manuscripts/{records.manuscript.id}/submissions",
        json=submission_payload(records, **overrides),
    )


def test_create_and_transition_submission(
    client, operator_context, submission_records, grant_factory, operator
):
    active_grant(grant_factory, user=operator, author=submission_records.author)
    created = create_submission(client, submission_records)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["status"] == "planned"
    assert body["latest_task_status"] is None
    assert body["latest_task_step"] is None
    assert body["round_number"] == 1
    assert body["journal_name"] == "Journal A"
    assert body["publisher_name"] == "Elsevier"
    assert body["notes"] == "first target"
    assert set(body["allowed_transitions"]) == {
        "preparing",
        "submitted",
        "cancelled",
    }
    submission_id = body["id"]

    detail = client.get(f"/api/v1/submissions/{submission_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json() == body
    listed = client.get(
        f"/api/v1/manuscripts/{submission_records.manuscript.id}/submissions",
        params={"page": 1, "page_size": 20, "status": "planned"},
    )
    assert listed.status_code == 200, listed.text
    assert listed.json()["total"] == 1
    assert listed.json()["items"] == [body]

    submitted = client.post(
        f"/api/v1/submissions/{submission_id}/transitions",
        json={
            "target": "submitted",
            "note": "Submitted directly on journal site",
            "submitted_at": "2026-11-21T08:00:00Z",
        },
    )
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["status"] == "submitted"
    assert submitted.json()["submitted_at"] == "2026-11-21T08:00:00Z"

    history = client.get(f"/api/v1/submissions/{submission_id}/history")
    assert history.status_code == 200, history.text
    assert history.json()["items"] == [
        {
            "id": history.json()["items"][0]["id"],
            "submission_id": submission_id,
            "from_status": "planned",
            "to_status": "submitted",
            "source": "manual",
            "task_id": None,
            "actor_user_id": operator.id,
            "note": "Submitted directly on journal site",
            "created_at": history.json()["items"][0]["created_at"],
        }
    ]


def test_list_supports_pagination_and_status_whitelist(
    client, operator_context, submission_records, grant_factory, operator
):
    active_grant(grant_factory, user=operator, author=submission_records.author)
    first = create_submission(client, submission_records)
    second = create_submission(
        client,
        submission_records,
        journal_id=submission_records.second_journal.id,
        portal_id=submission_records.second_portal.id,
    )
    assert first.status_code == second.status_code == 201
    cancelled = client.post(
        f"/api/v1/submissions/{first.json()['id']}/transitions",
        json={"target": "cancelled", "note": "No longer a target"},
    )
    assert cancelled.status_code == 200, cancelled.text
    path = f"/api/v1/manuscripts/{submission_records.manuscript.id}/submissions"

    page = client.get(path, params={"page": 1, "page_size": 1})
    assert page.status_code == 200, page.text
    assert page.json()["page"] == page.json()["page_size"] == 1
    assert page.json()["total"] == 2
    assert len(page.json()["items"]) == 1
    cancelled_page = client.get(path, params={"status": "cancelled"})
    assert [item["id"] for item in cancelled_page.json()["items"]] == [
        first.json()["id"]
    ]
    planned_page = client.get(path, params={"status": "planned"})
    assert [item["id"] for item in planned_page.json()["items"]] == [
        second.json()["id"]
    ]
    for params in ({"status": "archived"}, {"page": 0}, {"page_size": 101}):
        response = client.get(path, params=params)
        assert response.status_code == 422, response.text
        assert response.json()["code"] == "VALIDATION_ERROR"


def test_submission_routes_require_authentication(
    client, submission_records, grant_factory, operator
):
    active_grant(grant_factory, user=operator, author=submission_records.author)
    list_path = f"/api/v1/manuscripts/{submission_records.manuscript.id}/submissions"
    assert client.get(list_path).status_code == 401
    assert create_submission(client, submission_records).status_code == 401
    assert client.get(f"/api/v1/submissions/{uuid4()}").status_code == 401
    assert client.get(f"/api/v1/submissions/{uuid4()}/history").status_code == 401
    assert client.post(
        f"/api/v1/submissions/{uuid4()}/transitions",
        json={"target": "cancelled", "note": "Cancel"},
    ).status_code == 401


def test_submission_writes_require_csrf(
    client, operator_context, submission_records, grant_factory, operator
):
    active_grant(grant_factory, user=operator, author=submission_records.author)
    client.headers.pop("X-CSRF-Token")
    denied = create_submission(client, submission_records)
    assert denied.status_code == 403, denied.text
    assert denied.json()["code"] == "SECURITY_CHECK_FAILED"

    client.headers["X-CSRF-Token"] = operator_context.csrf_token
    created = create_submission(client, submission_records)
    assert created.status_code == 201, created.text
    submission_id = created.json()["id"]
    client.headers.pop("X-CSRF-Token")
    denied_transition = client.post(
        f"/api/v1/submissions/{submission_id}/transitions",
        json={"target": "cancelled", "note": "Cancel"},
    )
    assert denied_transition.status_code == 403, denied_transition.text
    assert denied_transition.json()["code"] == "SECURITY_CHECK_FAILED"
    assert client.get(f"/api/v1/submissions/{submission_id}").json()["status"] == "planned"
    assert client.get(f"/api/v1/submissions/{submission_id}/history").json() == {
        "items": []
    }


def test_cross_author_access_is_denied_without_exposing_submission_data(
    client,
    db_session,
    operator_context,
    submission_records,
    grant_factory,
    operator,
    user_factory,
    auth_context_factory,
):
    active_grant(grant_factory, user=operator, author=submission_records.author)
    created = create_submission(client, submission_records)
    assert created.status_code == 201, created.text
    submission_id = created.json()["id"]

    other_author = Author(display_name="Other Author", alternate_names=[])
    db_session.add(other_author)
    db_session.commit()
    other_user = user_factory("other-operator", roles=("submission_operator",))
    active_grant(grant_factory, user=other_user, author=other_author)
    auth_context_factory(other_user)

    for response in (
        client.get(f"/api/v1/submissions/{submission_id}"),
        client.get(f"/api/v1/submissions/{submission_id}/history"),
        client.get(
            f"/api/v1/manuscripts/{submission_records.manuscript.id}/submissions"
        ),
        client.post(
            f"/api/v1/manuscripts/{submission_records.manuscript.id}/submissions",
            json=submission_payload(submission_records),
        ),
        client.post(
            f"/api/v1/submissions/{submission_id}/transitions",
            json={"target": "cancelled", "note": "Not authorized"},
        ),
    ):
        assert response.status_code == 403, response.text
        assert response.json()["code"] == "PERMISSION_DENIED"
        assert "status" not in response.json()
        assert "items" not in response.json()


def test_same_journal_active_round_conflict(
    client, operator_context, submission_records, grant_factory, operator
):
    active_grant(grant_factory, user=operator, author=submission_records.author)
    first = create_submission(client, submission_records)
    duplicate = create_submission(client, submission_records)
    assert first.status_code == 201, first.text
    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json()["code"] == "SUBMISSION_ROUND_ACTIVE"


def test_invalid_transition_is_a_conflict_and_appends_no_history(
    client, operator_context, submission_records, grant_factory, operator
):
    active_grant(grant_factory, user=operator, author=submission_records.author)
    created = create_submission(client, submission_records)
    submission_id = created.json()["id"]
    response = client.post(
        f"/api/v1/submissions/{submission_id}/transitions",
        json={"target": "accepted", "note": "Invalid direct acceptance"},
    )
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "INVALID_SUBMISSION_STATE"
    assert client.get(f"/api/v1/submissions/{submission_id}").json()["status"] == "planned"
    assert client.get(f"/api/v1/submissions/{submission_id}/history").json() == {
        "items": []
    }


def test_mismatched_portal_is_rejected_as_validation_error(
    client, operator_context, submission_records, grant_factory, operator
):
    active_grant(grant_factory, user=operator, author=submission_records.author)
    response = create_submission(
        client, submission_records, portal_id=submission_records.second_portal.id
    )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_missing_manuscript_and_submission_return_not_found(
    client, operator_context, submission_records, grant_factory, operator
):
    active_grant(grant_factory, user=operator, author=submission_records.author)
    missing_manuscript = uuid4()
    missing_submission = uuid4()
    responses = (
        client.post(
            f"/api/v1/manuscripts/{missing_manuscript}/submissions",
            json=submission_payload(submission_records),
        ),
        client.get(f"/api/v1/manuscripts/{missing_manuscript}/submissions"),
        client.get(f"/api/v1/submissions/{missing_submission}"),
        client.get(f"/api/v1/submissions/{missing_submission}/history"),
        client.post(
            f"/api/v1/submissions/{missing_submission}/transitions",
            json={"target": "cancelled", "note": "Missing"},
        ),
    )
    for response in responses:
        assert response.status_code == 404, response.text
        assert response.json()["code"] == "RESOURCE_NOT_FOUND"


def test_submission_status_cannot_be_changed_with_an_arbitrary_patch(
    client, operator_context, submission_records, grant_factory, operator
):
    active_grant(grant_factory, user=operator, author=submission_records.author)
    created = create_submission(client, submission_records)
    submission_id = created.json()["id"]
    response = client.patch(
        f"/api/v1/submissions/{submission_id}", json={"status": "rejected"}
    )
    assert response.status_code == 405, response.text
    assert client.get(f"/api/v1/submissions/{submission_id}").json()["status"] == "planned"


def test_latest_task_and_evidence_lists_are_authorized_and_hide_storage(
    client,
    db_session,
    operator_context,
    operator,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
):
    from app.models import Submission
    from app.services.submission_evidence import SubmissionEvidenceService
    from test_submission_preparation import prepare, prepare_input

    task = prepare(
        db_session,
        operator,
        prepared_submission,
        prepare_input(
            prepared_submission,
            manuscript_version,
            manuscript_file,
            journal_account,
        ),
    )
    submission = db_session.get(Submission, str(prepared_submission.id))
    evidence = SubmissionEvidenceService(db_session).save(
        submission=submission,
        task=task,
        kind="before_final_submit",
        content_type="image/png",
        content=b"\x89PNG\r\n\x1a\nauthorized-test-image",
    )
    db_session.commit()

    task_response = client.get(
        f"/api/v1/submissions/{prepared_submission.id}/tasks/latest"
    )
    assert task_response.status_code == 200, task_response.text
    assert task_response.json()["id"] == task.id
    assert task_response.json()["task_status"] == "PENDING"
    assert task_response.json()["files"] == [
        {
            "purpose": "main_document",
            "original_filename": manuscript_file.original_filename,
            "size_bytes": manuscript_file.size_bytes,
            "sha256": manuscript_file.sha256,
        }
    ]
    assert "credential_ref" not in task_response.text

    evidence_response = client.get(
        f"/api/v1/submissions/{prepared_submission.id}/evidence"
    )
    assert evidence_response.status_code == 200, evidence_response.text
    body = evidence_response.json()
    assert len(body["items"]) == 1
    assert body["items"][0] == {
        "id": evidence.id,
        "submission_id": str(prepared_submission.id),
        "submission_task_id": task.id,
        "kind": "before_final_submit",
        "content_type": "image/png",
        "sha256": evidence.sha256,
        "collected_at": body["items"][0]["collected_at"],
        "created_at": body["items"][0]["created_at"],
    }
    assert "storage_path" not in evidence_response.text
