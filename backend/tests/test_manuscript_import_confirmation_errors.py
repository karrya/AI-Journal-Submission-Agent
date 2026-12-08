from app.services.file_validation import UnsupportedFileType
from app.services.files import FileService

pytest_plugins = ["test_manuscript_import_review"]


def test_confirm_file_validation_error_names_reviewed_file(
    client, operator_context, reviewed_job, monkeypatch
):
    job = reviewed_job()

    def reject_file(*args, **kwargs):
        raise UnsupportedFileType()

    monkeypatch.setattr(FileService, "register_staged_member", reject_file)

    response = client.post(f"/api/v1/manuscript-imports/{job.id}/confirm")

    assert response.status_code == 415, response.text
    assert response.json()["code"] == "UNSUPPORTED_FILE_TYPE"
    assert "main.docx" in response.json()["message"]
    assert "改选或拒绝" in response.json()["message"]
