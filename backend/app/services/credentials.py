"""Keychain credentials and encrypted, revocable browser session storage."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Protocol
from uuid import UUID, uuid4

import keyring
from cryptography.fernet import Fernet
from keyring.errors import PasswordDeleteError

from app.core.config import get_settings

DEFAULT_KEYCHAIN_SERVICE = "ai-journal-submission-agent"


class CredentialStoreError(RuntimeError):
    """A storage failure whose message cannot contain references or secrets."""


class CredentialStore(Protocol):
    def put(self, *, login_name: str, secret: str) -> str: ...

    def get(self, reference: str) -> str | None: ...

    def delete(self, reference: str) -> None: ...


class MacOSKeychainCredentialStore:
    def __init__(self, keyring=None, service: str = DEFAULT_KEYCHAIN_SERVICE):
        self._injected_keyring = keyring
        self.service = service

    @property
    def _backend(self):
        # Resolve the module at call time so tests always inject a fake backend.
        return self._injected_keyring or globals()["keyring"]

    def put(self, *, login_name: str, secret: str) -> str:
        if not login_name:
            raise ValueError("login_name must not be empty")
        reference = str(uuid4())
        try:
            self._backend.set_password(self.service, reference, secret)
        except Exception:
            raise CredentialStoreError("secure credential storage write failed") from None
        return reference

    def get(self, reference: str) -> str | None:
        try:
            return self._backend.get_password(self.service, reference)
        except Exception:
            raise CredentialStoreError("secure credential storage read failed") from None

    def delete(self, reference: str) -> None:
        try:
            self._backend.delete_password(self.service, reference)
        except PasswordDeleteError:
            return
        except Exception:
            raise CredentialStoreError("secure credential storage delete failed") from None


class SessionCipher:
    def __init__(self, key: bytes):
        self._fernet = Fernet(key)

    def seal(self, value: dict) -> bytes:
        plaintext = json.dumps(value, separators=(",", ":")).encode()
        return self._fernet.encrypt(plaintext)

    def open(self, value: bytes) -> dict:
        result = json.loads(self._fernet.decrypt(value))
        if not isinstance(result, dict):
            raise ValueError("invalid session payload")
        return result


class EncryptedSessionStore:
    """Keep Fernet keys in Keychain and only ciphertext in controlled storage."""

    def __init__(
        self,
        credential_store: CredentialStore,
        storage_root: str | Path | None = None,
    ):
        self.credentials = credential_store
        self.root = Path(storage_root or get_settings().storage_root).expanduser().resolve()

    @staticmethod
    def _account_id(account_id: str) -> str:
        parsed = str(UUID(account_id))
        if parsed != account_id.lower():
            raise ValueError("account_id must be a canonical UUID")
        return parsed

    def _path(self, account_id: str) -> Path:
        return self.root / "accounts" / self._account_id(account_id) / "session.enc"

    @staticmethod
    def _write_private(path: Path, ciphertext: bytes) -> None:
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        os.chmod(path.parent, 0o700)
        temporary = path.parent / f".{uuid4()}.tmp"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        descriptor = os.open(temporary, flags, 0o600)
        try:
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, "wb") as stream:
                descriptor = -1
                stream.write(ciphertext)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
            os.chmod(path, 0o600)
        finally:
            if descriptor >= 0:
                os.close(descriptor)
            temporary.unlink(missing_ok=True)

    def save(self, account_id: str, value: dict) -> str:
        key = Fernet.generate_key()
        reference = self.credentials.put(
            login_name=f"session:{self._account_id(account_id)}",
            secret=key.decode("ascii"),
        )
        try:
            self._write_private(
                self._path(account_id), SessionCipher(key).seal(value)
            )
        except Exception:
            self.credentials.delete(reference)
            raise
        return reference

    def open(self, account_id: str, reference: str) -> dict:
        encoded_key = self.credentials.get(reference)
        if encoded_key is None:
            raise ValueError("session key is unavailable")
        path = self._path(account_id)
        flags = os.O_RDONLY
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        descriptor = os.open(path, flags)
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise ValueError("session ciphertext is not a regular file")
            with os.fdopen(descriptor, "rb") as stream:
                descriptor = -1
                ciphertext = stream.read()
        finally:
            if descriptor >= 0:
                os.close(descriptor)
        return SessionCipher(encoded_key.encode("ascii")).open(ciphertext)

    def delete(self, account_id: str, reference: str | None) -> None:
        if reference is not None:
            self.credentials.delete(reference)
        self._path(account_id).unlink(missing_ok=True)
