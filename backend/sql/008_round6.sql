-- 【以 novel_owner 执行】第 6 轮复审整改（11_技术方案第六轮复审.md H1–H9）

-- ===== H1 H2：业务连接写 job 的边界 =====
-- 插入：created_at、status、结果列一律由数据库决定（不能回填申请时间绕过等待期）
-- 更新：只能把 queued 的任务改成 cancelled，其余列都不能动（result_key 只有维护身份能写）
CREATE OR REPLACE FUNCTION public.job_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  IF public.app_is_maint() OR current_user = 'novel_owner' THEN RETURN NEW; END IF;
  IF TG_OP = 'INSERT' THEN
    NEW.created_at := now(); NEW.status := 'queued';
    NEW.result_key := NULL; NEW.size_bytes := NULL; NEW.error := NULL; NEW.expires_at := NULL;
    RETURN NEW;
  END IF;
  IF (to_jsonb(NEW) - 'status') IS DISTINCT FROM (to_jsonb(OLD) - 'status')
     OR OLD.status <> 'queued' OR NEW.status <> 'cancelled' THEN
    RAISE EXCEPTION 'a business connection can only cancel a queued job' USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER job_guard ON job;
CREATE TRIGGER job_guard BEFORE INSERT OR UPDATE ON job FOR EACH ROW EXECUTE FUNCTION public.job_guard();

-- ===== H9：同一世界同时只能有一个排队中的清除请求 =====
CREATE UNIQUE INDEX job_one_purge ON job (world_id) WHERE kind = 'purge_world' AND status = 'queued';
CREATE UNIQUE INDEX job_one_delete ON job (created_by) WHERE kind = 'delete_account' AND status = 'queued';

-- ===== H4：定义者函数（属主 novel_owner）能处理任意成员的任务 =====
CREATE POLICY job_owner ON job FOR ALL TO novel_owner USING (true) WITH CHECK (true);

-- ===== H6：rotation_required 的覆盖面 =====
-- 待轮换且还没开始轮换时，事件摘要、状态说明、问答历史也不许写新密文（被移除者可能还留着旧 DEK）
CREATE OR REPLACE FUNCTION public.cipher_version_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE w record; r jsonb := to_jsonb(NEW); c text := TG_ARGV[0]; v text := TG_ARGV[1]; expect int;
BEGIN
  IF r->>c IS NULL THEN RETURN NEW; END IF;
  IF TG_OP = 'UPDATE' AND (to_jsonb(OLD)->>c) IS NOT DISTINCT FROM (r->>c) AND (to_jsonb(OLD)->>v) IS NOT DISTINCT FROM (r->>v) THEN RETURN NEW; END IF;
  SELECT key_version, rotation, rotation_required INTO w FROM public.world WHERE id = (r->>'world_id')::uuid;
  IF w.rotation_required AND w.rotation IS NULL THEN
    RAISE EXCEPTION 'a member was removed; start a key rotation before writing encrypted data' USING ERRCODE = '55006';
  END IF;
  expect := coalesce((w.rotation->>'to_version')::int, w.key_version);
  IF (r->>v)::int IS DISTINCT FROM expect THEN
    RAISE EXCEPTION '%.% must use key_version % (got %)', TG_TABLE_NAME, c, expect, r->>v USING ERRCODE = '40001';
  END IF;
  RETURN NEW;
END $$;

-- ===== H7：问答历史的密钥版本 =====
CREATE TRIGGER ab_cipher_guard BEFORE INSERT OR UPDATE ON ai_conversation
  FOR EACH ROW EXECUTE FUNCTION public.cipher_version_guard('cipher', 'key_version');

-- 待轮换时不许改加密开关
CREATE OR REPLACE FUNCTION public.world_key_fields_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  IF (NEW.key_version IS DISTINCT FROM OLD.key_version OR NEW.rotation IS DISTINCT FROM OLD.rotation)
     AND current_user <> 'novel_owner' AND NOT public.app_is_maint() THEN
    RAISE EXCEPTION 'key_version and rotation change only via rotation functions' USING ERRCODE = '42501';
  END IF;
  IF NEW.rotation_required IS DISTINCT FROM OLD.rotation_required AND current_user <> 'novel_owner' AND NOT public.app_is_maint() THEN
    RAISE EXCEPTION 'rotation_required changes only via functions' USING ERRCODE = '42501';   -- 【J5】
  END IF;
  IF NEW.encrypt_body IS DISTINCT FROM OLD.encrypt_body AND (OLD.rotation_required OR OLD.rotation IS NOT NULL) THEN
    RAISE EXCEPTION 'finish the key rotation before changing encryption' USING ERRCODE = '55006';   -- 【H6】
  END IF;
  IF NEW.encrypt_body IS DISTINCT FROM OLD.encrypt_body AND (EXISTS (
       SELECT 1 FROM public.chapter c WHERE c.world_id = NEW.id AND (c.body_cipher IS NOT NULL OR c.body_plain IS NOT NULL))
     OR EXISTS (SELECT 1 FROM public.chapter_revision r WHERE r.world_id = NEW.id)) THEN   -- 【J6】
    RAISE EXCEPTION 'encrypt_body can only change before any chapter body exists' USING ERRCODE = '55000';   -- 【K9】
  END IF;
  RETURN NEW;
