
-- ========== 用户与权限 ==========
CREATE TABLE app_user (
  id            uuid PRIMARY KEY,
  username      text NOT NULL UNIQUE,
  password_hash text NOT NULL,                 -- Argon2id
  totp_secret   bytea,                         -- 用服务端主密钥加密
  totp_key_id   smallint,                      -- 【R35】加密 totp_secret 用的主密钥编号，支持主密钥轮换
  is_admin      boolean NOT NULL DEFAULT false,
  disabled      boolean NOT NULL DEFAULT false,
  created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE device_token (                    -- 给 Worker 用
  id         uuid PRIMARY KEY,
  user_id    uuid NOT NULL REFERENCES app_user,
  name       text NOT NULL,
  token_hash text NOT NULL UNIQUE,             -- SHA-256，明文只显示一次
  scopes     text[] NOT NULL,                  -- tasks, chapters:read, suggestions:write
  config     jsonb NOT NULL DEFAULT '{}',      -- 【R33】本机模型与资源：chat_model、num_ctx、keep_alive、max_loaded、night_window
  last_seen  timestamptz,
  revoked_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE user_session (                    -- 【T8】
  token_hash  text PRIMARY KEY,                -- SHA-256(会话令牌)
  user_id     uuid NOT NULL REFERENCES app_user,
  csrf_token  text NOT NULL,                   -- 同步令牌模式（服务端保存，表单与请求头回传比对）【R36】
  stage       text NOT NULL DEFAULT 'password' CHECK (stage IN ('password','full')),   -- 【R36】过了密码、还没过两步验证 = password
  mfa_at      timestamptz,
  last_seen_at timestamptz NOT NULL DEFAULT now(),   -- 空闲 30 分钟失效
  expires_at  timestamptz NOT NULL,
  ip          inet,
  user_agent  text,
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON user_session (user_id);

CREATE TABLE login_attempt (                   -- 【T8】多进程共享的限流计数
  key        text NOT NULL,                    -- 'ip:1.2.3.4' 或 'user:alice'
  at         timestamptz NOT NULL DEFAULT now(),
  success    boolean NOT NULL
);
CREATE INDEX ON login_attempt (key, at);

CREATE TABLE world (
  id             uuid PRIMARY KEY,
  name           text NOT NULL,
  encrypt_body   boolean NOT NULL DEFAULT true,
  dict_rev       int NOT NULL DEFAULT 0,       -- 【T9】分词词典版本
  key_version    int NOT NULL DEFAULT 1,       -- 当前 DEK 版本
  rotation       jsonb,                        -- 【T7】轮换进度；不为空时章节只读
  rotation_required boolean NOT NULL DEFAULT false, -- 【J5】移除成员或成员注销后置真：完成轮换前禁止写正文、禁止关闭加密
  calendar       jsonb NOT NULL DEFAULT '{}',  -- 世界历的定义，例如 {"name":"修真历","epoch":"主角入宗"}
  version        int NOT NULL DEFAULT 1,
  created_at     timestamptz NOT NULL DEFAULT now(),
  updated_at     timestamptz NOT NULL DEFAULT now(),
  deleted_at     timestamptz
);

CREATE TABLE world_member (
  world_id uuid NOT NULL REFERENCES world,
  user_id  uuid NOT NULL REFERENCES app_user,
  role     text NOT NULL CHECK (role IN ('owner','editor','viewer')),
  PRIMARY KEY (world_id, user_id)
);

-- 【R1】公钥与私钥密文拆成两张表：公钥同世界成员要读；私钥密文只有本人经鉴权连接读写
CREATE TABLE user_public_key (                 -- 只增不改（17 节有禁止 UPDATE 的触发器）【R2】
  user_id     uuid NOT NULL REFERENCES app_user,
  key_no      int NOT NULL,                    -- 换密钥对时 +1，旧公钥保留用于验旧签名
  ecdh_pub    bytea NOT NULL,                  -- ECDH P-256，用来接收世界密钥
  sign_pub    bytea NOT NULL,                  -- ECDSA P-256，用来给世界密钥包裹签名
  fingerprint text NOT NULL,                   -- SHA-256(ecdh_pub || sign_pub) 的前 20 字节，按 4 位一组显示为"安全码"
  created_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, key_no)
);

CREATE TABLE user_keypair (                    -- 只给 novel_auth 授权【R1】
  user_id         uuid NOT NULL REFERENCES app_user,
  key_no          int NOT NULL,
  private_cipher  bytea NOT NULL,              -- AES-GCM(KEK, ecdh 私钥 || sign 私钥)
  private_nonce   bytea NOT NULL,
  kdf_salt        bytea NOT NULL,
  kdf_params      jsonb NOT NULL,              -- {"alg":"argon2id","m":65536,"t":3,"p":1}
  recovery_cipher bytea NOT NULL,              -- AES-GCM(恢复码派生密钥, 同一份私钥)【R22】
  recovery_nonce  bytea NOT NULL,
  recovery_salt   bytea NOT NULL,
  recovery_kdf    jsonb NOT NULL,
  PRIMARY KEY (user_id, key_no)
);

CREATE TABLE world_key (                       -- 每个成员一份包裹后的 DEK
  world_id      uuid NOT NULL REFERENCES world,
  user_id       uuid NOT NULL REFERENCES app_user,
  key_version   int NOT NULL DEFAULT 1,
  recipient_key_no int NOT NULL,               -- 用的是接收者第几号公钥
  ephemeral_pub bytea NOT NULL,                -- 包裹时生成的临时公钥
  wrapped_dek   bytea NOT NULL,                -- AES-KW(HKDF(ECDH(临时私钥, 成员公钥)), DEK)
  wrapped_by    uuid NOT NULL REFERENCES app_user,   -- 包裹者（必须是 owner）【R22】
  wrapper_key_no int NOT NULL,
  wrapper_fingerprint text NOT NULL,           -- 【N8】包裹者的安全码，纳入签名；新成员与所有者带外核对
  signature     bytea NOT NULL,                -- 包裹者用 sign 私钥对 (world_id,user_id,key_version,recipient_key_no,ephemeral_pub,wrapped_dek,wrapper_key_no,wrapper_fingerprint) 的 ECDSA 签名
  PRIMARY KEY (world_id, user_id, key_version)
);

-- ========== Schema ==========
CREATE TABLE schema_def (
  id         uuid PRIMARY KEY,
  world_id   uuid REFERENCES world,            -- 为空表示全局层
  type_name  text NOT NULL,
  parent     text,                             -- 类型继承
  body       jsonb NOT NULL,                   -- 由 YAML 转成的定义
  rev        int NOT NULL,                     -- Schema 自身的版本
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE NULLS NOT DISTINCT (world_id, type_name, rev)      -- 【M15】全局层（world_id 为空）同名类型也不能重复
);

-- ========== 书与章节 ==========
CREATE TABLE book (
  id         uuid PRIMARY KEY,
  world_id   uuid NOT NULL REFERENCES world,
  name       text NOT NULL,
  seq        int NOT NULL DEFAULT 0,
  summary    text,
  version    int NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  deleted_at timestamptz
);

CREATE TABLE chapter (
  id           uuid PRIMARY KEY,
  world_id     uuid NOT NULL REFERENCES world,
  book_id      uuid NOT NULL REFERENCES book,
  volume       int,
  no           int NOT NULL,
  title        text,
  outline      text,                           -- C 级：作者写的大纲
  body_cipher  bytea,                          -- S 级：AES-GCM 密文（encrypt_body=false 时为空）
  body_plain   text,                           -- encrypt_body=false 时才使用
  body_nonce   bytea,
  key_version  int,
  summary_cipher bytea,                        -- S 级：AI 摘要
  body_hash    text,                           -- 【T4】HMAC-SHA256(K_hash, 明文)，K_hash = HKDF(DEK, "body-hash")
  body_rev     int NOT NULL DEFAULT 0,         -- 【N1】正文修订号：只由客户端在正文变化时 +1，参与 AAD
  word_count   int NOT NULL DEFAULT 0,
  world_year   int,
  search_tsv   tsvector,                       -- 只对 title + outline（加密关闭时含正文）
  version      int NOT NULL DEFAULT 1,
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now(),
  deleted_at   timestamptz,
  CHECK (body_cipher IS NULL OR body_plain IS NULL)
);
CREATE UNIQUE INDEX chapter_book_no ON chapter (book_id, no) WHERE deleted_at IS NULL;

-- ========== 实体 ==========
CREATE TABLE entity (
  id         uuid PRIMARY KEY,
  world_id   uuid NOT NULL REFERENCES world,
  type       text NOT NULL,
  name       text NOT NULL,                    -- 不设唯一（审查项 A1）
  aliases    text[] NOT NULL DEFAULT '{}',
  summary    text,
  attrs      jsonb NOT NULL DEFAULT '{}',      -- 只放标量（审查项 A5）
  tags       text[] NOT NULL DEFAULT '{}',
  search_tsv tsvector,                         -- 应用层 jieba 分词（审查项 B1）
  version    int NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  deleted_at timestamptz
);

CREATE TABLE entity_embedding (                -- 审查项 A7
  entity_id  uuid NOT NULL REFERENCES entity,
  world_id   uuid NOT NULL REFERENCES world,
  model      text NOT NULL CHECK (model = 'bge-m3'),   -- 【R17】一期只支持一个向量模型（1024 维）
  src_hash   text NOT NULL,                    -- 生成向量时的文本哈希
  embedding  vector(1024) NOT NULL,
  PRIMARY KEY (entity_id, model)
);

CREATE TABLE appearance (                      -- 实体在哪本书哪几章出场
  world_id  uuid NOT NULL REFERENCES world,
  entity_id uuid NOT NULL REFERENCES entity,
  book_id   uuid NOT NULL REFERENCES book,
  chapters  int4range NOT NULL,
  role_note text,                              -- 在这本书里的身份
  deleted_at timestamptz,                      -- 【N9】撤销同步批次用软删除
  PRIMARY KEY (entity_id, book_id, chapters)
);
-- 【T12】写入时应用层合并重叠或相邻的区间，保证同一实体在同一本书里的区间互不重叠

-- ========== 关系 ==========
CREATE TABLE relation (
  id         uuid PRIMARY KEY,
  world_id   uuid NOT NULL REFERENCES world,
  book_id    uuid REFERENCES book,
  src        uuid NOT NULL REFERENCES entity,
  dst        uuid NOT NULL REFERENCES entity,
  type       text NOT NULL,
  chapters   int4range,                        -- 书内关系
  years      int4range,                        -- 全局关系
  attrs      jsonb NOT NULL DEFAULT '{}',
  version    int NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  deleted_at timestamptz,
  CHECK (src <> dst),
  CHECK (chapters IS NULL OR book_id IS NOT NULL),            -- 审查项 A2
  CHECK (NOT (chapters IS NOT NULL AND years IS NOT NULL)),   -- 审查项 A3
  CHECK (book_id IS NULL OR years IS NULL)                    -- 【R18】书内关系只用章节区间；chapters 为空 = 全书有效
);

-- ========== 剧情 ==========
CREATE TABLE event (
  id          uuid PRIMARY KEY,
  world_id    uuid NOT NULL REFERENCES world,
  chapter_id  uuid NOT NULL REFERENCES chapter,
  title       text NOT NULL,
  summary     text,                            -- 作者手写的摘要（C 级）
  summary_cipher bytea,                        -- 【R21】AI 从正文派生的摘要（S 级，加密）
  summary_nonce  bytea,
  summary_key_version int,                     -- 【K5】参与密钥轮换
  location_id uuid REFERENCES entity,
  seq         int NOT NULL DEFAULT 0,          -- 同一章内的先后
  version     int NOT NULL DEFAULT 1,
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now(),
  deleted_at  timestamptz
);

CREATE TABLE event_role (
  world_id  uuid NOT NULL REFERENCES world,
  event_id  uuid NOT NULL REFERENCES event,
  entity_id uuid NOT NULL REFERENCES entity,
  role      text NOT NULL,
  deleted_at timestamptz,                      -- 【N9】
  PRIMARY KEY (event_id, entity_id, role)
);

CREATE TABLE entity_state (                    -- 审查项 A4：挂在章节上
  world_id   uuid NOT NULL REFERENCES world,
  entity_id  uuid NOT NULL REFERENCES entity,
  chapter_id uuid NOT NULL REFERENCES chapter,
  attrs      jsonb NOT NULL,                   -- {"境界":"筑基初期","存活":true,"年龄":21}
  note       text,
  note_cipher bytea,                           -- 【R21】AI 写入的说明（引用了正文）加密存放
  note_nonce  bytea,
  note_key_version int,                        -- 【K5】参与密钥轮换
  deleted_at  timestamptz,                     -- 【N9】撤销时软删除；同一章再写状态用 ON CONFLICT … DO UPDATE SET deleted_at = NULL
  PRIMARY KEY (entity_id, chapter_id)
);

CREATE TABLE foreshadow (
  id         uuid PRIMARY KEY,
  world_id   uuid NOT NULL REFERENCES world,
  title      text NOT NULL,
  plant_event  uuid REFERENCES event,
  payoff_event uuid REFERENCES event,
  due_chapter  int,                            -- 计划回收章
  status     text NOT NULL DEFAULT 'open' CHECK (status IN ('open','paid','dropped')),
  version    int NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  deleted_at timestamptz
);

-- ========== 地图 ==========
CREATE TABLE map_layer (
  id        uuid PRIMARY KEY,
  world_id  uuid NOT NULL REFERENCES world,
  name      text NOT NULL,
  image_key text NOT NULL,                     -- 对象存储里的切片目录
  width     int NOT NULL,
  height    int NOT NULL,
  parent_id uuid REFERENCES map_layer,         -- 人界 → 南境 → 楚国
  version   int NOT NULL DEFAULT 1,
  deleted_at timestamptz
);

CREATE TABLE map_feature (
  id        uuid PRIMARY KEY,
  world_id  uuid NOT NULL REFERENCES world,
  layer_id  uuid NOT NULL REFERENCES map_layer,
  entity_id uuid REFERENCES entity,            -- 绑定地点实体，或者是路线的主人
  kind      text NOT NULL CHECK (kind IN ('point','polyline','polygon')),
  coords    jsonb NOT NULL,                    -- 像素坐标 [[x,y],...]
  chapters  int4range,                         -- 路线对应的章节
  book_id   uuid REFERENCES book,
  style     jsonb NOT NULL DEFAULT '{}',
  version   int NOT NULL DEFAULT 1,
  deleted_at timestamptz
);

-- ========== 规则 ==========
CREATE TABLE rule (
  id         uuid PRIMARY KEY,
  world_id   uuid REFERENCES world,            -- 为空表示全局规则
  template   text NOT NULL,                    -- 内置模板名（审查项 D5）
  params     jsonb NOT NULL DEFAULT '{}',
  severity   text NOT NULL CHECK (severity IN ('error','warn','info')),
  enabled    boolean NOT NULL DEFAULT true,
  note       text
);

CREATE TABLE rule_violation (
  id          bigserial PRIMARY KEY,
  world_id    uuid NOT NULL REFERENCES world,
  rule_id     uuid NOT NULL REFERENCES rule,
  subject_ids uuid[] NOT NULL,
  message     text NOT NULL,
  status      text NOT NULL DEFAULT 'open' CHECK (status IN ('open','ignored','fixed')),
  found_at    timestamptz NOT NULL DEFAULT now()
);

-- ========== AI ==========
CREATE TABLE ai_task (                         -- 审查项 C2
  id           bigserial PRIMARY KEY,
  world_id     uuid NOT NULL REFERENCES world,
  kind         text NOT NULL,
  payload      jsonb NOT NULL,                 -- 只放 ID，不放正文
  priority     int NOT NULL DEFAULT 5,         -- 交互式问答 = 1，批量抽取 = 9
  status       text NOT NULL DEFAULT 'queued'
               CHECK (status IN ('queued','running','done','failed','dead','cancelled')),
  attempts     int NOT NULL DEFAULT 0,
  max_attempts int NOT NULL DEFAULT 3,
  lease_until  timestamptz,
  worker_id    uuid REFERENCES device_token,
  dedup_key    text,                           -- 例如 extract:{chapter_id}:{body_hash}
  error        text,
  created_by   uuid REFERENCES app_user,
  created_at   timestamptz NOT NULL DEFAULT now(),
  finished_at  timestamptz
);
CREATE UNIQUE INDEX ai_task_dedup ON ai_task (dedup_key)
  WHERE status IN ('queued','running');

CREATE TABLE ai_suggestion (
  id            bigserial PRIMARY KEY,
  world_id      uuid NOT NULL REFERENCES world,
  task_id       bigint NOT NULL REFERENCES ai_task,
  attempt       int NOT NULL,                  -- 【T13】
  seq           int NOT NULL,                  -- 【T13】同一次执行内的序号
  kind          text NOT NULL,                 -- new_entity / new_relation / set_attr / merge / summary / warning
  target        jsonb NOT NULL,                -- 要做的变更
  base_versions jsonb NOT NULL DEFAULT '{}',   -- {"entity:<id>": 3}（审查项 C4）
  evidence      jsonb NOT NULL DEFAULT '{}',   -- 章节号、句子位置（不含原文）
  confidence    real,
  status        text NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending','accepted','rejected','stale')),
  decided_by    uuid REFERENCES app_user,
  decided_at    timestamptz,
  UNIQUE (task_id, attempt, seq)               -- 【T13】重复回报不会产生重复建议
);
-- warning 类建议的说明文字由正文派生，存成 Worker 加密后的密文（target.cipher）【T3】

CREATE TABLE ai_conversation (                 -- 问答历史，只存密文【T3】
  id          uuid PRIMARY KEY,
  world_id    uuid NOT NULL REFERENCES world,
  user_id     uuid NOT NULL REFERENCES app_user,
  cipher      bytea NOT NULL,
  nonce       bytea NOT NULL,
  key_version int NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE chapter_revision (                -- 正文历史版本，只存密文【T6】
  world_id    uuid NOT NULL REFERENCES world,
  chapter_id  uuid NOT NULL REFERENCES chapter,
  version     int NOT NULL,
  body_cipher bytea,                           -- 加密世界
  body_nonce  bytea,
  body_plain  text,                            -- 【N17】关闭加密的世界也留正文历史
  key_version int,
  created_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (chapter_id, version),
  CHECK ((body_cipher IS NOT NULL AND body_nonce IS NOT NULL AND key_version IS NOT NULL AND body_plain IS NULL)
      OR (body_cipher IS NULL AND body_plain IS NOT NULL))
);

-- ========== 历史与审计 ==========
CREATE TABLE history (
  id       bigserial,
  world_id uuid NOT NULL,
  tbl      text NOT NULL,
  row_id   text NOT NULL,                      -- 【R3】主键值，多列主键用 | 连接
  batch_id uuid,                               -- 章节同步批次（7.7）
  op       text NOT NULL,                      -- I/U/D
  before   jsonb,
  after    jsonb,                              -- 密文字段只记哈希
  actor    uuid,
  at       timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id, at)
) PARTITION BY RANGE (at);                     -- 按月分区，便于清理

CREATE TABLE audit_log (
  id      bigserial PRIMARY KEY,
  actor   uuid,
  action  text NOT NULL,                       -- login / export / key_rotate / member_add ...
  target  text,
  ip      inet,
  at      timestamptz NOT NULL DEFAULT now()
);
