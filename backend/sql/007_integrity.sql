-- 【以 novel_owner 执行】收尾迁移：全部建表完成后执行（顺序：3.2 → 3.3 → 3.4 → 16.9 → 16.13 → 本节）

-- ===== 补充表 =====
CREATE TABLE chapter_para_hash (                         -- R29：段落哈希，用于只分析改动段落
  world_id   uuid NOT NULL REFERENCES world,
  chapter_id uuid NOT NULL REFERENCES chapter,
  version    int NOT NULL,
  hashes     bytea[] NOT NULL,                           -- 每段 HMAC(K_hash, 段落)
  PRIMARY KEY (chapter_id, version)
);

-- ===== 跨世界引用约束（R10）：被引用表加 (world_id, id) 唯一键，引用方改为复合外键 =====
ALTER TABLE entity         ADD CONSTRAINT entity_wid  UNIQUE (world_id, id);
ALTER TABLE chapter        ADD CONSTRAINT chapter_wid UNIQUE (world_id, id);
ALTER TABLE book           ADD CONSTRAINT book_wid    UNIQUE (world_id, id);
ALTER TABLE event          ADD CONSTRAINT event_wid   UNIQUE (world_id, id);
ALTER TABLE outline_volume ADD CONSTRAINT ov_wid      UNIQUE (world_id, id);
ALTER TABLE foreshadow     ADD CONSTRAINT fs_wid      UNIQUE (world_id, id);
ALTER TABLE map_layer      ADD CONSTRAINT ml_wid      UNIQUE (world_id, id);
ALTER TABLE ai_task        ADD CONSTRAINT task_wid    UNIQUE (world_id, id);
ALTER TABLE relation      ADD CONSTRAINT rel_src_w  FOREIGN KEY (world_id, src)        REFERENCES entity  (world_id, id),
                          ADD CONSTRAINT rel_dst_w  FOREIGN KEY (world_id, dst)        REFERENCES entity  (world_id, id),
                          ADD CONSTRAINT rel_book_w FOREIGN KEY (world_id, book_id)    REFERENCES book    (world_id, id);
ALTER TABLE appearance    ADD CONSTRAINT app_ent_w  FOREIGN KEY (world_id, entity_id)  REFERENCES entity  (world_id, id),
                          ADD CONSTRAINT app_book_w FOREIGN KEY (world_id, book_id)    REFERENCES book    (world_id, id);
ALTER TABLE chapter       ADD CONSTRAINT ch_book_w  FOREIGN KEY (world_id, book_id)    REFERENCES book    (world_id, id),
                          ADD CONSTRAINT ch_pov_w   FOREIGN KEY (world_id, pov_entity) REFERENCES entity  (world_id, id);
ALTER TABLE event         ADD CONSTRAINT ev_ch_w    FOREIGN KEY (world_id, chapter_id) REFERENCES chapter (world_id, id),
                          ADD CONSTRAINT ev_loc_w   FOREIGN KEY (world_id, location_id) REFERENCES entity (world_id, id);
ALTER TABLE event_role    ADD CONSTRAINT er_ev_w    FOREIGN KEY (world_id, event_id)   REFERENCES event   (world_id, id),
                          ADD CONSTRAINT er_ent_w   FOREIGN KEY (world_id, entity_id)  REFERENCES entity  (world_id, id);
ALTER TABLE entity_state  ADD CONSTRAINT es_ent_w   FOREIGN KEY (world_id, entity_id)  REFERENCES entity  (world_id, id),
                          ADD CONSTRAINT es_ch_w    FOREIGN KEY (world_id, chapter_id) REFERENCES chapter (world_id, id);
ALTER TABLE entity_embedding ADD CONSTRAINT emb_ent_w FOREIGN KEY (world_id, entity_id) REFERENCES entity (world_id, id);
ALTER TABLE chapter_revision ADD CONSTRAINT rev_ch_w  FOREIGN KEY (world_id, chapter_id) REFERENCES chapter (world_id, id);
ALTER TABLE chapter_para_hash ADD CONSTRAINT ph_ch_w  FOREIGN KEY (world_id, chapter_id) REFERENCES chapter (world_id, id);
ALTER TABLE foreshadow    ADD CONSTRAINT fs_plant_w  FOREIGN KEY (world_id, plant_event)  REFERENCES event (world_id, id),
                          ADD CONSTRAINT fs_payoff_w FOREIGN KEY (world_id, payoff_event) REFERENCES event (world_id, id),
                          ADD CONSTRAINT fs_book_w   FOREIGN KEY (world_id, book_id)      REFERENCES book  (world_id, id);
ALTER TABLE foreshadow_step   ADD CONSTRAINT fst_fs_w FOREIGN KEY (world_id, foreshadow_id) REFERENCES foreshadow (world_id, id);
ALTER TABLE foreshadow_entity ADD CONSTRAINT fse_fs_w FOREIGN KEY (world_id, foreshadow_id) REFERENCES foreshadow (world_id, id),
                              ADD CONSTRAINT fse_e_w  FOREIGN KEY (world_id, entity_id)     REFERENCES entity     (world_id, id);
ALTER TABLE outline_volume ADD CONSTRAINT ov_book_w FOREIGN KEY (world_id, book_id)   REFERENCES book (world_id, id);
ALTER TABLE outline_arc    ADD CONSTRAINT oa_vol_w  FOREIGN KEY (world_id, volume_id) REFERENCES outline_volume (world_id, id);
ALTER TABLE map_layer      ADD CONSTRAINT ml_par_w  FOREIGN KEY (world_id, parent_id) REFERENCES map_layer (world_id, id);
ALTER TABLE map_feature    ADD CONSTRAINT mf_lay_w  FOREIGN KEY (world_id, layer_id)  REFERENCES map_layer (world_id, id),
                           ADD CONSTRAINT mf_ent_w  FOREIGN KEY (world_id, entity_id) REFERENCES entity (world_id, id),
                           ADD CONSTRAINT mf_book_w FOREIGN KEY (world_id, book_id)   REFERENCES book (world_id, id);
