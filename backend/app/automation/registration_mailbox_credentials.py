from typing import Protocol

import keyring

KEYCHAIN_SERVICE = "ai-journal-submission-agent"


class MailboxCredentialStore(Protocol):
    def put(self, reference: str, password: str) -> None: ...

    def get(self, reference: str) -> str | None: ...

    def delete(self, reference: str) -> None: ...


class KeychainMailboxCredentialStore:
    def put(self, reference: str, password: str) -> None:
        keyring.set_password(KEYCHAIN_SERVICE, reference, password)

    def get(self, reference: str) -> str | None:
        return keyring.get_password(KEYCHAIN_SERVICE, reference)

    def delete(self, reference: str) -> None:
        try:
            keyring.delete_password(KEYCHAIN_SERVICE, reference)
        except keyring.errors.PasswordDeleteError:
            return
