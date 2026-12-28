import hashlib
import hmac as hm
import json
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from novelgraph_worker import crypto as C

VEC = Path(__file__).resolve().parents[2] / "docs" / "dev" / "crypto_vectors.json"
W = "33333333-3333-4333-8333-333333333333"
U = "11111111-1111-4111-8111-111111111111"


def test_aes_gcm_roundtrip_and_aad():
    k = bytes(32)
    ct, n = C.gcm_encrypt(k, "正文".encode(), b"a|b")
    assert len(n) == 12 and len(ct) == len("正文".encode()) + 16
    assert C.gcm_decrypt(k, ct, n, b"a|b") == "正文".encode()
    with pytest.raises(C.CryptoError):
        C.gcm_decrypt(k, ct, n, b"a|c")


def test_p1363_der_roundtrip_and_verify():
    k = C.ec.generate_private_key(C.ec.SECP256R1())
    sig = C.sign_p1363(k, b"m")
    assert len(sig) == 64
    assert C.der_to_p1363(C.p1363_to_der(sig)) == sig
    pub = C.raw_public(k.public_key())
    assert len(pub) == 65 and pub[0] == 4
    assert C.verify_p1363(pub, sig, b"m") and not C.verify_p1363(pub, sig, b"x")


def test_wrap_unwrap_and_tamper():
    dek = bytes(range(32))
    o_sign = C.ec.generate_private_key(C.ec.SECP256R1())
    me = C.ec.generate_private_key(C.ec.SECP256R1())
    w = C.wrap_dek(dek, W, U, 3, 2, C.raw_public(me.public_key()), o_sign)
    assert len(w["wrapped_dek"]) == 40
    args = (W, U, 3, 2, w["ephemeral_pub"], w["wrapped_dek"], w["signature"], C.raw_public(o_sign.public_key()), me)
    assert C.unwrap_dek(*args) == dek
    with pytest.raises(C.CryptoError):  # 改 key_version → 签名消息不同
        C.unwrap_dek(W, U, 4, 2, *args[4:])
    other = C.ec.generate_private_key(C.ec.SECP256R1())
    with pytest.raises(C.CryptoError):  # 非 owner 签名公钥
        C.unwrap_dek(*args[:7], C.raw_public(other.public_key()), me)


def test_paragraphs_offsets():
    t = "  甲甲\n\n乙乙乙 \n \n\n丙\n丁\n"
    ps = C.split_paragraphs(t)
    assert [p for _, _, p in ps] == ["甲甲", "乙乙乙", "丙\n丁"]
    assert all(t[s:e] == p for s, e, p in ps)
    assert [p for _, _, p in ps] == [x.strip() for x in __import__("re").split(r"\n\s*\n", t) if x.strip()]


def test_fingerprint_format():
    fp = C.fingerprint(b"\x04" + bytes(64), b"\x04" + bytes(64))
    assert len(fp) == 40 and C.format_fingerprint(fp).count(" ") == 9


def test_private_keys_roundtrip():
    p = {"alg": "argon2id", "m": 1024, "t": 1, "p": 1}
    keys = C.PrivateKeys(C.private_pkcs8(C.ec.generate_private_key(C.ec.SECP256R1())), C.private_pkcs8(C.ec.generate_private_key(C.ec.SECP256R1())))
    kek = C.derive_key("口令", bytes(16), p)
    ct, n = C.encrypt_private_keys(kek, keys, U, 1)
    out = C.decrypt_private_keys("口令", U, 1, ct, n, bytes(16), p)
    assert out == keys
    with pytest.raises(C.CryptoError):
        C.decrypt_private_keys("错", U, 1, ct, n, bytes(16), p)
    with pytest.raises(C.CryptoError):
        C.decrypt_private_keys("口令", U, 2, ct, n, bytes(16), p)  # AAD 含 key_no


# ---------- 向量：用与 crypto.py 无关的最小实现独立复核 ----------
@pytest.fixture(scope="module")
def vec():
    return json.loads(VEC.read_text("utf-8"))


def _hkdf(ikm, info, salt=b""):
    prk = hm.new(salt or bytes(32), ikm, hashlib.sha256).digest()
    return hm.new(prk, info + b"\x01", hashlib.sha256).digest()


def test_vectors_ciphertexts_independent(vec):
    dek = C.b64d(vec["world_key"]["dek"])
    for name, c in vec["ciphertexts"].items():
        key = _hkdf(dek, b"local-index") if c.get("key") == "k_index" else dek
        pt = AESGCM(key).decrypt(C.b64d(c["nonce"]), C.b64d(c["cipher"]), c["aad"].encode())
        assert pt.decode() == c["plaintext"], name
    s = vec["ciphertexts"]["chapter_summary"]
    assert C.b64d(s["summary_cipher"]) == C.b64d(s["nonce"]) + C.b64d(s["cipher"])


def test_vectors_hash_and_subkeys(vec):
    dek = C.b64d(vec["world_key"]["dek"])
    kh = _hkdf(dek, b"body-hash")
    assert C.b64d(vec["subkeys"]["k_hash"]) == kh
    h = vec["hash"]
    assert hm.new(kh, h["text"].encode(), hashlib.sha256).hexdigest() == h["body_hash"]
    assert [hm.new(kh, p.encode(), hashlib.sha256).hexdigest() for p in h["paragraphs"]] == h["paragraph_hashes"]


def test_vectors_unwrap_and_private_key(vec):
    u, wk, o = vec["user"], vec["world_key"], vec["owner"]
    keys = C.decrypt_private_keys(u["passphrase"], u["user_id"], u["key_no"], C.b64d(u["private_cipher"]), C.b64d(u["private_nonce"]),
                                  C.b64d(u["kdf_salt"]), u["kdf_params"])
    assert C.b64e(keys.ecdh) == u["ecdh_pkcs8"]
    C.check_keypair_matches(keys, C.b64d(u["ecdh_pub"]), C.b64d(u["sign_pub"]))
    assert C.fingerprint(C.b64d(u["ecdh_pub"]), C.b64d(u["sign_pub"])) == u["fingerprint"]
    rec = C.derive_key(u["recovery_phrase"], C.b64d(u["recovery_salt"]), u["kdf_params"])
    assert C.gcm_decrypt(rec, C.b64d(u["recovery_cipher"]), C.b64d(u["recovery_nonce"]), u["recovery_aad"].encode())
    assert C.p1363_to_der(C.b64d(wk["signature_p1363"])) == C.b64d(wk["signature_der"])
    dek = C.unwrap_dek(wk["world_id"], u["user_id"], wk["key_version"], wk["recipient_key_no"], C.b64d(wk["ephemeral_pub"]),
                       C.b64d(wk["wrapped_dek"]), C.b64d(wk["signature_p1363"]), C.b64d(o["sign_pub"]), C.load_private(keys.ecdh))
    assert C.b64e(dek) == wk["dek"]
    assert wk["signed_message"].startswith("novelgraph-world-key|" + wk["world_id"])


def test_vectors_current_with_generator(vec):
    """重新生成必须得到相同内容（固定输入、确定性签名），防止向量与实现漂移。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location("gen", Path(__file__).resolve().parents[1] / "scripts" / "gen_vectors.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    tmp = VEC.read_text("utf-8")
    try:
        m.main()
        assert VEC.read_text("utf-8") == tmp
    finally:
        VEC.write_text(tmp, "utf-8")