ALTER TABLE ai_suggestion  ADD CONSTRAINT sug_task_w FOREIGN KEY (world_id, task_id)  REFERENCES ai_task (world_id, id);
ALTER TABLE sync_batch     ADD CONSTRAINT sb_ch_w    FOREIGN KEY (world_id, chapter_id) REFERENCES chapter (world_id, id);
-- 【M13】世界密钥只能包给成员，引用的公钥编号必须真实存在
ALTER TABLE world_key ADD CONSTRAINT wk_member FOREIGN KEY (world_id, user_id) REFERENCES world_member (world_id, user_id),
                      ADD CONSTRAINT wk_rcpt_key FOREIGN KEY (user_id, recipient_key_no) REFERENCES user_public_key (user_id, key_no),
                      ADD CONSTRAINT wk_wrap_key FOREIGN KEY (wrapped_by, wrapper_key_no) REFERENCES user_public_key (user_id, key_no);

-- ===== 排他约束（R19）=====
ALTER TABLE appearance ADD CONSTRAINT app_no_overlap
  EXCLUDE USING gist (entity_id WITH =, book_id WITH =, chapters WITH &&) WHERE (deleted_at IS NULL);
ALTER TABLE relation ADD CONSTRAINT rel_no_dup
  EXCLUDE USING gist (src WITH =, dst WITH =, type WITH =,
                      coalesce(book_id, '00000000-0000-0000-0000-000000000000'::uuid) WITH =,
                      coalesce(chapters, years, '(,)'::int4range) WITH &&)
  WHERE (deleted_at IS NULL);

-- ===== 正文守卫（R23 N17 N19 K6）：只能用当前密钥版本；轮换期间只有现任 owner 能写；加密世界不许写明文；移除成员后先轮换 =====
CREATE FUNCTION public.chapter_key_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE w record;
BEGIN
  SELECT key_version, rotation, encrypt_body, rotation_required INTO w FROM public.world WHERE id = NEW.world_id;
  IF w.rotation_required AND w.rotation IS NULL AND NEW.body_cipher IS NOT NULL
     AND (TG_OP = 'INSERT' OR NEW.body_cipher IS DISTINCT FROM OLD.body_cipher) THEN
    RAISE EXCEPTION 'a member was removed; start a key rotation before writing chapters' USING ERRCODE = '55006';   -- 【J5】
  END IF;
  IF w.encrypt_body AND NEW.body_plain IS NOT NULL THEN
    RAISE EXCEPTION 'world % encrypts bodies; body_plain not allowed', NEW.world_id USING ERRCODE = '23514';
  END IF;
  IF (NEW.body_cipher IS NOT NULL OR (to_jsonb(NEW)->>'summary_cipher') IS NOT NULL)
     AND (TG_OP = 'INSERT' OR NEW.body_cipher IS DISTINCT FROM OLD.body_cipher OR NEW.key_version IS DISTINCT FROM OLD.key_version
          OR (TG_OP = 'UPDATE' AND (to_jsonb(NEW)->>'summary_cipher') IS DISTINCT FROM (to_jsonb(OLD)->>'summary_cipher'))) THEN   -- 【J4】
    IF w.rotation IS NOT NULL AND NOT NEW.world_id = ANY(public.app_user_worlds('owner')) THEN   -- 【K6】轮换期间只有现任 owner 能写
      RAISE EXCEPTION 'world % is rotating keys; chapters are read-only', NEW.world_id USING ERRCODE = '55006';
    END IF;
    IF NEW.key_version IS DISTINCT FROM coalesce((w.rotation->>'to_version')::int, w.key_version) THEN
      RAISE EXCEPTION 'stale key_version % (expected %)', NEW.key_version,
        coalesce((w.rotation->>'to_version')::int, w.key_version) USING ERRCODE = '40001';
    END IF;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER ab_key_guard BEFORE INSERT OR UPDATE ON chapter            -- 【M2】任何更新都检查（含只改 body_plain）
  FOR EACH ROW EXECUTE FUNCTION public.chapter_key_guard();
CREATE TRIGGER ab_key_guard BEFORE INSERT OR UPDATE ON chapter_revision
  FOR EACH ROW EXECUTE FUNCTION public.chapter_key_guard();

-- ===== 公钥不可修改（R2）=====
CREATE FUNCTION public.forbid_update() RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN RAISE EXCEPTION '% is append-only', TG_TABLE_NAME; END $$;
CREATE TRIGGER no_update BEFORE UPDATE ON user_public_key FOR EACH ROW EXECUTE FUNCTION public.forbid_update();

-- ===== 章节改号（R20）：先置为负数再写回，避开非延迟唯一索引 =====
CREATE FUNCTION public.chapter_shift(p_book uuid, p_from int, p_delta int) RETURNS int
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE n int;
BEGIN
  IF EXISTS (SELECT 1 FROM public.chapter WHERE book_id = p_book AND no >= p_from AND no + p_delta < 1 AND deleted_at IS NULL) THEN
    RAISE EXCEPTION 'chapter number would drop below 1' USING ERRCODE = '23514';   -- 【M15】
  END IF;
  UPDATE public.chapter SET no = -(no + p_delta) WHERE book_id = p_book AND no >= p_from AND deleted_at IS NULL;
  GET DIAGNOSTICS n = ROW_COUNT;
  UPDATE public.chapter SET no = -no WHERE book_id = p_book AND no < 0;
  RETURN n;
END $$;

-- ===== 图遍历（R16 N3）：逐层 BFS；每个节点按"不同邻居"限额并稳定排序；超限即标截断；每层工作量 O(p_max_nodes) =====
CREATE FUNCTION public.graph_neighbors(p_world uuid, p_start uuid, p_depth int, p_book uuid, p_n int, p_year int,
    p_types text[] DEFAULT NULL, p_sym text[] DEFAULT '{}', p_dir text DEFAULT 'both',
    p_max_nodes int DEFAULT 2000, p_max_degree int DEFAULT 200)
RETURNS TABLE (node uuid, depth int, truncated boolean)
LANGUAGE plpgsql STABLE SET search_path = pg_catalog, public, pg_temp SET plan_cache_mode = force_custom_plan AS $$
DECLARE frontier uuid[] := ARRAY[p_start]; visited uuid[] := ARRAY[p_start]; nxt uuid[];
        d int := 0; cut boolean := false; partial boolean := false; over boolean; remaining int; per int;
