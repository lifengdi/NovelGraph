-- 【以 novel_owner 执行】关闭正文加密（解除加密）：已有正文的加密世界转为明文世界。
-- 流程：owner 调 begin_decrypt() → 浏览器逐章、逐修订解密后以明文上传（事件摘要、状态说明写回明文列）
--      → finish_decrypt() 核对没有任何密文残留后，encrypt_body = false、删除全部 world_key。
-- 解密期间：不许再写任何密文；正文改为只收明文；可以在还没有写入任何明文时取消。
-- 风险（界面会明说）：结束后正文以明文存在云端，云端可以检索；被移除过的成员如果留着旧 DEK，也读不到新写的明文以外的东西——明文本来就靠权限保护。

ALTER TABLE world ADD COLUMN decryption jsonb;          -- 不为空 = 正在解除加密 {started_by, started_at}

-- 世界字段守卫：decryption 只能经函数改；解密结束时（数据里已没有密文）允许关闭 encrypt_body
CREATE OR REPLACE FUNCTION public.world_key_fields_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE no_cipher boolean;
BEGIN
  IF (NEW.key_version IS DISTINCT FROM OLD.key_version OR NEW.rotation IS DISTINCT FROM OLD.rotation
      OR NEW.decryption IS DISTINCT FROM OLD.decryption)
     AND current_user <> 'novel_owner' AND NOT public.app_is_maint() THEN
    RAISE EXCEPTION 'key_version, rotation and decryption change only via their functions' USING ERRCODE = '42501';
  END IF;
  IF NEW.rotation_required IS DISTINCT FROM OLD.rotation_required AND current_user <> 'novel_owner' AND NOT public.app_is_maint() THEN
    RAISE EXCEPTION 'rotation_required changes only via functions' USING ERRCODE = '42501';   -- 【J5】
  END IF;
  IF NEW.encrypt_body IS DISTINCT FROM OLD.encrypt_body THEN
    -- 解密结束：只能由 finish_decrypt()（属主身份）在没有任何密文时把 true 改成 false
    IF OLD.decryption IS NOT NULL AND NEW.decryption IS NULL AND OLD.encrypt_body AND NOT NEW.encrypt_body
       AND current_user = 'novel_owner' THEN
      SELECT NOT EXISTS (SELECT 1 FROM public.chapter c WHERE c.world_id = NEW.id AND (c.body_cipher IS NOT NULL OR c.summary_cipher IS NOT NULL))
         AND NOT EXISTS (SELECT 1 FROM public.chapter_revision r WHERE r.world_id = NEW.id AND r.body_cipher IS NOT NULL)
        INTO no_cipher;
      IF NOT no_cipher THEN
        RAISE EXCEPTION 'ciphertext remains; cannot turn encryption off' USING ERRCODE = '55000';
      END IF;
      RETURN NEW;
    END IF;
    IF OLD.rotation_required OR OLD.rotation IS NOT NULL OR OLD.decryption IS NOT NULL THEN
      RAISE EXCEPTION 'finish the key rotation or decryption before changing encryption' USING ERRCODE = '55006';   -- 【H6】
    END IF;
    IF EXISTS (SELECT 1 FROM public.chapter c WHERE c.world_id = NEW.id AND (c.body_cipher IS NOT NULL OR c.body_plain IS NOT NULL))
       OR EXISTS (SELECT 1 FROM public.chapter_revision r WHERE r.world_id = NEW.id) THEN   -- 【J6】
      RAISE EXCEPTION 'encrypt_body can only change before any chapter body exists (use begin_decrypt)' USING ERRCODE = '55000';   -- 【K9】
    END IF;
  END IF;
  RETURN NEW;
END $$;

