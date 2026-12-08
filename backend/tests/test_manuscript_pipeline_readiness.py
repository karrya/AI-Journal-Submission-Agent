import json
import shutil

from app.api.v1.readiness import manuscript_pipeline_readiness
from app.core.config import get_settings
from test_operational_guards import copy_project_script, write_executable


def test_readiness_reports_missing_libreoffice_without_exposing_paths(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None if name == "soffice" else "/usr/bin/tool")
    result = manuscript_pipeline_readiness()
    assert result["libreoffice"] == "unavailable"
    assert "path" not in json.dumps(result).lower()


def test_readiness_reports_model_presence_without_secret(monkeypatch):
    monkeypatch.setattr(get_settings(), "kimi_api_key", "canary-secret-key")
    result = manuscript_pipeline_readiness()
    assert result["model"] == "configured"
    assert "canary-secret-key" not in json.dumps(result)
    assert result["libarchive"] == "available"
    assert result["document_parsers"] == "available"


def test_readiness_rejects_staging_equal_to_formal_storage(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "manuscript_staging_root", settings.storage_root)
    assert manuscript_pipeline_readiness()["staging"] == "invalid"


def test_manuscript_worker_script_runs_worker_module_from_backend(tmp_path):
    script = copy_project_script("dev_manuscript_worker.sh", tmp_path)
    (tmp_path / "backend").mkdir()
    capture = tmp_path / "worker-arguments"
    write_executable(
        tmp_path / ".venv" / "bin" / "python",
        '#!/bin/sh\nprintf "%s\\n" "$PWD" "$PYTHONPATH" "$PATH" "$@" > "$CAPTURE_FILE"\n',
    )
    import os
    import subprocess
    environment = os.environ.copy()
    environment["CAPTURE_FILE"] = str(capture)
    environment["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
    result = subprocess.run(
        ["bash", str(script)], cwd=tmp_path, env=environment,
        capture_output=True, text=True, timeout=10, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert capture.read_text().splitlines() == [
        str(tmp_path / "backend"),
        ".",
        "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
        "-m",
        "app.workers.run_manuscript_worker",
    ]
