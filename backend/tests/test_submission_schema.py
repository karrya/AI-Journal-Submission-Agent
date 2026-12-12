import pytest
from sqlalchemy import func, inspect, select, text
from sqlalchemy.exc import IntegrityError

from app.models import (
    Submission,
    SubmissionStatusHistory,
    TERMINAL_SUBMISSION_STATUSES,
)


def make_submission(
    records,
    *,
    journal=None,
    portal=None,
    round_number=1,
    status="planned",
):
    journal = journal or records.journal
    portal = portal or records.portal
    return Submission(
        manuscript_id=records.manuscript.id,
        author_id=records.author.id,
        journal_id=journal.id,
        portal_id=portal.id,
        round_number=round_number,
        status=status,
        platform_code=portal.platform_code,
    )


def test_submission_schema_is_at_current_head(db_engine):
    with db_engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0014"
    assert {
        "submissions",
        "submission_status_history",
        "submission_tasks",
        "submission_files",
        "submission_confirmations",
        "submission_evidence",
    } <= set(inspect(db_engine).get_table_names())


def test_active_scope_only_blocks_unfinished_rounds():
    computed = Submission.__table__.c.active_scope.computed
    assert computed is not None
    expression = str(computed.sqltext.text)
    for status in ("accepted", "rejected", "withdrawn", "cancelled"):
        assert f"'{status}'" in expression
    assert TERMINAL_SUBMISSION_STATUSES == frozenset(
        {"accepted", "rejected", "withdrawn", "cancelled"}
    )


def test_submission_constraints_preserve_rounds_and_block_one_active_scope():
    constraints = {
        constraint.name: tuple(column.name for column in constraint.columns)
        for constraint in Submission.__table__.constraints
        if constraint.__class__.__name__ == "UniqueConstraint"
    }
    assert constraints["uq_submissions_manuscript_journal_round"] == (
        "manuscript_id",
        "journal_id",
        "round_number",
    )
    assert constraints["uq_submissions_manuscript_journal_active"] == (
        "manuscript_id",
        "journal_id",
        "active_scope",
    )


def test_same_journal_rejects_two_unfinished_rounds(db_session, submission_records):
    db_session.add(make_submission(submission_records, round_number=1))
    db_session.commit()
    db_session.add(
        make_submission(
            submission_records,
            round_number=2,
            status="under_review",
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()
    assert db_session.scalar(select(func.count(Submission.id))) == 1


def test_same_round_number_is_rejected_even_for_terminal_rounds(
    db_session, submission_records
):
    db_session.add(
        make_submission(submission_records, round_number=1, status="accepted")
    )
    db_session.commit()
    db_session.add(
        make_submission(submission_records, round_number=1, status="rejected")
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_terminal_rounds_release_active_scope(db_session, submission_records):
    db_session.add_all(
        [
            make_submission(
                submission_records, round_number=1, status="accepted"
            ),
            make_submission(
                submission_records, round_number=2, status="withdrawn"
            ),
            make_submission(submission_records, round_number=3),
        ]
    )
    db_session.commit()
    rows = db_session.execute(
        text(
            "SELECT round_number, active_scope FROM submissions "
            "ORDER BY round_number"
        )
    ).all()
    assert [(row.round_number, row.active_scope) for row in rows] == [
        (1, None),
        (2, None),
        (3, "BLOCKED"),
    ]


def test_same_manuscript_can_run_rounds_for_different_journals(
    db_session, submission_records
):
    db_session.add_all(
        [
            make_submission(submission_records),
            make_submission(
                submission_records,
                journal=submission_records.second_journal,
                portal=submission_records.second_portal,
            ),
        ]
    )
    db_session.commit()
    assert db_session.scalar(select(func.count(Submission.id))) == 2


def test_status_history_is_appendable(db_session, submission_records):
    submission = make_submission(submission_records)
    db_session.add(submission)
    db_session.flush()
    history = SubmissionStatusHistory(
        submission_id=submission.id,
        from_status=None,
        to_status="planned",
        source="manual",
        task_id=None,
        actor_user_id=None,
        note="Created the first round",
    )
    db_session.add(history)
    db_session.commit()
    stored = db_session.scalar(
        select(SubmissionStatusHistory).where(
            SubmissionStatusHistory.submission_id == submission.id
        )
    )
    assert stored.from_status is None
    assert stored.to_status == "planned"
    assert stored.source == "manual"
    assert stored.note == "Created the first round"
    assert stored.created_at is not None


def test_submission_records_include_supported_and_manual_targets(submission_records):
    portal = submission_records.portal
    assert portal.platform_code == "EDITORIAL_MANAGER"
    assert portal.adapter_code == "EDITORIAL_MANAGER"
    assert portal.adapter_version == "1.0.0"
    assert portal.adapter_support_status == "SUPPORTED"
    assert portal.support_status == "SUPPORTED"
    assert submission_records.second_portal.support_status == "UNSUPPORTED"
    assert submission_records.publisher.registration_code == "ELSEVIER"
    assert submission_records.publisher.registration_support_status == "SUPPORTED"
    assert submission_records.authorship.is_corresponding is True
    assert submission_records.authorship.author_id == submission_records.author.id
    assert submission_records.manuscript.owner_author_id == submission_records.author.id
