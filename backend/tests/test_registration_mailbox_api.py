from test_registration_api import registration_records  # noqa: F401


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


def test_mailbox_authorization_create_and_revoke(
    client, operator_context, registration_records, db_session, monkeypatch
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

    grant = registration_records.grant
    grant.permissions = [
        "account:register",
        "email:verification:read",
        "credential:use",
    ]
    db_session.commit()

    response = client.post(
        "/api/v1/registration/mailbox-authorizations",
        json={
            "author_id": registration_records.author.id,
            "authorization_id": grant.id,
            "mailbox_email": registration_records.registration_email.normalized_email,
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
