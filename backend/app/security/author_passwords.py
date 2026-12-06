"""Encrypted-at-rest storage for author registration passwords."""

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings
from app.core.errors import AppError


def _fernet() -> Fernet:
    settings = get_settings()
    raw_key = (
        settings.author_registration_password_key
        or settings.csrf_secret_key
    )
    if not raw_key:
        raise AppError(
            503,
            "PASSWORD_ENCRYPTION_UNAVAILABLE",
            "未配置密码加密密钥，无法保存或读取注册密码",
        )
    derived = hashlib.sha256(raw_key.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(derived))


def encrypt_author_password(password: str) -> str:
    return _fernet().encrypt(password.encode("utf-8")).decode("ascii")


def decrypt_author_password(ciphertext: str) -> str:
    try:
        return _fernet().decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        raise AppError(
            409,
            "REGISTRATION_PASSWORD_UNREADABLE",
            "已保存的注册密码无法解密，请重新设置",
        ) from None
