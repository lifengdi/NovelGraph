-- 【以 novel_owner 执行】关系图：不按章节切片时（p_n 为空）也包含书内关系；不指定书时（p_book 为空）包含所有书的关系。
-- 原来 p_n 为空时 chapters @> NULL 为 NULL，书内关系全部被排除，关系图只剩"位于""亲属"这类全局关系。
CREATE OR REPLACE FUNCTION public.graph_neighbors(p_world uuid, p_start uuid, p_depth int, p_book uuid, p_n int, p_year int,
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
         AND ((r.book_id IS NOT NULL AND (p_book IS NULL OR r.book_id = p_book)
                AND (p_n IS NULL OR r.chapters IS NULL OR r.chapters @> p_n))
           OR (r.book_id IS NULL AND (r.years IS NULL OR p_year IS NULL OR r.years @> p_year)))
      UNION
      SELECT r.dst, r.src FROM public.relation r
       WHERE r.dst = ANY(frontier) AND r.world_id = p_world AND r.deleted_at IS NULL
         AND (p_dir IN ('in','both') OR r.type = ANY(p_sym))
         AND (p_types IS NULL OR r.type = ANY(p_types))
         AND ((r.book_id IS NOT NULL AND (p_book IS NULL OR r.book_id = p_book)
                AND (p_n IS NULL OR r.chapters IS NULL OR r.chapters @> p_n))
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
