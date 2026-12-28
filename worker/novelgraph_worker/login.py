"""login / refresh-keys：解私钥、验 world_key 签名、解出各版本 DEK 并存钥匙串。"""
from __future__ import annotations

import json
import logging

from . import crypto
from .client import ApiClient, ApiError
from .config import Config, save_config
from .keystore import Keystore

log = logging.getLogger("novelgraph.login")


class LoginError(Exception):
    pass


class OwnerKeyChanged(LoginError):
    pass


async def fetch_world_deks(api: ApiClient, ks: Keystore, world_id: str, user_id: str, key_no: int,
                           keys: crypto.PrivateKeys, accept_new_owner: bool = False) -> tuple[dict[int, bytes], list[str]]:
    rows = await api.world_keys(world_id)
    my_ecdh = crypto.load_private(keys.ecdh)
    deks: dict[int, bytes] = {}
    warns: list[str] = []
    for r in rows:
        v = r["key_version"]
        if not r.get("wrapper_is_owner"):
            warns.append(f"{world_id} v{v}: wrapper is not an owner, skipped")
            continue
        w_ecdh, w_sign = crypto.b64d(r["wrapper_ecdh_pub"]), crypto.b64d(r["wrapper_sign_pub"])
        fp = crypto.fingerprint(w_ecdh, w_sign)  # 自己重算，不信任服务端的列值（N8）
        if r.get("wrapper_fingerprint") and r["wrapper_fingerprint"] != fp:
            warns.append(f"{world_id} v{v}: wrapper fingerprint mismatch, skipped")
            continue
        known = ks.owner_fps().get(crypto.norm_uuid(world_id))
        if known and known != fp and not accept_new_owner:
            raise OwnerKeyChanged(f"world {world_id}: owner safety code changed ({crypto.format_fingerprint(known)} -> "
                                  f"{crypto.format_fingerprint(fp)}); verify with the owner, then rerun with --accept-new-owner")
        if r["recipient_key_no"] != key_no:
            warns.append(f"{world_id} v{v}: wrapped for key_no {r['recipient_key_no']}, mine is {key_no}, skipped")
            continue
        try:
            deks[v] = crypto.unwrap_dek(world_id, user_id, v, r["recipient_key_no"], crypto.b64d(r["ephemeral_pub"]),
                                        crypto.b64d(r["wrapped_dek"]), crypto.b64d(r["signature"]), w_sign, my_ecdh)
        except crypto.CryptoError as e:
            warns.append(f"{world_id} v{v}: {e}, skipped")
            continue
        ks.set_owner_fp(world_id, fp)
    return deks, warns


async def refresh_all(api: ApiClient, ks: Keystore, only_world: str | None = None, accept_new_owner: bool = False) -> tuple[dict, list[str]]:
    pk = ks.private_keys()
    if not pk:
        raise LoginError("not logged in")
    keys = crypto.PrivateKeys(crypto.b64d(pk["ecdh"]), crypto.b64d(pk["sign"]))
    me = await api.me()
    result, warns = {}, []
    for w in me.get("worlds", []):
        if only_world and crypto.norm_uuid(w["id"]) != crypto.norm_uuid(only_world):
            continue
        if not w.get("encrypt_body", True):
            continue
        try:
            deks, ws_ = await fetch_world_deks(api, ks, w["id"], pk["user_id"], pk["key_no"], keys, accept_new_owner)
        except ApiError as e:
            if e.status in (403, 404):
                warns.append(f"{w['id']}: no key granted yet")
                continue
            raise
        warns += ws_
        if deks:
            ks.put_world_deks(w["id"], deks)
            result[w["id"]] = sorted(deks)
    return result, warns


async def do_login(url: str, token: str, passphrase: str, ks: Keystore, cfg: Config, transport=None,
                   accept_new_owner: bool = False, save: bool = True) -> dict:
    api = ApiClient(url, token, transport=transport)
    try:
        me = await api.me()
        kp = await api.keypair()
        kdf = kp["kdf_params"]
        kdf = json.loads(kdf) if isinstance(kdf, str) else kdf
        try:
            keys = crypto.decrypt_private_keys(passphrase, me["user_id"], kp["key_no"], crypto.b64d(kp["private_cipher"]),
                                               crypto.b64d(kp["private_nonce"]), crypto.b64d(kp["kdf_salt"]), kdf)
        except crypto.CryptoError:
            raise LoginError("wrong encryption passphrase (or corrupted key)") from None
        crypto.check_keypair_matches(keys, crypto.b64d(kp["ecdh_pub"]), crypto.b64d(kp["sign_pub"]))
        ks.set_device_token(token)
        ks.set_private_keys(me["user_id"], kp["key_no"], keys)
        result, warns = await refresh_all(api, ks, accept_new_owner=accept_new_owner)
    finally:
        await api.aclose()
    cfg.server = url.rstrip("/")
    if save:
        save_config(cfg)
    return {"user": me.get("username"), "device_id": me.get("device_id"), "worlds": result, "warnings": warns,
            "fingerprint": crypto.format_fingerprint(crypto.fingerprint(crypto.b64d(kp["ecdh_pub"]), crypto.b64d(kp["sign_pub"])))}
