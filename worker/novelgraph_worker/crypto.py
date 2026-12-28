"""加密原语，逐字节遵守 docs/dev/crypto.md。所有二进制在 JSON 里用标准 base64（带 =）。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import uuid
from dataclasses import dataclass

from argon2.low_level import Type, hash_secret_raw
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature, encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.keywrap import aes_key_unwrap, aes_key_wrap

DEFAULT_KDF = {"alg": "argon2id", "m": 65536, "t": 3, "p": 1}


class CryptoError(Exception):
    pass


def b64e(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def b64d(s: str) -> bytes:
    return base64.b64decode(s, validate=True)


def norm_uuid(u) -> str:
    return str(uuid.UUID(str(u)))  # 小写、带连字符


def aad(*parts) -> bytes:
    return "|".join(str(p) for p in parts).encode("utf-8")


# ---------------- 口令 / KDF ----------------
def derive_key(secret: str, salt: bytes, params: dict | None = None) -> bytes:
    p = params or DEFAULT_KDF
    if p.get("alg", "argon2id") != "argon2id":
        raise CryptoError("unsupported kdf")
    return hash_secret_raw(secret.encode("utf-8"), salt, time_cost=int(p["t"]), memory_cost=int(p["m"]),
                           parallelism=int(p["p"]), hash_len=32, type=Type.ID)


# ---------------- AES-GCM ----------------
def gcm_encrypt(key: bytes, plaintext: bytes, aad_: bytes, nonce: bytes | None = None) -> tuple[bytes, bytes]:
    """返回 (ciphertext‖tag, nonce)。"""
    nonce = nonce or os.urandom(12)
    return AESGCM(key).encrypt(nonce, plaintext, aad_), nonce


def gcm_decrypt(key: bytes, ct: bytes, nonce: bytes, aad_: bytes) -> bytes:
    try:
        return AESGCM(key).decrypt(nonce, ct, aad_)
    except Exception as e:  # InvalidTag
        raise CryptoError("decrypt failed (wrong key or AAD)") from e


# ---------------- HKDF ----------------
def hkdf(ikm: bytes, info: bytes, salt: bytes | None = None, length: int = 32) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt or b"", info=info).derive(ikm)


# ---------------- 密钥对 ----------------
def raw_public(pub: ec.EllipticCurvePublicKey) -> bytes:
    return pub.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def load_public(raw: bytes) -> ec.EllipticCurvePublicKey:
    return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)


def load_private(pkcs8: bytes) -> ec.EllipticCurvePrivateKey:
    k = serialization.load_der_private_key(pkcs8, None)
    if not isinstance(k, ec.EllipticCurvePrivateKey):
        raise CryptoError("not an EC key")
    return k


def private_pkcs8(k: ec.EllipticCurvePrivateKey) -> bytes:
    return k.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())


def fingerprint(ecdh_pub: bytes, sign_pub: bytes) -> str:
    """安全码：hex(SHA-256(ecdh_pub ‖ sign_pub))[0:40]。"""
    return hashlib.sha256(ecdh_pub + sign_pub).hexdigest()[:40]


def format_fingerprint(fp: str) -> str:
    return " ".join(fp[i:i + 4] for i in range(0, len(fp), 4))


# ---------------- ECDSA（P1363 ⇄ DER）----------------
def sign_p1363(sign_priv: ec.EllipticCurvePrivateKey, msg: bytes) -> bytes:
    r, s = decode_dss_signature(sign_priv.sign(msg, ec.ECDSA(hashes.SHA256())))
    return r.to_bytes(32, "big") + s.to_bytes(32, "big")


def p1363_to_der(sig: bytes) -> bytes:
    if len(sig) != 64:
        raise CryptoError("bad signature length")
    return encode_dss_signature(int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big"))


def der_to_p1363(der: bytes) -> bytes:
    r, s = decode_dss_signature(der)
    return r.to_bytes(32, "big") + s.to_bytes(32, "big")


def verify_p1363(sign_pub_raw: bytes, sig: bytes, msg: bytes) -> bool:
    try:
        load_public(sign_pub_raw).verify(p1363_to_der(sig), msg, ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, CryptoError, ValueError):
        return False


# ---------------- 私钥密文 ----------------
@dataclass
class PrivateKeys:
    ecdh: bytes   # pkcs8
    sign: bytes   # pkcs8


def keypair_aad(user_id, key_no) -> bytes:
    return aad("keypair", norm_uuid(user_id), key_no)


def recovery_aad(user_id, key_no) -> bytes:
    return aad("recovery", norm_uuid(user_id), key_no)


def encrypt_private_keys(kek: bytes, keys: PrivateKeys, user_id, key_no, nonce: bytes | None = None,
                         recovery: bool = False) -> tuple[bytes, bytes]:
    pt = json.dumps({"ecdh": b64e(keys.ecdh), "sign": b64e(keys.sign)}, separators=(",", ":")).encode()
    a = recovery_aad(user_id, key_no) if recovery else keypair_aad(user_id, key_no)
    return gcm_encrypt(kek, pt, a, nonce)


def decrypt_private_keys(passphrase: str, user_id, key_no, private_cipher: bytes, private_nonce: bytes,
                         kdf_salt: bytes, kdf_params: dict | None = None) -> PrivateKeys:
    kek = derive_key(passphrase, kdf_salt, kdf_params)
    pt = gcm_decrypt(kek, private_cipher, private_nonce, keypair_aad(user_id, key_no))
    d = json.loads(pt)
    return PrivateKeys(ecdh=b64d(d["ecdh"]), sign=b64d(d["sign"]))


def check_keypair_matches(keys: PrivateKeys, ecdh_pub: bytes, sign_pub: bytes) -> None:
    if raw_public(load_private(keys.ecdh).public_key()) != ecdh_pub or raw_public(load_private(keys.sign).public_key()) != sign_pub:
        raise CryptoError("private key does not match published public key")


# ---------------- world_key ----------------
def wrap_info(key_version: int) -> bytes:
    return f"novelgraph-wrap|{key_version}".encode()


def wrap_message(world_id, user_id, key_version, recipient_key_no, ephemeral_pub: bytes, wrapped_dek: bytes) -> bytes:
    return aad("novelgraph-world-key", norm_uuid(world_id), norm_uuid(user_id), key_version, recipient_key_no,
               b64e(ephemeral_pub), b64e(wrapped_dek))


def wrap_dek(dek: bytes, world_id, user_id, key_version: int, recipient_key_no: int, recipient_ecdh_pub: bytes,
             wrapper_sign_priv: ec.EllipticCurvePrivateKey, ephemeral_priv: ec.EllipticCurvePrivateKey | None = None) -> dict:
    e = ephemeral_priv or ec.generate_private_key(ec.SECP256R1())
    eph_pub = raw_public(e.public_key())
    shared = e.exchange(ec.ECDH(), load_public(recipient_ecdh_pub))
    kw = hkdf(shared, wrap_info(key_version), salt=uuid.UUID(str(world_id)).bytes)
    wrapped = aes_key_wrap(kw, dek)
    sig = sign_p1363(wrapper_sign_priv, wrap_message(world_id, user_id, key_version, recipient_key_no, eph_pub, wrapped))
    return {"ephemeral_pub": eph_pub, "wrapped_dek": wrapped, "signature": sig}


def unwrap_dek(world_id, user_id, key_version: int, recipient_key_no: int, ephemeral_pub: bytes, wrapped_dek: bytes,
               signature: bytes, wrapper_sign_pub: bytes, my_ecdh_priv: ec.EllipticCurvePrivateKey) -> bytes:
    """先验签（R22），再 ECDH → HKDF → AES-KW 解包。验不过抛 CryptoError。"""
    msg = wrap_message(world_id, user_id, key_version, recipient_key_no, ephemeral_pub, wrapped_dek)
    if not verify_p1363(wrapper_sign_pub, signature, msg):
        raise CryptoError("world_key signature invalid")
    shared = my_ecdh_priv.exchange(ec.ECDH(), load_public(ephemeral_pub))
    kw = hkdf(shared, wrap_info(key_version), salt=uuid.UUID(str(world_id)).bytes)
    try:
        return aes_key_unwrap(kw, wrapped_dek)
    except Exception as e:
        raise CryptoError("AES-KW unwrap failed") from e


# ---------------- 子密钥与哈希 ----------------
def k_hash(dek: bytes) -> bytes:
    return hkdf(dek, b"body-hash")


def k_index(dek: bytes) -> bytes:
    return hkdf(dek, b"local-index")


def body_hash(dek: bytes, text: str) -> str:
    return hmac.new(k_hash(dek), text.encode("utf-8"), hashlib.sha256).hexdigest()


_PARA_SEP = re.compile(r"\n\s*\n")


def split_paragraphs(text: str) -> list[tuple[int, int, str]]:
    """按 \\n\\s*\\n 切分、去首尾空白后的非空块；返回 [(start, end, text)]，序号即列表下标，偏移为字符偏移。"""
    out: list[tuple[int, int, str]] = []
    pos = 0
    for m in list(_PARA_SEP.finditer(text)) + [None]:
        end = m.start() if m else len(text)
        seg = text[pos:end]
        stripped = seg.strip()
        if stripped:
            s = pos + (len(seg) - len(seg.lstrip()))
            out.append((s, s + len(stripped), stripped))
        pos = m.end() if m else len(text)
    return out


def paragraph_hashes(dek: bytes, text: str) -> list[str]:
    key = k_hash(dek)
    return [hmac.new(key, p.encode("utf-8"), hashlib.sha256).hexdigest() for _, _, p in split_paragraphs(text)]


# ---------------- 各类密文的 AAD 与加解密 ----------------
def aad_chapter_body(chapter_id, book_id, key_version, body_rev) -> bytes:
    return aad("chapter", chapter_id, book_id, key_version, body_rev)


def aad_chapter_summary(chapter_id, key_version) -> bytes:
    return aad("chapter.summary", chapter_id, key_version)


def aad_event_summary(event_id, key_version) -> bytes:
    return aad("event.summary", event_id, key_version)


def aad_state_note(entity_id, chapter_id, key_version) -> bytes:
    return aad("state.note", entity_id, chapter_id, key_version)


def aad_task(task_id, block_no, key_version) -> bytes:
    return aad("task", task_id, block_no, key_version)


def aad_suggestion(task_id, attempt, seq, key_version) -> bytes:
    return aad("suggestion", task_id, attempt, seq, key_version)


def decrypt_chapter_body(dek: bytes, chapter: dict) -> str:
    ct, nonce = b64d(chapter["body_cipher"]), b64d(chapter["body_nonce"])
    a = aad_chapter_body(chapter["id"], chapter["book_id"], chapter["key_version"], chapter["body_rev"])
    return gcm_decrypt(dek, ct, nonce, a).decode("utf-8")


def encrypt_text(dek: bytes, text: str, aad_: bytes, nonce: bytes | None = None) -> dict:
    ct, n = gcm_encrypt(dek, text.encode("utf-8"), aad_, nonce)
    return {"cipher": b64e(ct), "nonce": b64e(n)}


def decrypt_text(dek: bytes, cipher: str, nonce: str, aad_: bytes) -> str:
    return gcm_decrypt(dek, b64d(cipher), b64d(nonce), aad_).decode("utf-8")


def encrypt_suggestion_cipher(dek: bytes, text: str, task_id, attempt, seq, key_version) -> dict:
    return {**encrypt_text(dek, text, aad_suggestion(task_id, attempt, seq, key_version)), "key_version": key_version}


def encrypt_answer_chunk(dek: bytes, text: str, task_id, seq, key_version) -> dict:
    return encrypt_text(dek, text, aad_task(task_id, seq, key_version))
