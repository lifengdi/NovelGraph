-- 【以 novel_owner 执行】管理员删除备份：job 表对 novel_auth 只有 SELECT/INSERT，删除走这个定义者函数。
-- 只能删已结束（done/failed）的备份；有排队或进行中的恢复任务用到它时拒绝。写 admin.backup_delete 审计。
-- 返回备份文件的对象存储 key（应用在事务提交后删文件；失败或没有文件时为 NULL）。
CREATE FUNCTION public.admin_delete_backup(p_job uuid) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE j record;
BEGIN
  IF NOT EXISTS (SELECT 1 FROM public.app_user u WHERE u.id = public.app_uid() AND u.is_admin AND NOT u.disabled) THEN
    RAISE EXCEPTION 'admin only' USING ERRCODE = '42501';
  END IF;
  SELECT id, status, result_key INTO j FROM public.job WHERE id = p_job AND kind = 'backup' FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'backup not found' USING ERRCODE = 'P0002'; END IF;
  IF j.status NOT IN ('done', 'failed') THEN
    RAISE EXCEPTION 'backup is still queued or running' USING ERRCODE = '55006';
  END IF;
  IF EXISTS (SELECT 1 FROM public.job r WHERE r.kind = 'restore' AND r.status IN ('queued', 'running')
              AND r.params->>'backup_id' = p_job::text) THEN
    RAISE EXCEPTION 'a restore from this backup is in progress' USING ERRCODE = '55006';
  END IF;
  DELETE FROM public.job WHERE id = p_job;
  PERFORM public._audit('admin.backup_delete', p_job::text);
  RETURN j.result_key;
END $$;
REVOKE EXECUTE ON FUNCTION public.admin_delete_backup(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.admin_delete_backup(uuid) TO novel_auth;
