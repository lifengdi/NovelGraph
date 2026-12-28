-- 【以超级用户或托管库主账号执行，只执行一次】角色与库级权限（R4 R6 R9）
CREATE ROLE novel_owner    NOLOGIN;                       -- 全部表、函数的属主
CREATE ROLE novel_maint    NOLOGIN;                       -- 维护身份：迁移、备份时可见全部行（不依赖 BYPASSRLS）
CREATE ROLE novel_migrator LOGIN IN ROLE novel_owner, novel_maint;   -- Alembic 用
CREATE ROLE novel_backup   LOGIN IN ROLE novel_maint;     -- pg_dump 用，只读
CREATE ROLE novel_cron     LOGIN IN ROLE novel_owner, novel_maint;   -- 【N20】定时任务：建分区、清理、清除世界
CREATE ROLE novel_app      LOGIN;                         -- 业务运行时（受 RLS 约束）
CREATE ROLE novel_auth     LOGIN;                         -- 鉴权模块专用连接池（账号、会话、私钥密文）
CREATE ROLE novel_ro       NOLOGIN;                       -- 规则执行的只读身份
GRANT novel_ro TO novel_app;
-- 【M6】迁移和定时任务登录后自动切到属主角色（session_user 不变，维护判断仍成立），建出的对象属主一致
ALTER ROLE novel_migrator SET role = novel_owner;
ALTER ROLE novel_cron     SET role = novel_owner;

GRANT USAGE, CREATE ON SCHEMA public TO novel_owner;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO novel_app, novel_auth, novel_backup, novel_ro;
DO $$ BEGIN
  EXECUTE format('REVOKE TEMPORARY ON DATABASE %I FROM PUBLIC', current_database());   -- R6：禁止临时表遮蔽
END $$;

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS btree_gist;                -- R19：排他约束需要
