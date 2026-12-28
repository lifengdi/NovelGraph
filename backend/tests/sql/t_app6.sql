-- 第 6 轮（H 系列）业务连接用例，以 novel_app 执行。前半段 b2（wE 的 editor），后半段 b1（wE 的 owner）；提交，供后面核对审计和状态
\pset tuples_only on
\set wE '''11000000-0000-0000-0000-00000000000e'''
\set wP '''11000000-0000-0000-0000-00000000000a'''
\set wF '''11000000-0000-0000-0000-00000000000f'''
\set b1 '''00000000-0000-0000-0000-0000000000b1'''
\set b2 '''00000000-0000-0000-0000-0000000000b2'''

-- ===== 第一段：b2 =====
BEGIN;
SELECT set_config('app.user_id', '00000000-0000-0000-0000-0000000000b2', true) \g /dev/null
-- H1：插入时 created_at、status、结果列由数据库决定
INSERT INTO job (id, world_id, kind, created_by, created_at, status, result_key, size_bytes, error, expires_at)
VALUES ('72000000-0000-0000-0000-0000000000f1', :wE, 'export', :b2, '2000-01-01', 'done', 'evil/key.zip', 99, 'e', now() + interval '9 day');
SELECT t.val('SELECT (created_at >= now())::text FROM job WHERE id = ''72000000-0000-0000-0000-0000000000f1''', 'true', 'H1 插入 job 时 created_at 被强制为当前时间（clock_timestamp，不早于事务开始）');
SELECT t.val('SELECT status FROM job WHERE id = ''72000000-0000-0000-0000-0000000000f1''', 'queued', 'H1 插入 job 时 status 被强制为 queued');
SELECT t.val('SELECT (result_key IS NULL AND size_bytes IS NULL AND error IS NULL AND expires_at IS NULL)::text FROM job WHERE id = ''72000000-0000-0000-0000-0000000000f1''', 'true', 'H1 插入 job 时 result_key、size_bytes、error、expires_at 被清空');
INSERT INTO job (id, world_id, kind, created_by) VALUES ('72000000-0000-0000-0000-0000000000f2', :wE, 'export', :b2);
-- H2：只能 queued -> cancelled
SELECT t.failmsg('UPDATE job SET result_key = ''evil/key.zip'' WHERE id = ''72000000-0000-0000-0000-0000000000f1''', 'only cancel', 'H2 业务连接改 result_key');
SELECT t.failmsg('UPDATE job SET status = ''done'' WHERE id = ''72000000-0000-0000-0000-0000000000f1''', 'only cancel', 'H2 业务连接把导出任务改成 done');
SELECT t.failmsg('UPDATE job SET status = ''done'', result_key = ''evil/key.zip'' WHERE id = ''72000000-0000-0000-0000-0000000000f1''', 'only cancel', 'H2 业务连接同时改 status 和 result_key');
SELECT t.failmsg('UPDATE job SET params = ''{"x":1}'' WHERE id = ''72000000-0000-0000-0000-0000000000f1''', 'only cancel', 'H2 业务连接改 params');
SELECT t.failmsg('UPDATE job SET status = ''cancelled'', created_at = now() - interval ''2 day'' WHERE id = ''72000000-0000-0000-0000-0000000000f1''', 'only cancel', 'H2 取消同时改 created_at');
SELECT t.failmsg('UPDATE job SET status = ''cancelled'' WHERE id = ''72000000-0000-0000-0000-0000000000e1''', 'only cancel', 'H2 已完成的任务不能再改状态');
SELECT t.val('WITH u AS (UPDATE job SET status = ''cancelled'' WHERE id = ''72000000-0000-0000-0000-0000000000f1'' RETURNING 1) SELECT count(*)::text FROM u', '1', 'H2 queued -> cancelled 允许');
SELECT t.failmsg('UPDATE job SET status = ''queued'' WHERE id = ''72000000-0000-0000-0000-0000000000f1''', 'only cancel', 'H2 cancelled -> queued 被拒');
-- H7：问答历史的密钥版本（wE 当前 key_version = 1）
SELECT t.failmsg('INSERT INTO ai_conversation (id,world_id,user_id,cipher,nonce,key_version) VALUES (gen_random_uuid(),''11000000-0000-0000-0000-00000000000e'',''00000000-0000-0000-0000-0000000000b2'',''C'',''n'',9)', 'must use key_version', 'H7 ai_conversation 用错误的 key_version');
SELECT t.val('WITH x AS (INSERT INTO ai_conversation (id,world_id,user_id,cipher,nonce,key_version) VALUES (''62000000-0000-0000-0000-0000000000b2'',''11000000-0000-0000-0000-00000000000e'',''00000000-0000-0000-0000-0000000000b2'',''C'',''n'',1) RETURNING 1) SELECT count(*)::text FROM x', '1', 'H7 ai_conversation 用当前 key_version 可写');
COMMIT;