END $$;

-- 移除成员：只对加密世界置"待轮换"；导出任务作废的条件写清括号【H4 H6】
CREATE OR REPLACE FUNCTION public.remove_member(p_world uuid, p_user uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  IF NOT p_world = ANY(public.app_user_worlds('owner')) THEN RAISE EXCEPTION 'owner only' USING ERRCODE = '42501'; END IF;
  IF NOT EXISTS (SELECT 1 FROM public.world_member WHERE world_id = p_world AND user_id = p_user) THEN
    RAISE EXCEPTION 'not a member' USING ERRCODE = '02000';
  END IF;
  DELETE FROM public.world_key WHERE world_id = p_world AND user_id = p_user;
  DELETE FROM public.world_member WHERE world_id = p_world AND user_id = p_user;
  DELETE FROM public.ai_conversation WHERE world_id = p_world AND user_id = p_user;
  UPDATE public.job SET status = 'cancelled', result_key = NULL
   WHERE world_id = p_world AND created_by = p_user AND (status IN ('queued', 'running') OR kind = 'export');
  UPDATE public.world SET rotation_required = true,
         rotation = CASE WHEN rotation IS NULL THEN NULL ELSE rotation || '{"tainted": true}' END
   WHERE id = p_world AND encrypt_body;
  PERFORM public._audit('member.remove', p_world::text || ':' || p_user::text);
END $$;

-- ===== H3：清除世界成功时把任务标 done；拒绝时标 failed。定时任务据此决定是否删对象存储 =====
CREATE OR REPLACE PROCEDURE public.purge_world(p_world uuid, p_job uuid DEFAULT NULL) LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE t text; j record;
BEGIN
  IF NOT public.app_is_maint() THEN RAISE EXCEPTION 'maintenance role only' USING ERRCODE = '42501'; END IF;
  SELECT * INTO j FROM public.job WHERE id = p_job FOR UPDATE;
  IF j IS NULL OR j.kind <> 'purge_world' OR j.world_id IS DISTINCT FROM p_world OR j.status <> 'queued'
     OR j.created_at > now() - interval '24 hours'
     OR NOT EXISTS (SELECT 1 FROM public.world_member m WHERE m.world_id = p_world AND m.user_id = j.created_by AND m.role = 'owner') THEN
    UPDATE public.job SET status = 'failed', error = 'purge not authorized at execution time' WHERE id = p_job;
    RETURN;
  END IF;
  PERFORM set_config('app.purging', 'on', true);
  DELETE FROM public.history WHERE world_id = p_world;
  UPDATE public.job SET world_id = NULL, status = 'done', params = params || jsonb_build_object('purged_world', p_world) WHERE id = p_job;
  FOREACH t IN ARRAY ARRAY['ai_suggestion','ai_task','ai_conversation','rule_violation','rule','schema_def','chapter_para_hash',
      'chapter_revision','sync_batch','entity_embedding','foreshadow_entity','foreshadow_step','foreshadow','event_role','entity_state',
      'appearance','map_feature','map_layer','relation','event','outline_arc','outline_volume','chapter','entity','book','world_key',
      'invitation','notification','job'] LOOP
    EXECUTE format('DELETE FROM public.%I WHERE world_id = $1', t) USING p_world;
  END LOOP;
  DELETE FROM public.world_member WHERE world_id = p_world;
  DELETE FROM public.world WHERE id = p_world;
  PERFORM public._audit('world.purge', p_world::text);
END $$;

-- ===== H8：注销也有 24 小时等待期；被拒绝时标 failed 而不是抛异常回滚（任务不会每分钟重试）=====
CREATE OR REPLACE PROCEDURE public.anonymize_user(p_user uuid, p_job uuid DEFAULT NULL) LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE j record; w uuid;
BEGIN
  IF NOT public.app_is_maint() THEN RAISE EXCEPTION 'maintenance role only' USING ERRCODE = '42501'; END IF;
  IF p_job IS NOT NULL THEN
    SELECT * INTO j FROM public.job WHERE id = p_job FOR UPDATE;
    IF j IS NULL OR j.kind <> 'delete_account' OR j.status <> 'queued' OR j.created_by IS DISTINCT FROM p_user OR j.params->>'user_id' IS DISTINCT FROM p_user::text   -- 【8.1】params 缺 user_id 时 NULL 比较不能放行
       OR j.created_at > now() - interval '24 hours' THEN
      UPDATE public.job SET status = 'failed', error = 'not authorized' WHERE id = p_job; RETURN;
    END IF;
  END IF;
  IF EXISTS (SELECT 1 FROM public.world_member m WHERE m.user_id = p_user AND m.role = 'owner'
               AND NOT EXISTS (SELECT 1 FROM public.world_member o WHERE o.world_id = m.world_id AND o.role = 'owner' AND o.user_id <> p_user)) THEN
    IF p_job IS NULL THEN RAISE EXCEPTION 'transfer or delete worlds you solely own first' USING ERRCODE = '23514'; END IF;
    UPDATE public.job SET status = 'failed', error = 'sole owner of a world' WHERE id = p_job;
    INSERT INTO public.notification (user_id, kind, title) VALUES (p_user, 'account_delete_failed', '注销失败：你还是某个世界唯一的所有者，请先转移或删除');
    RETURN;
  END IF;
  FOR w IN SELECT m.world_id FROM public.world_member m JOIN public.world x ON x.id = m.world_id
            WHERE m.user_id = p_user AND x.encrypt_body LOOP                         -- 【H6】只对加密世界
    UPDATE public.world SET rotation_required = true,
           rotation = CASE WHEN rotation IS NULL THEN NULL ELSE rotation || '{"tainted": true}' END WHERE id = w;
    INSERT INTO public.notification (user_id, world_id, kind, title)
    SELECT m.user_id, w, 'rotation_required', '有成员注销了账号，请轮换世界密钥' FROM public.world_member m WHERE m.world_id = w AND m.role = 'owner' AND m.user_id <> p_user;
  END LOOP;
  DELETE FROM public.world_key WHERE user_id = p_user;
  DELETE FROM public.world_member WHERE user_id = p_user;
  DELETE FROM public.user_session WHERE user_id = p_user;
  UPDATE public.ai_task SET worker_id = NULL WHERE worker_id IN (SELECT d.id FROM public.device_token d WHERE d.user_id = p_user);
  DELETE FROM public.device_token WHERE user_id = p_user;
  DELETE FROM public.totp_backup_code WHERE user_id = p_user;
  DELETE FROM public.user_keypair WHERE user_id = p_user;
  DELETE FROM public.notification WHERE user_id = p_user;
  DELETE FROM public.user_setting WHERE user_id = p_user;
  DELETE FROM public.ai_conversation WHERE user_id = p_user;
  UPDATE public.app_user SET username = 'deleted-' || replace(id::text, '-', ''), password_hash = '!', totp_secret = NULL,
         disabled = true WHERE id = p_user;
  IF p_job IS NOT NULL THEN UPDATE public.job SET status = 'done' WHERE id = p_job; END IF;
  PERFORM public._audit('user.anonymize', p_user::text);
END $$;

-- ===== H5：轮换、初始化由数据库自己写审计；管理员操作有专用的审计函数 =====
CREATE FUNCTION public.world_rotation_audit() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  IF OLD.rotation IS NULL AND NEW.rotation IS NOT NULL THEN
    PERFORM public._audit('rotation.begin', NEW.id::text || ':v' || (NEW.rotation->>'to_version'));
  ELSIF OLD.rotation IS NOT NULL AND NEW.rotation IS NULL AND NEW.key_version > OLD.key_version THEN
    PERFORM public._audit('rotation.finish', NEW.id::text || ':v' || NEW.key_version);
  ELSIF OLD.rotation IS NOT NULL AND NEW.rotation IS NULL THEN
    PERFORM public._audit('rotation.cancel', NEW.id::text);
  END IF;
  RETURN NULL;
END $$;
CREATE TRIGGER world_rotation_audit AFTER UPDATE OF rotation, key_version ON world
  FOR EACH ROW EXECUTE FUNCTION public.world_rotation_audit();

CREATE FUNCTION public.setup_audit() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  IF NEW.key = 'initialized' THEN PERFORM public._audit('setup.done', NULL); END IF;
  RETURN NULL;
END $$;
CREATE TRIGGER setup_audit AFTER INSERT ON system_setting FOR EACH ROW EXECUTE FUNCTION public.setup_audit();

-- 管理员操作：只授权鉴权连接，调用者必须是管理员；动作名自动加 admin. 前缀
CREATE FUNCTION public.admin_audit(p_action text, p_target text DEFAULT NULL, p_ip inet DEFAULT NULL) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM public.app_user u WHERE u.id = public.app_uid() AND u.is_admin AND NOT u.disabled) THEN
    RAISE EXCEPTION 'admin only' USING ERRCODE = '42501';
  END IF;
  PERFORM public._audit('admin.' || p_action, p_target, p_ip);
END $$;
REVOKE EXECUTE ON FUNCTION public.world_rotation_audit(), public.setup_audit(), public.admin_audit(text, text, inet) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.admin_audit(text, text, inet) TO novel_auth;
