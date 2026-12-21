import pytest
from pydantic import ValidationError


def validate_action(value):
    from app.automation.submission_actions import SubmissionAction

    return SubmissionAction.model_validate(value)


def test_upload_action_requires_typed_ids():
    from app.automation.submission_actions import UploadAction

    action = validate_action(
        {
            "kind": "upload",
            "control_id": "file-1",
            "observation_id": "obs-1",
            "submission_file_id": "frozen-file-1",
        }
    )

    assert isinstance(action, UploadAction)
    assert action.submission_file_id == "frozen-file-1"


def test_action_rejects_script_and_arbitrary_path():
    with pytest.raises(ValidationError):
        validate_action({"kind": "evaluate", "script": "document.forms[0].submit()"})
    with pytest.raises(ValidationError):
        validate_action(
            {
                "kind": "upload",
                "control_id": "file-1",
                "observation_id": "obs-1",
                "path": "/etc/passwd",
            }
        )


def test_action_rejects_unknown_field_and_unbounded_wait():
    with pytest.raises(ValidationError):
        validate_action(
            {
                "kind": "fill",
                "control_id": "c1",
                "observation_id": "obs-1",
                "field_key": "author.-1.display_name",
            }
        )
    with pytest.raises(ValidationError):
        validate_action({"kind": "wait", "max_seconds": 31})


def test_receipt_action_contains_only_observed_control_ids():
    action = validate_action(
        {
            "kind": "receipt",
            "control_id": "receipt-id",
            "status_control_id": "receipt-status",
            "observation_id": "obs-1",
        }
    )

    assert action.control_id == "receipt-id"
    assert action.status_control_id == "receipt-status"