-- ===== 第二段：b1 =====
BEGIN;
SELECT set_config('app.user_id', '00000000-0000-0000-0000-0000000000b1', true) \g /dev/null
-- H1 + H9：owner 申请清除世界，回填 created_at 无效；同世界第二个排队请求被唯一索引拒绝
INSERT INTO job (id, world_id, kind, created_by, created_at) VALUES ('72000000-0000-0000-0000-0000000000f3', :wE, 'purge_world', :b1, now() - interval '3 day');
SELECT t.val('SELECT (created_at >= now())::text FROM job WHERE id = ''72000000-0000-0000-0000-0000000000f3''', 'true', 'H1 清除请求回填 created_at 无效（等待期不能绕过）');
SELECT t.failmsg('INSERT INTO job (id,world_id,kind,created_by) VALUES (gen_random_uuid(),''11000000-0000-0000-0000-00000000000e'',''purge_world'',''00000000-0000-0000-0000-0000000000b1'')', 'job_one_purge', 'H9 同一世界第二个排队清除请求');
SELECT t.val('WITH u AS (UPDATE job SET status = ''cancelled'' WHERE id = ''72000000-0000-0000-0000-0000000000f3'' RETURNING 1) SELECT count(*)::text FROM u', '1', 'H2 owner 取消清除请求');
SELECT t.val('WITH x AS (INSERT INTO job (id,world_id,kind,created_by) VALUES (''72000000-0000-0000-0000-0000000000f4'',''11000000-0000-0000-0000-00000000000e'',''purge_world'',''00000000-0000-0000-0000-0000000000b1'') RETURNING 1) SELECT count(*)::text FROM x', '1', 'H9 取消后可以再次申请');
UPDATE job SET status = 'cancelled' WHERE id = '72000000-0000-0000-0000-0000000000f4';
INSERT INTO job (id, kind, params, created_by) VALUES ('72000000-0000-0000-0000-0000000000f5','delete_account','{"user_id":"00000000-0000-0000-0000-0000000000b1"}', :b1);
SELECT t.failmsg('INSERT INTO job (id,kind,params,created_by) VALUES (gen_random_uuid(),''delete_account'',''{"user_id":"00000000-0000-0000-0000-0000000000b1"}'',''00000000-0000-0000-0000-0000000000b1'')', 'job_one_delete', 'H9 同一用户第二个排队注销请求');
UPDATE job SET status = 'cancelled' WHERE id = '72000000-0000-0000-0000-0000000000f5';
-- H4 H6：明文世界移除成员不置待轮换，但导出任务照样作废
SELECT t.val('SELECT remove_member(''11000000-0000-0000-0000-00000000000a'',''00000000-0000-0000-0000-0000000000b2'')::text', '', 'H6 移除明文世界的成员');
SELECT t.val('SELECT rotation_required::text FROM world WHERE id = ''11000000-0000-0000-0000-00000000000a''', 'false', 'H6 明文世界移除成员不置 rotation_required');
SELECT t.val('SELECT status || ''/'' || coalesce(result_key, ''NULL'') FROM job WHERE id = ''72000000-0000-0000-0000-0000000000e3''', 'cancelled/NULL', 'H4 明文世界被移除者已完成的导出任务作废');
-- H4：加密世界移除成员
SELECT t.val('SELECT remove_member(''11000000-0000-0000-0000-00000000000e'',''00000000-0000-0000-0000-0000000000b2'')::text', '', 'H4 移除加密世界的成员');
SELECT t.val('SELECT rotation_required::text FROM world WHERE id = ''11000000-0000-0000-0000-00000000000e''', 'true', 'H6 加密世界移除成员置 rotation_required');
SELECT t.val('SELECT count(*)::text FROM job WHERE world_id = ''11000000-0000-0000-0000-00000000000e'' AND created_by = ''00000000-0000-0000-0000-0000000000b2'' AND kind = ''export'' AND (status <> ''cancelled'' OR result_key IS NOT NULL)', '0', 'H4 被移除者的导出任务全部 cancelled 且 result_key 为空');
SELECT t.val('SELECT status || ''/'' || coalesce(result_key, ''NULL'') FROM job WHERE id = ''72000000-0000-0000-0000-0000000000e1''', 'cancelled/NULL', 'H4 已完成的导出任务作废并清空 result_key');
-- H6：待轮换且未开始轮换时，三类密文都不许写（用当前版本也不行）
SELECT t.failmsg('INSERT INTO event (id,world_id,chapter_id,title,summary_cipher,summary_nonce,summary_key_version) VALUES (gen_random_uuid(),''11000000-0000-0000-0000-00000000000e'',''41000000-0000-0000-0000-00000000000e'',''e'',''C'',''n'',1)', 'start a key rotation', 'H6 待轮换时写 event.summary_cipher');
SELECT t.failmsg('INSERT INTO entity_state (world_id,entity_id,chapter_id,attrs,note_cipher,note_nonce,note_key_version) VALUES (''11000000-0000-0000-0000-00000000000e'',''31000000-0000-0000-0000-00000000000e'',''41000000-0000-0000-0000-00000000000e'',''{}'',''C'',''n'',1)', 'start a key rotation', 'H6 待轮换时写 entity_state.note_cipher');
SELECT t.failmsg('INSERT INTO ai_conversation (id,world_id,user_id,cipher,nonce,key_version) VALUES (gen_random_uuid(),''11000000-0000-0000-0000-00000000000e'',''00000000-0000-0000-0000-0000000000b1'',''C'',''n'',1)', 'start a key rotation', 'H6 待轮换时写 ai_conversation');
SELECT t.val('WITH x AS (INSERT INTO event (id,world_id,chapter_id,title) VALUES (gen_random_uuid(),''11000000-0000-0000-0000-00000000000e'',''41000000-0000-0000-0000-00000000000e'',''明文标题'') RETURNING 1) SELECT count(*)::text FROM x', '1', 'H6 待轮换时不带密文的事件仍可写');
SELECT t.failmsg('UPDATE world SET encrypt_body = false WHERE id = ''11000000-0000-0000-0000-00000000000f''', 'finish the key rotation', 'H6 待轮换时改 encrypt_body');
-- H5：轮换开始 / 取消 / 再开始 / 结束
SELECT t.val('SELECT begin_rotation(''11000000-0000-0000-0000-00000000000e'')::text', '2', 'H5 开始轮换');
SELECT t.val('SELECT cancel_rotation(''11000000-0000-0000-0000-00000000000e'')::text', '', 'H5 取消轮换');
SELECT t.val('SELECT rotation_required::text FROM world WHERE id = ''11000000-0000-0000-0000-00000000000e''', 'true', 'H6 取消轮换后仍待轮换');
SELECT t.failmsg('INSERT INTO ai_conversation (id,world_id,user_id,cipher,nonce,key_version) VALUES (gen_random_uuid(),''11000000-0000-0000-0000-00000000000e'',''00000000-0000-0000-0000-0000000000b1'',''C'',''n'',1)', 'start a key rotation', 'H6 取消轮换后仍不许写密文');
SELECT t.val('SELECT begin_rotation(''11000000-0000-0000-0000-00000000000e'')::text', '2', 'H5 再次开始轮换');
SELECT t.val('WITH x AS (INSERT INTO ai_conversation (id,world_id,user_id,cipher,nonce,key_version) VALUES (gen_random_uuid(),''11000000-0000-0000-0000-00000000000e'',''00000000-0000-0000-0000-0000000000b1'',''C'',''n'',2) RETURNING 1) SELECT count(*)::text FROM x', '1', 'H7 轮换中 ai_conversation 用新版本可写');
SELECT t.failmsg('INSERT INTO ai_conversation (id,world_id,user_id,cipher,nonce,key_version) VALUES (gen_random_uuid(),''11000000-0000-0000-0000-00000000000e'',''00000000-0000-0000-0000-0000000000b1'',''C'',''n'',1)', 'must use key_version', 'H7 轮换中 ai_conversation 用旧版本被拒');
UPDATE chapter SET body_cipher = 'N2', key_version = 2 WHERE world_id = '11000000-0000-0000-0000-00000000000e';
INSERT INTO world_key (world_id,user_id,key_version,recipient_key_no,ephemeral_pub,wrapped_dek,wrapped_by,wrapper_key_no,wrapper_fingerprint,signature)
SELECT '11000000-0000-0000-0000-00000000000e', u, 2, 1, 'e', 'w', '00000000-0000-0000-0000-0000000000b1', 1, 'f', 's'
  FROM unnest(ARRAY['00000000-0000-0000-0000-0000000000b1','00000000-0000-0000-0000-0000000000b3']::uuid[]) u;
SELECT t.val('SELECT finish_rotation(''11000000-0000-0000-0000-00000000000e'')::text', '', 'H5 结束轮换');
SELECT t.val('SELECT key_version || ''/'' || rotation_required FROM world WHERE id = ''11000000-0000-0000-0000-00000000000e''', '2/false', 'H6 结束轮换后 key_version=2 且待轮换标记清除');
COMMIT;
