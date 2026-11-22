import json
import os
import stat
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models import JournalAccount, OperationLog, User
from app.schemas.submission_accounts import (
    JournalAccountCreate,
    JournalAccountResponse,
    JournalAccountUpdate,
)
from app.services.credentials import (
    EncryptedSessionStore,
    MacOSKeychainCredentialStore,
    SessionCipher,
)
from app.services.audit import AuditService
from app.services.submission_accounts import JournalAccountService

PASSWORD = "correct horse battery staple"
SESSION_COOKIE = "session-cookie-value-that-must-stay-encrypted"


def account_store(fake_keyring):
    return MacOSKeychainCredentialStore(keyring=fake_keyring, service="asa-test")


def account_service(db_session, operator, fake_keyring):
    return JournalAccountService(
        db_session,
        operator,
        "request-account",
        credential_store=account_store(fake_keyring),
    )


def grant_account_access(grant_factory, operator, author):
    now = datetime.now(UTC)
    return grant_factory(
        user=operator,
        author=author,
        permissions=["submission:read", "submission:manage", "credential:use"],
        valid_from=now - timedelta(minutes=5),
        valid_to=now + timedelta(hours=1),
    )


def create_account(db_session, operator, submission_records, fake_keyring):
    return account_service(db_session, operator, fake_keyring).create(
        JournalAccountCreate(
            author_id=submission_records.author.id,
            portal_id=submission_records.portal.id,
            login_name="Author@Example.test",
            password=PASSWORD,
        )
    )


def fail_next_delete(fake_keyring, monkeypatch):
    original = fake_keyring.delete_password
    failed = False

    def fail_once(service, reference):
        nonlocal failed
        if not failed:
            failed = True
            raise RuntimeError("injected Keychain delete failure")
        original(service, reference)

    monkeypatch.setattr(fake_keyring, "delete_password", fail_once)


def fail_tombstone_filesystem(stage, pending_root, monkeypatch):
    failed = False

    def trip():
        nonlocal failed
        if failed:
            return False
        failed = True
        return True

    if stage == "mkdir":
        original = Path.mkdir

        def fail_mkdir(path, *args, **kwargs):
            if path == pending_root and trip():
                raise OSError("injected tombstone mkdir failure")
            return original(path, *args, **kwargs)

        monkeypatch.setattr(Path, "mkdir", fail_mkdir)
    elif stage == "chmod":
        original = os.chmod

        def fail_chmod(path, *args, **kwargs):
            if Path(path) == pending_root and trip():
                raise OSError("injected tombstone chmod failure")
            return original(path, *args, **kwargs)

        monkeypatch.setattr(os, "chmod", fail_chmod)
    elif stage == "open":
        original = os.open

        def fail_open(path, *args, **kwargs):
            if Path(path).parent == pending_root and trip():
                raise OSError("injected tombstone open failure")
            return original(path, *args, **kwargs)

        monkeypatch.setattr(os, "open", fail_open)
    elif stage == "replace":
        original = os.replace

        def fail_replace(source, destination):
            if Path(destination).parent == pending_root and trip():
                raise OSError("injected tombstone replace failure")
            return original(source, destination)

        monkeypatch.setattr(os, "replace", fail_replace)
    else:
        original = Path.unlink

        def fail_unlink(path, *args, **kwargs):
            if path.parent == pending_root and trip():
                raise OSError("injected tombstone unlink failure")
            return original(path, *args, **kwargs)

        monkeypatch.setattr(Path, "unlink", fail_unlink)


def reconciled_store(fake_keyring, test_storage_root):
    store = MacOSKeychainCredentialStore(
        keyring=fake_keyring, service="asa-test", storage_root=test_storage_root
    )
    store.reconcile()
    return store


