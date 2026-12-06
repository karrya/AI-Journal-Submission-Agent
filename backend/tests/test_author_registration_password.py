from sqlalchemy import select

from app.models import OperationLog


class FakeCredentialStore:
    values = {}

    def get(self, reference):
        return self.values.get(reference)

    def put(self, *, login_name, secret):
        self.values[login_name] = secret
        return login_name

    def delete(self, reference):
        self.values.pop(reference, None)


def test_set_status_and_clear_never_expose_the_password(
    client, admin_context, author, db_session, monkeypatch
):
    FakeCredentialStore.values = {}
    monkeypatch.setattr(
        "app.services.authors.KeychainRegistrationCredentialStore",
        FakeCredentialStore,
    )
    path = f"/api/v1/authors/{author.id}/registration-password"
    secret = "classified-password-123"

    response = client.put(path, json={"password": secret})

    assert response.status_code == 200, response.text
    assert response.json() == {"set": True}
    assert secret not in response.text

    status = client.get(path)
    assert status.status_code == 200, status.text
    assert status.json() == {"set": True}
    assert secret not in status.text

    db_session.expire_all()
    log = db_session.scalar(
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
    assert client.get(path).json() == {"set": False}


def test_password_requires_csrf_and_minimum_length(
    client, admin_context, author, monkeypatch
):
    FakeCredentialStore.values = {}
    monkeypatch.setattr(
        "app.services.authors.KeychainRegistrationCredentialStore",
        FakeCredentialStore,
    )
    path = f"/api/v1/authors/{author.id}/registration-password"

    denied = client.put(
        path,
        json={"password": "classified-password-123"},
        headers={"X-CSRF-Token": "wrong"},
    )
    assert denied.status_code == 403
    short = client.put(path, json={"password": "short"})
    assert short.status_code == 422
