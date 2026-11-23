"""Task-scoped registration email confirmation and immutable evidence."""

import hashlib
from uuid import uuid4

import pytest
from alembic import command
from pydantic import ValidationError
from sqlalchemy import inspect, text
from test_registration_data import FakeCredentialStore
from test_registration_service import approved_input as approved_input_fixture
from test_registration_service import registration_records as registration_records_fixture

from app.automation.registration_contracts import RegistrationAutomationError
from app.automation.registration_data import RegistrationDataProvider
from app.core.errors import AppError
from app.models import utc_now
from app.schemas.registration import RegistrationTaskCreate
from app.services.registration import RegistrationService

approved_input = approved_input_fixture
registration_records = registration_records_fixture


@pytest.mark.parametrize(
    "field", ["registration_email_id", "confirm_registration_email"]
)
def test_registration_email_fields_are_required(approved_input, field):
    values = approved_input.model_dump()
    values.pop(field)

    with pytest.raises(ValidationError):
        RegistrationTaskCreate.model_validate(values)


def test_registration_email_confirmation_is_required(approved_input, registration_records):
    values = approved_input.model_dump()
    values.update(
        {
            "registration_email_id": registration_records.registration_email.id,
            "confirm_registration_email": False,
        }
    )

    with pytest.raises(ValidationError):
        RegistrationTaskCreate.model_validate(values)


def test_confirmed_email_is_frozen_without_changing_global_status(
    db_session, operator, approved_input, registration_records
):
    email = registration_records.registration_email
    email.verification_status = "unverified"
    email.authorization_status = "unconfirmed"
    db_session.commit()
    payload = approved_input.model_copy(
        update={"registration_email_id": email.id, "confirm_registration_email": True}
    )

    task = RegistrationService(db_session, operator, "email-confirm").create_task(payload)

    assert task.registration_email_id == email.id
    assert task.registration_email_snapshot == email.normalized_email
    assert task.registration_email_confirmed_by == operator.id
    assert task.registration_email_confirmed_at is not None
    assert task.registration_email_hash == hashlib.sha256(
        email.normalized_email.encode("utf-8")
    ).hexdigest()
    assert len(task.registration_email_hash) == 64
    assert email.verification_status == "unverified"
    assert email.authorization_status == "unconfirmed"


def test_provider_uses_confirmed_snapshot_even_after_author_email_changes(
    db_session, operator, approved_input, registration_records
):
    email = registration_records.registration_email
    registration_records.author.given_name = "Ada"
    registration_records.author.family_name = "Lovelace"
    email.verification_status = "unverified"
    email.authorization_status = "unconfirmed"
    db_session.commit()
    payload = approved_input.model_copy(
        update={"registration_email_id": email.id, "confirm_registration_email": True}
    )
    task = RegistrationService(db_session, operator, "snapshot").create_task(payload)
    email.normalized_email = "synthetic-changed-after-confirmation"
    email.email = "synthetic-changed-after-confirmation"
    db_session.commit()

    data = RegistrationDataProvider(store=FakeCredentialStore()).load(task, db_session)

    assert data.login_name == task.registration_email_snapshot
    assert data.login_name != email.normalized_email


@pytest.mark.parametrize(
    "field",
    [
        "registration_email_snapshot",
        "registration_email_confirmed_by",
        "registration_email_confirmed_at",
        "registration_email_hash",
    ],
)
def test_provider_fails_closed_when_snapshot_evidence_is_missing(
    db_session, operator, approved_input, registration_records, field
):
    registration_records.author.given_name = "Ada"
    registration_records.author.family_name = "Lovelace"
    task = RegistrationService(db_session, operator, "snapshot-evidence").create_task(
        approved_input
    )
    setattr(task, field, None)
    db_session.commit()
    store = FakeCredentialStore()

    with pytest.raises(RegistrationAutomationError) as caught:
        RegistrationDataProvider(store=store).load(task, db_session)

    assert caught.value.code == "REGISTRATION_DATA_INCOMPLETE"
    assert store.values == {}


@pytest.mark.parametrize("problem", ["other_author", "institutional", "deleted"])
def test_registration_email_must_belong_to_author_and_have_registration_purpose(
    db_session, operator, approved_input, registration_records, problem
):
    email = registration_records.registration_email
    if problem == "other_author":
        email.author_id = registration_records.other_author.id
    elif problem == "institutional":
        email.purpose = "institutional"
    else:
        email.deleted_at = utc_now()
    db_session.commit()
    payload = approved_input.model_copy(update={"registration_email_id": email.id})

    with pytest.raises(AppError) as caught:
        RegistrationService(db_session, operator, "email-invalid").create_task(payload)

    assert (caught.value.status_code, caught.value.code) == (
        422,
        "REGISTRATION_EMAIL_INVALID",
    )


def test_idempotency_key_cannot_change_confirmed_email(
    db_session, operator, approved_input, registration_records
):
    service = RegistrationService(db_session, operator, "email-idempotency")
    service.create_task(approved_input)
    changed = approved_input.model_copy(
        update={
            "registration_email_id": registration_records.second_registration_email.id
        }
    )

    with pytest.raises(AppError) as caught:
        service.create_task(changed)

    assert caught.value.code == "IDEMPOTENCY_KEY_REUSED"


def test_0011_adds_nullable_email_evidence_without_backfilling_legacy_tasks(
    db_engine, registration_records, registration_migration_config
):
    task_id = str(uuid4())
    command.downgrade(registration_migration_config, "0010")
    with db_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO registration_tasks ("
                "id, author_id, publisher_id, journal_id, portal_id, authorization_id, "
                "platform_code, task_status, retry_count, retryable, cancel_requested, "
                "idempotency_key, created_at, updated_at"
                ") VALUES ("
                ":id, :author_id, :publisher_id, :journal_id, :portal_id, "
                ":authorization_id, 'TEST_PLATFORM', 'PENDING', 0, 0, 0, "
                ":idempotency_key, CURRENT_TIMESTAMP(6), CURRENT_TIMESTAMP(6))"
            ),
            {
                "id": task_id,
                "author_id": registration_records.author.id,
                "publisher_id": registration_records.publisher.id,
                "journal_id": registration_records.journal.id,
                "portal_id": registration_records.portal.id,
                "authorization_id": registration_records.grant.id,
                "idempotency_key": f"legacy-email-{task_id}",
            },
        )

    command.upgrade(registration_migration_config, "0011")

    with db_engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0011"
        evidence = connection.execute(
            text(
                "SELECT registration_email_id, registration_email_snapshot, "
                "registration_email_confirmed_by, registration_email_confirmed_at, "
                "registration_email_hash FROM registration_tasks WHERE id = :id"
            ),
            {"id": task_id},
        ).one()
    assert tuple(evidence) == (None, None, None, None, None)
    columns = {
        column["name"]: column
        for column in inspect(db_engine).get_columns("registration_tasks")
    }
    assert all(
        columns[name]["nullable"]
        for name in (
            "registration_email_id",
            "registration_email_snapshot",
            "registration_email_confirmed_by",
            "registration_email_confirmed_at",
            "registration_email_hash",
        )
    )
    assert any(
        index["column_names"] == ["registration_email_id"]
        for index in inspect(db_engine).get_indexes("registration_tasks")
    )