def attach_session(
    db_session, operator, submission_records, fake_keyring, test_storage_root
):
    response = create_account(db_session, operator, submission_records, fake_keyring)
    sessions = EncryptedSessionStore(
        account_store(fake_keyring), storage_root=test_storage_root
    )
    session_ref = sessions.save(str(response.id), {"cookies": []})
    account = db_session.get(JournalAccount, str(response.id))
    account.session_ref = session_ref
    db_session.commit()
    path = test_storage_root / "accounts" / str(response.id) / "session.enc"
    return account, session_ref, path


def test_account_response_never_contains_secret_fields():
    fields = JournalAccountResponse.model_fields
    assert not {
        "password",
        "credential_ref",
        "retired_credential_ref",
        "session_ref",
        "cookies",
    } & set(fields)


def test_keychain_store_uses_opaque_reference(fake_keyring):
    store = MacOSKeychainCredentialStore(keyring=fake_keyring, service="asa-test")
    reference = store.put(login_name="author@example.test", secret="correct horse")
    assert reference != "author@example.test"
    assert store.get(reference) == "correct horse"
    store.delete(reference)
    assert store.get(reference) is None


def test_cross_author_account_is_rejected(db_session, operator, submission_records):
    with pytest.raises(AppError) as caught:
        JournalAccountService(db_session, operator, "request-account").create(
            JournalAccountCreate(
                author_id=uuid4(),
                portal_id=submission_records.portal.id,
                login_name="author@example.test",
                password="not-persisted",
            )
        )
    assert caught.value.status_code in {403, 404, 422}


def test_session_cipher_round_trips_only_dictionary_payloads():
    key = Fernet.generate_key()
    cipher = SessionCipher(key)
    sealed = cipher.seal({"cookies": [{"name": "session", "value": "secret"}]})
    assert sealed != b'{"cookies":'
    assert cipher.open(sealed) == {
        "cookies": [{"name": "session", "value": "secret"}]
    }
    with pytest.raises(InvalidToken):
        cipher.open(sealed[:-1] + bytes([sealed[-1] ^ 1]))
    with pytest.raises(ValueError, match="invalid session payload"):
        cipher.open(Fernet(key).encrypt(b"[]"))


def test_create_stores_password_only_in_fake_keychain(
    db_session, operator, submission_records, grant_factory, fake_keyring
):
    grant_account_access(grant_factory, operator, submission_records.author)
    response = create_account(
        db_session, operator, submission_records, fake_keyring
    )
    record = db_session.get(JournalAccount, str(response.id))
    assert record is not None
    assert response.login_name == "A***@example.test"
    assert response.login_name != record.login_name
    assert response.status == "pending_verification"
    assert record.credential_ref not in {record.login_name, PASSWORD}
    assert account_store(fake_keyring).get(record.credential_ref) == PASSWORD
    assert PASSWORD not in json.dumps(response.model_dump(mode="json"))
    assert PASSWORD not in str(record.__dict__)
    assert PASSWORD not in str(
        list(db_session.scalars(select(OperationLog)))
    )


def test_duplicate_normalized_login_is_conflicted_without_orphaned_secret(
    db_session, operator, submission_records, grant_factory, fake_keyring
):
    grant_account_access(grant_factory, operator, submission_records.author)
    create_account(db_session, operator, submission_records, fake_keyring)
    with pytest.raises(AppError) as caught:
        account_service(db_session, operator, fake_keyring).create(
            JournalAccountCreate(
                author_id=submission_records.author.id,
                portal_id=submission_records.portal.id,
                login_name="author@example.TEST",
                password="a-different-password",
            )
        )
    assert caught.value.status_code == 409
    assert db_session.scalar(select(func.count(JournalAccount.id))) == 1
    assert len(fake_keyring.secrets) == 1


