"""macOS 钥匙串（keyring，service=novelgraph-worker）：设备令牌、私钥（pkcs8）、各世界各版本 DEK、已记住的所有者安全码。"""
from __future__ import annotations

import json

import keyring

from . import crypto

SERVICE = "novelgraph-worker"


class Keystore:
    def __init__(self, backend=None):
        self._kr = backend or keyring

    def _get(self, name: str):
        v = self._kr.get_password(SERVICE, name)
        return json.loads(v) if v else None

    def _set(self, name: str, value) -> None:
        self._kr.set_password(SERVICE, name, json.dumps(value))

    def _del(self, name: str) -> None:
        try:
            self._kr.delete_password(SERVICE, name)
        except keyring.errors.PasswordDeleteError:
            pass

    # 设备令牌
    def device_token(self) -> str | None:
        return self._get("device_token")

    def set_device_token(self, t: str) -> None:
        self._set("device_token", t)

    # 私钥
    def private_keys(self) -> dict | None:
        """{"user_id", "key_no", "ecdh": b64 pkcs8, "sign": b64 pkcs8}"""
        return self._get("private_keys")

    def set_private_keys(self, user_id: str, key_no: int, keys: crypto.PrivateKeys) -> None:
        self._set("private_keys", {"user_id": user_id, "key_no": key_no,
                                   "ecdh": crypto.b64e(keys.ecdh), "sign": crypto.b64e(keys.sign)})

    # DEK：{world_id: {str(version): b64}}
    def deks(self) -> dict:
        return self._get("deks") or {}

    def set_deks(self, deks: dict) -> None:
        self._set("deks", deks)

    def dek(self, world_id: str, version: int) -> bytes | None:
        v = self.deks().get(crypto.norm_uuid(world_id), {}).get(str(version))
        return crypto.b64d(v) if v else None

    def put_world_deks(self, world_id: str, versions: dict[int, bytes]) -> None:
        d = self.deks()
        d[crypto.norm_uuid(world_id)] = {str(k): crypto.b64e(v) for k, v in versions.items()}
        self.set_deks(d)

    # 已记住的所有者安全码（N8）
    def owner_fps(self) -> dict:
        return self._get("owner_fps") or {}

    def set_owner_fp(self, world_id: str, fp: str) -> None:
        d = self.owner_fps()
        d[crypto.norm_uuid(world_id)] = fp
        self._set("owner_fps", d)

    def clear(self) -> None:
        for n in ("device_token", "private_keys", "deks", "owner_fps"):
            self._del(n)
