import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from dotenv import load_dotenv
from sqlalchemy import inspect, select, text
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.orm import Session

from app.core.test_guards import validate_test_environment

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_DIR.parent
TEST_DATABASE = "academic_submission_agent_test"
LIVE_STORAGE_ROOT = PROJECT_ROOT / "storage"

sys.path.insert(0, str(PROJECT_ROOT))
load_dotenv(PROJECT_ROOT / ".env", override=False)


def validate_test_database_url(url: str) -> str:
    parsed = make_url(url)
    if not parsed.drivername.startswith("mysql+"):
        raise RuntimeError("tests require a MySQL TEST_DATABASE_URL")
    if parsed.database != TEST_DATABASE:
        raise RuntimeError(
            "TEST_DATABASE_URL must target the fixed academic_submission_agent_test "
            "database ending in _test"
        )
    validate_test_environment(
        parsed.database,
        LIVE_STORAGE_ROOT.parent / "test-storage-validation",
        LIVE_STORAGE_ROOT,
        environment=os.environ.get("ENVIRONMENT"),
        database_host=parsed.host,
    )
    return url


def validate_test_storage_root(root: Path) -> Path:
    validate_test_environment(
        TEST_DATABASE,
        root,
        LIVE_STORAGE_ROOT,
        environment=os.environ.get("ENVIRONMENT"),
        database_host="127.0.0.1",
    )
    return root


