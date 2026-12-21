from datetime import timedelta
from uuid import uuid4

from test_registration_api import registration_records as registration_records_fixture

from app.models import (
    Journal,
    JournalSubmissionPortal,
    RegistrationTask,
    utc_now,
)

registration_records = registration_records_fixture


def make_task(
    db_session,
    records,
    *,
    journal,
    portal,
    key,
    status,
    step,
    platform_code="TEST_PLATFORM",
):
    task = RegistrationTask(
        id=str(uuid4()),
        author_id=records.author.id,
        publisher_id=records.publisher.id,
        journal_id=journal.id,
        portal_id=portal.id,
        authorization_id=records.grant.id,
        platform_code=platform_code,
        task_status=status,
        current_step=step,
        registration_email_snapshot="author@example.org",
        last_activity_at=utc_now(),
        idempotency_key=key,
        created_by=records.user.id,
    )
    db_session.add(task)
    db_session.commit()
    return task


def second_journal(db_session, records, *, name, host):
    journal = Journal(
        publisher_id=records.publisher.id,
        name=name,
        subject_categories=[],
        article_types=[],
        identity_status="VERIFIED",
    )
    db_session.add(journal)
    db_session.flush()
    portal = JournalSubmissionPortal(
        journal_id=journal.id,
        original_url=f"https://{host}/start",
        final_url=f"https://{host}/register",
        redirect_chain=[],
        verification_status="VERIFIED",
        access_status="ACCESSIBLE",
        platform_code="OTHER_PLATFORM",
        confidence=1.0,
        evidence_summary=[],
        normalized_host=host,
        adapter_code="TEST_ADAPTER",
        adapter_name="Other Adapter",
        adapter_version="1.0.0",
        adapter_support_status="SUPPORTED",
        adapter_allowed_domains=[host],
        adapter_last_verified_at=utc_now(),
        support_status="SUPPORTED",
    )
    db_session.add(portal)
    db_session.commit()
    return journal, portal


def test_accounts_aggregate_success_and_cancel_by_author_journal(
    client, operator_context, db_session, registration_records
):
    make_task(
        db_session,
        registration_records,
        journal=registration_records.journal,
        portal=registration_records.portal,
        key="account-success-1",
        status="REGISTERED",
        step="ALREADY_REGISTERED",
    )
    make_task(
        db_session,
        registration_records,
        journal=registration_records.journal,
        portal=registration_records.portal,
        key="account-cancel-1",
        status="CANCELLED",
        step="用户取消",
    )

    response = client.get("/api/v1/registration/accounts")

    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert len(items) == 1
    item = items[0]
    assert item["author_name"] == "Registration API Author"
    assert item["journal_name"] == "Registration API Journal"
    assert item["publisher_name"] == "Elsevier"
    assert item["registration_email"] == "author@example.org"
    assert "password" not in item
    assert item["result"] == "SUCCESS"
    assert item["success_count"] == 1
    assert item["cancelled_count"] == 1
    assert item["total_count"] == 2


def test_accounts_group_by_journal_and_exclude_deleted(
    client, operator_context, db_session, registration_records
):
    make_task(
        db_session,
        registration_records,
        journal=registration_records.journal,
        portal=registration_records.portal,
        key="account-success-2",
        status="REGISTERED",
        step="COMPLETED",
    )
    other_journal, other_portal = second_journal(
        db_session,
        registration_records,
        name="Failed Journal",
        host="other.example",
    )
    make_task(
        db_session,
        registration_records,
        journal=other_journal,
        portal=other_portal,
        key="account-failed-1",
        status="FAILED",
        step="REGISTRATION_FAILED",
        platform_code="OTHER_PLATFORM",
    )
    deleted_journal, deleted_portal = second_journal(
        db_session,
        registration_records,
        name="Deleted Journal",
        host="deleted.example",
    )
    make_task(
        db_session,
        registration_records,
        journal=deleted_journal,
        portal=deleted_portal,
        key="account-deleted-1",
        status="DELETED",
        step="DELETED",
        platform_code="OTHER_PLATFORM",
    )

    response = client.get("/api/v1/registration/accounts")

    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert {item["journal_name"] for item in items} == {
        "Registration API Journal",
        "Failed Journal",
    }
    failed = next(
        item for item in items if item["journal_name"] == "Failed Journal"
    )
    assert failed["result"] == "FAILED"
    assert failed["failed_count"] == 1


def test_accounts_filter_by_result(
    client, operator_context, db_session, registration_records
):
    make_task(
        db_session,
        registration_records,
        journal=registration_records.journal,
        portal=registration_records.portal,
        key="account-success-3",
        status="REGISTERED",
        step="COMPLETED",
    )
    other_journal, other_portal = second_journal(
        db_session,
        registration_records,
        name="Pending Journal",
        host="pending.example",
    )
    make_task(
        db_session,
        registration_records,
        journal=other_journal,
        portal=other_portal,
        key="account-pending-1",
        status="PROCESSING",
        step="WAITING_CAPTCHA",
        platform_code="OTHER_PLATFORM",
    )

    success = client.get(
        "/api/v1/registration/accounts", params={"result": "SUCCESS"}
    )
    pending = client.get(
        "/api/v1/registration/accounts", params={"result": "PENDING"}
    )

    assert success.status_code == 200
    assert [item["result"] for item in success.json()["items"]] == ["SUCCESS"]
    assert pending.status_code == 200
    assert [item["result"] for item in pending.json()["items"]] == ["PENDING"]


def test_accounts_paginate_groups_by_coalesced_activity(
    client, operator_context, db_session, registration_records
):
    old_task = make_task(
        db_session,
        registration_records,
        journal=registration_records.journal,
        portal=registration_records.portal,
        key="account-old-activity",
        status="REGISTERED",
        step="COMPLETED",
    )
    old_task.last_activity_at = utc_now() - timedelta(days=1)
    old_task.created_at = utc_now() - timedelta(days=1)
    new_journal, new_portal = second_journal(
        db_session,
        registration_records,
        name="New Activity Journal",
        host="new-activity.example",
    )
    new_task = make_task(
        db_session,
        registration_records,
        journal=new_journal,
        portal=new_portal,
        key="account-new-created-at",
        status="PENDING",
        step=None,
        platform_code="OTHER_PLATFORM",
    )
    new_task.last_activity_at = None
    new_task.created_at = utc_now()
    db_session.commit()

    first = client.get("/api/v1/registration/accounts", params={"page_size": 1})
    second = client.get(
        "/api/v1/registration/accounts", params={"page": 2, "page_size": 1}
    )

    assert first.status_code == 200, first.text
    assert first.json()["total"] == 2
    assert [item["journal_name"] for item in first.json()["items"]] == [
        "New Activity Journal"
    ]
    assert second.status_code == 200, second.text
    assert second.json()["total"] == 2
    assert [item["journal_name"] for item in second.json()["items"]] == [
        "Registration API Journal"
    ]
