import json
from datetime import datetime

from app.automation.registration_checkpoint import (
    checkpoint_submitted_at,
    load_automation_checkpoint,
    merge_automation_checkpoint,
)


def test_merge_keeps_only_allowlisted_non_secret_fields():
    merged = merge_automation_checkpoint(
        None,
        {
            "phase": "SUBMITTED",
            "submitted_at": "2026-12-06T03:00:00+00:00",
            "email_verified": True,
            "password": "classified-secret",
            "cookie": "session=classified",
            "current_step": "SUBMITTING_REGISTRATION",
        },
    )

    assert merged["phase"] == "SUBMITTED"
    assert merged["email_verified"] is True
    assert "current_step" not in merged
    assert "classified" not in json.dumps(merged)


def test_merge_bounds_lists_and_counters():
    merged = merge_automation_checkpoint(
        {
            "processed_message_hashes": [f"old-{index}" for index in range(25)],
            "post_submit_continue_count": 9,
        },
        {
            "used_code_hashes": [f"code-{index}" for index in range(30)],
            "pre_submit_recovery_count": 9,
        },
    )

    assert merged["processed_message_hashes"] == [
        f"old-{index}" for index in range(5, 25)
    ]
    assert merged["used_code_hashes"] == [
        f"code-{index}" for index in range(10, 30)
    ]
    assert merged["post_submit_continue_count"] == 2
    assert merged["pre_submit_recovery_count"] == 2


def test_legacy_null_checkpoint_loads_as_form_phase():
    checkpoint = load_automation_checkpoint(None)

    assert checkpoint.phase == "FORM"
    assert checkpoint.email_verified is False
    assert checkpoint.submitted_at is None


def test_submitted_at_is_parsed_as_naive_utc():
    assert checkpoint_submitted_at(
        {"submitted_at": "2026-12-06T03:00:00+00:00"}
    ) == datetime(2026, 12, 6, 3, 0)
