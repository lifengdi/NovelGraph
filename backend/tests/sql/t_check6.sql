-- 第 6 轮：提交后的状态与审计核对（超级用户，不受 RLS 限制）
\pset tuples_only on
SELECT t.val('SELECT status || ''/'' || coalesce(world_id::text, ''NULL'') FROM job WHERE id = ''72000000-0000-0000-0000-0000000000a1''', 'done/NULL', 'H3 purge_world 成功后 job.status = done');
SELECT t.val('SELECT count(*)::text FROM world WHERE id = ''11000000-0000-0000-0000-0000000000a1''', '0', 'H3 合格的清除请求已删除世界');
SELECT t.val('SELECT params->>''purged_world'' FROM job WHERE id = ''72000000-0000-0000-0000-0000000000a1''', '11000000-0000-0000-0000-0000000000a1', 'H3 成功后任务保留 purged_world');
SELECT t.val('SELECT status FROM job WHERE id = ''72000000-0000-0000-0000-0000000000a2''', 'failed', 'H3 等待期内被拒绝时 job.status = failed');
SELECT t.val('SELECT count(*)::text FROM world WHERE id = ''11000000-0000-0000-0000-0000000000a2''', '1', 'H3 被拒绝时世界仍在');
-- H8
SELECT t.val('SELECT status FROM job WHERE id = ''72000000-0000-0000-0000-0000000000d4''', 'failed', 'H8 未满 24 小时的注销任务被拒绝');
SELECT t.val('SELECT username FROM app_user WHERE id = ''00000000-0000-0000-0000-0000000000d4''', 'd4', 'H8 未满 24 小时不执行注销');
SELECT t.val('SELECT status FROM job WHERE id = ''72000000-0000-0000-0000-0000000000d1''', 'failed', 'H8 唯一 owner 时注销任务标 failed（不抛异常）');
SELECT t.val('SELECT username FROM app_user WHERE id = ''00000000-0000-0000-0000-0000000000d1''', 'd1', 'H8 唯一 owner 时账号未被匿名化');
SELECT t.val('SELECT count(*)::text FROM notification WHERE user_id = ''00000000-0000-0000-0000-0000000000d1'' AND kind = ''account_delete_failed''', '1', 'H8 唯一 owner 时通知本人');
SELECT t.val('SELECT status FROM job WHERE id = ''72000000-0000-0000-0000-0000000000d2''', 'done', 'H8 满 24 小时且不是唯一 owner：注销任务 done');
SELECT t.val('SELECT (username LIKE ''deleted-%'' AND disabled)::text FROM app_user WHERE id = ''00000000-0000-0000-0000-0000000000d2''', 'true', 'H8 满 24 小时后账号匿名化');
SELECT t.val('SELECT rotation_required::text FROM world WHERE id = ''11000000-0000-0000-0000-0000000000d6''', 'true', 'H6 注销成员使加密世界待轮换');
SELECT t.val('SELECT count(*)::text FROM notification WHERE user_id = ''00000000-0000-0000-0000-0000000000d3'' AND kind = ''rotation_required''', '1', 'H8 注销后通知其他 owner 轮换');
SELECT t.val('SELECT status || ''/'' || username FROM job j, app_user u WHERE j.id = ''72000000-0000-0000-0000-0000000000d5'' AND u.id = ''00000000-0000-0000-0000-0000000000d5''', 'failed/d5', 'H8 任务 params 缺 user_id（NULL 比较）时不执行注销');
-- H5：轮换审计（b1 对 wE：begin、cancel、begin、finish）
SELECT t.val('SELECT count(*)::text FROM audit_log WHERE action = ''rotation.begin'' AND target = ''11000000-0000-0000-0000-00000000000e:v2''', '2', 'H5 两次开始轮换各写一条 rotation.begin');
SELECT t.val('SELECT count(*)::text FROM audit_log WHERE action = ''rotation.cancel'' AND target = ''11000000-0000-0000-0000-00000000000e''', '1', 'H5 取消轮换写一条 rotation.cancel');
SELECT t.val('SELECT count(*)::text FROM audit_log WHERE action = ''rotation.finish'' AND target = ''11000000-0000-0000-0000-00000000000e:v2''', '1', 'H5 结束轮换写一条 rotation.finish');
SELECT t.val('SELECT actor::text FROM audit_log WHERE action = ''rotation.finish'' AND target LIKE ''11000000%''', '00000000-0000-0000-0000-0000000000b1', 'H5 轮换审计的操作者取自会话');
SELECT t.val('SELECT count(*)::text FROM audit_log WHERE action = ''member.remove'' AND target LIKE ''11000000-0000-0000-0000-00000000000_:00000000-0000-0000-0000-0000000000b2''', '2', 'H4 移除成员写 member.remove');
SELECT t.val('SELECT count(*)::text FROM ai_conversation WHERE world_id = ''11000000-0000-0000-0000-00000000000e'' AND user_id = ''00000000-0000-0000-0000-0000000000b2''', '0', 'H4 移除成员时删除其问答历史');
SELECT t.val('SELECT count(*)::text FROM audit_log WHERE action = ''setup.done''', '1', 'H5 setup_initialize 写 setup.done（第二次被拒不重复写）');
SELECT t.val('SELECT count(*)::text FROM audit_log WHERE action = ''admin.test_action'' AND target = ''x''', '1', 'H5 管理员经 admin_audit 写入 admin.test_action');