BEGIN
  IF NOT p_world = ANY(public.app_user_worlds('viewer')) THEN RETURN; END IF;   -- 【M16】
  node := p_start; depth := 0; truncated := false; RETURN NEXT;
  WHILE d < least(p_depth, 6) AND cardinality(frontier) > 0 LOOP
    d := d + 1;
    remaining := p_max_nodes - cardinality(visited);
    -- 剩余名额比前沿还少时，只展开前沿的前一部分（按 uuid 排序，结果稳定），每层工作量 O(p_max_nodes)
    IF cardinality(frontier) > greatest(remaining, 50) THEN
      frontier := (SELECT array_agg(x) FROM (SELECT x FROM unnest(frontier) x ORDER BY x LIMIT greatest(remaining, 50)) q);
      partial := true;
    END IF;
    -- 每个前沿节点最多取 per 个"不同邻居"（不是边数）；超出就记为截断【N3】
    per := least(p_max_degree, greatest(3, ceil(remaining * 2.0 / cardinality(frontier))::int));
    WITH e AS (
      SELECT r.src AS f, r.dst AS nb FROM public.relation r
       WHERE r.src = ANY(frontier) AND r.world_id = p_world AND r.deleted_at IS NULL
         AND (p_dir IN ('out','both') OR r.type = ANY(p_sym))
         AND (p_types IS NULL OR r.type = ANY(p_types))
         AND ((r.book_id = p_book AND (r.chapters IS NULL OR r.chapters @> p_n))
           OR (r.book_id IS NULL AND (r.years IS NULL OR p_year IS NULL OR r.years @> p_year)))
      UNION
      SELECT r.dst, r.src FROM public.relation r
       WHERE r.dst = ANY(frontier) AND r.world_id = p_world AND r.deleted_at IS NULL
         AND (p_dir IN ('in','both') OR r.type = ANY(p_sym))
         AND (p_types IS NULL OR r.type = ANY(p_types))
         AND ((r.book_id = p_book AND (r.chapters IS NULL OR r.chapters @> p_n))
           OR (r.book_id IS NULL AND (r.years IS NULL OR p_year IS NULL OR r.years @> p_year)))
    ), ranked AS (
      SELECT nb, row_number() OVER (PARTITION BY f ORDER BY nb) AS rn
        FROM e WHERE nb NOT IN (SELECT unnest(visited))
    )
    SELECT (SELECT array_agg(nb ORDER BY nb) FROM (SELECT DISTINCT nb FROM ranked WHERE rn <= per) q),
           coalesce(bool_or(rn > per), false)
      INTO nxt, over FROM ranked;
    IF over THEN partial := true; END IF;              -- 有节点的邻居没取全：继续往下展开，但结果标为截断
    IF nxt IS NULL THEN EXIT; END IF;
    IF cardinality(nxt) > remaining THEN nxt := nxt[1:remaining]; cut := true; END IF;
    visited := visited || nxt; frontier := nxt;
    RETURN QUERY SELECT e.id, d, (cut OR partial) FROM public.entity e WHERE e.id = ANY(nxt) AND e.deleted_at IS NULL;
    IF cut THEN EXIT; END IF;
  END LOOP;
END $$;
CREATE INDEX rel_src_live ON relation (src) WHERE deleted_at IS NULL;
CREATE INDEX rel_dst_live ON relation (dst) WHERE deleted_at IS NULL;

-- ===== 接受邀请（R7）：invitation 只 ENABLE 不 FORCE，由定义者函数校验并原子写入 =====
CREATE FUNCTION public.accept_invitation(p_token_hash text) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE inv record; me uuid := public.app_uid();
BEGIN
  IF EXISTS (SELECT 1 FROM public.invitation i JOIN public.world_member m ON m.world_id = i.world_id AND m.user_id = me
             WHERE i.token_hash = p_token_hash) THEN
    RAISE EXCEPTION 'already a member of this world' USING ERRCODE = '23505';   -- 【M15】不消耗令牌
  END IF;
  UPDATE public.invitation SET used_by = me, used_at = now()
   WHERE token_hash = p_token_hash AND used_at IS NULL AND revoked_at IS NULL AND expires_at > now()
   RETURNING world_id, role INTO inv;                     -- 并发两次只有一次能改到
  IF inv IS NULL THEN RAISE EXCEPTION 'invitation invalid, used, revoked or expired' USING ERRCODE = '28000'; END IF;
  INSERT INTO public.world_member (world_id, user_id, role) VALUES (inv.world_id, me, inv.role)
    ON CONFLICT (world_id, user_id) DO NOTHING;
  RETURN inv.world_id;
END $$;

