import json
import stat
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import func, select

from app.core.errors import AppError
from app.models import JournalAccount, OperationLog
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


def test_account_response_never_contains_secret_fields():
    fields = JournalAccountResponse.model_fields
    assert not {"password", "credential_ref", "session_ref", "cookies"} & set(fields)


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
    assert {"password", "credential_ref", "session_ref", "cookies"}.isdisjoint(
        created.json()
    )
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
