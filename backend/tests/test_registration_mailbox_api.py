from datetime import timedelta
from types import SimpleNamespace

import pytest

from app.models import Author, AuthorAuthorization, AuthorEmail, utc_now


class FakeMailboxClient:
    def __init__(self):
        self.tested = []

    def test_connection(self, config, password):
        self.tested.append((config.imap_host, password))


class FakeCredentialStore:
    def __init__(self):
        self.values = {}

    def put(self, reference, password):
        self.values[reference] = password

    def get(self, reference):
        return self.values.get(reference)

    def delete(self, reference):
        self.values.pop(reference, None)


@pytest.fixture
def mailbox_records(db_session, operator):
    now = utc_now()
    author = Author(display_name="Mailbox Author", alternate_names=[])
    db_session.add(author)
    db_session.flush()
    email = AuthorEmail(
        author_id=author.id,
        email="synthetic-mailbox-registration",
        normalized_email="synthetic-mailbox-registration",
        purpose="registration",
        verification_status="unverified",
        authorization_status="unconfirmed",
    )
    grant = AuthorAuthorization(
        author_id=author.id,
        user_id=operator.id,
        permissions=[
            "account:register",
            "email:verification:read",
            "credential:use",
        ],
        valid_from=now - timedelta(minutes=1),
        valid_to=now + timedelta(hours=1),
    )
    db_session.add_all([email, grant])
    db_session.commit()
    return SimpleNamespace(
        author=author,
        registration_email=email,
        grant=grant,
        user=operator,
    )


def test_mailbox_authorization_create_and_revoke(
    client, operator_context, mailbox_records, monkeypatch
):
    fake_client = FakeMailboxClient()
    fake_store = FakeCredentialStore()
    monkeypatch.setattr(
        "app.services.registration_mailbox.ImapMailboxClient",
        lambda: fake_client,
    )
    monkeypatch.setattr(
        "app.services.registration_mailbox.KeychainMailboxCredentialStore",
        lambda: fake_store,
    )

    response = client.post(
        "/api/v1/registration/mailbox-authorizations",
        json={
            "author_id": mailbox_records.author.id,
            "authorization_id": mailbox_records.grant.id,
            "mailbox_email": mailbox_records.registration_email.normalized_email,
            "imap_host": "imap.example.com",
            "imap_port": 993,
            "use_tls": True,
            "username": "synthetic-registration",
            "password": "synthetic-password",
        },
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "ACTIVE"
    assert "password" not in response.text
    assert "credential_ref" not in response.text
    assert fake_client.tested
    assert len(fake_store.values) == 1

    revoked = client.delete(
        f"/api/v1/registration/mailbox-authorizations/{body['id']}"
    )
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["status"] == "REVOKED"
    assert fake_store.values == {}


def test_mailbox_authorization_can_be_reactivated_after_revoke(
    client, operator_context, mailbox_records, monkeypatch
):
    fake_client = FakeMailboxClient()
    fake_store = FakeCredentialStore()
    monkeypatch.setattr(
        "app.services.registration_mailbox.ImapMailboxClient",
        lambda: fake_client,
    )
    monkeypatch.setattr(
        "app.services.registration_mailbox.KeychainMailboxCredentialStore",
        lambda: fake_store,
    )
    payload = {
        "author_id": mailbox_records.author.id,
        "authorization_id": mailbox_records.grant.id,
        "mailbox_email": mailbox_records.registration_email.normalized_email,
        "imap_host": "imap.example.com",
        "imap_port": 993,
        "use_tls": True,
        "username": "synthetic-registration",
        "password": "synthetic-password",
    }
    created = client.post(
        "/api/v1/registration/mailbox-authorizations", json=payload
    )
    assert created.status_code == 201, created.text
    authorization_id = created.json()["id"]

    revoked = client.delete(
        f"/api/v1/registration/mailbox-authorizations/{authorization_id}"
    )
    assert revoked.status_code == 200, revoked.text

    reactivated = client.post(
        "/api/v1/registration/mailbox-authorizations", json=payload
    )
    assert reactivated.status_code == 201, reactivated.text
    assert reactivated.json()["id"] == authorization_id
    assert reactivated.json()["status"] == "ACTIVE"
    assert len(fake_store.values) == 1
