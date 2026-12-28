-- 【以 novel_owner 执行】开发中发现的权限缺口（第 1 波联调）

-- 词典版本：editor 改实体名、别名时也要 +1（5.5）；world 的 UPDATE 策略只允许 owner，所以走定义者函数
CREATE FUNCTION public.bump_dict_rev(p_world uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE b text := current_setting('app.batch_id', true);
BEGIN
  IF NOT p_world = ANY(public.app_user_worlds('editor')) THEN RAISE EXCEPTION 'editor only' USING ERRCODE = '42501'; END IF;
  -- 词典版本不是设定内容：不记进同步批次，否则撤销批次会把 dict_rev 回退
  PERFORM set_config('app.batch_id', '', true);
  UPDATE public.world SET dict_rev = dict_rev + 1 WHERE id = p_world;
  PERFORM set_config('app.batch_id', coalesce(b, ''), true);
END $$;

-- 伏笔链节点没有软删除列；editor 也要能删（g_del 只允许 owner）
CREATE FUNCTION public.delete_foreshadow_step(p_world uuid, p_id uuid) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE n int;
BEGIN
  IF NOT p_world = ANY(public.app_user_worlds('editor')) THEN RAISE EXCEPTION 'editor only' USING ERRCODE = '42501'; END IF;
  DELETE FROM public.foreshadow_step WHERE world_id = p_world AND id = p_id;
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n > 0;
END $$;

-- 定义者函数的属主是 novel_owner，而 foreshadow_step 开了 FORCE RLS：给属主单独放行删除（同 J1 的做法）
CREATE POLICY fst_owner_del ON foreshadow_step FOR DELETE TO novel_owner USING (true);

-- 凭邀请注册（16.3：只有带有效邀请时才允许注册）。鉴权连接看不到 invitation，由定义者函数只回答"有效与否"
CREATE FUNCTION public.invitation_valid(p_token_hash text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT EXISTS (SELECT 1 FROM public.invitation
                  WHERE token_hash = p_token_hash AND used_at IS NULL AND revoked_at IS NULL AND expires_at > now())
$$;

REVOKE EXECUTE ON FUNCTION public.bump_dict_rev(uuid), public.delete_foreshadow_step(uuid, uuid), public.invitation_valid(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.bump_dict_rev(uuid), public.delete_foreshadow_step(uuid, uuid) TO novel_app;
GRANT EXECUTE ON FUNCTION public.invitation_valid(text) TO novel_auth;
