-- 【以 novel_owner 执行】身份函数、RLS 生成器、历史与版本触发器
-- 约定（R6）：所有 SECURITY DEFINER 函数 search_path = pg_catalog, public, pg_temp（pg_temp 最后），表名一律带 public.

-- 维护身份：只看登录角色（session_user），SET ROLE 改不了它
CREATE FUNCTION public.app_is_maint() RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog, pg_temp AS $$
  SELECT pg_has_role(session_user, 'novel_maint', 'MEMBER')
$$;

-- 当前用户：维护身份返回 NULL；业务连接未设置时报错（失败即关闭）
CREATE FUNCTION public.app_uid() RETURNS uuid
LANGUAGE plpgsql STABLE SET search_path = pg_catalog, pg_temp AS $$
BEGIN
  IF public.app_is_maint() THEN RETURN NULL; END IF;
  RETURN current_setting('app.user_id')::uuid;
END $$;

-- 当前用户可见的世界（维护身份可见全部）
CREATE FUNCTION public.app_user_worlds(min_role text) RETURNS uuid[]
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  IF public.app_is_maint() THEN RETURN ARRAY(SELECT w.id FROM public.world w); END IF;
  RETURN ARRAY(
    SELECT m.world_id FROM public.world_member m
    WHERE m.user_id = public.app_uid()
      AND CASE min_role WHEN 'viewer' THEN true
                        WHEN 'editor' THEN m.role IN ('owner','editor')
                        WHEN 'owner'  THEN m.role = 'owner' END);
END $$;
CREATE INDEX world_member_user ON world_member (user_id);

-- 自管理的三张表：只 ENABLE 不 FORCE，属主（定义者函数）读它们时不会递归（T16、R7）
ALTER TABLE world ENABLE ROW LEVEL SECURITY;                                       -- R1
CREATE POLICY w_read ON world FOR SELECT USING (id = ANY((SELECT public.app_user_worlds('viewer'))::uuid[]));
CREATE POLICY w_upd  ON world FOR UPDATE USING (id = ANY((SELECT public.app_user_worlds('owner'))::uuid[]))
                                     WITH CHECK (id = ANY((SELECT public.app_user_worlds('owner'))::uuid[]));
ALTER TABLE world_member ENABLE ROW LEVEL SECURITY;
CREATE POLICY m_read ON world_member FOR SELECT USING (world_id = ANY((SELECT public.app_user_worlds('viewer'))::uuid[]));
-- 【N18】没有 INSERT 策略：加成员只能经 create_world()、accept_invitation()；owner 只能改角色、移除成员
CREATE POLICY m_upd  ON world_member FOR UPDATE USING (world_id = ANY((SELECT public.app_user_worlds('owner'))::uuid[]))
                                        WITH CHECK (world_id = ANY((SELECT public.app_user_worlds('owner'))::uuid[]));
CREATE POLICY m_del  ON world_member FOR DELETE USING (world_id = ANY((SELECT public.app_user_worlds('owner'))::uuid[]));