def clear_test_data(connection: Connection) -> None:
    table_names = set(inspect(connection).get_table_names())
    if "manuscript_documents" in table_names:
        connection.execute(text("UPDATE manuscript_documents SET parent_id = NULL"))
    if "manuscripts" in table_names:
        connection.execute(text("UPDATE manuscripts SET current_version_id = NULL"))
    if "users" in table_names:
        connection.execute(text("UPDATE users SET created_by = NULL"))
    for table in (
        "manuscript_document_renditions",
        "manuscript_generation_jobs",
        "manuscript_documents",
        "manuscript_metadata_candidates",
        "manuscript_import_items",
        "manuscript_import_jobs",
        "submission_confirmations",
        "submission_evidence",
        "submission_files",
        "submission_tasks",
        "registration_confirmations",
        "registration_tasks",
        "journal_accounts",
        "submission_status_history",
        "submissions",
        "registration_mailbox_authorizations",
        "operation_logs",
        "journal_discovery_logs",
        "journal_source_snapshots",
        "journal_submission_portals",
        "discovery_tasks",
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
            connection.execute(text(f"DELETE FROM `{table}`"))


class FakeKeyring:
    """In-memory Keychain double; tests must never touch the user's Keychain."""

    def __init__(self):
        self.secrets = {}

    def set_password(self, service, reference, secret):
        self.secrets[(service, reference)] = secret

    def get_password(self, service, reference):
        return self.secrets.get((service, reference))

    def delete_password(self, service, reference):
        self.secrets.pop((service, reference), None)


@pytest.fixture
def fake_keyring():
    return FakeKeyring()


@pytest.fixture(autouse=True)
def isolate_account_keychain(fake_keyring, monkeypatch):
    """Route all account tests and API requests through the in-memory fake."""
    monkeypatch.setattr("app.services.credentials.keyring", fake_keyring)


@pytest.fixture(scope="session")
def db_engine(tmp_path_factory: pytest.TempPathFactory):
    if os.environ.get("ENVIRONMENT") != "test":
        raise RuntimeError("MySQL integration tests require ENVIRONMENT=test")
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        raise RuntimeError("TEST_DATABASE_URL is required for MySQL integration tests")
    parsed = make_url(validate_test_database_url(url))
    session_storage_root = validate_test_storage_root(
        tmp_path_factory.mktemp("session-storage")
    )
    os.environ["STORAGE_ROOT"] = str(session_storage_root)
    validate_test_environment(
        parsed.database,
        session_storage_root,
        LIVE_STORAGE_ROOT,
        environment=os.environ.get("ENVIRONMENT"),
        database_host=parsed.host,
    )

    from app.core.database import create_mysql_engine

    engine = create_mysql_engine(url)
    try:
        with engine.connect() as connection:
            actual_database = connection.scalar(text("SELECT DATABASE()"))
        if actual_database != TEST_DATABASE:
            raise RuntimeError("connected test session is not on the _test database")

        missing = object()
        previous_url = os.environ.get("ALEMBIC_DATABASE_URL", missing)
        os.environ["ALEMBIC_DATABASE_URL"] = url
        try:
            alembic_config = Config(str(BACKEND_DIR / "alembic.ini"))
            command.upgrade(alembic_config, "head")
        finally:
            if previous_url is missing:
                os.environ.pop("ALEMBIC_DATABASE_URL", None)
            else:
                os.environ["ALEMBIC_DATABASE_URL"] = previous_url

        with engine.begin() as connection:
            clear_test_data(connection)
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def registration_migration_config():
    previous_url = os.environ.get("ALEMBIC_DATABASE_URL")
    os.environ["ALEMBIC_DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    try:
        yield config
    finally:
        command.upgrade(config, "head")
        if previous_url is None:
            os.environ.pop("ALEMBIC_DATABASE_URL", None)
        else:
            os.environ["ALEMBIC_DATABASE_URL"] = previous_url


@pytest.fixture
def test_storage_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    root = validate_test_storage_root(tmp_path / "isolated-test-storage")
    root.mkdir()
    monkeypatch.setenv("STORAGE_ROOT", str(root))

    from app.core.config import get_settings

    get_settings.cache_clear()
    yield root
    get_settings.cache_clear()


@pytest.fixture
def db_session(db_engine, test_storage_root):
    session = Session(bind=db_engine, expire_on_commit=False)
    try:
        yield session
    finally:
        session.rollback()
        session.close()
        with db_engine.begin() as connection:
            clear_test_data(connection)


@pytest.fixture
def client(db_engine, db_session, monkeypatch: pytest.MonkeyPatch):
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import sessionmaker

    from app.core.config import get_settings
    from app.core.database import get_db
    from app.main import app

    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv(
        "CSRF_SECRET_KEY", "test-only-csrf-secret-key-with-at-least-32-bytes"
    )
    monkeypatch.setenv("ALLOWED_ORIGINS", '["http://localhost:5173"]')
    get_settings.cache_clear()

    testing_session_local = sessionmaker(
        bind=db_engine, autoflush=False, expire_on_commit=False
    )

    def override_get_db():
        session = testing_session_local()
        try:
            yield session
        finally:
            session.close()

    from app.core import database

    monkeypatch.setattr(database, "engine", db_engine)
    monkeypatch.setattr(database, "SessionLocal", testing_session_local)
    app.dependency_overrides[get_db] = override_get_db

    if hasattr(app.state, "login_rate_limiter"):
        app.state.login_rate_limiter = type(app.state.login_rate_limiter)()

    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    get_settings.cache_clear()


@pytest.fixture
def second_client(client):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def admin_with_initial_password(db_session):
    from argon2 import PasswordHasher

    from app.models import Role, User, UserRole

    password = "Test-Initial-Passphrase-2026!"
    role = Role(
        code="system_admin",
        name="System Administrator",
        description="Test administrator role",
    )
    user = User(
        username="initial-admin",
        normalized_username="initial-admin",
        display_name="Initial Administrator",
        password_hash=PasswordHasher().hash(password),
        status="active",
        must_change_password=True,
    )
    db_session.add_all([role, user])
    db_session.flush()
    db_session.add(UserRole(user_id=user.id, role_id=role.id))
    db_session.commit()
    return {"username": "initial-admin", "password": password}


@pytest.fixture
def login_initial_admin(client, admin_with_initial_password):
    response = client.post(
        "/api/v1/auth/login",
        json=admin_with_initial_password,
        headers={"Origin": "http://localhost:5173"},
    )
    assert response.status_code == 200
    return response.json()


@pytest.fixture
def frozen_now():
    return datetime(2026, 11, 4, 12, 0, tzinfo=UTC)


@pytest.fixture
def user_factory(db_session):
    from app.models import Role, User, UserRole

    def create(username: str, *, roles: tuple[str, ...], status: str = "active"):
        user = User(
            username=username,
            normalized_username=username,
            display_name=username,
            password_hash="test-only-password-hash",
            status=status,
            must_change_password=False,
        )
        db_session.add(user)
        db_session.flush()
        for code in roles:
            role = db_session.scalar(select(Role).where(Role.code == code))
            if role is None:
                role = Role(code=code, name=code, description=f"Test {code} role")
                db_session.add(role)
                db_session.flush()
            db_session.add(UserRole(user_id=user.id, role_id=role.id))
        db_session.commit()
        return user

    return create


@pytest.fixture
def operator(user_factory):
    return user_factory("operator", roles=("submission_operator",))


@pytest.fixture
def reviewer(user_factory):
    return user_factory("reviewer", roles=("reviewer",))


@pytest.fixture
def auditor(user_factory):
    return user_factory("auditor", roles=("auditor",))


@pytest.fixture
def admin(user_factory):
    return user_factory("admin", roles=("system_admin",))


@pytest.fixture
def disabled_admin(user_factory):
    return user_factory(
        "disabled-admin", roles=("system_admin", "reviewer"), status="disabled"
    )


@pytest.fixture
def author(db_session):
    from app.models import Author

    record = Author(display_name="Permission Test Author", alternate_names=[])
    db_session.add(record)
    db_session.commit()
    return record


@pytest.fixture
def grant_factory(db_session, frozen_now):
    from app.models import AuthorAuthorization

    def create(
        *,
        user,
        author,
        permission=None,
        permissions=None,
        valid_from=None,
        valid_to=None,
        revoked_at=None,
    ):
        if permission is not None and permissions is not None:
            raise ValueError("pass permission or permissions, not both")
        codes = permissions if permissions is not None else [permission]
        values = [getattr(code, "value", code) for code in codes]
        start = valid_from or frozen_now - timedelta(hours=1)
        end = valid_to or frozen_now + timedelta(hours=1)
        if start.tzinfo is not None:
            start = start.astimezone(UTC).replace(tzinfo=None)
        if end.tzinfo is not None:
            end = end.astimezone(UTC).replace(tzinfo=None)
        if revoked_at is not None and revoked_at.tzinfo is not None:
            revoked_at = revoked_at.astimezone(UTC).replace(tzinfo=None)
        grant = AuthorAuthorization(
            user_id=user.id,
            author_id=author.id,
            permissions=values,
            valid_from=start,
            valid_to=end,
            revoked_at=revoked_at,
        )
        db_session.add(grant)
        db_session.commit()
        return grant

    return create


@pytest.fixture
def auth_context_factory(client, db_session):
    from secrets import token_urlsafe
    from types import SimpleNamespace

    from app.core.config import get_settings
    from app.models import AuthSession, utc_now
    from app.security.csrf import csrf_token, token_hash

    def authenticate(user, target_client=None):
        target = target_client or client
        raw_token = token_urlsafe(32)
        hashed_token = token_hash(raw_token)
        csrf = csrf_token(hashed_token, get_settings().csrf_secret_key)
        now = utc_now()
        session = AuthSession(
            token_hash=hashed_token,
            csrf_token_hash=token_hash(csrf),
            user_id=user.id,
            created_at=now,
            last_seen_at=now,
            idle_expires_at=now + timedelta(hours=1),
            absolute_expires_at=now + timedelta(hours=8),
        )
        db_session.add(session)
        db_session.commit()
        target.cookies.set("asa_session", raw_token, path="/")
        target.headers.update({"Origin": "http://localhost:5173", "X-CSRF-Token": csrf})
        return SimpleNamespace(user=user, session=session, csrf_token=csrf)

    return authenticate


@pytest.fixture
def admin_context(admin, auth_context_factory):
    return auth_context_factory(admin)


@pytest.fixture
def operator_context(operator, auth_context_factory):
    return auth_context_factory(operator)


@pytest.fixture
def institution(db_session):
    from app.models import Institution

    record = Institution(
        name="Test University",
        normalized_name="test university",
        institution_type="university",
        address_line1="1 Test Road",
        city="Test City",
        region="Test Region",
        postal_code="123456",
        country_code="CN",
    )
    db_session.add(record)
    db_session.commit()
    return record


@pytest.fixture
def owner(db_session):
    from app.models import Author

    record = Author(display_name="File Owner", alternate_names=[])
    db_session.add(record)
    db_session.commit()
    return record


@pytest.fixture
def owner_permissions(grant_factory, operator, owner):
    now = datetime.now(UTC)
    return grant_factory(
        user=operator,
        author=owner,
        permissions=[
            "manuscript:create",
            "manuscript:read",
            "manuscript:update",
            "manuscript:file:manage",
        ],
        valid_from=now - timedelta(minutes=5),
        valid_to=now + timedelta(hours=1),
    )


@pytest.fixture
def manuscript(client, db_session, operator_context, owner_permissions, owner):
    from app.models import Manuscript

    response = client.post(
        "/api/v1/manuscripts",
        json={
            "owner_author_id": owner.id,
            "title": "File study",
            "abstract": "Abstract",
            "keywords": ["files"],
            "article_type": "research",
            "language": "en",
        },
    )
    assert response.status_code == 201, response.text
    db_session.expire_all()
    record = db_session.get(Manuscript, response.json()["id"])
    db_session.commit()
    return record


@pytest.fixture
def enable_submission_automation(monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(
        get_settings(), "submission_em_automation_enabled", True
    )


@pytest.fixture
def submission_records(db_session):
    from app.models import (
        Author,
        Journal,
        JournalSubmissionPortal,
        Manuscript,
        ManuscriptAuthor,
        Publisher,
        utc_now,
    )

    now = utc_now()
    author = Author(display_name="Submission Author", alternate_names=[])
    publisher = Publisher(
        name="Elsevier",
        normalized_name="elsevier",
        registration_code="ELSEVIER",
        registration_support_status="SUPPORTED",
        registration_support_level="V0_1",
        registration_official_domains=["editorialmanager.example"],
    )
    second_publisher = Publisher(
        name="Manual Publisher",
        normalized_name="manual publisher",
        registration_support_status="UNSUPPORTED",
    )
    db_session.add_all([author, publisher, second_publisher])
    db_session.flush()

    journal = Journal(
        publisher_id=publisher.id,
        platform_code="EDITORIAL_MANAGER",
        name="Journal A",
        subject_categories=[],
        article_types=[],
        requirements=[],
        identity_status="VERIFIED",
    )
    second_journal = Journal(
        publisher_id=second_publisher.id,
        platform_code="MANUAL_PLATFORM",
        name="Journal B",
        subject_categories=[],
        article_types=[],
        requirements=[],
    )
    db_session.add_all([journal, second_journal])
    db_session.flush()

    portal = JournalSubmissionPortal(
        journal_id=journal.id,
        original_url="https://editorialmanager.example/submit",
        final_url="https://editorialmanager.example/submit",
        redirect_chain=[],
        verification_status="VERIFIED",
        access_status="ACCESSIBLE",
        platform_code="EDITORIAL_MANAGER",
        confidence=1.0,
        evidence_summary=[],
        normalized_host="editorialmanager.example",
        adapter_code="EDITORIAL_MANAGER",
        adapter_name="Editorial Manager",
        adapter_version="1.0.0",
        adapter_support_status="SUPPORTED",
        adapter_allowed_domains=["editorialmanager.example"],
        adapter_capability_config={},
        adapter_last_verified_at=now,
        support_status="SUPPORTED",
    )
    second_portal = JournalSubmissionPortal(
        journal_id=second_journal.id,
        original_url="https://manual.example/submit",
        final_url="https://manual.example/submit",
        redirect_chain=[],
        verification_status="VERIFIED",
        access_status="ACCESSIBLE",
        platform_code="MANUAL_PLATFORM",
        confidence=1.0,
        evidence_summary=[],
        normalized_host="manual.example",
        adapter_support_status="UNSUPPORTED",
        adapter_allowed_domains=[],
        support_status="UNSUPPORTED",
    )
    record = Manuscript(
        internal_number=f"M-{uuid4()}",
        owner_author_id=author.id,
        title="Multi-journal study",
        abstract="Abstract",
        keywords=[],
        article_type="research",
        language="en",
    )
    db_session.add_all([portal, second_portal, record])
    db_session.flush()
    authorship = ManuscriptAuthor(
        manuscript_id=record.id,
        author_id=author.id,
        position=1,
        is_corresponding=True,
    )
    db_session.add(authorship)
    db_session.commit()
    return SimpleNamespace(
        author=author,
        publisher=publisher,
        second_publisher=second_publisher,
        journal=journal,
        second_journal=second_journal,
        portal=portal,
        second_portal=second_portal,
        manuscript=record,
        authorship=authorship,
    )


@pytest.fixture
def verified_submission_accounts(db_session, submission_records):
    from app.models import JournalAccount, utc_now

    records = []
    for portal in (submission_records.portal, submission_records.second_portal):
        record = JournalAccount(
            author_id=submission_records.author.id,
            portal_id=portal.id,
            login_name=f"verified-{portal.id}@example.test",
            normalized_login_name=f"verified-{portal.id}@example.test",
            credential_ref=str(uuid4()),
            status="active",
            last_verified_at=utc_now(),
        )
        db_session.add(record)
        records.append(record)
    db_session.commit()
    return records


@pytest.fixture
def prepared_submission(
    db_session,
    operator,
    submission_records,
    grant_factory,
    enable_submission_automation,
    verified_submission_accounts,
):
    from app.schemas.submissions import SubmissionCreate
    from app.services.submissions import SubmissionService

    grant_factory(
        user=operator,
        author=submission_records.author,
        permissions=[
            "manuscript:read",
            "manuscript:update",
            "manuscript:file:manage",
            "submission:read",
            "submission:manage",
            "submission:prepare",
            "credential:use",
        ],
        valid_from=datetime.now(UTC) - timedelta(minutes=5),
        valid_to=datetime.now(UTC) + timedelta(hours=1),
    )
    return SubmissionService(
        db_session, operator, "fixture-submission"
    ).create_for_manuscript(
        submission_records.manuscript.id,
        SubmissionCreate(
            author_id=submission_records.author.id,
            journal_id=submission_records.journal.id,
            portal_id=submission_records.portal.id,
        ),
    )


@pytest.fixture
def journal_account(db_session, submission_records):
    from app.models import JournalAccount

    record = JournalAccount(
        author_id=submission_records.author.id,
        portal_id=submission_records.portal.id,
        login_name="author@example.test",
        normalized_login_name="author@example.test",
        credential_ref=str(uuid4()),
        status="active",
    )
    db_session.add(record)
    db_session.commit()
    return record


@pytest.fixture
def version_file_factory(db_session, test_storage_root):
    from hashlib import sha256

    from app.models import FileFamily, Manuscript, ManuscriptFile, ManuscriptVersion
    from app.services.storage import StorageService

    def create(
        *,
        manuscript_id: str,
        version_number: int = 1,
        original_filename: str = "main.pdf",
        content: bytes = b"%PDF-1.4\n% frozen submission fixture\n%%EOF\n",
    ):
        version = ManuscriptVersion(
            manuscript_id=str(manuscript_id),
            version_number=version_number,
            label=f"Version {version_number}",
            change_note="Submission preparation fixture",
            metadata_snapshot={
                "title": f"Frozen study v{version_number}",
                "abstract": "Frozen abstract",
                "keywords": ["submission", "snapshot"],
                "article_type": "research",
                "language": "en",
            },
        )
        family = FileFamily(
            manuscript_id=str(manuscript_id),
            author_id=db_session.get(
                Manuscript, str(manuscript_id)
            ).owner_author_id,
            file_type="main_manuscript",
            display_name=f"Main document v{version_number}",
        )
        db_session.add_all([version, family])
        db_session.flush()
        file_id = str(uuid4())
        storage = StorageService(test_storage_root)
        relative = storage.relative_path(
            family.author_id,
            str(manuscript_id),
            version.id,
            file_id,
            ".pdf",
        )
        destination = storage.resolve(relative)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content)
        record = ManuscriptFile(
            id=file_id,
            file_family_id=family.id,
            manuscript_id=str(manuscript_id),
            manuscript_version_id=version.id,
            file_version=1,
            original_filename=original_filename,
            stored_filename=original_filename,
            storage_path=relative.as_posix(),
            mime_type="application/pdf",
            extension=".pdf",
            size_bytes=len(content),
            sha256=sha256(content).hexdigest(),
            scan_status="not_scanned",
            integrity_status="normal",
            status="active",
        )
        db_session.add(record)
        db_session.commit()
        return version, record

    return create


@pytest.fixture
def primary_version_file(version_file_factory, prepared_submission):
    return version_file_factory(manuscript_id=str(prepared_submission.manuscript_id))


@pytest.fixture
def manuscript_version(primary_version_file):
    return primary_version_file[0]


@pytest.fixture
def manuscript_file(primary_version_file):
    return primary_version_file[1]


@pytest.fixture
def other_version_file(version_file_factory, prepared_submission):
    return version_file_factory(
        manuscript_id=str(prepared_submission.manuscript_id),
        version_number=2,
        original_filename="other.pdf",
        content=b"%PDF-1.4\n% other version\n%%EOF\n",
    )[1]


@pytest.fixture
def em_server():
    """Run one loopback simulator per test and always release its resources."""
    import socket
    import tempfile
    import threading
    import time

    import uvicorn

    from app.automation.network_policy import BrowserNetworkPolicy
    from em_simulator.app import create_em_app

    temporary = tempfile.TemporaryDirectory(prefix="em-simulator-")
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    host, port = listener.getsockname()
    app = create_em_app(Path(temporary.name))
    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        access_log=False,
        log_level="error",
        lifespan="off",
        ws="none",
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(
        target=server.run,
        kwargs={"sockets": [listener]},
        name="editorial-manager-simulator",
        daemon=True,
    )
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and thread.is_alive() and time.monotonic() < deadline:
        time.sleep(0.01)
    if not server.started:
        server.should_exit = True
        thread.join(timeout=2)
        listener.close()
        temporary.cleanup()
        raise RuntimeError("Editorial Manager simulator did not start")

    def configure(**changes):
        allowed = {
            "captcha",
            "dom_drift",
            "submit_timeout_seconds",
            "receipt_available",
        }
        if unknown := set(changes) - allowed:
            raise ValueError(f"unknown simulator behaviors: {sorted(unknown)}")
        for name, value in changes.items():
            setattr(app.state.behavior, name, value)

    origin = f"http://{host}:{port}"
    handle = SimpleNamespace(
        app=app,
        host=host,
        port=port,
        origin=origin,
        url=f"{origin}/login",
        policy=BrowserNetworkPolicy(
            allowed_hosts=(host,), allow_loopback=True, environment="test"
        ),
        configure=configure,
    )
    try:
        yield handle
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        if thread.is_alive():
            server.force_exit = True
            thread.join(timeout=5)
        listener.close()
        temporary.cleanup()
        if thread.is_alive():
            raise RuntimeError("Editorial Manager simulator did not stop")
