-- 以 novel_app 执行：u3（w1 的只读成员）
\pset tuples_only on
BEGIN;
SELECT set_config('app.user_id', '00000000-0000-0000-0000-0000000000a3', true);
SELECT t.fail('SELECT password_hash FROM app_user', 'R1 读密码哈希');
SELECT t.fail('SELECT private_cipher FROM user_keypair', 'R1 读私钥密文');
SELECT t.val('SELECT count(*)::text FROM app_user', '3', 'N22 只能看到本人和同世界成员（u1 u3 u4）');
SELECT t.val('SELECT string_agg(name, '','' ORDER BY name) FROM world', 'w1', 'R1 world 只见自己的世界');
SELECT t.val('SELECT count(*)::text FROM entity', '2', 'RLS 实体只见 w1');
SELECT t.val('WITH u AS (UPDATE entity SET name = ''改'' RETURNING 1) SELECT count(*)::text FROM u', '0', 'viewer 改实体影响 0 行');
SELECT t.fail('CREATE TEMP TABLE world_member (x int)', 'R6 禁止建临时表');
SELECT t.fail('SELECT * FROM history_default', 'R8 直读历史分区');
SELECT t.fail('INSERT INTO history (world_id,tbl,row_id,op) VALUES (''10000000-0000-0000-0000-000000000001'',''x'',''x'',''I'')', 'R9 直接写历史');
SELECT t.fail('UPDATE audit_log SET action = ''x''', 'R9 篡改审计');
SELECT t.fail('CALL public.apply_rls()', 'N14 业务连接调用维护过程');
SELECT t.fail('INSERT INTO user_public_key (user_id,key_no,ecdh_pub,sign_pub,fingerprint) VALUES (''00000000-0000-0000-0000-0000000000a2'',1,''E'',''S'',''evil'')', 'N7 业务连接给别人插公钥');
SELECT t.fail('INSERT INTO audit_log (action) VALUES (''伪造'')', 'N20 直接写审计');
SELECT t.val('WITH x AS (INSERT INTO ai_task (world_id,kind,payload,created_by) VALUES (''10000000-0000-0000-0000-000000000001'',''ask'',''{}'',''00000000-0000-0000-0000-0000000000a3'') RETURNING 1) SELECT count(*)::text FROM x', '1', 'N21 viewer 能提问');
SELECT t.fail('INSERT INTO ai_task (world_id,kind,payload) VALUES (''10000000-0000-0000-0000-000000000001'',''extract_entities'',''{}'')', 'N21 viewer 不能提交抽取');
SELECT t.fail('INSERT INTO ai_task (world_id,kind,payload,created_by) VALUES (''10000000-0000-0000-0000-000000000001'',''ask'',''{}'',''00000000-0000-0000-0000-0000000000a1'')', 'M13 冒充别人提问');
COMMIT;