def test_database_failure_removes_new_keychain_credential(
    db_session, operator, submission_records, grant_factory, fake_keyring, monkeypatch
):
    grant_account_access(grant_factory, operator, submission_records.author)
    original_flush = db_session.flush

    def fail_after_flush():
        original_flush()
        raise RuntimeError("account database failure")

    monkeypatch.setattr(db_session, "flush", fail_after_flush)
    with pytest.raises(RuntimeError, match="account database failure"):
        create_account(db_session, operator, submission_records, fake_keyring)
    monkeypatch.setattr(db_session, "flush", original_flush)
    assert fake_keyring.secrets == {}
    assert db_session.scalar(select(func.count(JournalAccount.id))) == 0


def test_session_file_is_encrypted_private_and_revocable(
    db_session,
    operator,
    submission_records,
    grant_factory,
    fake_keyring,
    test_storage_root,
):
    grant_account_access(grant_factory, operator, submission_records.author)
    response = create_account(db_session, operator, submission_records, fake_keyring)
    store = account_store(fake_keyring)
    sessions = EncryptedSessionStore(
        credential_store=store, storage_root=test_storage_root
    )
    session_ref = sessions.save(
        str(response.id), {"cookies": [{"name": "session", "value": SESSION_COOKIE}]}
    )
    account = db_session.get(JournalAccount, str(response.id))
    account.session_ref = session_ref
    db_session.commit()

    path = test_storage_root / "accounts" / str(response.id) / "session.enc"
    ciphertext = path.read_bytes()
    assert SESSION_COOKIE.encode() not in ciphertext
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert sessions.open(str(response.id), session_ref)["cookies"][0]["value"] == (
        SESSION_COOKIE
    )

    revoked = account_service(db_session, operator, fake_keyring).revoke_session(
        str(response.id)
    )
    assert revoked.has_session is False
    assert store.get(session_ref) is None
    assert not path.exists()
    assert account.session_ref is None


def test_disabling_account_revokes_session_immediately(
    db_session,
    operator,
    submission_records,
    grant_factory,
    fake_keyring,
    test_storage_root,
):
    grant_account_access(grant_factory, operator, submission_records.author)
    response = create_account(db_session, operator, submission_records, fake_keyring)
    store = account_store(fake_keyring)
    sessions = EncryptedSessionStore(store, test_storage_root)
    session_ref = sessions.save(str(response.id), {"cookies": []})
    account = db_session.get(JournalAccount, str(response.id))
    account.session_ref = session_ref
    db_session.commit()

    updated = account_service(db_session, operator, fake_keyring).update(
        str(response.id), JournalAccountUpdate(status="disabled")
    )
    assert updated.status == "disabled"
    assert updated.has_session is False
    assert store.get(session_ref) is None
    assert not (
        test_storage_root / "accounts" / str(response.id) / "session.enc"
    ).exists()


def test_password_update_rotates_keychain_reference(
    db_session, operator, submission_records, grant_factory, fake_keyring
):
    grant_account_access(grant_factory, operator, submission_records.author)
    response = create_account(db_session, operator, submission_records, fake_keyring)
    account = db_session.get(JournalAccount, str(response.id))
    old_reference = account.credential_ref
    account_service(db_session, operator, fake_keyring).update(
        str(response.id), JournalAccountUpdate(password="replacement-password")
    )
    assert account.credential_ref != old_reference
    store = account_store(fake_keyring)
    assert store.get(old_reference) is None
    assert store.get(account.credential_ref) == "replacement-password"


