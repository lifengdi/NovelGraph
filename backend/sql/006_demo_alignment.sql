-- D2 大纲
ALTER TABLE book ADD COLUMN core text;                     -- 一句话核心
ALTER TABLE book ADD COLUMN theme text;
ALTER TABLE book ADD COLUMN main_line text;
ALTER TABLE book ADD COLUMN sub_lines jsonb NOT NULL DEFAULT '[]';   -- [{"name":"情感线","desc":"…"}]
ALTER TABLE book ADD COLUMN writing_rules text[] NOT NULL DEFAULT '{}';

CREATE TABLE outline_volume (
  id         uuid PRIMARY KEY,
  world_id   uuid NOT NULL REFERENCES world,
  book_id    uuid NOT NULL REFERENCES book,
  seq        int NOT NULL,
  name       text NOT NULL,
  chapters   int4range NOT NULL,                  -- [1,121)
  map_note   text, realm_note text, enemy_note text, goal text, hook text,
  version    int NOT NULL DEFAULT 1,
  deleted_at timestamptz
);
CREATE UNIQUE INDEX outline_volume_seq ON outline_volume (book_id, seq) WHERE deleted_at IS NULL;   -- 【R20】
CREATE TABLE outline_arc (
  id         uuid PRIMARY KEY,
  world_id   uuid NOT NULL REFERENCES world,
  volume_id  uuid NOT NULL REFERENCES outline_volume,
  chapters   int4range NOT NULL,
  name       text NOT NULL,
  summary    text,
  version    int NOT NULL DEFAULT 1,
  deleted_at timestamptz
);
ALTER TABLE chapter ADD COLUMN hook text;                  -- 章末钩子
ALTER TABLE chapter ADD COLUMN requirements text[] NOT NULL DEFAULT '{}';   -- 写作要求
ALTER TABLE chapter ADD COLUMN pov_entity uuid REFERENCES entity;           -- 视角人物
ALTER TABLE chapter ADD COLUMN target_words int;
-- 只有章纲、还没写正文的章节：body_cipher 和 body_plain 都为空

-- D3 设定档案
ALTER TABLE entity ADD COLUMN profile jsonb NOT NULL DEFAULT '{}';   -- {"background","personality":[],"motive"}
ALTER TABLE entity ADD COLUMN secret text;                            -- 隐藏设定（剧透）

-- D4 地图区域
ALTER TABLE map_feature ADD COLUMN name text;
ALTER TABLE map_feature ADD COLUMN label_pos jsonb;                   -- [x, y]

-- D5 伏笔详情
ALTER TABLE foreshadow ADD COLUMN category text;
ALTER TABLE foreshadow ADD COLUMN importance text CHECK (importance IN ('一般','重要','核心'));
ALTER TABLE foreshadow ADD COLUMN description text;
ALTER TABLE foreshadow ADD COLUMN plant_note text;
ALTER TABLE foreshadow ADD COLUMN payoff_note text;
ALTER TABLE foreshadow ADD COLUMN tip text;
ALTER TABLE foreshadow ADD COLUMN book_id uuid REFERENCES book;
ALTER TABLE foreshadow ADD COLUMN plant_chapter int;                  -- 冗余，便于看板排序；以 plant_event 为准
CREATE TABLE foreshadow_step (                                        -- 伏笔链：埋设 → 强化 → 回收
  id            uuid PRIMARY KEY,
  world_id      uuid NOT NULL REFERENCES world,
  foreshadow_id uuid NOT NULL REFERENCES foreshadow,
  chapter_no    int NOT NULL,
  kind          text NOT NULL CHECK (kind IN ('plant','reinforce','payoff')),
  note          text
);
CREATE TABLE foreshadow_entity (
  world_id      uuid NOT NULL REFERENCES world,
  foreshadow_id uuid NOT NULL REFERENCES foreshadow,
  entity_id     uuid NOT NULL REFERENCES entity,
  deleted_at    timestamptz,                   -- 【N9】
  PRIMARY KEY (foreshadow_id, entity_id)
);

-- D6 世界信息
ALTER TABLE world ADD COLUMN description text;
ALTER TABLE world ADD COLUMN genre text;

-- 新表套用 3.4 的 RLS 策略与 3.4 的历史触发器（由 Alembic 统一生成）
CREATE INDEX outline_volume_book ON outline_volume (book_id) WHERE deleted_at IS NULL;
CREATE INDEX outline_arc_volume ON outline_arc (volume_id) WHERE deleted_at IS NULL;
CREATE INDEX foreshadow_step_fs ON foreshadow_step (foreshadow_id);
