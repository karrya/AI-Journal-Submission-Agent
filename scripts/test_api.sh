#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="$ROOT_DIR/.venv/bin/python"
TEST_DATABASE_NAME="academic_submission_agent_test"

if [[ ! -x "$PYTHON" ]]; then
    printf '需要项目虚拟环境中的 Python：%s\n' "$PYTHON" >&2
    exit 1
fi

# 仅当调用方未注入测试数据库 URL 时，才复用已配置的测试 URL。
# 该值仅保留在进程环境中，绝不写入任何生成文件。
if [[ -z "${TEST_DATABASE_URL:-}" ]]; then
    TEST_DATABASE_URL="$(PYTHONPATH="$ROOT_DIR/backend" "$PYTHON" -c 'from app.core.config import get_settings; print(get_settings().test_database_url or "")')"
fi
if [[ -z "$TEST_DATABASE_URL" ]]; then
    printf '必须为测试数据库注入或配置 TEST_DATABASE_URL。\n' >&2
    exit 1
fi

"$PYTHON" - "$TEST_DATABASE_URL" "$TEST_DATABASE_NAME" <<'PY'
import sys
from sqlalchemy.engine import make_url

url = make_url(sys.argv[1])
if not url.drivername.startswith("mysql+") or url.database != sys.argv[2]:
    raise SystemExit("拒绝针对非测试数据库运行 API 契约测试")
if url.host not in {"localhost", "127.0.0.1", "::1"}:
    raise SystemExit(
        "拒绝运行 API 契约测试：TEST_DATABASE_URL 主机必须显式指定为"
        "回环地址（localhost、127.0.0.1 或 ::1）"
    )
PY

WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/asa-api-contract.XXXXXX")"
BACKEND_PID=""
cleanup() {
    if [[ -n "$BACKEND_PID" ]]; then
        kill "$BACKEND_PID" 2>/dev/null || true
        wait "$BACKEND_PID" 2>/dev/null || true
    fi
    rm -rf "$WORK_DIR"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

export ENVIRONMENT=test
export DATABASE_URL="$TEST_DATABASE_URL"
export ALEMBIC_DATABASE_URL="$TEST_DATABASE_URL"
export STORAGE_ROOT="${TEST_STORAGE_ROOT:-$WORK_DIR/storage}"
export SESSION_COOKIE_SECURE=false
export ALLOWED_ORIGINS='["http://localhost:5173"]'
export CSRF_SECRET_KEY="$("$PYTHON" -c 'import secrets; print(secrets.token_urlsafe(48))')"
export PYTHONPATH="$ROOT_DIR/backend"

"$PYTHON" - "$TEST_DATABASE_URL" "$STORAGE_ROOT" "$ROOT_DIR/storage" <<'PY'
import os
import sys

from sqlalchemy.engine import make_url

from app.core.test_guards import validate_test_environment

url = make_url(sys.argv[1])
try:
    validate_test_environment(
        url.database,
        sys.argv[2],
        sys.argv[3],
        environment=os.environ.get("ENVIRONMENT"),
        database_host=url.host,
    )
except RuntimeError as error:
    raise SystemExit(str(error)) from None
PY

"$PYTHON" - <<'PY'
import socket

with socket.socket() as probe:
    if probe.connect_ex(("127.0.0.1", 8001)) == 0:
        raise SystemExit("拒绝运行 API 契约测试：127.0.0.1:8001 已被占用")
PY

mkdir -p "$STORAGE_ROOT"

new_password() {
    printf 'Aa!%s' "$("$PYTHON" -c 'import secrets; print(secrets.token_hex(16))')"
}
ADMIN_PASSWORD="$(new_password)"
NEW_ADMIN_PASSWORD="$(new_password)"
OPERATOR_PASSWORD="$(new_password)"
EXPIRED_OPERATOR_PASSWORD="$(new_password)"
WRITE_ONLY_OPERATOR_PASSWORD="$(new_password)"
BAD_CSRF_TOKEN="$("$PYTHON" -c 'import secrets; print(secrets.token_urlsafe(32))')"
export ADMIN_PASSWORD NEW_ADMIN_PASSWORD OPERATOR_PASSWORD
export EXPIRED_OPERATOR_PASSWORD WRITE_ONLY_OPERATOR_PASSWORD BAD_CSRF_TOKEN

"$PYTHON" - "$ROOT_DIR" <<'PY'
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text

root = Path(sys.argv[1])
os.chdir(root / "backend")
command.upgrade(Config(str(root / "backend" / "alembic.ini")), "head")

from app.core.database import SessionLocal
from app.models import (
    Author,
    AuthorAuthorization,
    Journal,
    JournalAccount,
    JournalSubmissionPortal,
    Publisher,
    Role,
    User,
    UserRole,
)
from app.security.passwords import hash_password

session = SessionLocal()
try:
    table_names = set(inspect(session.bind).get_table_names())
    if "manuscripts" in table_names:
        session.execute(text("UPDATE manuscripts SET current_version_id = NULL"))
    for table in (
        "submission_confirmations",
        "submission_evidence",
        "submission_files",
        "submission_tasks",
        "registration_confirmations",
        "registration_tasks",
        "journal_accounts",
        "submission_status_history",
        "submissions",
        "journal_discovery_logs",
        "journal_source_snapshots",
        "journal_submission_portals",
        "discovery_tasks",
        "operation_logs",
        "manuscript_files",
        "file_families",
        "manuscript_authors",
        "manuscript_versions",
        "manuscripts",
        "journals",
        "publishers",
        "author_authorizations",
        "author_institutions",
        "author_emails",
        "auth_sessions",
        "user_roles",
        "authors",
        "institutions",
        "roles",
        "users",
    ):
        if table in table_names:
            session.execute(text(f"DELETE FROM `{table}`"))

    roles = {}
    for code, name in (
        ("system_admin", "系统管理员"),
        ("submission_operator", "投稿操作员"),
        ("reviewer", "审稿人"),
        ("author", "作者"),
        ("auditor", "审计员"),
    ):
        role = Role(code=code, name=name, description=f"API 契约测试角色：{name}")
        session.add(role)
        roles[code] = role

    users = {}
    user_specs = (
        ("00000000-0000-4000-8000-000000000001", "initial-admin", "ADMIN_PASSWORD", "system_admin", True),
        ("00000000-0000-4000-8000-000000000002", "contract-operator", "OPERATOR_PASSWORD", "submission_operator", False),
        ("00000000-0000-4000-8000-000000000003", "expired-operator", "EXPIRED_OPERATOR_PASSWORD", "submission_operator", False),
        ("00000000-0000-4000-8000-000000000004", "write-only-operator", "WRITE_ONLY_OPERATOR_PASSWORD", "submission_operator", False),
    )
    for user_id, username, password_variable, role_code, must_change in user_specs:
        user = User(
            id=user_id,
            username=username,
            normalized_username=username,
            display_name=username,
            password_hash=hash_password(os.environ[password_variable]),
            status="active",
            must_change_password=must_change,
        )
        session.add(user)
        session.flush()
        session.add(UserRole(user_id=user.id, role_id=roles[role_code].id))
        users[username] = user

    now = datetime.now(UTC).replace(tzinfo=None)
    publishers = [
        Publisher(
            id="00000000-0000-4000-8000-000000000101",
            name="Contract Publisher A",
            normalized_name="contract publisher a",
        ),
        Publisher(
            id="00000000-0000-4000-8000-000000000102",
            name="Contract Publisher B",
            normalized_name="contract publisher b",
        ),
    ]
    session.add_all(publishers)
    session.flush()
    journals = [
        Journal(
            id="00000000-0000-4000-8000-000000000103",
            publisher_id=publishers[0].id,
            name="Contract Journal A",
            platform_code="EDITORIAL_MANAGER",
            identity_status="VERIFIED",
            verified_at=now,
        ),
        Journal(
            id="00000000-0000-4000-8000-000000000104",
            publisher_id=publishers[1].id,
            name="Contract Journal B",
            platform_code="MANUAL_PLATFORM",
            identity_status="VERIFIED",
            verified_at=now,
        ),
    ]
    session.add_all(journals)
    session.flush()
    session.add_all([
        JournalSubmissionPortal(
            id="00000000-0000-4000-8000-000000000105",
            journal_id=journals[0].id,
            original_url="https://contract-a.example/submit",
            final_url="https://contract-a.example/submit",
            redirect_chain=[],
            verification_status="VERIFIED",
            access_status="ACCESSIBLE",
            platform_code="EDITORIAL_MANAGER",
            confidence=1.0,
            evidence_summary=[],
            normalized_host="contract-a.example",
            adapter_support_status="SUPPORTED",
            adapter_allowed_domains=["contract-a.example"],
            adapter_last_verified_at=now,
            support_status="SUPPORTED",
        ),
        JournalSubmissionPortal(
            id="00000000-0000-4000-8000-000000000106",
            journal_id=journals[1].id,
            original_url="https://contract-b.example/submit",
            final_url="https://contract-b.example/submit",
            redirect_chain=[],
            verification_status="VERIFIED",
            access_status="ACCESSIBLE",
            platform_code="MANUAL_PLATFORM",
            confidence=1.0,
            evidence_summary=[],
            normalized_host="contract-b.example",
            adapter_support_status="UNSUPPORTED",
            adapter_allowed_domains=[],
            adapter_last_verified_at=now,
            support_status="UNSUPPORTED",
        ),
    ])

    registered_owner = Author(
        id="00000000-0000-4000-8000-000000000006",
        display_name="Registered Submission Owner",
        alternate_names=[],
    )
    session.add(registered_owner)
    session.flush()
    session.add(AuthorAuthorization(
        user_id=users["contract-operator"].id,
        author_id=registered_owner.id,
        permissions=[
            "manuscript:create",
            "manuscript:read",
            "manuscript:update",
            "manuscript:file:manage",
            "submission:read",
            "submission:manage",
            "submission:prepare",
            "submission:confirm",
            "credential:use",
        ],
        valid_from=now - timedelta(minutes=5),
        valid_to=now + timedelta(hours=1),
        reviewed_by=users["initial-admin"].id,
        reviewed_at=now,
    ))
    session.add(AuthorAuthorization(
        user_id=users["write-only-operator"].id,
        author_id=registered_owner.id,
        permissions=["manuscript:update"],
        valid_from=now - timedelta(minutes=5),
        valid_to=now + timedelta(hours=1),
        reviewed_by=users["initial-admin"].id,
        reviewed_at=now,
    ))
    for index, portal_id in enumerate((
        "00000000-0000-4000-8000-000000000105",
        "00000000-0000-4000-8000-000000000106",
    ), start=1):
        session.add(JournalAccount(
            author_id=registered_owner.id,
            portal_id=portal_id,
            login_name="registered-owner@example.test",
            normalized_login_name="registered-owner@example.test",
            credential_ref=f"00000000-0000-4000-8000-00000000100{index}",
            status="active",
            last_verified_at=now,
        ))

    expired_author = Author(
        id="00000000-0000-4000-8000-000000000005",
        display_name="Expired Grant Author",
        alternate_names=[],
    )
    session.add(expired_author)
    session.flush()
    session.add(AuthorAuthorization(
        user_id=users["expired-operator"].id,
        author_id=expired_author.id,
        permissions=["author:profile:read"],
        valid_from=now - timedelta(hours=2),
        valid_to=now - timedelta(hours=1),
        reviewed_by=users["initial-admin"].id,
        reviewed_at=now - timedelta(hours=2),
    ))
    session.commit()
finally:
    session.rollback()
    session.close()
PY

cd "$ROOT_DIR"
"$PYTHON" -m uvicorn app.main:app --host 127.0.0.1 --port 8001 >"$WORK_DIR/backend.log" 2>&1 &
BACKEND_PID=$!

ready=false
for _ in {1..60}; do
    if ! kill -0 "$BACKEND_PID" 2>/dev/null; then
        printf '隔离的 API 后端在就绪前已退出。\n' >&2
        exit 1
    fi
    if curl --silent --fail --output /dev/null "http://127.0.0.1:8001/api/v1/health"; then
        ready=true
        break
    fi
    sleep 1
done
if [[ "$ready" != true ]]; then
    printf '隔离的 API 后端未在 60 秒内就绪。\n' >&2
    exit 1
fi

npx --prefix "$ROOT_DIR/frontend" newman run \
    "$ROOT_DIR/backend/tests/postman/v0.1.postman_collection.json" \
    --environment "$ROOT_DIR/backend/tests/postman/local.postman_environment.json" \
    --env-var "base_url=http://127.0.0.1:8001" \
    --env-var "ADMIN_PASSWORD=$ADMIN_PASSWORD" \
    --env-var "NEW_ADMIN_PASSWORD=$NEW_ADMIN_PASSWORD" \
    --env-var "OPERATOR_PASSWORD=$OPERATOR_PASSWORD" \
    --env-var "EXPIRED_OPERATOR_PASSWORD=$EXPIRED_OPERATOR_PASSWORD" \
    --env-var "WRITE_ONLY_OPERATOR_PASSWORD=$WRITE_ONLY_OPERATOR_PASSWORD" \
    --env-var "CSRF_TOKEN=" \
    --env-var "BAD_CSRF_TOKEN=$BAD_CSRF_TOKEN" \
    --env-var "asa_session=" \
    --timeout-request 30000 \
    --reporters cli
