from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, select

from app.core.config import Settings
from app.models import Submission, SubmissionFile



def test_universal_ai_is_disabled_by_default():
    assert Settings.model_fields["submission_ai_automation_enabled"].default is False


def test_submission_files_allow_shared_purpose_but_not_duplicate_file(db_engine):
    constraints = inspect(db_engine).get_unique_constraints("submission_files")
    normalized = {tuple(item["column_names"]) for item in constraints}

    assert ("submission_task_id", "manuscript_file_id") in normalized
    assert ("submission_task_id", "purpose") not in normalized


def test_universal_submission_migration_is_the_single_head():
    backend = Path(__file__).resolve().parents[1]
    scripts = ScriptDirectory.from_config(Config(str(backend / "alembic.ini")))

    assert scripts.get_heads() == ["0027"]
    assert scripts.get_revision("0027").down_revision == "0026"
    assert scripts.get_revision("0026").down_revision == "0025"


@pytest.fixture
def pending_submission_task(
    db_session,
    operator,
    prepared_submission,
    manuscript_version,
    manuscript_file,
    journal_account,
    fake_keyring,
):
    from app.schemas.submissions import SubmissionFileInput, SubmissionPrepare
    from app.services.credentials import DEFAULT_KEYCHAIN_SERVICE
    from app.services.submission_preparation import SubmissionPreparationService

    fake_keyring.set_password(
        DEFAULT_KEYCHAIN_SERVICE,
        journal_account.credential_ref,
        "test-only-submission-secret",
    )
    return SubmissionPreparationService(
        db_session, operator, "universal-migration-fixture"
    ).prepare(
        prepared_submission.id,
        SubmissionPrepare(
            manuscript_version_id=manuscript_version.id,
            journal_account_id=journal_account.id,
            idempotency_key="universal-migration-fixture-key",
            declarations={"original_work": True},
            files=[
                SubmissionFileInput(
                    manuscript_file_id=manuscript_file.id,
                    purpose="main_document",
                )
            ],
        ),
    )


def test_0027_upgrade_prechecks_duplicate_file_before_ddl(
    db_engine,
    db_session,
    pending_submission_task,
    manuscript_file,
    registration_migration_config,
):
    config = registration_migration_config
    command.downgrade(config, "0026")
    duplicate = SubmissionFile(
        submission_task_id=pending_submission_task.id,
        manuscript_file_id=manuscript_file.id,
        manuscript_version_id=manuscript_file.manuscript_version_id,
        purpose="other",
        original_filename=manuscript_file.original_filename,
        size_bytes=manuscript_file.size_bytes,
        sha256=manuscript_file.sha256,
    )
    db_session.add(duplicate)
    db_session.commit()
    try:
        with pytest.raises(ValueError, match="duplicate manuscript file"):
            command.upgrade(config, "0027")
        names = {
            item["name"] for item in inspect(db_engine).get_unique_constraints("submission_files")
        }
        assert "uq_submission_files_task_purpose" in names
        assert "uq_submission_files_task_manuscript_file" not in names
    finally:
        db_session.delete(duplicate)
        db_session.commit()
        command.upgrade(config, "head")


def test_0027_downgrade_prechecks_shared_purpose_before_ddl(
    db_engine,
    db_session,
    pending_submission_task,
    version_file_factory,
    registration_migration_config,
):
    manuscript = db_session.get(Submission, pending_submission_task.submission_id)
    _version, other_file = version_file_factory(
        manuscript_id=manuscript.manuscript_id,
        version_number=2,
    )
    existing = db_session.scalars(
        select(SubmissionFile).where(
            SubmissionFile.submission_task_id == pending_submission_task.id
        )
    ).first()
    assert existing is not None
    duplicate_purpose = SubmissionFile(
        submission_task_id=pending_submission_task.id,
        manuscript_file_id=other_file.id,
        manuscript_version_id=other_file.manuscript_version_id,
        purpose=existing.purpose,
        original_filename=other_file.original_filename,
        size_bytes=other_file.size_bytes,
        sha256=other_file.sha256,
    )
    db_session.add(duplicate_purpose)
    db_session.commit()
    try:
        with pytest.raises(ValueError, match="duplicate submission purpose"):
            command.downgrade(registration_migration_config, "0026")
        names = {
            item["name"] for item in inspect(db_engine).get_unique_constraints("submission_files")
        }
        assert "uq_submission_files_task_manuscript_file" in names
        assert "uq_submission_files_task_purpose" not in names
    finally:
        db_session.delete(duplicate_purpose)
        db_session.commit()
        command.upgrade(registration_migration_config, "head")
