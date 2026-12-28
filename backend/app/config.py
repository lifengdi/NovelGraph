"""配置项（9.3 节）。全部从环境变量读取，前缀 NG_ 可省略。"""
from __future__ import annotations

import base64
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # 业务连接（novel_app）、鉴权连接（novel_auth）、网关直连（LISTEN 用，不经 PgBouncer）
    database_url: str = "postgresql+psycopg://novel_app:dev_app@127.0.0.1:55432/novelgraph"
    auth_database_url: str = "postgresql+psycopg://novel_auth:dev_auth@127.0.0.1:55432/novelgraph"
    database_url_direct: str = ""
    # 定时任务连接（novel_cron）：清除世界、注销账号、分区
    cron_database_url: str = "postgresql+psycopg://novel_cron:dev_cron@127.0.0.1:55432/novelgraph"

    # 多把主密钥 "id:base64key,id:base64key"，第一把用于加密，其余只解密【R35】
    server_master_keys: str = "1:" + base64.b64encode(b"\x00" * 32).decode()

    session_ttl_hours: int = 12
    session_idle_minutes: int = 30
    cookie_secure: bool = False
    worker_lease_seconds: int = 60
    graph_max_depth: int = 3
    graph_max_nodes: int = 2000

    object_store_dir: str = "./data/objects"   # 一期默认本地目录；生产换 S3 兼容存储
    setup_token_file: str = "./data/setup-token"
    export_rate_per_hour: int = 10
    ask_rate_per_minute: int = 10
    global_rate_per_minute: int = 300
    trusted_proxies: str = "127.0.0.1"

    gateway_url: str = "http://127.0.0.1:8001"   # App 调网关（问答转发）

    # 运维（ops.cron / ops.backup / /metrics）
    backup_database_url: str = "postgresql://novel_backup:dev_backup@127.0.0.1:55432/novelgraph"
    backup_age_recipient: str = ""               # age 公钥；填了就加密备份
    metrics_token: str = ""                      # 非空时 /metrics 接受 Authorization: Bearer <token>

    # 恢复任务（ops.cron）：超级用户连接串（在同实例新建目标库）、age 私钥文件（备份加密时必需）。未配置时恢复任务标 failed
    restore_superuser_url: str = ""
    age_identity_file: str = ""

    @property
    def master_keys(self) -> list[tuple[int, bytes]]:
        out = []
        for part in self.server_master_keys.split(","):
            kid, key = part.strip().split(":", 1)
            raw = base64.b64decode(key)
            if len(raw) != 32:
                raise ValueError("SERVER_MASTER_KEYS 每把必须是 32 字节")
            out.append((int(kid), raw))
        return out


@lru_cache
def get_settings() -> Settings:
    return Settings()