def test_account_api_redacts_secrets_and_enforces_author_scope(
    client,
    db_session,
    operator,
    operator_context,
    submission_records,
    grant_factory,
    fake_keyring,
):
    grant_account_access(grant_factory, operator, submission_records.author)
    created = client.post(
        "/api/v1/journal-accounts",
        json={
            "author_id": submission_records.author.id,
            "portal_id": submission_records.portal.id,
            "login_name": "Author@Example.test",
            "password": PASSWORD,
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["login_name"] == "A***@example.test"
    assert PASSWORD not in created.text
    assert {
        "password",
        "credential_ref",
        "retired_credential_ref",
        "session_ref",
        "cookies",
    }.isdisjoint(created.json())
    account_id = created.json()["id"]

    listed = client.get(
        "/api/v1/journal-accounts",
        params={"author_id": submission_records.author.id},
    )
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()["items"]] == [account_id]
    detail = client.get(f"/api/v1/journal-accounts/{account_id}")
    assert detail.status_code == 200
    assert detail.json() == created.json()

    updated = client.patch(
        f"/api/v1/journal-accounts/{account_id}", json={"status": "active"}
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["status"] == "active"
    revoked = client.post(f"/api/v1/journal-accounts/{account_id}/revoke-session")
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["has_session"] is False
    assert PASSWORD not in revoked.text


def test_account_create_requires_csrf_before_writing_keychain(
    client, operator, operator_context, submission_records, grant_factory, fake_keyring
):
    grant_account_access(grant_factory, operator, submission_records.author)
    client.headers.pop("X-CSRF-Token", None)
    response = client.post(
        "/api/v1/journal-accounts",
        json={
            "author_id": submission_records.author.id,
            "portal_id": submission_records.portal.id,
            "login_name": "author@example.test",
            "password": PASSWORD,
        },
        headers={"Origin": "http://localhost:5173"},
    )
    assert response.status_code == 403
    assert fake_keyring.secrets == {}


def test_duplicate_cleanup_failure_preserves_conflict_and_reconciles_secret(
    db_session,
    operator,
    submission_records,
    grant_factory,
    fake_keyring,
    test_storage_root,
    monkeypatch,
):
    grant_account_access(grant_factory, operator, submission_records.author)
    created = create_account(db_session, operator, submission_records, fake_keyring)
    original_ref = db_session.get(JournalAccount, str(created.id)).credential_ref
    fail_next_delete(fake_keyring, monkeypatch)

    with pytest.raises(AppError) as caught:
        create_account(db_session, operator, submission_records, fake_keyring)
    assert caught.value.status_code == 409
    assert caught.value.code == "JOURNAL_ACCOUNT_CONFLICT"
    assert len(fake_keyring.secrets) == 2

    reconciled_store(fake_keyring, test_storage_root)
    assert set(fake_keyring.secrets.values()) == {PASSWORD}
    assert [key[1] for key in fake_keyring.secrets] == [original_ref]


def test_rotation_delete_failure_returns_committed_result_and_reconciles_old_secret(
    db_session,
    operator,
    submission_records,
    grant_factory,
    fake_keyring,
    test_storage_root,
    monkeypatch,
):
    grant_account_access(grant_factory, operator, submission_records.author)
    created = create_account(db_session, operator, submission_records, fake_keyring)
    account = db_session.get(JournalAccount, str(created.id))
    old_ref = account.credential_ref
    fail_next_delete(fake_keyring, monkeypatch)

    response = account_service(db_session, operator, fake_keyring).update(
        str(created.id), JournalAccountUpdate(password="replacement-password")
    )
    assert str(response.id) == str(created.id)
    assert account.credential_ref != old_ref
    assert old_ref in [key[1] for key in fake_keyring.secrets]

    reconciled_store(fake_keyring, test_storage_root)
    assert old_ref not in [key[1] for key in fake_keyring.secrets]
    assert account_store(fake_keyring).get(account.credential_ref) == (
        "replacement-password"
    )


def test_session_save_cleanup_failure_preserves_error_and_reconciles_key(
    fake_keyring, test_storage_root, monkeypatch
):
    fail_next_delete(fake_keyring, monkeypatch)
    sessions = EncryptedSessionStore(account_store(fake_keyring), test_storage_root)
    with pytest.raises(TypeError):
        sessions.save(str(uuid4()), {"not_json": object()})
    assert len(fake_keyring.secrets) == 1

    reconciled_store(fake_keyring, test_storage_root)
    assert fake_keyring.secrets == {}


def test_revoke_keychain_delete_failure_is_durable_and_retryable(
    db_session,
    operator,
    submission_records,
    grant_factory,
    fake_keyring,
    test_storage_root,
    monkeypatch,
):
    grant_account_access(grant_factory, operator, submission_records.author)
    account, session_ref, path = attach_session(
        db_session, operator, submission_records, fake_keyring, test_storage_root
    )
    fail_next_delete(fake_keyring, monkeypatch)

    response = account_service(db_session, operator, fake_keyring).revoke_session(
        account.id
    )
    assert response.has_session is False
    assert account.session_ref is None
    assert not path.exists()
    assert account_store(fake_keyring).get(session_ref) is not None

    reconciled_store(fake_keyring, test_storage_root)
    assert account_store(fake_keyring).get(session_ref) is None


def test_ciphertext_delete_failure_keeps_retry_reference_and_hides_dead_session(
    db_session,
    operator,
    submission_records,
    grant_factory,
    fake_keyring,
    test_storage_root,
    monkeypatch,
):
    grant_account_access(grant_factory, operator, submission_records.author)
    account, session_ref, path = attach_session(
        db_session, operator, submission_records, fake_keyring, test_storage_root
    )
    original_unlink = Path.unlink

    def fail_ciphertext_delete(target, *args, **kwargs):
        if target == path:
            raise OSError("injected ciphertext delete failure")
        return original_unlink(target, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_ciphertext_delete)
    service = account_service(db_session, operator, fake_keyring)
    with pytest.raises(OSError, match="injected ciphertext delete failure"):
        service.revoke_session(account.id)
    monkeypatch.setattr(Path, "unlink", original_unlink)

    db_session.expire_all()
    account = db_session.get(JournalAccount, account.id)
    assert account.session_ref == session_ref
    assert path.exists()
    assert account_store(fake_keyring).get(session_ref) is None
    assert service.get(account.id).has_session is False

    assert service.revoke_session(account.id).has_session is False
    assert not path.exists()
    assert account.session_ref is None


@pytest.mark.parametrize("operation", ["revoke", "disable"])
@pytest.mark.parametrize("stage", ["audit", "flush", "commit"])
def test_post_delete_database_failures_are_retryable_and_never_report_live_session(
    db_session,
    operator,
    submission_records,
    grant_factory,
    fake_keyring,
    test_storage_root,
    monkeypatch,
    operation,
    stage,
):
    grant_account_access(grant_factory, operator, submission_records.author)
    account, session_ref, path = attach_session(
        db_session, operator, submission_records, fake_keyring, test_storage_root
    )
    service = account_service(db_session, operator, fake_keyring)
    action = (
        "journal_account.revoke_session"
        if operation == "revoke"
        else "journal_account.update"
    )

    if stage == "audit":
        original_record = AuditService.record

        def fail_audit(audit, **kwargs):
            if kwargs.get("action") == action:
                raise RuntimeError("injected account audit failure")
            return original_record(audit, **kwargs)

        monkeypatch.setattr(AuditService, "record", fail_audit)
    elif stage == "flush":
        db_session.autoflush = False
        original_flush = db_session.flush
        monkeypatch.setattr(
            db_session,
            "flush",
            lambda: (_ for _ in ()).throw(RuntimeError("injected account flush failure")),
        )
    else:
        original_commit = db_session.commit
        monkeypatch.setattr(
            db_session,
            "commit",
            lambda: (_ for _ in ()).throw(RuntimeError("injected account commit failure")),
        )

    def revoke_or_disable():
        if operation == "revoke":
            return service.revoke_session(account.id)
        return service.update(account.id, JournalAccountUpdate(status="disabled"))

    with pytest.raises(RuntimeError, match=f"injected account {stage} failure"):
        revoke_or_disable()
    if stage == "audit":
        monkeypatch.setattr(AuditService, "record", original_record)
    elif stage == "flush":
        monkeypatch.setattr(db_session, "flush", original_flush)
    else:
        monkeypatch.setattr(db_session, "commit", original_commit)

    db_session.expire_all()
    account = db_session.get(JournalAccount, account.id)
    assert account.session_ref == session_ref
    assert account_store(fake_keyring).get(session_ref) is None
    assert not path.exists()
    assert service.get(account.id).has_session is False
    assert revoke_or_disable().has_session is False
    assert account.session_ref is None


@pytest.mark.parametrize("stage", ["mkdir", "chmod", "open", "replace", "unlink"])
@pytest.mark.parametrize("target", ["duplicate", "session"])
def test_tombstone_filesystem_failures_preserve_original_errors(
    db_session,
    operator,
    submission_records,
    grant_factory,
    fake_keyring,
    test_storage_root,
    monkeypatch,
    target,
    stage,
):
    pending_root = test_storage_root / "accounts" / ".credential-deletions"
    if target == "duplicate":
        grant_account_access(grant_factory, operator, submission_records.author)
        create_account(db_session, operator, submission_records, fake_keyring)
    fail_next_delete(fake_keyring, monkeypatch)
    fail_tombstone_filesystem(stage, pending_root, monkeypatch)

    if target == "duplicate":
        with pytest.raises(AppError) as caught:
            create_account(db_session, operator, submission_records, fake_keyring)
        assert caught.value.status_code == 409
        assert caught.value.code == "JOURNAL_ACCOUNT_CONFLICT"
    else:
        sessions = EncryptedSessionStore(account_store(fake_keyring), test_storage_root)
        with pytest.raises(TypeError):
            sessions.save(str(uuid4()), {"not_json": object()})


def test_concurrent_rotations_keep_row_lock_and_track_every_new_secret(
    db_session,
    db_engine,
    operator,
    submission_records,
    grant_factory,
    fake_keyring,
    test_storage_root,
):
    grant_account_access(grant_factory, operator, submission_records.author)
    created = create_account(db_session, operator, submission_records, fake_keyring)
    account = db_session.get(JournalAccount, str(created.id))
    original_ref = account.credential_ref
    stale_ref = account_store(fake_keyring).put(
        login_name="stale", secret="stale-secret"
    )
    account.retired_credential_ref = stale_ref
    db_session.commit()
    account_id = account.id
    operator_id = operator.id
    first_deleted_stale = threading.Event()
    second_finished = threading.Event()

    def rotate(first, password):
        with Session(bind=db_engine, expire_on_commit=False) as session:
            store = account_store(fake_keyring)
            if first:
                original_delete = store.delete

                def delete_and_signal(reference):
                    result = original_delete(reference)
                    if reference == stale_ref:
                        first_deleted_stale.set()
                    return result

                store.delete = delete_and_signal
            service = JournalAccountService(
                session,
                session.get(User, operator_id),
                f"concurrent-{password}",
                credential_store=store,
            )
            if first:
                original_commit = session.commit

                def pause_after_reconciliation_commit():
                    current = session.get(JournalAccount, account_id)
                    is_reconciliation = (
                        current.credential_ref == original_ref
                        and current.retired_credential_ref is None
                    )
                    original_commit()
                    if is_reconciliation:
                        assert second_finished.wait(timeout=10)

                session.commit = pause_after_reconciliation_commit
            try:
                return service.update(
                    account_id, JournalAccountUpdate(password=password)
                )
            finally:
                if not first:
                    second_finished.set()

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(rotate, True, "first-rotation")
        assert first_deleted_stale.wait(timeout=10)
        second = executor.submit(rotate, False, "second-rotation")
        first.result(timeout=20)
        second.result(timeout=20)

    db_session.expire_all()
    account = db_session.get(JournalAccount, account_id)
    secrets = {
        reference: secret
        for (service, reference), secret in fake_keyring.secrets.items()
        if service == "asa-test"
    }
    assert account.credential_ref != original_ref
    tracked_refs = {account.credential_ref, account.retired_credential_ref} - {None}
    assert set(secrets) == tracked_refs
    assert original_ref not in secrets
    assert stale_ref not in secrets