-- RLS 生成器（R5）：凡含 world_id 的表一律 ENABLE + FORCE，并按"读=viewer，写=editor，删=owner"生成策略。
-- world_id 可为空的表（rule、schema_def）额外允许读全局行。例外表单独写策略。
CREATE PROCEDURE public.apply_rls() LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE t record; cond_r text; cond_e text; cond_o text;
BEGIN
  FOR t IN
    SELECT c.relname, a.attnotnull AS nn
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'world_id' AND NOT a.attisdropped
    WHERE n.nspname = 'public' AND c.relkind IN ('r','p') AND NOT c.relispartition
      AND c.relname NOT IN ('world_member','invitation','history','notification','job','world_key','ai_conversation')
  LOOP
    -- 【N2】函数包在标量子查询里，每条语句只算一次；【N5】world_id 可为空的表，全局行只允许维护身份写
    cond_r := CASE WHEN t.nn THEN 'world_id = ANY((SELECT public.app_user_worlds(''viewer''))::uuid[])'
                   ELSE '(world_id IS NULL OR world_id = ANY((SELECT public.app_user_worlds(''viewer''))::uuid[]))' END;
    cond_e := CASE WHEN t.nn THEN 'world_id = ANY((SELECT public.app_user_worlds(''editor''))::uuid[])'
                   ELSE '((world_id IS NULL AND (SELECT public.app_is_maint())) OR world_id = ANY((SELECT public.app_user_worlds(''editor''))::uuid[]))' END;
    cond_o := CASE WHEN t.nn THEN 'world_id = ANY((SELECT public.app_user_worlds(''owner''))::uuid[])'
                   ELSE '((world_id IS NULL AND (SELECT public.app_is_maint())) OR world_id = ANY((SELECT public.app_user_worlds(''owner''))::uuid[]))' END;
    EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t.relname);
    EXECUTE format('ALTER TABLE public.%I FORCE ROW LEVEL SECURITY', t.relname);
    EXECUTE format('DROP POLICY IF EXISTS g_read ON public.%I', t.relname);
    EXECUTE format('DROP POLICY IF EXISTS g_ins  ON public.%I', t.relname);
    EXECUTE format('DROP POLICY IF EXISTS g_upd  ON public.%I', t.relname);
    EXECUTE format('DROP POLICY IF EXISTS g_del  ON public.%I', t.relname);
    EXECUTE format('CREATE POLICY g_read ON public.%I FOR SELECT USING (%s)', t.relname, cond_r);
    EXECUTE format('CREATE POLICY g_ins  ON public.%I FOR INSERT WITH CHECK (%s)', t.relname, cond_e);
    EXECUTE format('CREATE POLICY g_upd  ON public.%I FOR UPDATE USING (%s) WITH CHECK (%s)', t.relname, cond_e, cond_e);
    EXECUTE format('CREATE POLICY g_del  ON public.%I FOR DELETE USING (%s)', t.relname, cond_o);
  END LOOP;
END $$;

-- 通用历史触发器（R3）：
--   · 主键列由挂触发器时传入（TG_ARGV），没有 id 列的表也能用
--   · world 表的 world_id 取自身 id
--   · 批次号取 app.batch_id（章节同步写入时设置），用于整批撤销
--   · 统一剔除密文、哈希令牌、全文向量等字段（R25）
CREATE FUNCTION public.write_history() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE b jsonb; a jsonb; r jsonb; pk text; wid uuid; bid uuid;
BEGIN
  b := CASE WHEN TG_OP <> 'INSERT' THEN to_jsonb(OLD) END;
  a := CASE WHEN TG_OP <> 'DELETE' THEN to_jsonb(NEW) END;
  r := coalesce(a, b);
  SELECT string_agg(coalesce(r->>x, ''), '|') INTO pk FROM unnest(TG_ARGV) AS x;
  wid := CASE WHEN TG_TABLE_NAME = 'world' THEN (r->>'id')::uuid ELSE (r->>'world_id')::uuid END;
  IF wid IS NULL THEN RETURN NULL; END IF;               -- 【N5】
  IF public.app_is_maint() AND current_setting('app.purging', true) = 'on' THEN RETURN NULL; END IF;   -- 【M17】清除世界时不写历史（只有维护身份能这样做）
  bid := nullif(current_setting('app.batch_id', true), '')::uuid;
  IF bid IS NOT NULL AND NOT EXISTS (SELECT 1 FROM public.sync_batch sb WHERE sb.id = bid AND sb.world_id = wid
        AND sb.created_by = nullif(current_setting('app.user_id', true), '')::uuid AND sb.undone_at IS NULL) THEN
    bid := NULL;                                         -- 【N19】伪造或别人的批次号不记
  END IF;
  IF b IS NOT NULL THEN SELECT coalesce(jsonb_object_agg(key, value), '{}') INTO b FROM jsonb_each(b)
     WHERE key !~ '(cipher|nonce|body_plain|search_tsv|embedding|wrapped_dek|signature|token_hash)'; END IF;
  IF a IS NOT NULL THEN SELECT coalesce(jsonb_object_agg(key, value), '{}') INTO a FROM jsonb_each(a)
     WHERE key !~ '(cipher|nonce|body_plain|search_tsv|embedding|wrapped_dek|signature|token_hash)'; END IF;
  INSERT INTO public.history (world_id, tbl, row_id, op, before, after, actor, batch_id)
  VALUES (wid, TG_TABLE_NAME, pk, left(TG_OP, 1), b, a,
          nullif(current_setting('app.user_id', true), '')::uuid, bid);
  RETURN NULL;
END $$;

