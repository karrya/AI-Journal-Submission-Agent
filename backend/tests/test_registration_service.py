"""Registration task creation, authorization, and workflow state transitions."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models import (
    Author,
    AuthorAuthorization,
    AuthorEmail,
    Journal,
    JournalSubmissionPortal,
    Publisher,
    RegistrationMailboxAuthorization,
    RegistrationTask,
    User,
    utc_now,
)
from app.schemas.registration import RegistrationTaskCreate
from app.security.author_passwords import encrypt_author_password
from app.services.registration import RegistrationService
from app.services.registration_workflow import RegistrationWorkflowService


@pytest.fixture
def registration_records(db_session, operator):
    now = utc_now()
    password = encrypt_author_password("Synthetic-Registration-Passphrase!")
    author = Author(
        display_name="Task Author",
        alternate_names=[],
        registration_password_ciphertext=password,
    )
    other_author = Author(
        display_name="Other Task Author",
        alternate_names=[],
        registration_password_ciphertext=password,
    )
    publisher = Publisher(
        name="Elsevier",
        normalized_name="elsevier",
        registration_code="ELSEVIER",
        registration_support_status="SUPPORTED",
        registration_support_level="V0_1",
        registration_official_domains=["register.example"],
    )
    db_session.add_all([author, other_author, publisher])
    db_session.flush()
    registration_email = AuthorEmail(
        author_id=author.id,
        email="synthetic-registration-a",
        normalized_email="synthetic-registration-a",
        purpose="registration",
        verification_status="unverified",
        authorization_status="unconfirmed",
    )
    second_registration_email = AuthorEmail(
        author_id=author.id,
        email="synthetic-registration-b",
        normalized_email="synthetic-registration-b",
        purpose="registration",
        verification_status="verified",
        authorization_status="authorized",
    )
    journal = Journal(
        publisher_id=publisher.id,
        name="Task Journal",
        subject_categories=[],
        article_types=[],
        identity_status="VERIFIED",
    )
    db_session.add(journal)
    db_session.flush()
    portal = JournalSubmissionPortal(
        journal_id=journal.id,
        original_url="https://register.example/start",
        final_url="https://register.example/register",
        redirect_chain=[],
        verification_status="VERIFIED",
        access_status="ACCESSIBLE",
        platform_code="TEST_PLATFORM",
        confidence=1.0,
        evidence_summary=[],
        normalized_host="register.example",
        adapter_code="TEST_ADAPTER",
        adapter_name="Test Adapter",
        adapter_version="1.2.3",
        adapter_support_status="SUPPORTED",
        adapter_allowed_domains=["register.example"],
        adapter_last_verified_at=now,
        support_status="SUPPORTED",
    )
    grant = AuthorAuthorization(
        author_id=author.id,
        user_id=operator.id,
        permissions=["account:register"],
        valid_from=now - timedelta(minutes=1),
        valid_to=now + timedelta(hours=1),
    )
    db_session.add_all([portal, grant, registration_email, second_registration_email])
    db_session.commit()
    return SimpleNamespace(
        author=author,
        other_author=other_author,
        publisher=publisher,
        journal=journal,
        support=publisher,
        portal=portal,
        grant=grant,
        registration_email=registration_email,
        second_registration_email=second_registration_email,
        user=operator,
    )


@pytest.fixture
def approved_input(registration_records):
    return RegistrationTaskCreate(
        author_id=registration_records.author.id,
        publisher_id=registration_records.publisher.id,
        journal_id=registration_records.journal.id,
        authorization_id=registration_records.grant.id,
        registration_email_id=registration_records.registration_email.id,
        confirm_registration_email=True,
        platform_code="TEST_PLATFORM",
        idempotency_key="registration-service-key-0001",
    )


@pytest.fixture
def task(db_session, operator, approved_input):
    return RegistrationService(db_session, operator, "fixture-create").create_task(
        approved_input
    )


def assert_app_error(caught, status_code, code):
    assert caught.value.status_code == status_code
    assert caught.value.code == code


def test_create_and_reuse_registration_task(
    db_session, operator, approved_input, registration_records
):
    service = RegistrationService(db_session, operator, "request-create")

    first = service.create_task(approved_input)
    registration_records.author.registration_password_ciphertext = None
    db_session.commit()
    second = service.create_task(approved_input)

    assert first.id == second.id
    assert first.task_status == "PENDING"
    assert first.created_by == operator.id
    assert db_session.scalar(select(func.count(RegistrationTask.id))) == 1


def test_new_registration_task_requires_author_password(
    db_session, operator, approved_input, registration_records
):
    registration_records.author.registration_password_ciphertext = None
    db_session.commit()
    with pytest.raises(AppError) as caught:
        RegistrationService(db_session, operator, "request-create").create_task(
            approved_input
        )
    assert_app_error(caught, 422, "REGISTRATION_PASSWORD_REQUIRED")


def test_create_binds_verified_portal_and_adapter_without_client_url(
    db_session, operator, approved_input, registration_records
):
    task = RegistrationService(db_session, operator, "request-create").create_task(
        approved_input
    )

    assert task.portal_id == registration_records.portal.id
    assert task.adapter_code == "TEST_ADAPTER"
    assert task.adapter_version == "1.2.3"
    assert not hasattr(task, "registration_url")


def test_create_skips_unsupported_newer_portal_for_supported_older_portal(
    db_session, operator, approved_input, registration_records
):
    db_session.add(
        JournalSubmissionPortal(
            journal_id=registration_records.journal.id,
            original_url="https://register.example/newer",
            final_url="https://register.example/newer",
            redirect_chain=[],
            verification_status="VERIFIED",
            access_status="ACCESSIBLE",
            platform_code="TEST_PLATFORM",
            confidence=1.0,
            evidence_summary=[],
            normalized_host="register.example",
            adapter_code="NEWER_ADAPTER",
            adapter_name="Newer Test Adapter",
            adapter_version="9.9.9",
            adapter_support_status="SUPPORTED",
            adapter_allowed_domains=["register.example"],
            adapter_last_verified_at=utc_now(),
            support_status="TESTING",
            created_at=registration_records.portal.created_at + timedelta(minutes=1),
        )
    )
    db_session.commit()

    task = RegistrationService(db_session, operator, "request-create").create_task(
        approved_input
    )

    assert task.portal_id == registration_records.portal.id
    assert task.adapter_code == "TEST_ADAPTER"
    assert task.adapter_version == "1.2.3"


def test_concurrent_create_with_same_key_creates_one_task(
    db_engine, db_session, registration_records, approved_input
):
    user_id = registration_records.user.id

    def create():
        with Session(bind=db_engine, expire_on_commit=False) as session:
            user = session.get(User, user_id)
            return RegistrationService(session, user, "request-concurrent").create_task(
                approved_input
            ).id

    with ThreadPoolExecutor(max_workers=2) as pool:
        ids = list(pool.map(lambda _: create(), range(2)))

    assert ids[0] == ids[1]
    assert db_session.scalar(select(func.count(RegistrationTask.id))) == 1


def test_idempotency_key_cannot_be_reused_for_another_target(
    db_session, operator, approved_input, registration_records
):
    service = RegistrationService(db_session, operator, "request-create")
    service.create_task(approved_input)
    other_journal = Journal(
        publisher_id=registration_records.publisher.id,
        name="Other Task Journal",
        subject_categories=[],
        article_types=[],
    )
    db_session.add(other_journal)
    db_session.commit()
    changed = approved_input.model_copy(update={"journal_id": other_journal.id})

    with pytest.raises(AppError) as caught:
        service.create_task(changed)

    assert_app_error(caught, 409, "IDEMPOTENCY_KEY_REUSED")
    assert db_session.scalar(select(func.count(RegistrationTask.id))) == 1


def test_admin_cannot_create_without_explicit_author_consent(
    db_session, admin, approved_input
):
    with pytest.raises(AppError) as caught:
        RegistrationService(db_session, admin, "request-admin").create_task(
            approved_input.model_copy(update={"authorization_id": uuid4()})
        )

    assert_app_error(caught, 403, "AUTHORIZATION_INVALID")
    assert db_session.scalar(select(func.count(RegistrationTask.id))) == 0


def test_read_only_role_cannot_create_even_with_author_consent(
    db_session, reviewer, approved_input, registration_records
):
    registration_records.grant.user_id = reviewer.id
    db_session.commit()

    with pytest.raises(AppError) as caught:
        RegistrationService(db_session, reviewer, "request-reviewer").create_task(
            approved_input
        )

    assert_app_error(caught, 403, "PERMISSION_DENIED")


def test_create_rejects_unsupported_target(
    db_session, operator, approved_input, registration_records
):
    registration_records.portal.support_status = "TESTING"
    db_session.commit()

    with pytest.raises(AppError) as caught:
        RegistrationService(db_session, operator, "request-create").create_task(
            approved_input
        )

    assert_app_error(caught, 409, "JOURNAL_ENDPOINT_NOT_SUPPORTED")


def test_client_cannot_select_task_state(approved_input):
    with pytest.raises(ValidationError):
        RegistrationTaskCreate(
            **approved_input.model_dump(), task_status="REGISTERED"
        )


def test_get_and_list_only_return_tasks_with_current_consent(
    db_session, operator, approved_input, task, registration_records
):
    service = RegistrationService(db_session, operator, "request-read")
    records, total = service.list_tasks({}, page=1, page_size=20)

    assert service.get_task(task.id).id == task.id
    assert [record.id for record in records] == [task.id]
    assert total == 1

    registration_records.grant.revoked_at = utc_now()
    db_session.commit()
    records, total = service.list_tasks({}, page=1, page_size=20)

    assert records == []
    assert total == 0
    with pytest.raises(AppError) as caught:
        service.get_task(task.id)
    assert_app_error(caught, 403, "PERMISSION_DENIED")


def test_cancel_after_external_action_requires_reconciliation_and_preserves_evidence(
    db_session, operator, task
):
    task.task_status = "SUBMITTED"
    task.last_external_action = "SUBMIT"
    task.external_evidence_ref = "controlled-platform-evidence"
    db_session.commit()

    with pytest.raises(AppError) as caught:
        RegistrationService(
            db_session, operator, "request-cancel"
        ).cancel_task(task.id, reason="停止后续外部动作")

    assert_app_error(caught, 409, "PLATFORM_RECONCILIATION_REQUIRED")
    assert task.last_external_action == "SUBMIT"
    assert task.external_evidence_ref == "controlled-platform-evidence"


def test_cancelled_or_completed_task_can_be_restarted(db_session, operator, task):
    service = RegistrationService(db_session, operator, "request-retry")
    task.task_status = "CANCELLED"
    task.cancel_requested = True
    task.retryable = True
    task.retry_count = 7
    task.worker_id = "worker-a"
    task.lease_expires_at = utc_now() + timedelta(minutes=5)
    db_session.commit()

    restarted = service.retry_task(task.id, reason="人工确认后重新执行")

    assert restarted.task_status == "PENDING"
    assert restarted.cancel_requested is False
    assert restarted.retryable is False
    assert restarted.retry_count == 0
    assert restarted.worker_id is None
    assert restarted.lease_expires_at is None
    assert restarted.current_step == "人工确认后重新执行"
    assert restarted.last_activity_at is not None


def test_pending_task_cannot_be_restarted(db_session, operator, task):
    with pytest.raises(AppError) as caught:
        RegistrationService(db_session, operator, "request-retry").retry_task(task.id)

    assert_app_error(caught, 409, "INVALID_TASK_STATE")


def test_terminal_task_rejects_generic_transition(task):
    task.task_status = "REGISTERED"

    with pytest.raises(AppError) as caught:
        RegistrationWorkflowService().transition(
            task, "PENDING", actor_id=str(uuid4()), reason="非法回退"
        )

    assert_app_error(caught, 409, "INVALID_TASK_STATE")


def test_submission_states_require_dedicated_workflow_methods(task):
    workflow = RegistrationWorkflowService()
    actor_id = str(uuid4())

    with pytest.raises(AppError) as caught:
        workflow.transition(
            task, "SUBMITTING", actor_id=actor_id, reason="绕过确认"
        )
    assert_app_error(caught, 409, "INVALID_TASK_STATE")

    task.task_status = "FILLING_FORM"
    task.external_evidence_ref = "controlled-form-evidence"
    workflow.mark_ready_to_submit(task, actor_id=actor_id, reason="表单已填写")
    from app.models import RegistrationConfirmation

    confirmation = RegistrationConfirmation(
        task_id=task.id,
        action_type="SUBMIT_REGISTRATION",
        summary_hash="0" * 64,
        token_hash="1" * 64,
        requested_by=actor_id,
        expires_at=utc_now() + timedelta(minutes=5),
        consumed_at=utc_now(),
    )
    workflow.start_submission(
        task,
        actor_id=actor_id,
        confirmation=confirmation,
        reason="确认令牌已核销",
    )
    workflow.mark_submission_unknown(task, actor_id=actor_id, reason="提交结果未知")

    assert task.task_status == "SUBMISSION_UNKNOWN"
    assert task.current_step == "提交结果未知"
    assert task.last_activity_at is not None


def test_submission_cannot_start_before_ready(task):
    with pytest.raises(AppError) as caught:
        RegistrationWorkflowService().start_submission(
            task,
            actor_id=str(uuid4()),
            confirmation=None,
            reason="尚未确认",
        )

    assert_app_error(caught, 409, "INVALID_TASK_STATE")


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
        db_session,
        registration_records.user,
        generic_ai_enabled=True,
    ).create_task(approved_input)

    assert task.entry_source == "USER_PROVIDED"
    assert task.channel_mode == "GENERIC_AI"
    assert task.trust_domain_set == ["example.com", "register.example"]


def test_generic_task_creation_rejected_when_flag_disabled(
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

    with pytest.raises(AppError) as caught:
        RegistrationService(
            db_session, registration_records.user, generic_ai_enabled=False
        ).create_task(approved_input)

    assert caught.value.code == "GENERIC_AI_DISABLED"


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
        db_session,
        registration_records.user,
        generic_ai_enabled=True,
    ).create_task(payload)

    portal = db_session.get(JournalSubmissionPortal, task.portal_id)
    assert portal.entry_source == "USER_PROVIDED"
    assert portal.automation_mode == "GENERIC_AI"
    assert "outside.example.net" in portal.trust_domain_set
    assert task.channel_mode == "GENERIC_AI"


def test_user_provided_urls_on_same_registrable_domain_conflict(
    db_session, registration_records
):
    first = RegistrationTaskCreate(
        author_id=registration_records.author.id,
        publisher_id=registration_records.publisher.id,
        journal_id=registration_records.journal.id,
        authorization_id=registration_records.grant.id,
        registration_email_id=registration_records.registration_email.id,
        confirm_registration_email=True,
        entry_url="https://register.example.com/one",
        entry_source="USER_PROVIDED",
        idempotency_key="idem-domain-conflict-1",
    )
    second = first.model_copy(
        update={
            "entry_url": "https://auth.example.com/two",
            "idempotency_key": "idem-domain-conflict-2",
        }
    )
    service = RegistrationService(
        db_session, registration_records.user, generic_ai_enabled=True
    )
    service.create_task(first)

    with pytest.raises(AppError) as caught:
        service.create_task(second)

    assert caught.value.code == "REGISTRATION_TASK_CONFLICT"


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
        RegistrationService(
            db_session, registration_records.user, generic_ai_enabled=True
        ).create_task(payload)
    assert caught.value.status_code == 422


@pytest.mark.parametrize(
    "entry_url",
    [
        "https://outside.example.net/register?token=classified-link",
        "https://outside.example.net/register#classified-link",
    ],
)
def test_user_provided_entry_url_rejects_query_and_fragment(
    db_session, registration_records, entry_url
):
    payload = RegistrationTaskCreate(
        author_id=registration_records.author.id,
        publisher_id=registration_records.publisher.id,
        journal_id=registration_records.journal.id,
        authorization_id=registration_records.grant.id,
        registration_email_id=registration_records.registration_email.id,
        confirm_registration_email=True,
        entry_url=entry_url,
        entry_source="USER_PROVIDED",
        idempotency_key=f"idem-user-provided-{abs(hash(entry_url))}",
    )

    with pytest.raises(AppError) as caught:
        RegistrationService(
            db_session, registration_records.user, generic_ai_enabled=True
        ).create_task(payload)
    assert caught.value.status_code == 422
