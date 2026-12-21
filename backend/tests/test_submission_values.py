from dataclasses import fields
from types import SimpleNamespace

import pytest

from app.automation.adapters import AdapterExecutionError, FrozenUpload


def context():
    return SimpleNamespace(
        metadata={
            "title": "Synthetic title",
            "keywords": ["alpha", "beta"],
            "language": "en",
        },
        authors=(
            {
                "position": 1,
                "display_name": "Synthetic Author",
                "given_name": "Synthetic",
                "family_name": "Author",
                "is_corresponding": True,
            },
        ),
        declarations={"original_work": True},
        files=(
            SimpleNamespace(
                file_id="file-1",
                filename="main.pdf",
                purpose="main_manuscript",
            ),
        ),
    )


def resolver(value):
    from app.automation.submission_values import SubmissionValueResolver

    return SubmissionValueResolver(value)


def test_resolves_metadata_and_author_values_from_frozen_context():
    values = resolver(context())

    assert values.value("title") == "Synthetic title"
    assert values.value("keywords") == "alpha, beta"
    assert values.value("author.1.display_name") == "Synthetic Author"
    assert values.value("author.1.is_corresponding") is True
    assert values.value("original_work") is True


def test_unknown_author_position_and_field_fail_closed():
    values = resolver(context())

    with pytest.raises(AdapterExecutionError) as caught:
        values.value("author.2.display_name")
    assert caught.value.code == "SUBMISSION_DATA_INCOMPLETE"
    with pytest.raises(AdapterExecutionError) as caught:
        values.value("not_a_frozen_field")
    assert caught.value.code == "SUBMISSION_DATA_INCOMPLETE"


def test_upload_requires_exact_nonempty_frozen_file_id():
    values = resolver(context())

    assert values.upload("file-1").filename == "main.pdf"
    with pytest.raises(AdapterExecutionError) as caught:
        values.upload("not-a-frozen-file")
    assert caught.value.code == "SUBMISSION_FILE_NOT_FROZEN"

    incomplete = context()
    incomplete.files[0].file_id = None
    with pytest.raises(AdapterExecutionError) as caught:
        resolver(incomplete).upload("file-1")
    assert caught.value.code == "SUBMISSION_FILE_NOT_FROZEN"


def test_frozen_upload_has_backward_compatible_file_id():
    assert any(item.name == "file_id" and item.default is None for item in fields(FrozenUpload))
