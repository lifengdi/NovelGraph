-- 以 novel_app 执行：u4（w1 的 editor）
\pset tuples_only on
BEGIN;
SELECT set_config('app.user_id', '00000000-0000-0000-0000-0000000000a4', true);
SELECT t.val('WITH u AS (UPDATE entity_state SET deleted_at = now() RETURNING 1) SELECT count(*)::text FROM u', '1', 'N9 editor 撤销时软删除人物状态');
SELECT t.val('SELECT notify(''00000000-0000-0000-0000-0000000000a1'',''10000000-0000-0000-0000-000000000001'',''member'',''u4 提醒 u1'')::text', '', 'N10 给同世界的人发通知');
SELECT t.fail('SELECT notify(''00000000-0000-0000-0000-0000000000a2'',''10000000-0000-0000-0000-000000000002'',''x'',''越权'')', 'N10 给别的世界的人发通知');
SELECT audit('test.action', 'x');
SELECT t.fail('SELECT audit(''随便写'')', 'K13 审计动作名必须规范');
SELECT t.fail('INSERT INTO job (id,world_id,kind,created_by) VALUES (gen_random_uuid(),''10000000-0000-0000-0000-000000000001'',''purge_world'',''00000000-0000-0000-0000-0000000000a4'')', 'K3 editor 不能请求清除世界');
SELECT t.fail('INSERT INTO job (id,kind,params,created_by) VALUES (gen_random_uuid(),''delete_account'',''{"user_id":"00000000-0000-0000-0000-0000000000a1"}'',''00000000-0000-0000-0000-0000000000a4'')', 'K3 替别人申请注销');
SELECT t.val('WITH x AS (INSERT INTO job (id,kind,params,created_by) VALUES (gen_random_uuid(),''delete_account'',''{"user_id":"00000000-0000-0000-0000-0000000000a4"}'',''00000000-0000-0000-0000-0000000000a4'') RETURNING 1) SELECT count(*)::text FROM x', '1', 'K3 本人申请注销');
COMMIT;
