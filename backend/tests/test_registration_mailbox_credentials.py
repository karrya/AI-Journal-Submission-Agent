import keyring

from app.automation.registration_mailbox_credentials import (
    KeychainMailboxCredentialStore,
)


def test_keychain_mailbox_store_round_trip(monkeypatch):
    values = {}

    monkeypatch.setattr(
        keyring,
        "set_password",
        lambda service, name, value: values.__setitem__(name, value),
    )
    monkeypatch.setattr(
        keyring, "get_password", lambda service, name: values.get(name)
    )
    monkeypatch.setattr(
        keyring, "delete_password", lambda service, name: values.pop(name)
    )

    store = KeychainMailboxCredentialStore()
    store.put("mailbox:1", "synthetic-password")

    assert store.get("mailbox:1") == "synthetic-password"
    store.delete("mailbox:1")
    assert store.get("mailbox:1") is None


def test_keychain_mailbox_store_delete_missing_is_safe(monkeypatch):
    def missing(service, name):
        raise keyring.errors.PasswordDeleteError("missing")

    monkeypatch.setattr(keyring, "delete_password", missing)
    KeychainMailboxCredentialStore().delete("mailbox:missing")
