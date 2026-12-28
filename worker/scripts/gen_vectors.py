"""生成 docs/dev/crypto_vectors.json（固定输入，供前端单测比对）。用法：cd worker && .venv/bin/python scripts/gen_vectors.py"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from novelgraph_worker import crypto as C  # noqa: E402

OUT = Path(__file__).resolve().parents[2] / "docs" / "dev" / "crypto_vectors.json"
b = C.b64e


def key_from_scalar(n: int) -> ec.EllipticCurvePrivateKey:
    return ec.derive_private_key(n, ec.SECP256R1())


def det_sign(priv, msg: bytes) -> bytes:
    """确定性 ECDSA（RFC 6979），让向量文件可重复生成；不支持时退回随机签名（验签照样通过）。"""
    try:
        r, s = decode_dss_signature(priv.sign(msg, ec.ECDSA(hashes.SHA256(), deterministic_signing=True)))
        return r.to_bytes(32, "big") + s.to_bytes(32, "big")
    except TypeError:
        return C.sign_p1363(priv, msg)


def nonce(i: int) -> bytes:
    return bytes([i]) * 12


def main() -> None:
    uid = "11111111-1111-4111-8111-111111111111"
    owner_uid = "22222222-2222-4222-8222-222222222222"
    wid = "33333333-3333-4333-8333-333333333333"
    bid = "44444444-4444-4444-8444-444444444444"
    cid = "55555555-5555-4555-8555-555555555555"
    eid = "66666666-6666-4666-8666-666666666666"
    evid = "77777777-7777-4777-8777-777777777777"
    conv = "88888888-8888-4888-8888-888888888888"
    kv, key_no = 2, 3
    passphrase = "correct horse battery staple 口令"
    salt = bytes(range(16))
    kdf = dict(C.DEFAULT_KDF)
    kek = C.derive_key(passphrase, salt, kdf)

    # 用户（接收者）密钥对
    u_ecdh, u_sign = key_from_scalar(0x1111_2222_3333_4444_5555_6666_7777_8888_9999_AAAA), key_from_scalar(0x0F0E_0D0C_0B0A_0908_0706_0504_0302_0100_FFEE)
    keys = C.PrivateKeys(C.private_pkcs8(u_ecdh), C.private_pkcs8(u_sign))
    u_ecdh_pub, u_sign_pub = C.raw_public(u_ecdh.public_key()), C.raw_public(u_sign.public_key())
    pc, pn = C.encrypt_private_keys(kek, keys, uid, key_no, nonce(1))

    rec_phrase = " ".join(["abandon"] * 11 + ["about"])
    rec_salt = bytes(range(16, 32))
    rec_key = C.derive_key(rec_phrase, rec_salt, kdf)
    rc, rn = C.encrypt_private_keys(rec_key, keys, uid, key_no, nonce(2), recovery=True)

    # 世界所有者（包裹者）
    o_ecdh, o_sign = key_from_scalar(0x0AAA_BBBB_CCCC_DDDD_EEEE_1234_5678_9ABC_DEF0), key_from_scalar(0x0BBB_CCCC_DDDD_EEEE_FFFF_1357_9BDF_0246_8ACE)
    o_ecdh_pub, o_sign_pub = C.raw_public(o_ecdh.public_key()), C.raw_public(o_sign.public_key())
    dek = bytes(range(100, 132))
    eph = key_from_scalar(0x0CCC_DDDD_EEEE_FFFF_0000_2468_ACE0_1357_9BDF)
    wrap = C.wrap_dek(dek, wid, uid, kv, key_no, u_ecdh_pub, o_sign, ephemeral_priv=eph)
    msg = C.wrap_message(wid, uid, kv, key_no, wrap["ephemeral_pub"], wrap["wrapped_dek"])
    wrap["signature"] = det_sign(o_sign, msg)
    assert C.verify_p1363(o_sign_pub, wrap["signature"], msg)
    assert C.unwrap_dek(wid, uid, kv, key_no, wrap["ephemeral_pub"], wrap["wrapped_dek"], wrap["signature"], o_sign_pub, u_ecdh) == dek

    body = "第一段。\n\n  第二段，有首尾空白。  \n \n\n第三段\n含换行。\n"
    body_rev, summ, rev_ver = 7, "本章摘要：沈砚入坊市。", 4
    cts: dict[str, dict] = {}

    def enc(name: str, plaintext: str, a: bytes, n: int, prefix_nonce: bool = False) -> None:
        ct, nn = C.gcm_encrypt(dek, plaintext.encode(), a, nonce(n))
        cts[name] = {"plaintext": plaintext, "aad": a.decode(), "nonce": b(nn), "cipher": b(ct)}
        if prefix_nonce:
            cts[name]["summary_cipher"] = b(nn + ct)

    enc("chapter_body", body, C.aad_chapter_body(cid, bid, kv, body_rev), 10)
    enc("chapter_summary", summ, C.aad_chapter_summary(cid, kv), 11, True)
    enc("chapter_revision", body, C.aad("revision", cid, rev_ver, kv), 12)
    enc("event_summary", "事件摘要", C.aad_event_summary(evid, kv), 13)
    enc("state_note", "境界突破的说明", C.aad_state_note(eid, cid, kv), 14)
    enc("conversation", '[{"q":"沈砚是谁？"}]', C.aad("conversation", conv, uid, kv), 15)
    enc("task_payload", json.dumps({"question": "沈砚的师父是谁？", "scope": "book", "book_id": bid, "max_chapter": 12}, ensure_ascii=False),
        C.aad_task(9001, 0, kv), 16)
    enc("answer_chunk_1", "沈砚的师父是葛老[", C.aad_task(9001, 1, kv), 17)
    enc("answer_chunk_2", "ent-1]。", C.aad_task(9001, 2, kv), 18)
    enc("search_result", json.dumps([{"chapter_id": cid, "offset": 1500, "score": 0.8123}], separators=(",", ":")), C.aad_task(9002, 1, kv), 19)
    enc("suggestion", "警告说明文字", C.aad_suggestion(9003, 2, 5, kv), 20)
    k_index = C.k_index(dek)
    ct, nn = C.gcm_encrypt(k_index, b'{"shard":"data"}', C.aad("index", wid, 3), nonce(21))
    cts["index_shard"] = {"plaintext": '{"shard":"data"}', "aad": C.aad("index", wid, 3).decode(), "nonce": b(nn), "cipher": b(ct),
                          "key": "k_index"}

    out = {
        "_doc": "由 worker/scripts/gen_vectors.py 生成。二进制字段均为标准 base64；AAD 为 UTF-8 字符串（| 连接）。",
        "user": {"user_id": uid, "key_no": key_no, "passphrase": passphrase, "kdf_params": kdf, "kdf_salt": b(salt), "kek": b(kek),
                 "ecdh_pkcs8": b(keys.ecdh), "sign_pkcs8": b(keys.sign), "ecdh_pub": b(u_ecdh_pub), "sign_pub": b(u_sign_pub),
                 "fingerprint": C.fingerprint(u_ecdh_pub, u_sign_pub),
                 "private_aad": C.keypair_aad(uid, key_no).decode(), "private_nonce": b(pn), "private_cipher": b(pc),
                 "recovery_phrase": rec_phrase, "recovery_salt": b(rec_salt), "recovery_key": b(rec_key),
                 "recovery_aad": C.recovery_aad(uid, key_no).decode(), "recovery_nonce": b(rn), "recovery_cipher": b(rc)},
        "owner": {"user_id": owner_uid, "ecdh_pub": b(o_ecdh_pub), "sign_pub": b(o_sign_pub), "sign_pkcs8": b(C.private_pkcs8(o_sign)),
                  "fingerprint": C.fingerprint(o_ecdh_pub, o_sign_pub)},
        "world_key": {"world_id": wid, "key_version": kv, "recipient_user_id": uid, "recipient_key_no": key_no, "dek": b(dek),
                      "hkdf_salt": b(__import__("uuid").UUID(wid).bytes), "hkdf_info": f"novelgraph-wrap|{kv}",
                      "ephemeral_pub": b(wrap["ephemeral_pub"]), "wrapped_dek": b(wrap["wrapped_dek"]),
                      "signed_message": msg.decode(), "signature_p1363": b(wrap["signature"]),
                      "signature_der": b(C.p1363_to_der(wrap["signature"])), "wrapper_user_id": owner_uid},
        "ids": {"chapter_id": cid, "book_id": bid, "entity_id": eid, "event_id": evid, "conversation_id": conv, "body_rev": body_rev},
        "subkeys": {"k_hash": b(C.k_hash(dek)), "k_index": b(k_index)},
        "hash": {"text": body, "body_hash": C.body_hash(dek, body), "paragraphs": [p for _, _, p in C.split_paragraphs(body)],
                 "paragraph_hashes": C.paragraph_hashes(dek, body)},
        "ciphertexts": cts,
    }
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", "utf-8")
    print("wrote", OUT)


if __name__ == "__main__":
    main()
