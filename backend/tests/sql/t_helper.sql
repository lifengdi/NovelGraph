-- 测试辅助函数（以超级用户创建，调用者身份执行）
CREATE SCHEMA t; GRANT USAGE ON SCHEMA t TO PUBLIC;
CREATE FUNCTION t.fail(q text, label text) RETURNS text LANGUAGE plpgsql AS $$
BEGIN
  EXECUTE q;
  RETURN 'FAIL（应被拒绝却成功）: ' || label;
EXCEPTION WHEN others THEN
  RETURN 'PASS 拒绝: ' || label || ' ← ' || left(SQLERRM, 70);
END $$;
CREATE FUNCTION t.val(q text, expect text, label text) RETURNS text LANGUAGE plpgsql AS $$
DECLARE v text;
BEGIN
  EXECUTE q INTO v;
  RETURN CASE WHEN v IS NOT DISTINCT FROM expect THEN 'PASS ' ELSE 'FAIL ' END || label || ' = ' || coalesce(v, 'NULL') || '（期望 ' || coalesce(expect, 'NULL') || '）';
EXCEPTION WHEN others THEN
  RETURN 'FAIL 报错: ' || label || ' ← ' || left(SQLERRM, 70);
END $$;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA t TO PUBLIC;
