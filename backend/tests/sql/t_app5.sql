-- 第 5 轮（J 系列），以 novel_app 执行，最后回滚
\pset tuples_only on
BEGIN;
SELECT set_config('app.user_id', '00000000-0000-0000-0000-0000000000a4', true);
SELECT t.fail('SELECT audit(''world.purge'', ''10000000-0000-0000-0000-000000000001'')', 'J7 业务连接伪造敏感审计');
SELECT t.val('SELECT count(*)::text FROM ai_conversation', '0', 'J2 结束轮换后旧版本问答历史已删除（本人看不到）');
INSERT INTO job (id, world_id, kind, created_by) VALUES ('70000000-0000-0000-0000-000000000001','10000000-0000-0000-0000-000000000001','export','00000000-0000-0000-0000-0000000000a4');
SELECT t.fail('INSERT INTO event (id,world_id,chapter_id,title,summary_cipher,summary_nonce,summary_key_version) VALUES (gen_random_uuid(),''10000000-0000-0000-0000-000000000001'',''40000000-0000-0000-0000-000000000001'',''e'',''C'',''n'',1)', 'J4 用旧密钥版本写事件摘要');
SELECT t.val('WITH x AS (INSERT INTO event (id,world_id,chapter_id,title,summary_cipher,summary_nonce,summary_key_version) VALUES (gen_random_uuid(),''10000000-0000-0000-0000-000000000001'',''40000000-0000-0000-0000-000000000001'',''e'',''C'',''n'',2) RETURNING 1) SELECT count(*)::text FROM x', '1', 'J4 用当前版本写事件摘要');
SELECT set_config('app.user_id', '00000000-0000-0000-0000-0000000000a1', true);
SELECT t.val('WITH d AS (DELETE FROM job WHERE id = ''70000000-0000-0000-0000-000000000001'' RETURNING 1) SELECT count(*)::text FROM d', '0', 'J10 owner 删别人的导出任务无效');
SELECT t.val('WITH x AS (INSERT INTO job (id,world_id,kind,created_by) VALUES (''70000000-0000-0000-0000-000000000002'',''10000000-0000-0000-0000-000000000001'',''purge_world'',''00000000-0000-0000-0000-0000000000a1'') RETURNING 1) SELECT count(*)::text FROM x', '1', 'J3 owner 申请清除世界');
SELECT t.val('SELECT count(*)::text FROM notification WHERE kind = ''purge_requested''', '1', 'J3 申请后通知 owner');
SELECT t.fail('UPDATE job SET created_at = now() - interval ''2 day'' WHERE id = ''70000000-0000-0000-0000-000000000002''', 'J3 改申请时间绕过等待期');
SELECT t.fail('UPDATE job SET status = ''done'' WHERE id = ''70000000-0000-0000-0000-000000000002''', 'J3 业务连接把清除请求改成完成');
SELECT t.val('WITH u AS (UPDATE job SET status = ''cancelled'' WHERE id = ''70000000-0000-0000-0000-000000000002'' RETURNING 1) SELECT count(*)::text FROM u', '1', 'J3 取消清除请求');
SELECT t.val('SELECT remove_member(''10000000-0000-0000-0000-000000000001'',''00000000-0000-0000-0000-0000000000a3'')::text', '', 'J5 移除成员');
SELECT t.val('SELECT rotation_required::text FROM world WHERE id = ''10000000-0000-0000-0000-000000000001''', 'true', 'J5 移除后标记待轮换');
SELECT t.fail('UPDATE chapter SET body_cipher = ''X'', key_version = 2 WHERE no = 1', 'J5 待轮换时写正文');
SELECT t.fail('UPDATE world SET rotation_required = false WHERE id = ''10000000-0000-0000-0000-000000000001''', 'J5 业务连接直接清除待轮换标记');
SELECT t.val('SELECT begin_rotation(''10000000-0000-0000-0000-000000000001'')::text', '3', 'J5 发起轮换');
SELECT t.val('SELECT cancel_rotation(''10000000-0000-0000-0000-000000000001'')::text', '', 'J5 取消轮换');
SELECT t.val('SELECT rotation_required::text FROM world WHERE id = ''10000000-0000-0000-0000-000000000001''', 'true', 'J5 取消轮换后仍待轮换');
SELECT t.fail('UPDATE chapter SET body_cipher = ''Y'', key_version = 2 WHERE no = 1', 'J5 取消轮换后写正文');
SELECT t.val('SELECT begin_rotation(''10000000-0000-0000-0000-000000000001'')::text', '3', 'J5 再次发起轮换');
SELECT t.val('WITH u AS (UPDATE chapter SET body_cipher = ''N3'', key_version = 3 WHERE no = 1 RETURNING 1) SELECT count(*)::text FROM u', '1', 'J5 轮换中可以写正文');
ROLLBACK;