-- ===== 首次初始化只能成功一次（R24）=====
CREATE FUNCTION public.setup_initialize(p_id uuid, p_username text, p_hash text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  PERFORM pg_advisory_xact_lock(hashtext('novelgraph.setup'));
  INSERT INTO public.system_setting (key, value) VALUES ('initialized', 'true'::jsonb)
    ON CONFLICT (key) DO NOTHING;
  IF NOT FOUND THEN RAISE EXCEPTION 'already initialized' USING ERRCODE = '42710'; END IF;
  INSERT INTO public.app_user (id, username, password_hash, is_admin) VALUES (p_id, p_username, p_hash, true);
END $$;

-- ===== 第 2 轮整改补充（N4 N7 N10 N11 N17–N22）=====

-- 公钥：只能本人经鉴权连接写，key_no 必须连续，安全码由数据库按公钥重算【N7】
CREATE FUNCTION public.user_public_key_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  IF NOT public.app_is_maint() AND NEW.user_id IS DISTINCT FROM public.app_uid() THEN
    RAISE EXCEPTION 'can only add your own public key' USING ERRCODE = '42501';
  END IF;
  IF NEW.key_no <> coalesce((SELECT max(k.key_no) FROM public.user_public_key k WHERE k.user_id = NEW.user_id), 0) + 1 THEN
    RAISE EXCEPTION 'key_no must be max + 1' USING ERRCODE = '23514';
  END IF;
  NEW.fingerprint := encode(substring(sha256(NEW.ecdh_pub || NEW.sign_pub) from 1 for 20), 'hex');
  RETURN NEW;
END $$;
CREATE TRIGGER upk_guard BEFORE INSERT ON user_public_key FOR EACH ROW EXECUTE FUNCTION public.user_public_key_guard();


-- 事件摘要、状态说明：密文必须带当前密钥版本【J4】
CREATE FUNCTION public.cipher_version_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE w record; r jsonb := to_jsonb(NEW); c text := TG_ARGV[0]; v text := TG_ARGV[1]; expect int;
BEGIN
  IF r->>c IS NULL THEN RETURN NEW; END IF;
  IF TG_OP = 'UPDATE' AND (to_jsonb(OLD)->>c) IS NOT DISTINCT FROM (r->>c) AND (to_jsonb(OLD)->>v) IS NOT DISTINCT FROM (r->>v) THEN RETURN NEW; END IF;
  SELECT key_version, rotation INTO w FROM public.world WHERE id = NEW.world_id;
  expect := coalesce((w.rotation->>'to_version')::int, w.key_version);
  IF (r->>v)::int IS DISTINCT FROM expect THEN
    RAISE EXCEPTION '%.% must use key_version % (got %)', TG_TABLE_NAME, c, expect, r->>v USING ERRCODE = '40001';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER ab_cipher_guard BEFORE INSERT OR UPDATE ON event
  FOR EACH ROW EXECUTE FUNCTION public.cipher_version_guard('summary_cipher', 'summary_key_version');
CREATE TRIGGER ab_cipher_guard BEFORE INSERT OR UPDATE ON entity_state
  FOR EACH ROW EXECUTE FUNCTION public.cipher_version_guard('note_cipher', 'note_key_version');

-- 发起与结束轮换：只有 owner【N19】
CREATE FUNCTION public.begin_rotation(p_world uuid) RETURNS int
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE v int;
BEGIN
  IF NOT p_world = ANY(public.app_user_worlds('owner')) THEN RAISE EXCEPTION 'owner only' USING ERRCODE = '42501'; END IF;
  UPDATE public.world SET
         rotation = jsonb_build_object('to_version', key_version + 1, 'started_by', public.app_uid(), 'started_at', now())
   WHERE id = p_world AND rotation IS NULL RETURNING key_version + 1 INTO v;
  IF v IS NULL THEN RAISE EXCEPTION 'rotation already in progress' USING ERRCODE = '55006'; END IF;
  RETURN v;
END $$;
CREATE FUNCTION public.finish_rotation(p_world uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE tv int;
BEGIN
  IF NOT p_world = ANY(public.app_user_worlds('owner')) THEN RAISE EXCEPTION 'owner only' USING ERRCODE = '42501'; END IF;   -- 【K6】
  SELECT (rotation->>'to_version')::int INTO tv FROM public.world WHERE id = p_world FOR UPDATE;
  IF tv IS NULL THEN RAISE EXCEPTION 'no rotation in progress' USING ERRCODE = '55000'; END IF;
  -- 【M5 K5】所有用世界密钥加密的数据都必须已是新版本，否则删掉旧 world_key 后永远解不开
  IF EXISTS (SELECT 1 FROM public.chapter WHERE world_id = p_world AND (body_cipher IS NOT NULL OR summary_cipher IS NOT NULL) AND key_version <> tv)
     OR EXISTS (SELECT 1 FROM public.chapter_revision WHERE world_id = p_world AND body_cipher IS NOT NULL AND key_version <> tv)
     OR EXISTS (SELECT 1 FROM public.event WHERE world_id = p_world AND summary_cipher IS NOT NULL AND summary_key_version <> tv)
     OR EXISTS (SELECT 1 FROM public.entity_state WHERE world_id = p_world AND note_cipher IS NOT NULL AND note_key_version <> tv) THEN
    RAISE EXCEPTION 'some encrypted data is not re-encrypted yet' USING ERRCODE = '55000';
  END IF;
  -- 【K7】每个成员都要有新版本的 world_key
  IF EXISTS (SELECT 1 FROM public.world_member m WHERE m.world_id = p_world
               AND NOT EXISTS (SELECT 1 FROM public.world_key k WHERE k.world_id = p_world AND k.user_id = m.user_id AND k.key_version = tv)) THEN
    RAISE EXCEPTION 'some members have no key for the new version' USING ERRCODE = '55000';
  END IF;
  -- 旧密钥加密、还没处理的东西作废：待审建议标 stale，排队的问答与正文检索任务取消（可以重新生成）
  UPDATE public.ai_suggestion SET status = 'stale' WHERE world_id = p_world AND status = 'pending' AND target ? 'cipher';
  UPDATE public.ai_task SET status = 'cancelled' WHERE world_id = p_world AND status IN ('queued','running') AND kind IN ('ask','search_body');
  -- 【J2 J4】旧密钥加密、不再需要的密文直接删除：问答历史、已结束任务的问题、已处理建议的说明
  DELETE FROM public.ai_conversation WHERE world_id = p_world AND key_version <> tv;
  UPDATE public.ai_task SET payload = payload - 'cipher' WHERE world_id = p_world AND payload ? 'cipher' AND status <> 'queued';
  UPDATE public.ai_suggestion SET target = target - 'cipher' WHERE world_id = p_world AND status <> 'pending' AND target ? 'cipher';
  -- 【J5】待轮换标记在结束时才清除（取消轮换不清除）；轮换途中又移除了成员（tainted）就保持标记，需要再轮换一次
  UPDATE public.world SET key_version = tv, rotation = NULL,
         rotation_required = coalesce((rotation->>'tainted')::boolean, false) WHERE id = p_world;
  DELETE FROM public.world_key WHERE world_id = p_world AND key_version < tv;
END $$;

-- 取消轮换：任何现任 owner，且还没有任何数据用新版本加密【M5 K6】
CREATE FUNCTION public.cancel_rotation(p_world uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE tv int := (SELECT (rotation->>'to_version')::int FROM public.world WHERE id = p_world);
BEGIN
  IF NOT p_world = ANY(public.app_user_worlds('owner')) THEN RAISE EXCEPTION 'owner only' USING ERRCODE = '42501'; END IF;   -- 【K6】
  IF tv IS NULL THEN RAISE EXCEPTION 'no rotation in progress' USING ERRCODE = '55000'; END IF;
  IF EXISTS (SELECT 1 FROM public.chapter WHERE world_id = p_world AND key_version = tv)
     OR EXISTS (SELECT 1 FROM public.chapter_revision WHERE world_id = p_world AND key_version = tv)
     OR EXISTS (SELECT 1 FROM public.event WHERE world_id = p_world AND summary_key_version = tv)
     OR EXISTS (SELECT 1 FROM public.entity_state WHERE world_id = p_world AND note_key_version = tv) THEN
    RAISE EXCEPTION 'data already re-encrypted; finish the rotation instead' USING ERRCODE = '55000';
  END IF;
  UPDATE public.world SET rotation = NULL WHERE id = p_world;
  DELETE FROM public.world_key WHERE world_id = p_world AND key_version = tv;
END $$;

-- 密钥版本和轮换状态只能经上面的函数改，owner 也不能直接 UPDATE world【M5】
CREATE FUNCTION public.world_key_fields_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  IF (NEW.key_version IS DISTINCT FROM OLD.key_version OR NEW.rotation IS DISTINCT FROM OLD.rotation)
     AND current_user <> 'novel_owner' AND NOT public.app_is_maint() THEN
    RAISE EXCEPTION 'key_version and rotation change only via rotation functions' USING ERRCODE = '42501';
  END IF;
  IF NEW.rotation_required IS DISTINCT FROM OLD.rotation_required AND current_user <> 'novel_owner' AND NOT public.app_is_maint() THEN
    RAISE EXCEPTION 'rotation_required changes only via functions' USING ERRCODE = '42501';   -- 【J5】
  END IF;
  IF NEW.encrypt_body IS DISTINCT FROM OLD.encrypt_body AND (EXISTS (
       SELECT 1 FROM public.chapter c WHERE c.world_id = NEW.id AND (c.body_cipher IS NOT NULL OR c.body_plain IS NOT NULL))
     OR EXISTS (SELECT 1 FROM public.chapter_revision r WHERE r.world_id = NEW.id)) THEN   -- 【J6】修订也算
    RAISE EXCEPTION 'encrypt_body can only change before any chapter body exists' USING ERRCODE = '55000';   -- 【K9】
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER ab_world_guard BEFORE UPDATE ON world FOR EACH ROW EXECUTE FUNCTION public.world_key_fields_guard();

-- 移除成员：先删他的世界密钥，再删成员行；之后前端必须发起一次轮换（6.2）【K8】
CREATE FUNCTION public.remove_member(p_world uuid, p_user uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  IF NOT p_world = ANY(public.app_user_worlds('owner')) THEN RAISE EXCEPTION 'owner only' USING ERRCODE = '42501'; END IF;
  IF NOT EXISTS (SELECT 1 FROM public.world_member WHERE world_id = p_world AND user_id = p_user) THEN
    RAISE EXCEPTION 'not a member' USING ERRCODE = '02000';
  END IF;
  DELETE FROM public.world_key WHERE world_id = p_world AND user_id = p_user;
  DELETE FROM public.world_member WHERE world_id = p_world AND user_id = p_user;
  DELETE FROM public.ai_conversation WHERE world_id = p_world AND user_id = p_user;          -- 【J5】
  UPDATE public.job SET status = 'cancelled', result_key = NULL                            -- 导出文件作废
   WHERE world_id = p_world AND created_by = p_user AND status <> 'done' OR (world_id = p_world AND created_by = p_user AND kind = 'export');
  UPDATE public.world SET rotation_required = true,                                         -- 开始轮换前正文只读
         rotation = CASE WHEN rotation IS NULL THEN NULL ELSE rotation || '{"tainted": true}' END   -- 轮换途中移除：这次轮换结束后还要再轮换
   WHERE id = p_world;
  PERFORM public._audit('member.remove', p_world::text || ':' || p_user::text);
END $$;

-- 清除请求：通知该世界其他 owner（等待期 24 小时内任何 owner 都可取消）【J3】
CREATE FUNCTION public.job_purge_notice() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  IF NEW.kind = 'purge_world' THEN
    INSERT INTO public.notification (user_id, world_id, kind, title)
    SELECT m.user_id, NEW.world_id, 'purge_requested', '有 owner 申请清除这个世界，24 小时后执行，期间可以取消'
      FROM public.world_member m WHERE m.world_id = NEW.world_id AND m.role = 'owner';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER job_notice AFTER INSERT ON job FOR EACH ROW EXECUTE FUNCTION public.job_purge_notice();
-- 业务连接改任务：身份列不可改；清除、注销请求只能改成 cancelled（防止改 created_at 绕过等待期）【J3】
CREATE FUNCTION public.job_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  IF public.app_is_maint() OR current_user = 'novel_owner' THEN RETURN NEW; END IF;
  IF (NEW.id, NEW.world_id, NEW.kind, NEW.params, NEW.created_by, NEW.created_at)
     IS DISTINCT FROM (OLD.id, OLD.world_id, OLD.kind, OLD.params, OLD.created_by, OLD.created_at) THEN
    RAISE EXCEPTION 'job identity columns are immutable' USING ERRCODE = '42501';
  END IF;
  IF OLD.kind IN ('purge_world','delete_account') AND (OLD.status <> 'queued' OR NEW.status <> 'cancelled') THEN
    RAISE EXCEPTION 'only a queued request can be cancelled' USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER job_guard BEFORE UPDATE ON job FOR EACH ROW EXECUTE FUNCTION public.job_guard();

-- 每个世界至少保留一个 owner【N18】
CREATE FUNCTION public.keep_one_owner() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  IF public.app_is_maint() AND current_setting('app.purging', true) = 'on' THEN RETURN coalesce(NEW, OLD); END IF;   -- 清除世界
  PERFORM 1 FROM public.world WHERE id = OLD.world_id FOR NO KEY UPDATE;   -- 【M7】串行化同一世界的成员变更
  IF OLD.role = 'owner' AND (TG_OP = 'DELETE' OR NEW.role <> 'owner')
     AND NOT EXISTS (SELECT 1 FROM public.world_member m WHERE m.world_id = OLD.world_id AND m.role = 'owner'
                       AND m.user_id <> OLD.user_id)
     AND EXISTS (SELECT 1 FROM public.world w WHERE w.id = OLD.world_id) THEN
    RAISE EXCEPTION 'a world must keep at least one owner' USING ERRCODE = '23514';
  END IF;
  RETURN coalesce(NEW, OLD);
END $$;
CREATE TRIGGER keep_owner BEFORE UPDATE OR DELETE ON world_member FOR EACH ROW EXECUTE FUNCTION public.keep_one_owner();

-- 给别人发通知：调用者和接收者必须在同一世界【N10】
CREATE FUNCTION public.notify(p_user uuid, p_world uuid, p_kind text, p_title text, p_link text DEFAULT NULL) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  IF NOT p_world = ANY(public.app_user_worlds('viewer'))
     OR NOT EXISTS (SELECT 1 FROM public.world_member m WHERE m.world_id = p_world AND m.user_id = p_user) THEN
    RAISE EXCEPTION 'not in the same world' USING ERRCODE = '42501';
  END IF;
  INSERT INTO public.notification (user_id, world_id, kind, title, link) VALUES (p_user, p_world, p_kind, left(p_title, 200), p_link);
END $$;

-- 审计只经函数写，操作者取当前会话用户，不能伪造【N20】
ALTER TABLE audit_log ADD COLUMN source text;        -- 【K13】写入来源：novel_app / novel_auth / novel_cron
CREATE FUNCTION public._audit(p_action text, p_target text DEFAULT NULL, p_ip inet DEFAULT NULL) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  IF p_action !~ '^[a-z][a-z_.]{2,40}$' THEN RAISE EXCEPTION 'bad audit action' USING ERRCODE = '22023'; END IF;
  INSERT INTO public.audit_log (actor, action, target, ip, source)
  VALUES (nullif(current_setting('app.user_id', true), '')::uuid, p_action, left(p_target, 300), p_ip, session_user);
END $$;
-- 对外的 audit()：敏感动作只能由各自的定义者函数经 _audit() 写入【J7】
CREATE FUNCTION public.audit(p_action text, p_target text DEFAULT NULL, p_ip inet DEFAULT NULL) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  IF p_action ~ '^(world\.purge|user\.anonymize|member\.|key\.|rotation\.|setup\.|admin\.)' THEN
    RAISE EXCEPTION 'reserved audit action' USING ERRCODE = '42501';
  END IF;
  PERFORM public._audit(p_action, p_target, p_ip);
END $$;

-- 清除世界（由 novel_cron 执行 owner 申请、已过 24 小时等待期的清除任务）【N11 J3】
CREATE PROCEDURE public.purge_world(p_world uuid, p_job uuid DEFAULT NULL) LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE t text; j record;
BEGIN
  IF NOT public.app_is_maint() THEN RAISE EXCEPTION 'maintenance role only' USING ERRCODE = '42501'; END IF;
  -- 【J3】执行时再核验：任务有效、已过 24 小时等待期、发起人此刻仍是 owner；否则任务失败
  SELECT * INTO j FROM public.job WHERE id = p_job FOR UPDATE;
  IF j IS NULL OR j.kind <> 'purge_world' OR j.world_id IS DISTINCT FROM p_world OR j.status <> 'queued'
     OR j.created_at > now() - interval '24 hours'
     OR NOT EXISTS (SELECT 1 FROM public.world_member m WHERE m.world_id = p_world AND m.user_id = j.created_by AND m.role = 'owner') THEN
    UPDATE public.job SET status = 'failed', error = 'purge not authorized at execution time' WHERE id = p_job;
    RETURN;
  END IF;
  PERFORM set_config('app.purging', 'on', true);          -- 【M17】只对本事务、只对维护身份生效
  DELETE FROM public.history WHERE world_id = p_world;
  UPDATE public.job SET world_id = NULL, params = params || jsonb_build_object('purged_world', p_world) WHERE id = p_job;   -- 【K12】保留触发它的任务
  FOREACH t IN ARRAY ARRAY['ai_suggestion','ai_task','ai_conversation','rule_violation','rule','schema_def','chapter_para_hash',
      'chapter_revision','sync_batch','entity_embedding','foreshadow_entity','foreshadow_step','foreshadow','event_role','entity_state',
      'appearance','map_feature','map_layer','relation','event','outline_arc','outline_volume','chapter','entity','book','world_key',
      'invitation','notification','job'] LOOP
    EXECUTE format('DELETE FROM public.%I WHERE world_id = $1', t) USING p_world;
  END LOOP;
  DELETE FROM public.world_member WHERE world_id = p_world;
  DELETE FROM public.world WHERE id = p_world;
  PERFORM public._audit('world.purge', p_world::text);
END $$;

-- 注销用户 = 匿名化（不硬删，避免破坏他人数据里的引用）【N11】
CREATE PROCEDURE public.anonymize_user(p_user uuid, p_job uuid DEFAULT NULL) LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE j record; w uuid;
BEGIN
  IF NOT public.app_is_maint() THEN RAISE EXCEPTION 'maintenance role only' USING ERRCODE = '42501'; END IF;
  IF p_job IS NOT NULL THEN                                   -- 【J3】执行时核验任务
    SELECT * INTO j FROM public.job WHERE id = p_job FOR UPDATE;
    IF j IS NULL OR j.kind <> 'delete_account' OR j.status <> 'queued' OR j.created_by <> p_user OR j.params->>'user_id' <> p_user::text THEN
      UPDATE public.job SET status = 'failed', error = 'not authorized' WHERE id = p_job; RETURN;
    END IF;
  END IF;
  -- 【J9】他持有过这些世界的密钥：标记待轮换并通知 owner
  FOR w IN SELECT world_id FROM public.world_member WHERE user_id = p_user LOOP
    UPDATE public.world SET rotation_required = true,
           rotation = CASE WHEN rotation IS NULL THEN NULL ELSE rotation || '{"tainted": true}' END WHERE id = w;
    INSERT INTO public.notification (user_id, world_id, kind, title)
    SELECT m.user_id, w, 'rotation_required', '有成员注销了账号，请轮换世界密钥' FROM public.world_member m WHERE m.world_id = w AND m.role = 'owner' AND m.user_id <> p_user;
  END LOOP;
  IF EXISTS (SELECT 1 FROM public.world_member m WHERE m.user_id = p_user AND m.role = 'owner'
               AND NOT EXISTS (SELECT 1 FROM public.world_member o WHERE o.world_id = m.world_id AND o.role = 'owner' AND o.user_id <> p_user)) THEN
    RAISE EXCEPTION 'transfer or delete worlds you solely own first' USING ERRCODE = '23514';
  END IF;
  DELETE FROM public.world_key WHERE user_id = p_user;
  DELETE FROM public.world_member WHERE user_id = p_user;
  DELETE FROM public.user_session WHERE user_id = p_user;
  UPDATE public.ai_task SET worker_id = NULL WHERE worker_id IN (SELECT d.id FROM public.device_token d WHERE d.user_id = p_user);   -- 【M4】
  DELETE FROM public.device_token WHERE user_id = p_user;
  DELETE FROM public.totp_backup_code WHERE user_id = p_user;
  DELETE FROM public.user_keypair WHERE user_id = p_user;
  DELETE FROM public.notification WHERE user_id = p_user;
  DELETE FROM public.user_setting WHERE user_id = p_user;
  DELETE FROM public.ai_conversation WHERE user_id = p_user;
  -- 【M4】匿名用户名用完整 id，避免重名；【K1】注释单独成行，不吞掉后面的赋值
  UPDATE public.app_user SET username = 'deleted-' || replace(id::text, '-', ''), password_hash = '!', totp_secret = NULL,
         disabled = true WHERE id = p_user;
  PERFORM public._audit('user.anonymize', p_user::text);
END $$;

-- ===== 生成策略、挂触发器、建分区 =====
CALL public.apply_rls();
CALL public.attach_triggers();
CALL public.ensure_history_partitions(12);

-- 例外表的策略
ALTER TABLE world_key ENABLE ROW LEVEL SECURITY; ALTER TABLE world_key FORCE ROW LEVEL SECURITY;
CREATE POLICY wk_read ON world_key FOR SELECT USING ((SELECT public.app_is_maint()) OR user_id = (SELECT public.app_uid())
                                                   OR world_id = ANY((SELECT public.app_user_worlds('owner'))::uuid[]));
CREATE POLICY wk_ins  ON world_key FOR INSERT WITH CHECK (world_id = ANY((SELECT public.app_user_worlds('owner'))::uuid[]) AND wrapped_by = (SELECT public.app_uid()));
CREATE POLICY wk_del  ON world_key FOR DELETE USING (world_id = ANY((SELECT public.app_user_worlds('owner'))::uuid[]));
ALTER TABLE ai_conversation ENABLE ROW LEVEL SECURITY; ALTER TABLE ai_conversation FORCE ROW LEVEL SECURITY;
-- 【J1 J2】问答历史不跟着轮换（结束轮换时删除旧版本的问答历史，界面事先提示）；
-- 定义者函数（属主 novel_owner）需要看到全部行才能检查和清理，给属主单独放行
CREATE POLICY ac_owner ON ai_conversation FOR ALL TO novel_owner USING (true) WITH CHECK (true);
CREATE POLICY t_owner  ON ai_task         FOR ALL TO novel_owner USING (true) WITH CHECK (true);
CREATE POLICY ac_self ON ai_conversation FOR ALL USING ((SELECT public.app_is_maint()) OR user_id = (SELECT public.app_uid()))
                                         WITH CHECK (user_id = (SELECT public.app_uid()) AND world_id = ANY((SELECT public.app_user_worlds('viewer'))::uuid[]));
ALTER TABLE job ENABLE ROW LEVEL SECURITY; ALTER TABLE job FORCE ROW LEVEL SECURITY;
-- 【J10】读：创建者 + 世界 owner；写：按类型；改：创建者，或世界 owner 取消清除请求（job_guard 限定只能改成 cancelled）；删：只有创建者
CREATE POLICY job_read ON job FOR SELECT USING ((SELECT public.app_is_maint()) OR created_by = (SELECT public.app_uid())
                                          OR (world_id IS NOT NULL AND world_id = ANY((SELECT public.app_user_worlds('owner'))::uuid[])));
CREATE POLICY job_ins ON job FOR INSERT
  WITH CHECK ((SELECT public.app_is_maint()) OR (created_by = (SELECT public.app_uid()) AND CASE kind   -- 【K3】按类型限制
      WHEN 'purge_world'    THEN world_id = ANY((SELECT public.app_user_worlds('owner'))::uuid[])   -- 一期只有 owner 能申请，管理员不能清除别人的世界
      WHEN 'delete_account' THEN world_id IS NULL AND params->>'user_id' = (SELECT public.app_uid())::text
      WHEN 'backup'         THEN current_user = 'novel_auth' AND world_id IS NULL     -- 管理员接口（应用层另校验 is_admin）
      WHEN 'restore'        THEN current_user = 'novel_auth' AND world_id IS NULL
      ELSE world_id IS NULL OR world_id = ANY((SELECT public.app_user_worlds('editor'))::uuid[]) END));
CREATE POLICY job_upd ON job FOR UPDATE
  USING ((SELECT public.app_is_maint()) OR created_by = (SELECT public.app_uid())
         OR (kind = 'purge_world' AND world_id = ANY((SELECT public.app_user_worlds('owner'))::uuid[])))
  WITH CHECK ((SELECT public.app_is_maint()) OR created_by = (SELECT public.app_uid())
         OR (kind = 'purge_world' AND status = 'cancelled' AND world_id = ANY((SELECT public.app_user_worlds('owner'))::uuid[])));
CREATE POLICY job_del ON job FOR DELETE USING ((SELECT public.app_is_maint()) OR created_by = (SELECT public.app_uid()));

-- viewer 也能提问、做正文检索（只限这两类任务）【N21】
CREATE POLICY t_ask_ins ON ai_task FOR INSERT WITH CHECK (kind IN ('ask','search_body') AND world_id = ANY((SELECT public.app_user_worlds('viewer'))::uuid[]));
CREATE POLICY t_ask_upd ON ai_task FOR UPDATE USING (kind IN ('ask','search_body') AND world_id = ANY((SELECT public.app_user_worlds('viewer'))::uuid[]))
                                       WITH CHECK (kind IN ('ask','search_body') AND world_id = ANY((SELECT public.app_user_worlds('viewer'))::uuid[]));
-- 账号类表按连接分开【N22】：业务连接只看本人和同世界成员；鉴权连接看全部账号（登录时要按用户名查），私钥密文只看本人
ALTER TABLE app_user ENABLE ROW LEVEL SECURITY;
CREATE POLICY u_app  ON app_user FOR SELECT TO novel_app USING (id = (SELECT public.app_uid())
   OR id IN (SELECT m.user_id FROM public.world_member m WHERE m.world_id = ANY((SELECT public.app_user_worlds('viewer'))::uuid[])));
CREATE POLICY u_auth ON app_user FOR ALL TO novel_auth USING (true) WITH CHECK (true);
ALTER TABLE user_keypair ENABLE ROW LEVEL SECURITY;
CREATE POLICY kp_self ON user_keypair FOR ALL TO novel_auth USING (user_id = (SELECT public.app_uid())) WITH CHECK (user_id = (SELECT public.app_uid()));
CREATE POLICY kp_maint ON user_keypair FOR SELECT TO novel_backup USING (true);
CREATE POLICY u_maint  ON app_user     FOR SELECT TO novel_backup USING (true);   -- 【M1】否则备份里没有账号，恢复时外键失败
-- 【M13】问答和正文检索任务只有提问者本人（及其设备）能看、能改
CREATE POLICY t_ask_own ON ai_task AS RESTRICTIVE FOR ALL
  USING (kind NOT IN ('ask','search_body') OR created_by = (SELECT public.app_uid()) OR (SELECT public.app_is_maint())
         OR current_user = 'novel_owner')
  WITH CHECK (kind NOT IN ('ask','search_body') OR created_by = (SELECT public.app_uid()) OR (SELECT public.app_is_maint())
              OR current_user = 'novel_owner');   -- 【K4 J1】

-- ===== 授权（R9）=====
-- 业务连接：所有业务表 DML；不含账号类表、审计表、历史分区
DO $$ DECLARE t text; BEGIN
  FOR t IN SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
           WHERE n.nspname = 'public' AND c.relkind IN ('r','p') AND NOT c.relispartition
             AND c.relname NOT IN ('app_user','user_session','device_token','login_attempt','totp_backup_code',
                                   'user_keypair','system_setting','audit_log','history','user_public_key')
  LOOP EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON public.%I TO novel_app', t); END LOOP;
END $$;
GRANT SELECT ON history TO novel_app;
-- 【M14】规则执行的只读身份：业务表只读（仍受 RLS 约束）
DO $$ DECLARE t text; BEGIN
  FOR t IN SELECT c.relname FROM pg_class c WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r','p') AND NOT c.relispartition
             AND c.relname NOT IN ('app_user','user_session','device_token','login_attempt','totp_backup_code','user_keypair','system_setting','audit_log')
  LOOP EXECUTE format('GRANT SELECT ON public.%I TO novel_ro', t); END LOOP;
END $$;                                  -- 只读，插入只经触发器
GRANT SELECT (id, username, is_admin, disabled) ON app_user TO novel_app;   -- 不含密码哈希、TOTP（R1）
GRANT SELECT ON user_public_key TO novel_app;                          -- 公钥：业务连接只读【N7】
-- 审计只经 audit() 函数写，不直接授 INSERT【N20】
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO novel_app;
-- 鉴权连接：账号类表
GRANT SELECT, INSERT, UPDATE, DELETE ON app_user, user_session, device_token, login_attempt, totp_backup_code, user_keypair TO novel_auth;
GRANT SELECT ON audit_log TO novel_auth;                               -- 管理员查看
GRANT SELECT, INSERT ON user_public_key TO novel_auth;
GRANT SELECT ON system_setting TO novel_auth;
GRANT SELECT, INSERT ON job TO novel_auth;                             -- 【K2 J3】管理员发起备份、恢复；本人发起清除世界（须是 owner）、注销自己
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO novel_auth;
-- 备份：全部只读（含分区、序列），可见全部行靠 novel_maint 身份
GRANT SELECT ON ALL TABLES IN SCHEMA public TO novel_backup;
GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO novel_backup;
-- 函数与存储过程：先收回 PUBLIC，再按需授权【N14】
REVOKE EXECUTE ON ALL ROUTINES IN SCHEMA public FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.app_is_maint(), public.app_uid(), public.app_user_worlds(text) TO novel_app, novel_auth, novel_backup, novel_ro;
GRANT EXECUTE ON FUNCTION public.create_world(uuid, text), public.accept_invitation(text),
                          public.chapter_shift(uuid, int, int),
                          public.graph_neighbors(uuid, uuid, int, uuid, int, int, text[], text[], text, int, int) TO novel_app;
GRANT EXECUTE ON FUNCTION public.setup_initialize(uuid, text, text) TO novel_auth;
GRANT EXECUTE ON FUNCTION public.notify(uuid, uuid, text, text, text), public.begin_rotation(uuid), public.finish_rotation(uuid), public.cancel_rotation(uuid) TO novel_app;
GRANT EXECUTE ON FUNCTION public.audit(text, text, inet) TO novel_app, novel_auth;
-- public._audit() 不授权给任何登录角色，只被定义者函数调用【J7】
GRANT EXECUTE ON FUNCTION public.user_public_key_guard(), public.keep_one_owner() TO novel_app, novel_auth;
GRANT EXECUTE ON PROCEDURE public.purge_world(uuid, uuid), public.anonymize_user(uuid, uuid), public.ensure_history_partitions(int) TO novel_cron;
GRANT EXECUTE ON FUNCTION public.remove_member(uuid, uuid) TO novel_app;
-- 以后新建的对象自动带上备份权限、函数默认不对 PUBLIC 开放【N4 N14】；迁移连接后先 SET ROLE novel_owner，保证属主一致【N15】
ALTER DEFAULT PRIVILEGES FOR ROLE novel_owner IN SCHEMA public GRANT SELECT ON TABLES TO novel_backup;
ALTER DEFAULT PRIVILEGES FOR ROLE novel_owner IN SCHEMA public GRANT SELECT ON SEQUENCES TO novel_backup;
ALTER DEFAULT PRIVILEGES FOR ROLE novel_owner IN SCHEMA public REVOKE EXECUTE ON ROUTINES FROM PUBLIC;
-- novel_app 的业务表权限：每次迁移结束重跑本节的授权块（幂等），不用默认权限，避免账号类新表被误授权
GRANT EXECUTE ON FUNCTION public.write_history(), public.bump_version(), public.chapter_key_guard(), public.forbid_update() TO novel_app, novel_auth;
