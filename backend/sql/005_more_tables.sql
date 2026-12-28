CREATE TABLE system_setting (
  key        text PRIMARY KEY,
  value      jsonb NOT NULL,
  updated_by uuid REFERENCES app_user,
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE user_setting (
  user_id  uuid PRIMARY KEY REFERENCES app_user,
  profile  jsonb NOT NULL DEFAULT '{}',          -- 昵称、头像
  prefs    jsonb NOT NULL DEFAULT '{}',          -- 主题、字号、自动保存间隔……
  notify   jsonb NOT NULL DEFAULT '{}',
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE totp_backup_code (
  user_id   uuid NOT NULL REFERENCES app_user,
  code_hash text NOT NULL,
  used_at   timestamptz,
  PRIMARY KEY (user_id, code_hash)
);

CREATE TABLE invitation (
  id          uuid PRIMARY KEY,
  world_id    uuid NOT NULL REFERENCES world,
  role        text NOT NULL CHECK (role IN ('editor','viewer')),
  token_hash  text NOT NULL UNIQUE,
  created_by  uuid NOT NULL REFERENCES app_user,
  expires_at  timestamptz NOT NULL,
  used_by     uuid REFERENCES app_user,
  used_at     timestamptz,
  revoked_at  timestamptz
);

CREATE TABLE notification (
  id         bigserial PRIMARY KEY,
  user_id    uuid NOT NULL REFERENCES app_user,
  world_id   uuid REFERENCES world,
  kind       text NOT NULL,
  title      text NOT NULL,
  link       text,
  read_at    timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX notification_unread ON notification (user_id, created_at DESC) WHERE read_at IS NULL;

CREATE TABLE sync_batch (                      -- 7.7 章节同步的批次【G29】
  id         uuid PRIMARY KEY,
  world_id   uuid NOT NULL REFERENCES world,
  chapter_id uuid NOT NULL REFERENCES chapter,
  mode       text NOT NULL CHECK (mode IN ('auto','review')),
  n_changes  int NOT NULL,
  created_by uuid REFERENCES app_user,
  created_at timestamptz NOT NULL DEFAULT now(),
  undone_at  timestamptz
);
-- history.batch_id 已在 3.2 定义
CREATE INDEX history_batch ON history (batch_id) WHERE batch_id IS NOT NULL;
ALTER TABLE world ADD COLUMN settings jsonb NOT NULL DEFAULT '{}';   -- 含 sync：{mode, threshold, riskReview, kinds}
ALTER TABLE world ADD COLUMN archived_at timestamptz;

CREATE TABLE job (                              -- 导入、导出、备份任务【G20】
  id         uuid PRIMARY KEY,
  world_id   uuid REFERENCES world,
  kind       text NOT NULL CHECK (kind IN ('import','export','backup','restore','purge_world','delete_account')),   -- 【M3】清除世界、注销账号也走任务
  status     text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','done','failed','cancelled')),   -- 【J3】cancelled：撤回清除请求、移除成员时作废
  params     jsonb NOT NULL DEFAULT '{}',
  result_key text,                              -- 对象存储里的文件
  size_bytes bigint,
  error      text,
  created_by uuid REFERENCES app_user,
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz
);

-- RLS：带 world_id 的新表按 3.4 的方式套策略；用户级的表只允许看自己
ALTER TABLE notification ENABLE ROW LEVEL SECURITY;   -- 【N10】不 FORCE：给别人发通知只经定义者函数 notify()
CREATE POLICY n_self ON notification FOR ALL USING ((SELECT public.app_is_maint()) OR user_id = (SELECT public.app_uid()))
                                     WITH CHECK (user_id = (SELECT public.app_uid()));
ALTER TABLE user_setting ENABLE ROW LEVEL SECURITY; ALTER TABLE user_setting FORCE ROW LEVEL SECURITY;
CREATE POLICY us_self ON user_setting FOR ALL USING ((SELECT public.app_is_maint()) OR user_id = (SELECT public.app_uid()))
                                      WITH CHECK (user_id = (SELECT public.app_uid()));
ALTER TABLE invitation ENABLE ROW LEVEL SECURITY;   -- 【R7】不 FORCE：accept_invitation() 以属主身份读写
CREATE POLICY inv_owner ON invitation FOR ALL USING (world_id = ANY((SELECT public.app_user_worlds('owner'))::uuid[]))
                                      WITH CHECK (world_id = ANY((SELECT public.app_user_worlds('owner'))::uuid[])
                                                  AND created_by = (SELECT public.app_uid()));   -- 【M15】
-- sync_batch 等带 world_id 的新表由 17 节的 apply_rls() 统一生成策略
-- system_setting、totp_backup_code 只给 novel_auth 授权（见 17 节）
