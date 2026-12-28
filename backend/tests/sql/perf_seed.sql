\set ON_ERROR_STOP 1
INSERT INTO world (id,name) VALUES ('10000000-0000-0000-0000-000000000003','w3');
INSERT INTO world_member VALUES ('10000000-0000-0000-0000-000000000003','00000000-0000-0000-0000-0000000000a1','owner');
INSERT INTO book (id,world_id,name) VALUES ('20000000-0000-0000-0000-000000000003','10000000-0000-0000-0000-000000000003','b3');
ALTER TABLE relation DISABLE TRIGGER zz_history; ALTER TABLE entity DISABLE TRIGGER zz_history;
INSERT INTO entity (id,world_id,type,name) SELECT ('70000000-0000-0000-0000-'||lpad(g::text,12,'0'))::uuid,'10000000-0000-0000-0000-000000000003','人物','p'||g FROM generate_series(1,5000) g;
-- 幂律：目标点按 floor(5000 * random()^3) 取，制造枢纽节点
INSERT INTO relation (id,world_id,book_id,src,dst,type,chapters)
SELECT gen_random_uuid(),'10000000-0000-0000-0000-000000000003','20000000-0000-0000-0000-000000000003',
  ('70000000-0000-0000-0000-'||lpad(s::text,12,'0'))::uuid, ('70000000-0000-0000-0000-'||lpad(d::text,12,'0'))::uuid,
  't'||(g % 7), int4range(1 + (g % 500), 1001)
FROM (SELECT g, 1 + (g % 5000) AS s, 1 + floor(4999 * random()^3)::int AS d FROM generate_series(1,50000) g) x WHERE s <> d
ON CONFLICT DO NOTHING;
ALTER TABLE relation ENABLE TRIGGER zz_history; ALTER TABLE entity ENABLE TRIGGER zz_history;
ANALYZE relation; ANALYZE entity;
SELECT 'relations=' || count(*) FROM relation WHERE world_id='10000000-0000-0000-0000-000000000003';
SELECT 'hub_degree=' || max(c) FROM (SELECT dst, count(*) c FROM relation GROUP BY dst) z;
