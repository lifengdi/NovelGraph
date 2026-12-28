#!/usr/bin/env bash
# 数据库层回归用例：临时容器 ng-sqltest（不映射端口）里建新库，按 alembic 的方式执行 sql/000-010，再跑全部用例。
# 用法：backend/tests/sql/run.sh        （NG_KEEP=1 保留容器便于排查；PERF=0 跳过性能）
# 退出码：0 全部通过；1 有失败或报错。
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
SQL="$(cd "$HERE/../../sql" && pwd)"
C=ng-sqltest
DB=ngsql
IMAGE=pgvector/pgvector:pg17
RES="$(mktemp -t ngsql-res.XXXXXX)"
LOG="$(mktemp -t ngsql-log.XXXXXX)"

dk() { docker "$@" 2> >(grep -v 'config.json' >&2); }
cleanup() { if [ "${NG_KEEP:-0}" = 1 ]; then echo "保留容器 $C"; else dk rm -f $C >/dev/null 2>&1; fi; rm -f "$LOG"; }
trap cleanup EXIT
# 在容器里以指定角色执行 psql（所有输出合并到 stdout）
px() { local u=$1; shift; dk exec -i $C psql -X -U "$u" -d $DB -v ON_ERROR_STOP=0 "$@" 2>&1; }
# 只留 PASS/FAIL/ERROR 行追加到结果文件
keep() { grep -E 'PASS|FAIL|ERROR' >> "$RES"; }

dk rm -f $C >/dev/null 2>&1      # 只清理上一次留下的同名容器，不碰其他容器
dk run -d --name $C -e POSTGRES_PASSWORD=x -e POSTGRES_HOST_AUTH_METHOD=trust $IMAGE >/dev/null || { echo "容器启动失败"; exit 1; }
for i in $(seq 1 60); do   # 初始化阶段会重启一次，等第二次 ready
  [ "$(dk logs $C 2>&1 | grep -c 'ready to accept connections')" -ge 2 ] && break; sleep 1
done
dk exec $C psql -X -U postgres -qc "CREATE DATABASE $DB" || exit 1
dk exec $C mkdir -p /sql /t && dk cp "$SQL/." $C:/sql && dk cp "$HERE/." $C:/t || exit 1

echo "== 迁移：000（超级用户）+ 001-010（SET ROLE novel_owner）"
dk exec $C psql -X -U postgres -d $DB -q -v ON_ERROR_STOP=1 -f /sql/000_bootstrap_superuser.sql || { echo "000 失败"; exit 1; }
for f in $(ls "$SQL" | grep -E '^(00[1-9]|0[1-9][0-9])_.*\.sql$' | sort); do
  dk exec $C psql -X -U postgres -d $DB -q -v ON_ERROR_STOP=1 -c 'SET ROLE novel_owner' -f /sql/$f >"$LOG" 2>&1 \
    || { echo "迁移 $f 失败："; cat "$LOG"; exit 1; }
  echo "  $f OK"
done

px postgres -q -v ON_ERROR_STOP=1 -f /t/t_helper.sql >"$LOG" || { cat "$LOG"; exit 1; }
px postgres -q -v ON_ERROR_STOP=1 -f /t/t_seed.sql   >"$LOG" || { cat "$LOG"; exit 1; }

U=00000000-0000-0000-0000-0000000000
W=10000000-0000-0000-0000-00000000000
for f in t_app1 t_app2 t_app3 t_app4 t_app5; do px novel_app -q -f /t/$f.sql | keep; done
px novel_auth -q -f /t/t_auth.sql | keep

