-- 1) 带 world_id 却没开 RLS 的表
SELECT c.relname FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'world_id'
 WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r','p') AND NOT c.relispartition AND NOT c.relrowsecurity;
-- 2) 授权给 novel_app 的历史分区
SELECT c.relname FROM pg_class c WHERE c.relispartition AND c.relname LIKE 'history%'
   AND has_table_privilege('novel_app', c.oid, 'SELECT');
-- 3) search_path 不安全的定义者函数
SELECT p.proname FROM pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.prosecdef
   AND NOT EXISTS (SELECT 1 FROM unnest(p.proconfig) c WHERE c LIKE 'search_path=pg_catalog,%pg_temp');
-- 4) 属主不是 novel_owner 的表【M6 K10】
SELECT relname FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relkind IN ('r','p')
   AND pg_get_userbyid(relowner) <> 'novel_owner';