-- 正文守卫：解密期间收明文、拒绝新密文
CREATE OR REPLACE FUNCTION public.chapter_key_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE w record; new_cipher boolean;
BEGIN
  SELECT key_version, rotation, encrypt_body, rotation_required, decryption INTO w FROM public.world WHERE id = NEW.world_id;
  new_cipher := (NEW.body_cipher IS NOT NULL OR (to_jsonb(NEW)->>'summary_cipher') IS NOT NULL)
     AND (TG_OP = 'INSERT' OR NEW.body_cipher IS DISTINCT FROM OLD.body_cipher OR NEW.key_version IS DISTINCT FROM OLD.key_version
          OR (TG_OP = 'UPDATE' AND (to_jsonb(NEW)->>'summary_cipher') IS DISTINCT FROM (to_jsonb(OLD)->>'summary_cipher')));
  IF w.decryption IS NOT NULL THEN
    IF new_cipher THEN
      RAISE EXCEPTION 'world % is being decrypted; only plaintext can be written', NEW.world_id USING ERRCODE = '55006';
    END IF;
    RETURN NEW;
  END IF;
  IF w.rotation_required AND w.rotation IS NULL AND NEW.body_cipher IS NOT NULL
     AND (TG_OP = 'INSERT' OR NEW.body_cipher IS DISTINCT FROM OLD.body_cipher) THEN
    RAISE EXCEPTION 'a member was removed; start a key rotation before writing chapters' USING ERRCODE = '55006';   -- 【J5】
  END IF;
  IF w.encrypt_body AND NEW.body_plain IS NOT NULL THEN
    RAISE EXCEPTION 'world % encrypts bodies; body_plain not allowed', NEW.world_id USING ERRCODE = '23514';
  END IF;
  IF new_cipher THEN
    IF w.rotation IS NOT NULL AND NOT NEW.world_id = ANY(public.app_user_worlds('owner')) THEN   -- 【K6】
      RAISE EXCEPTION 'world % is rotating keys; chapters are read-only', NEW.world_id USING ERRCODE = '55006';
    END IF;
    IF NEW.key_version IS DISTINCT FROM coalesce((w.rotation->>'to_version')::int, w.key_version) THEN
      RAISE EXCEPTION 'stale key_version % (expected %)', NEW.key_version,
        coalesce((w.rotation->>'to_version')::int, w.key_version) USING ERRCODE = '40001';
    END IF;
  END IF;
  RETURN NEW;
END $$;

-- 事件摘要、状态说明、问答历史：解密期间不许写新密文
CREATE OR REPLACE FUNCTION public.cipher_version_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE w record; r jsonb := to_jsonb(NEW); c text := TG_ARGV[0]; v text := TG_ARGV[1]; expect int;
BEGIN
  IF r->>c IS NULL THEN RETURN NEW; END IF;
  IF TG_OP = 'UPDATE' AND (to_jsonb(OLD)->>c) IS NOT DISTINCT FROM (r->>c) AND (to_jsonb(OLD)->>v) IS NOT DISTINCT FROM (r->>v) THEN RETURN NEW; END IF;
  SELECT key_version, rotation, rotation_required, decryption INTO w FROM public.world WHERE id = (r->>'world_id')::uuid;
  IF w.decryption IS NOT NULL THEN
    RAISE EXCEPTION 'world is being decrypted; write plaintext instead' USING ERRCODE = '55006';
  END IF;
  IF w.rotation_required AND w.rotation IS NULL THEN
    RAISE EXCEPTION 'a member was removed; start a key rotation before writing encrypted data' USING ERRCODE = '55006';
  END IF;
  expect := coalesce((w.rotation->>'to_version')::int, w.key_version);
  IF (r->>v)::int IS DISTINCT FROM expect THEN
    RAISE EXCEPTION '%.% must use key_version % (got %)', TG_TABLE_NAME, c, expect, r->>v USING ERRCODE = '40001';
  END IF;
  RETURN NEW;
END $$;

