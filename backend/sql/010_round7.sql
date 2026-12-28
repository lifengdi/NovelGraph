-- 【以 novel_owner 执行】第 7 轮复审整改（12_技术方案第七轮复审.md G1–G10 的数据库部分）

-- ===== G1：取消轮换时清理用新版本写的问答历史（否则重新轮换到同一版本号后成了无法解密的脏数据）=====
CREATE OR REPLACE FUNCTION public.cancel_rotation(p_world uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE tv int := (SELECT (rotation->>'to_version')::int FROM public.world WHERE id = p_world);
BEGIN
  IF NOT p_world = ANY(public.app_user_worlds('owner')) THEN RAISE EXCEPTION 'owner only' USING ERRCODE = '42501'; END IF;
  IF tv IS NULL THEN RAISE EXCEPTION 'no rotation in progress' USING ERRCODE = '55000'; END IF;
  IF EXISTS (SELECT 1 FROM public.chapter WHERE world_id = p_world AND key_version = tv)
     OR EXISTS (SELECT 1 FROM public.chapter_revision WHERE world_id = p_world AND key_version = tv)
     OR EXISTS (SELECT 1 FROM public.event WHERE world_id = p_world AND summary_key_version = tv)
     OR EXISTS (SELECT 1 FROM public.entity_state WHERE world_id = p_world AND note_key_version = tv) THEN
    RAISE EXCEPTION 'data already re-encrypted; finish the rotation instead' USING ERRCODE = '55000';
  END IF;
  UPDATE public.world SET rotation = NULL WHERE id = p_world;
  DELETE FROM public.ai_conversation WHERE world_id = p_world AND key_version = tv;   -- 【G1】
  DELETE FROM public.world_key WHERE world_id = p_world AND key_version = tv;
END $$;

-- ===== G2：job.created_at 用 clock_timestamp()（now() 是事务开始时间，挂起的事务可以回填更早的申请时间）=====
CREATE OR REPLACE FUNCTION public.job_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  IF public.app_is_maint() OR current_user = 'novel_owner' THEN RETURN NEW; END IF;
  IF TG_OP = 'INSERT' THEN
    NEW.created_at := clock_timestamp(); NEW.status := 'queued';
    NEW.result_key := NULL; NEW.size_bytes := NULL; NEW.error := NULL; NEW.expires_at := NULL;
    RETURN NEW;
  END IF;
  IF (to_jsonb(NEW) - 'status') IS DISTINCT FROM (to_jsonb(OLD) - 'status')
     OR OLD.status <> 'queued' OR NEW.status <> 'cancelled' THEN
    RAISE EXCEPTION 'a business connection can only cancel a queued job' USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END $$;

-- ===== G3：有排队中的清除请求时，不许移除或降级该世界的 owner（先取消清除请求）=====
-- 维护身份（清除世界、注销账号的定时任务）不受限
CREATE FUNCTION public.purge_owner_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  IF public.app_is_maint() THEN RETURN coalesce(NEW, OLD); END IF;
  IF OLD.role = 'owner' AND (TG_OP = 'DELETE' OR NEW.role <> 'owner')
     AND EXISTS (SELECT 1 FROM public.job j WHERE j.world_id = OLD.world_id AND j.kind = 'purge_world' AND j.status = 'queued') THEN
    RAISE EXCEPTION 'cancel the pending purge request before removing or demoting an owner' USING ERRCODE = '55006';
  END IF;
  RETURN coalesce(NEW, OLD);
END $$;
CREATE TRIGGER purge_owner_guard BEFORE UPDATE OR DELETE ON world_member FOR EACH ROW EXECUTE FUNCTION public.purge_owner_guard();

-- 移除成员：通知被移除者【G3】；撤销他在该世界创建的未用邀请【G4】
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
  UPDATE public.invitation SET revoked_at = now()
   WHERE world_id = p_world AND created_by = p_user AND used_at IS NULL AND revoked_at IS NULL;
  UPDATE public.world SET rotation_required = true,
         rotation = CASE WHEN rotation IS NULL THEN NULL ELSE rotation || '{"tainted": true}' END
   WHERE id = p_world AND encrypt_body;
  INSERT INTO public.notification (user_id, world_id, kind, title)
  SELECT p_user, NULL, 'member_removed', '你已被移出世界「' || left(w.name, 60) || '」' FROM public.world w WHERE w.id = p_world;
  PERFORM public._audit('member.remove', p_world::text || ':' || p_user::text);
END $$;

-- ===== G4：邀请的创建者必须仍是该世界的 owner =====
CREATE OR REPLACE FUNCTION public.accept_invitation(p_token_hash text) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE inv record; me uuid := public.app_uid();
BEGIN
  IF EXISTS (SELECT 1 FROM public.invitation i JOIN public.world_member m ON m.world_id = i.world_id AND m.user_id = me
             WHERE i.token_hash = p_token_hash) THEN
    RAISE EXCEPTION 'already a member of this world' USING ERRCODE = '23505';
  END IF;
  UPDATE public.invitation i SET used_by = me, used_at = now()
   WHERE i.token_hash = p_token_hash AND i.used_at IS NULL AND i.revoked_at IS NULL AND i.expires_at > now()
     AND EXISTS (SELECT 1 FROM public.world_member o WHERE o.world_id = i.world_id AND o.user_id = i.created_by AND o.role = 'owner')
   RETURNING i.world_id, i.role INTO inv;
  IF inv IS NULL THEN RAISE EXCEPTION 'invitation invalid, used, revoked or expired' USING ERRCODE = '28000'; END IF;
  INSERT INTO public.world_member (world_id, user_id, role) VALUES (inv.world_id, me, inv.role)
    ON CONFLICT (world_id, user_id) DO NOTHING;
  RETURN inv.world_id;
END $$;

CREATE OR REPLACE FUNCTION public.invitation_valid(p_token_hash text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT EXISTS (SELECT 1 FROM public.invitation i
                  WHERE i.token_hash = p_token_hash AND i.used_at IS NULL AND i.revoked_at IS NULL AND i.expires_at > now()
                    AND EXISTS (SELECT 1 FROM public.world_member o WHERE o.world_id = i.world_id AND o.user_id = i.created_by AND o.role = 'owner'))
$$;

-- ===== G6：清除世界的失败分支只处理排队中的清除任务；成功时记下"对象存储待清理"，定时任务补删 =====
CREATE OR REPLACE PROCEDURE public.purge_world(p_world uuid, p_job uuid DEFAULT NULL) LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE t text; j record;
BEGIN
  IF NOT public.app_is_maint() THEN RAISE EXCEPTION 'maintenance role only' USING ERRCODE = '42501'; END IF;
  SELECT * INTO j FROM public.job WHERE id = p_job FOR UPDATE;
  IF j IS NULL OR j.kind <> 'purge_world' OR j.world_id IS DISTINCT FROM p_world OR j.status <> 'queued'
     OR j.created_at > now() - interval '24 hours'
     OR NOT EXISTS (SELECT 1 FROM public.world_member m WHERE m.world_id = p_world AND m.user_id = j.created_by AND m.role = 'owner') THEN
    UPDATE public.job SET status = 'failed', error = 'purge not authorized at execution time'
     WHERE id = p_job AND kind = 'purge_world' AND status = 'queued';                       -- 【G6】
    RETURN;
  END IF;
  PERFORM set_config('app.purging', 'on', true);
  DELETE FROM public.history WHERE world_id = p_world;
  UPDATE public.job SET world_id = NULL, status = 'done',
         params = params || jsonb_build_object('purged_world', p_world, 'storage_pending', true) WHERE id = p_job;   -- 【G6】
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

-- ===== G8：最后一个未停用的管理员不能被停用、取消管理员或注销 =====
CREATE FUNCTION public.last_admin_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  IF OLD.is_admin AND NOT OLD.disabled AND (NEW.disabled OR NOT NEW.is_admin) THEN
    PERFORM pg_advisory_xact_lock(hashtext('novelgraph.admin'));
    IF NOT EXISTS (SELECT 1 FROM public.app_user u WHERE u.is_admin AND NOT u.disabled AND u.id <> OLD.id) THEN
      RAISE EXCEPTION 'the last active administrator cannot be disabled or demoted' USING ERRCODE = '23514';
    END IF;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER last_admin_guard BEFORE UPDATE OF is_admin, disabled ON app_user FOR EACH ROW EXECUTE FUNCTION public.last_admin_guard();

-- 注销：失败分支加状态守卫【G6】；撤销该用户创建的未用邀请【G4】；最后一个管理员标 failed【G8】
CREATE OR REPLACE PROCEDURE public.anonymize_user(p_user uuid, p_job uuid DEFAULT NULL) LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE j record; w uuid;
BEGIN
  IF NOT public.app_is_maint() THEN RAISE EXCEPTION 'maintenance role only' USING ERRCODE = '42501'; END IF;
  IF p_job IS NOT NULL THEN
    SELECT * INTO j FROM public.job WHERE id = p_job FOR UPDATE;
    IF j IS NULL OR j.kind <> 'delete_account' OR j.status <> 'queued' OR j.created_by IS DISTINCT FROM p_user OR j.params->>'user_id' IS DISTINCT FROM p_user::text
       OR j.created_at > now() - interval '24 hours' THEN
      UPDATE public.job SET status = 'failed', error = 'not authorized' WHERE id = p_job AND kind = 'delete_account' AND status = 'queued'; RETURN;   -- 【G6】
    END IF;
  END IF;
  IF EXISTS (SELECT 1 FROM public.world_member m WHERE m.user_id = p_user AND m.role = 'owner'
               AND NOT EXISTS (SELECT 1 FROM public.world_member o WHERE o.world_id = m.world_id AND o.role = 'owner' AND o.user_id <> p_user)) THEN
    IF p_job IS NULL THEN RAISE EXCEPTION 'transfer or delete worlds you solely own first' USING ERRCODE = '23514'; END IF;
    UPDATE public.job SET status = 'failed', error = 'sole owner of a world' WHERE id = p_job AND status = 'queued';
    INSERT INTO public.notification (user_id, kind, title) VALUES (p_user, 'account_delete_failed', '注销失败：你还是某个世界唯一的所有者，请先转移或删除');
    RETURN;
  END IF;
  PERFORM pg_advisory_xact_lock(hashtext('novelgraph.admin'));
  IF EXISTS (SELECT 1 FROM public.app_user u WHERE u.id = p_user AND u.is_admin AND NOT u.disabled)
     AND NOT EXISTS (SELECT 1 FROM public.app_user u WHERE u.is_admin AND NOT u.disabled AND u.id <> p_user) THEN   -- 【G8】
    IF p_job IS NULL THEN RAISE EXCEPTION 'the last active administrator cannot be removed' USING ERRCODE = '23514'; END IF;
    UPDATE public.job SET status = 'failed', error = 'last administrator' WHERE id = p_job AND status = 'queued';
    INSERT INTO public.notification (user_id, kind, title) VALUES (p_user, 'account_delete_failed', '注销失败：你是最后一个管理员，请先指定另一位管理员');
    RETURN;
  END IF;
  FOR w IN SELECT m.world_id FROM public.world_member m JOIN public.world x ON x.id = m.world_id
            WHERE m.user_id = p_user AND x.encrypt_body LOOP
    UPDATE public.world SET rotation_required = true,
           rotation = CASE WHEN rotation IS NULL THEN NULL ELSE rotation || '{"tainted": true}' END WHERE id = w;
    INSERT INTO public.notification (user_id, world_id, kind, title)
    SELECT m.user_id, w, 'rotation_required', '有成员注销了账号，请轮换世界密钥' FROM public.world_member m WHERE m.world_id = w AND m.role = 'owner' AND m.user_id <> p_user;
  END LOOP;
  UPDATE public.invitation SET revoked_at = now() WHERE created_by = p_user AND used_at IS NULL AND revoked_at IS NULL;   -- 【G4】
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

-- ===== G9：world 只变 dict_rev（词典版本）时不加 version，避免 owner 编辑世界设置时出现假冲突 =====
CREATE OR REPLACE FUNCTION public.bump_version() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
  IF TG_TABLE_NAME = 'world' AND (to_jsonb(NEW)->>'dict_rev') IS DISTINCT FROM (to_jsonb(OLD)->>'dict_rev')
     AND (to_jsonb(NEW) - 'dict_rev') = (to_jsonb(OLD) - 'dict_rev') THEN
    RETURN NEW;
  END IF;
  NEW := jsonb_populate_record(NEW, jsonb_build_object(
           'version', coalesce((to_jsonb(OLD)->>'version')::int, 0) + 1, 'updated_at', now()));
  RETURN NEW;
END $$;

-- ===== G7：Web 进程不再使用 novel_cron。需要维护身份才能做的几件事，改成只授权给业务连接的定义者函数 =====

-- 系统设置：只有未停用的管理员；键白名单；写 admin.settings_change 审计
CREATE FUNCTION public.set_system_setting(p_key text, p_value jsonb) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM public.app_user u WHERE u.id = public.app_uid() AND u.is_admin AND NOT u.disabled) THEN
    RAISE EXCEPTION 'admin only' USING ERRCODE = '42501';
  END IF;
  IF p_key IS NULL OR p_key NOT IN ('site_name','allow_register','session_ttl_hours','login_lock','object_store','ai_defaults',
                                    'backup_schedule','audit_retention_days','webhook_url') THEN
    RAISE EXCEPTION 'unknown system setting' USING ERRCODE = '22023';
  END IF;
  IF p_value IS NULL THEN RAISE EXCEPTION 'value required' USING ERRCODE = '22023'; END IF;
  INSERT INTO public.system_setting (key, value, updated_by) VALUES (p_key, p_value, public.app_uid())
    ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_by = EXCLUDED.updated_by, updated_at = now();
  PERFORM public._audit('admin.settings_change', p_key);
END $$;

-- 管理员读全部备份/恢复任务（job 默认只有创建者能读；定时备份没有创建者）
CREATE POLICY job_admin_read ON job FOR SELECT TO novel_auth
  USING (kind IN ('backup', 'restore')
         AND EXISTS (SELECT 1 FROM public.app_user u WHERE u.id = (SELECT public.app_uid()) AND u.is_admin AND NOT u.disabled));

-- 导入、导出任务的状态更新：调用者必须是任务创建者；只有 queued→running/failed、running→done/failed；
-- result_key 必须在 worlds/<world_id>/ 前缀下。不合法的转移返回 false（不改任何东西）
CREATE FUNCTION public.job_progress(p_job uuid, p_status text, p_result_key text DEFAULT NULL, p_size bigint DEFAULT NULL,
                                    p_error text DEFAULT NULL, p_params jsonb DEFAULT NULL, p_expires_days int DEFAULT NULL) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE j record; prefix text;
BEGIN
  IF p_status IS NULL OR p_status NOT IN ('running', 'done', 'failed') THEN RAISE EXCEPTION 'bad job status' USING ERRCODE = '22023'; END IF;
  SELECT * INTO j FROM public.job WHERE id = p_job FOR UPDATE;
  IF j IS NULL OR j.kind NOT IN ('import', 'export') OR j.created_by IS DISTINCT FROM public.app_uid() THEN
    RAISE EXCEPTION 'not your import/export job' USING ERRCODE = '42501';
  END IF;
  IF NOT ((j.status = 'queued' AND p_status IN ('running', 'failed')) OR (j.status = 'running' AND p_status IN ('done', 'failed'))) THEN
    RETURN false;
  END IF;
  IF p_status = 'done' THEN
    prefix := 'worlds/' || j.world_id::text || '/';
    IF j.world_id IS NULL OR p_result_key IS NULL OR left(p_result_key, length(prefix)) <> prefix OR p_result_key ~ '(^|/)\.\.(/|$)' THEN
      RAISE EXCEPTION 'result_key must be under worlds/<world>/' USING ERRCODE = '22023';
    END IF;
    IF p_expires_days IS NOT NULL AND p_expires_days NOT BETWEEN 1 AND 30 THEN RAISE EXCEPTION 'bad expiry' USING ERRCODE = '22023'; END IF;
  END IF;
  UPDATE public.job SET status = p_status,
         result_key = CASE WHEN p_status = 'done' THEN p_result_key ELSE result_key END,
         size_bytes = CASE WHEN p_status = 'done' THEN p_size ELSE size_bytes END,
         error = CASE WHEN p_status = 'failed' THEN left(p_error, 500) WHEN p_status = 'done' THEN NULL ELSE error END,
         expires_at = CASE WHEN p_status = 'done' AND p_expires_days IS NOT NULL THEN now() + make_interval(days => p_expires_days) ELSE expires_at END,
         params = CASE WHEN p_params IS NULL THEN params ELSE params || (p_params - 'committing' - 'committed' - 'user_id') END
   WHERE id = p_job;
  RETURN true;
END $$;

-- 导入提交的防重复标记：claim 抢占（只有 done 且没提交过的导入任务能抢到）、release 放弃、finish 记录结果
CREATE FUNCTION public.job_import_mark(p_job uuid, p_op text, p_result jsonb DEFAULT NULL) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE n int;
BEGIN
  IF p_op NOT IN ('claim', 'release', 'finish') THEN RAISE EXCEPTION 'bad op' USING ERRCODE = '22023'; END IF;
  IF p_op = 'claim' THEN
    UPDATE public.job SET params = params || '{"committing": true}'::jsonb
     WHERE id = p_job AND kind = 'import' AND created_by = public.app_uid() AND status = 'done'
       AND params->'committing' IS NULL AND params->'committed' IS NULL;
  ELSIF p_op = 'release' THEN
    UPDATE public.job SET params = params - 'committing'
     WHERE id = p_job AND kind = 'import' AND created_by = public.app_uid() AND status = 'done' AND params->'committing' IS NOT NULL;
  ELSE
    UPDATE public.job SET params = (params - 'committing') || jsonb_build_object('committed', coalesce(p_result, '{}'::jsonb))
     WHERE id = p_job AND kind = 'import' AND created_by = public.app_uid() AND status = 'done' AND params->'committing' IS NOT NULL;
  END IF;
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n > 0;
END $$;

REVOKE EXECUTE ON FUNCTION public.purge_owner_guard(), public.last_admin_guard(), public.set_system_setting(text, jsonb),
  public.job_progress(uuid, text, text, bigint, text, jsonb, int), public.job_import_mark(uuid, text, jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.set_system_setting(text, jsonb) TO novel_auth;
GRANT EXECUTE ON FUNCTION public.job_progress(uuid, text, text, bigint, text, jsonb, int), public.job_import_mark(uuid, text, jsonb) TO novel_app;
GRANT EXECUTE ON FUNCTION public.purge_owner_guard(), public.last_admin_guard() TO novel_app, novel_auth;
