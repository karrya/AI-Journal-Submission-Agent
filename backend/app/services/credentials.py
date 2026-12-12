"""Keychain credentials and encrypted, revocable browser session storage."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path
from typing import Protocol
from uuid import UUID, uuid4

import keyring  # noqa: F401  # 通过 globals() 延迟解析，便于测试注入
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
    def __init__(
        self,
        keyring=None,  # noqa: F811  # 保留既有依赖注入参数名
        service: str = DEFAULT_KEYCHAIN_SERVICE,
        storage_root: str | Path | None = None,
    ):
        self._injected_keyring = keyring
        self.service = service
        root = Path(storage_root or get_settings().storage_root).expanduser().resolve()
        self.pending_root = root / "accounts" / ".credential-deletions"

    @property
    def _backend(self):
        # Resolve the module at call time so tests always inject a fake backend.
        return self._injected_keyring or globals()["keyring"]

    def _pending_path(self, reference: str) -> Path:
        digest = hashlib.sha256(
            f"{self.service}\0{reference}".encode("utf-8")
        ).hexdigest()
        return self.pending_root / f"{digest}.ref"

    def _schedule_delete(self, reference: str) -> None:
        """Persist a retry marker before acknowledging a failed deletion."""
        try:
            path = self._pending_path(reference)
            self.pending_root.mkdir(parents=True, mode=0o700, exist_ok=True)
            os.chmod(self.pending_root, 0o700)
            temporary = self.pending_root / f".{uuid4()}.tmp"
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
            if hasattr(os, "O_NOFOLLOW"):
                flags |= os.O_NOFOLLOW
            descriptor = os.open(temporary, flags, 0o600)
            try:
                with os.fdopen(descriptor, "wb") as stream:
                    descriptor = -1
                    stream.write(reference.encode("ascii"))
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, path)
            finally:
                if descriptor >= 0:
                    os.close(descriptor)
                temporary.unlink(missing_ok=True)
        except OSError:
            raise CredentialStoreError("credential deletion could not be queued") from None

    def _discard_delete(self, reference: str) -> None:
        try:
            self._pending_path(reference).unlink(missing_ok=True)
        except OSError:
            # A stale marker is safe: deletion is idempotent and will be retried.
            pass

    def _delete_backend(self, reference: str) -> bool:
        try:
            self._backend.delete_password(self.service, reference)
        except PasswordDeleteError:
            return True
        except Exception:
            return False
        return True

    def put(self, *, login_name: str, secret: str) -> str:
        if not login_name:
            raise ValueError("login_name must not be empty")
        self.reconcile()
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
        if self._delete_backend(reference):
            self._discard_delete(reference)
        else:
            self._schedule_delete(reference)

    def reconcile(self) -> None:
        """Retry durable deletion markers without leaking backend errors."""
        try:
            paths = list(self.pending_root.glob("*.ref"))
        except OSError:
            return
        for path in paths:
            try:
                reference = path.read_text(encoding="ascii")
                parsed = str(UUID(reference))
                if parsed != reference:
                    continue
            except (OSError, UnicodeError, ValueError):
                continue
            if self._delete_backend(reference):
                self._discard_delete(reference)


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
            try:
                self.credentials.delete(reference)
            except CredentialStoreError:
                # Preserve the original serialization/filesystem failure.
                pass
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

    def has_live_session(self, account_id: str, reference: str | None) -> bool:
        """A rolled-back reference must not claim missing material is still live."""
        if reference is None:
            return False
        path = self._path(account_id)
        flags = os.O_RDONLY
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        try:
            descriptor = os.open(path, flags)
            try:
                if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                    return False
            finally:
                os.close(descriptor)
            return self.credentials.get(reference) is not None
        except (OSError, CredentialStoreError):
            return False

    def delete(self, account_id: str, reference: str | None) -> None:
        if reference is not None:
            self.credentials.delete(reference)
        self._path(account_id).unlink(missing_ok=True)