-- 开始解除加密：只有 owner；不能在轮换中；世界必须是加密的
CREATE FUNCTION public.begin_decrypt(p_world uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE n int;
BEGIN
  IF NOT p_world = ANY(public.app_user_worlds('owner')) THEN RAISE EXCEPTION 'owner only' USING ERRCODE = '42501'; END IF;
  UPDATE public.world SET decryption = jsonb_build_object('started_by', public.app_uid(), 'started_at', now())
   WHERE id = p_world AND encrypt_body AND rotation IS NULL AND decryption IS NULL;
  GET DIAGNOSTICS n = ROW_COUNT;
  IF n = 0 THEN RAISE EXCEPTION 'world is not encrypted, or a rotation/decryption is in progress' USING ERRCODE = '55006'; END IF;
  -- 排队的问答、正文检索任务的问题是密文，取消
  UPDATE public.ai_task SET status = 'cancelled' WHERE world_id = p_world AND status IN ('queued','running') AND kind IN ('ask','search_body');
  PERFORM public._audit('world.decrypt_begin', p_world::text);
END $$;

-- 取消：只能在还没有写入任何明文正文时
CREATE FUNCTION public.cancel_decrypt(p_world uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  IF NOT p_world = ANY(public.app_user_worlds('owner')) THEN RAISE EXCEPTION 'owner only' USING ERRCODE = '42501'; END IF;
  IF NOT EXISTS (SELECT 1 FROM public.world WHERE id = p_world AND decryption IS NOT NULL) THEN
    RAISE EXCEPTION 'no decryption in progress' USING ERRCODE = '55000';
  END IF;
  IF EXISTS (SELECT 1 FROM public.chapter WHERE world_id = p_world AND body_plain IS NOT NULL)
     OR EXISTS (SELECT 1 FROM public.chapter_revision WHERE world_id = p_world AND body_plain IS NOT NULL) THEN
    RAISE EXCEPTION 'some chapters are already plaintext; finish the decryption instead' USING ERRCODE = '55000';
  END IF;
  UPDATE public.world SET decryption = NULL WHERE id = p_world;
  PERFORM public._audit('world.decrypt_cancel', p_world::text);
END $$;

-- 结束：核对没有密文残留；AI 摘要等派生密文直接丢弃（下次分析时重新生成）；删除全部世界密钥
CREATE FUNCTION public.finish_decrypt(p_world uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  IF NOT p_world = ANY(public.app_user_worlds('owner')) THEN RAISE EXCEPTION 'owner only' USING ERRCODE = '42501'; END IF;
  PERFORM 1 FROM public.world WHERE id = p_world AND decryption IS NOT NULL FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'no decryption in progress' USING ERRCODE = '55000'; END IF;
  IF EXISTS (SELECT 1 FROM public.chapter WHERE world_id = p_world AND body_cipher IS NOT NULL)
     OR EXISTS (SELECT 1 FROM public.chapter_revision WHERE world_id = p_world AND body_cipher IS NOT NULL)
     OR EXISTS (SELECT 1 FROM public.event WHERE world_id = p_world AND summary_cipher IS NOT NULL)
     OR EXISTS (SELECT 1 FROM public.entity_state WHERE world_id = p_world AND note_cipher IS NOT NULL) THEN
    RAISE EXCEPTION 'some chapters, revisions, event summaries or state notes are still encrypted' USING ERRCODE = '55000';
  END IF;
  UPDATE public.chapter SET summary_cipher = NULL, key_version = NULL WHERE world_id = p_world AND (summary_cipher IS NOT NULL OR key_version IS NOT NULL);
  DELETE FROM public.ai_conversation WHERE world_id = p_world;
  UPDATE public.ai_task SET payload = payload - 'cipher' WHERE world_id = p_world AND payload ? 'cipher';
  UPDATE public.ai_suggestion SET status = CASE WHEN status = 'pending' THEN 'stale' ELSE status END, target = target - 'cipher'
   WHERE world_id = p_world AND target ? 'cipher';
  UPDATE public.world SET encrypt_body = false, decryption = NULL, rotation_required = false WHERE id = p_world;
  DELETE FROM public.world_key WHERE world_id = p_world;
  PERFORM public._audit('world.decrypt_finish', p_world::text);
END $$;

-- 轮换与解密互斥；明文世界不能轮换
CREATE OR REPLACE FUNCTION public.begin_rotation(p_world uuid) RETURNS int
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE v int;
BEGIN
  IF NOT p_world = ANY(public.app_user_worlds('owner')) THEN RAISE EXCEPTION 'owner only' USING ERRCODE = '42501'; END IF;
  UPDATE public.world SET
         rotation = jsonb_build_object('to_version', key_version + 1, 'started_by', public.app_uid(), 'started_at', now())
   WHERE id = p_world AND rotation IS NULL AND decryption IS NULL AND encrypt_body RETURNING key_version + 1 INTO v;
  IF v IS NULL THEN RAISE EXCEPTION 'rotation or decryption already in progress, or world not encrypted' USING ERRCODE = '55006'; END IF;
  RETURN v;
END $$;

REVOKE EXECUTE ON FUNCTION public.begin_decrypt(uuid), public.cancel_decrypt(uuid), public.finish_decrypt(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.begin_decrypt(uuid), public.cancel_decrypt(uuid), public.finish_decrypt(uuid) TO novel_app;
