-- 软删除的行不进业务索引
CREATE INDEX entity_world_type ON entity (world_id, type) WHERE deleted_at IS NULL;
CREATE INDEX entity_name_prefix ON entity (world_id, name text_pattern_ops) WHERE deleted_at IS NULL;
CREATE INDEX entity_aliases ON entity USING gin (aliases);
CREATE INDEX entity_attrs ON entity USING gin (attrs jsonb_path_ops);
CREATE INDEX entity_tsv ON entity USING gin (search_tsv);
CREATE INDEX chapter_tsv ON chapter USING gin (search_tsv);

CREATE INDEX rel_src ON relation (src, type) WHERE deleted_at IS NULL;
CREATE INDEX rel_dst ON relation (dst, type) WHERE deleted_at IS NULL;
CREATE INDEX rel_book ON relation (book_id) WHERE deleted_at IS NULL;
CREATE INDEX rel_chapters ON relation USING gist (chapters);   -- 审查项 B4：单列 GiST
CREATE INDEX rel_years ON relation USING gist (years);

CREATE INDEX emb_hnsw ON entity_embedding USING hnsw (embedding vector_cosine_ops);
CREATE INDEX event_chapter ON event (chapter_id) WHERE deleted_at IS NULL;
CREATE INDEX state_chapter ON entity_state (chapter_id);
CREATE INDEX task_pick ON ai_task (priority, created_at) WHERE status = 'queued';
