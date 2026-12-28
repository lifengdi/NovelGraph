-- 以 novel_auth 执行
\pset tuples_only on
BEGIN;
SELECT set_config('app.user_id', '00000000-0000-0000-0000-0000000000a1', true);
SELECT t.val('SELECT count(*)::text FROM user_keypair', '1', 'N22 鉴权连接只看本人私钥密文');
SELECT t.fail('INSERT INTO user_public_key (user_id,key_no,ecdh_pub,sign_pub,fingerprint) VALUES (''00000000-0000-0000-0000-0000000000a2'',1,''E'',''S'',''evil'')', 'N7 给别人插公钥');
SELECT t.fail('INSERT INTO user_public_key (user_id,key_no,ecdh_pub,sign_pub,fingerprint) VALUES (''00000000-0000-0000-0000-0000000000a1'',5,''E2'',''S2'',''x'')', 'N7 key_no 不连续');
INSERT INTO user_public_key (user_id,key_no,ecdh_pub,sign_pub,fingerprint) VALUES ('00000000-0000-0000-0000-0000000000a1',2,'E2','S2','evil');
SELECT t.val('SELECT (fingerprint = encode(substring(sha256(''E2''::bytea || ''S2''::bytea) from 1 for 20),''hex''))::text FROM user_public_key WHERE key_no = 2', 'true', 'N7 安全码由数据库重算');
COMMIT;