-- 版本号与更新时间（R30）：任何 UPDATE 都自动 version + 1、updated_at = now()
CREATE FUNCTION public.bump_version() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
  NEW := jsonb_populate_record(NEW, jsonb_build_object(
           'version', coalesce((to_jsonb(OLD)->>'version')::int, 0) + 1, 'updated_at', now()));
  RETURN NEW;
END $$;

-- 挂触发器（在全部建表完成后调用，见 17 节）
CREATE PROCEDURE public.attach_triggers() LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE t record; pkcols text;
BEGIN
  FOR t IN
    SELECT c.oid, c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind IN ('r','p') AND NOT c.relispartition
      AND (c.relname = 'world' OR EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = c.oid AND a.attname = 'world_id'))
      AND c.relname NOT IN ('history','entity_embedding','ai_task','ai_suggestion','ai_conversation','rule_violation','notification','job','chapter_para_hash')
  LOOP
    SELECT string_agg(quote_literal(a.attname), ',' ORDER BY k.ord) INTO pkcols
    FROM pg_index i CROSS JOIN LATERAL unnest(i.indkey) WITH ORDINALITY AS k(attnum, ord)
    JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = k.attnum
    WHERE i.indrelid = t.oid AND i.indisprimary;
    EXECUTE format('DROP TRIGGER IF EXISTS zz_history ON public.%I', t.relname);
    EXECUTE format('CREATE TRIGGER zz_history AFTER INSERT OR UPDATE OR DELETE ON public.%I FOR EACH ROW EXECUTE FUNCTION public.write_history(%s)', t.relname, pkcols);
    IF EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = t.oid AND a.attname = 'version')
       AND NOT EXISTS (SELECT 1 FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey)
                       WHERE i.indrelid = t.oid AND i.indisprimary AND a.attname = 'version') THEN   -- 【N6】
      EXECUTE format('DROP TRIGGER IF EXISTS aa_version ON public.%I', t.relname);
      EXECUTE format('CREATE TRIGGER aa_version BEFORE UPDATE ON public.%I FOR EACH ROW EXECUTE FUNCTION public.bump_version()', t.relname);
    END IF;
  END LOOP;
END $$;

-- history：默认分区兜底 + 未来 12 个月分区（R3）；只授权父表（R8）
CREATE TABLE history_default PARTITION OF history DEFAULT;
CREATE PROCEDURE public.ensure_history_partitions(months int DEFAULT 12) LANGUAGE plpgsql
SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE m date := date_trunc('month', now())::date; i int; nm text;
BEGIN
  FOR i IN 0..months LOOP
    nm := 'history_' || to_char(m + (i || ' month')::interval, 'YYYY_MM');
    IF to_regclass('public.' || nm) IS NULL THEN
      -- 默认分区里若已有这个月的数据，先挪出再建分区
      EXECUTE format('CREATE TABLE public.%I (LIKE public.history INCLUDING DEFAULTS)', nm);
      EXECUTE format('WITH moved AS (DELETE FROM public.history_default WHERE at >= %L AND at < %L RETURNING *) INSERT INTO public.%I SELECT * FROM moved',
                     m + (i || ' month')::interval, m + ((i + 1) || ' month')::interval, nm);
      EXECUTE format('ALTER TABLE public.history ATTACH PARTITION public.%I FOR VALUES FROM (%L) TO (%L)',
                     nm, m + (i || ' month')::interval, m + ((i + 1) || ' month')::interval);
      EXECUTE format('REVOKE ALL ON public.%I FROM PUBLIC', nm);
      EXECUTE format('GRANT SELECT ON public.%I TO novel_backup', nm);   -- 【N4】
    END IF;
  END LOOP;
END $$;
ALTER TABLE history ENABLE ROW LEVEL SECURITY;      -- 不 FORCE：触发器以属主身份写入
CREATE POLICY h_read ON history FOR SELECT USING (world_id = ANY((SELECT public.app_user_worlds('viewer'))::uuid[]));

-- 建世界并把自己设为 owner（原子）
CREATE FUNCTION public.create_world(p_id uuid, p_name text) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  INSERT INTO public.world (id, name) VALUES (p_id, p_name);
  INSERT INTO public.world_member (world_id, user_id, role) VALUES (p_id, public.app_uid(), 'owner');
  RETURN p_id;
END $$;