# R24 初始化只能一次；H5 setup.done 审计
px novel_auth -tAc "SELECT setup_initialize('${U}ad','admin','h')" >/dev/null
px novel_auth -tAc "SELECT t.fail('SELECT setup_initialize(gen_random_uuid(),''a2'',''h'')','R24 第二次初始化')" | keep
# H5 admin_audit：非管理员被拒；管理员写 admin.xxx（审计动作名会自动加前缀）
px novel_auth -tAc "SELECT set_config('app.user_id','${U}a1',false); SELECT t.fail('SELECT admin_audit(''x_action'',''x'')','H5 非管理员调用 admin_audit'); SELECT t.fail('SELECT audit(''admin.x'',''x'')','H5 audit() 不能写 admin. 前缀')" | keep
px novel_auth -tAc "SELECT set_config('app.user_id','${U}ad',false); SELECT admin_audit('test_action','x'); SELECT 'PASS H5 管理员调用 admin_audit'" | keep
px novel_auth -tAc "SELECT t.fail('INSERT INTO audit_log (action) VALUES (''伪造'')','H5 鉴权连接直接写审计')" | keep
px novel_app -tAc "SELECT set_config('app.user_id','${U}a1',false); SELECT t.fail('SELECT admin_audit(''x_action'',''x'')','H5 业务连接不能调用 admin_audit')" | keep
# N5 迁移账号写全局表；N4 定时任务建分区
px novel_migrator -tAc "SET ROLE novel_owner; INSERT INTO schema_def (id,type_name,body,rev) VALUES (gen_random_uuid(),'人物','{}',1); INSERT INTO rule (id,template,severity) VALUES (gen_random_uuid(),'dead_reappears','error'); SELECT 'PASS N5 迁移账号写入全局 schema_def 和 rule'" | keep
px novel_cron -tAc "CALL public.ensure_history_partitions(14); SELECT 'PASS N4 定时任务滚动分区'" | keep
dk exec $C sh -c "pg_dump -U novel_backup -d $DB --enable-row-security -Fc -f /tmp/b.dump" && echo 'PASS N4 滚动分区后备份成功' >> "$RES" || echo 'FAIL N4 备份' >> "$RES"
px postgres -tAc "SELECT CASE WHEN count(*)=0 THEN 'PASS J1 结束轮换删除了别人旧版本的问答历史' ELSE 'FAIL J1' END FROM ai_conversation WHERE id='60000000-0000-0000-0000-000000000001'" | keep

# J3 清除世界的执行时核验。job 行以 novel_owner 身份插入（超级用户不是维护身份，job_guard 会把 created_at 改成 now()）；
# 同一世界同时只能有一个排队请求（H9），所以逐个插入、逐个调用（被拒绝的请求会被标 failed）
ins() { px postgres -qtAc "SET ROLE novel_owner; INSERT INTO job (id,world_id,kind,created_by,created_at) VALUES ('$1','${W}2','purge_world','$2', now() - interval '$3')" >/dev/null; }
call() { px novel_cron -qtAc "CALL public.purge_world('${W}2'${1:+,'$1'})"; }
call
ins 71000000-0000-0000-0000-000000000001 ${U}a2 0h;  call 71000000-0000-0000-0000-000000000001
ins 71000000-0000-0000-0000-000000000002 ${U}a1 25h; call 71000000-0000-0000-0000-000000000002
px postgres -tAc "SELECT CASE WHEN (SELECT count(*) FROM world WHERE id='${W}2')=1 AND (SELECT string_agg(status,',' ORDER BY id) FROM job WHERE id IN ('71000000-0000-0000-0000-000000000001','71000000-0000-0000-0000-000000000002'))='failed,failed' THEN 'PASS J3 无任务、等待期内、发起人不是 owner 时都不清除（任务标 failed）' ELSE 'FAIL J3' END" | keep
ins 71000000-0000-0000-0000-000000000003 ${U}a2 25h; call 71000000-0000-0000-0000-000000000003
px postgres -tAc "SELECT CASE WHEN (SELECT count(*) FROM world WHERE id='${W}2')=0 AND (SELECT status FROM job WHERE id='71000000-0000-0000-0000-000000000003')='done' THEN 'PASS N11 J3 H3 合格的请求清除世界并把任务标 done' ELSE 'FAIL N11' END" | keep

