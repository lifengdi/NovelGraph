"""密码哈希、令牌、TOTP 与服务端主密钥加密。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import get_settings

_ph = PasswordHasher(time_cost=3, memory_cost=64 * 1024, parallelism=2)
# 用户不存在时也做一次同样耗时的校验，避免靠响应时间判断用户名是否存在
_DUMMY = _ph.hash("dummy-password-for-timing")


def hash_password(pw: str) -> str:
    return _ph.hash(pw)


def verify_password(stored: str | None, pw: str) -> bool:
    try:
        return _ph.verify(stored or _DUMMY, pw) and stored is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def new_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def sha256_hex(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def consteq(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


# ---- 服务端主密钥：只用来加密 TOTP 密钥【R35】 ----
def encrypt_secret(plain: bytes) -> tuple[bytes, int]:
    kid, key = get_settings().master_keys[0]
    nonce = os.urandom(12)
    return nonce + AESGCM(key).encrypt(nonce, plain, b"totp"), kid


def decrypt_secret(blob: bytes, kid: int) -> bytes:
    keys = dict(get_settings().master_keys)
    if kid not in keys:
        raise ValueError("主密钥不存在")
    return AESGCM(keys[kid]).decrypt(blob[:12], blob[12:], b"totp")


def new_totp_secret() -> str:
    return pyotp.random_base32()


def totp_ok(secret_b32: str, code: str) -> bool:
    return pyotp.TOTP(secret_b32).verify(code.strip(), valid_window=1)


def totp_uri(secret_b32: str, username: str, issuer: str = "NovelGraph") -> str:
    return pyotp.TOTP(secret_b32).provisioning_uri(name=username, issuer_name=issuer)


def new_backup_codes(n: int = 10) -> list[str]:
    return ["-".join(secrets.token_hex(2) for _ in range(3)) for _ in range(n)]


def b64e(b: bytes | None) -> str | None:
    return None if b is None else base64.b64encode(b).decode()


def b64d(s: str | None) -> bytes | None:
    return None if s is None else base64.b64decode(s)
