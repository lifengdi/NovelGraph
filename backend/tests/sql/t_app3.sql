-- 以 novel_app 执行：u2 接受 w1 的邀请
\pset tuples_only on
BEGIN;
SELECT set_config('app.user_id', '00000000-0000-0000-0000-0000000000a2', true);
SELECT t.val('SELECT count(*)::text FROM entity WHERE world_id = ''10000000-0000-0000-0000-000000000001''', '0', 'R7 接受前看不到 w1');
SELECT t.val('SELECT accept_invitation(''TOK'')::text', '10000000-0000-0000-0000-000000000001', 'R7 接受邀请');
SELECT t.val('SELECT count(*)::text FROM entity WHERE world_id = ''10000000-0000-0000-0000-000000000001''', '2', 'R7 接受后能看到 w1');
SELECT t.fail('SELECT accept_invitation(''TOK'')', 'R7 同一邀请第二次使用');
SELECT t.fail('SELECT accept_invitation(''NOPE'')', 'R7 无效邀请');
COMMIT;