px novel_cron -tAc "INSERT INTO ai_task (world_id,kind,payload,created_by,status,lease_until) VALUES ('${W}1','ask','{}','${U}a3','running',now()-interval '1 minute'); UPDATE ai_task SET status='queued', worker_id=NULL WHERE status='running' AND lease_until < now(); SELECT 'PASS K4 定时任务回收含问答任务的租约'" | keep
px novel_auth -tAc "SELECT set_config('app.user_id','${U}a1',false); INSERT INTO job (id,kind,created_by) VALUES (gen_random_uuid(),'backup','${U}a1'); SELECT 'PASS K2 鉴权连接发起备份任务'" | keep
px novel_cron -tAc "CALL public.anonymize_user('${U}a3'); SELECT CASE WHEN username LIKE 'deleted-%' AND disabled THEN (CASE WHEN password_hash = '!' AND totp_secret IS NULL THEN 'PASS N11 K1 注销用户（匿名化且清除密码哈希）' ELSE 'FAIL K1 哈希未清除' END) ELSE 'FAIL N11 注销' END FROM app_user WHERE id='${U}a3'" | keep
px postgres -tAc "SELECT CASE WHEN w.rotation_required AND EXISTS (SELECT 1 FROM notification n WHERE n.kind='rotation_required' AND n.user_id='${U}a1') THEN 'PASS J9 注销后世界待轮换并通知 owner' ELSE 'FAIL J9' END FROM world w WHERE id='${W}1'" | keep

# 第 6 轮 H1-H9（独立的用户和世界）
px postgres -q -v ON_ERROR_STOP=1 -f /t/t_seed6.sql >"$LOG" || { cat "$LOG"; exit 1; }
px novel_app -q -f /t/t_app6.sql | keep
px novel_cron -q -f /t/t_cron6.sql | grep -E 'ERROR' >> "$RES"
px postgres -q -f /t/t_check6.sql | keep

# CI 守卫（0 行）、属主、备份恢复
G=$(dk exec -i $C psql -X -U postgres -d $DB -tA -f /sql/ci_guard.sql 2>&1 | grep -c .)
[ "$G" -eq 0 ] && echo 'PASS CI守卫 0 行' >> "$RES" || echo "FAIL CI守卫 $G 行" >> "$RES"
px postgres -tAc "SELECT CASE WHEN count(*)=0 THEN 'PASS M6 全部表属主为 novel_owner' ELSE 'FAIL M6 '||string_agg(relname||':'||pg_get_userbyid(relowner),',') END FROM pg_class WHERE relnamespace='public'::regnamespace AND relkind IN ('r','p') AND pg_get_userbyid(relowner)<>'novel_owner'" | keep
dk exec $C sh -c "pg_dump -U novel_backup -d $DB --enable-row-security -Fc -f /tmp/b.dump && createdb -U postgres restored && pg_restore -U postgres -d restored /tmp/b.dump >/tmp/r.log 2>&1; true"
E=$(dk exec $C sh -c "grep -c ERROR /tmp/r.log" 2>/dev/null)
[ "${E:-1}" = 0 ] && echo 'PASS M1 备份恢复无错误' >> "$RES" || echo "FAIL M1 恢复报错 ${E:-?} 处" >> "$RES"
for t in app_user world world_member entity relation history; do
  a=$(dk exec $C psql -X -U postgres -d $DB -tAc "select count(*) from $t"); b=$(dk exec $C psql -X -U postgres -d restored -tAc "select count(*) from $t")
  [ "$a" = "$b" ] && echo "PASS M1 恢复后 $t 行数一致 $a" >> "$RES" || echo "FAIL M1 $t $a vs $b" >> "$RES"
done
px postgres -tAc "SELECT CASE WHEN actor='${U}a4' THEN 'PASS N20 审计操作者取自会话' ELSE 'FAIL N20' END FROM audit_log WHERE action='test.action'" | keep

# 性能（在同一个库里造 5000 实体 / 5 万关系）
if [ "${PERF:-1}" = 1 ]; then
  echo "== 性能"
  px postgres -q -v ON_ERROR_STOP=1 -f /t/perf_seed.sql
  px novel_app -q -f /t/perf5.sql | grep -E '^(枢纽|普通|中度|稳定性)|Time:|^ *[0-9t(]|ERROR'
fi

P=$(grep -c '^ *PASS' "$RES"); F=$(grep -vc '^ *PASS' "$RES")
echo "== 结果：PASS=$P FAIL/ERROR=$F"
grep -v '^ *PASS' "$RES"
[ "${NG_VERBOSE:-0}" = 1 ] && cat "$RES"
rm -f "$RES"
[ "$F" -eq 0 ]
