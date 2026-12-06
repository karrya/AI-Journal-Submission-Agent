from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models import OperationLog
from app.security.author_passwords import decrypt_author_password


def _ciphertext(db_engine, author_id):
    with db_engine.connect() as connection:
        return connection.scalar(
            text(
                "SELECT registration_password_ciphertext FROM authors "
                "WHERE id = :author_id"
            ),
            {"author_id": author_id},
        )


class FakeCredentialStore:
    values = {}

    def get(self, reference):
        return self.values.get(reference)

    def put(self, *, login_name, secret):
        self.values[login_name] = secret
        return login_name

    def delete(self, reference):
        self.values.pop(reference, None)


def test_set_status_and_clear_persist_ciphertext_without_exposing_password(
    client, admin_context, author, db_engine
):
    path = f"/api/v1/authors/{author.id}/registration-password"
    secret = "classified-password-123"

    response = client.put(path, json={"password": secret})

    assert response.status_code == 200, response.text
    assert response.json() == {"set": True}
    assert secret not in response.text

    ciphertext = _ciphertext(db_engine, author.id)
    assert ciphertext
    assert secret not in ciphertext
    assert decrypt_author_password(ciphertext) == secret

    status = client.get(path)
    assert status.status_code == 200, status.text
    assert status.json() == {"set": True}
    assert secret not in status.text

    with Session(bind=db_engine) as fresh:
        log = fresh.scalar(
            select(OperationLog).where(
                OperationLog.action == "author.registration_password.set"
            )
        )
    assert log is not None
    assert "set" in log.after_summary
    assert secret not in str(log.after_summary)

    cleared = client.delete(path)
    assert cleared.status_code == 200, cleared.text
    assert cleared.json() == {"set": False}
    assert _ciphertext(db_engine, author.id) is None
    assert client.get(path).json() == {"set": False}


def test_reveal_returns_password_and_audits_without_value(
    client, admin_context, author, db_session
):
    path = f"/api/v1/authors/{author.id}/registration-password"
    secret = "classified-password-123"
    assert client.put(path, json={"password": secret}).status_code == 200

    response = client.post(f"{path}/reveal")

    assert response.status_code == 200, response.text
    assert response.json() == {"password": secret}
    assert response.headers.get("cache-control") == "no-store"

    db_session.expire_all()
    log = db_session.scalar(
        select(OperationLog).where(
            OperationLog.action == "author.registration_password.read"
        )
    )
    assert log is not None
    assert log.category == "sensitive_access"
    assert secret not in str(log.after_summary)
    assert secret not in str(log.before_summary)


def test_reveal_without_password_returns_not_found(
    client, admin_context, author
):
    response = client.post(
        f"/api/v1/authors/{author.id}/registration-password/reveal"
    )

    assert response.status_code == 404
    assert response.json()["code"] == "REGISTRATION_PASSWORD_NOT_SET"


def test_legacy_keychain_value_is_still_readable(
    client, admin_context, author, monkeypatch
):
    from app.automation.registration_data import (
        author_registration_password_reference,
    )

    FakeCredentialStore.values = {
        author_registration_password_reference(author.id): "legacy-password-123"
    }
    monkeypatch.setattr(
        "app.services.authors.KeychainRegistrationCredentialStore",
        FakeCredentialStore,
    )

    status = client.get(
        f"/api/v1/authors/{author.id}/registration-password"
    )
    reveal = client.post(
        f"/api/v1/authors/{author.id}/registration-password/reveal"
    )

    assert status.json() == {"set": True}
    assert reveal.json() == {"password": "legacy-password-123"}


def test_password_requires_csrf_and_minimum_length(
    client, admin_context, author
):
    path = f"/api/v1/authors/{author.id}/registration-password"

    denied = client.put(
        path,
        json={"password": "classified-password-123"},
        headers={"X-CSRF-Token": "wrong"},
    )
    assert denied.status_code == 403
    short = client.put(path, json={"password": "short"})
    assert short.status_code == 422
