-- 领取：只领 queued 或租约过期的；attempts + 1；记下本次 attempt
UPDATE ai_task SET status = 'running', worker_id = :me, attempts = attempts + 1, lease_until = now() + interval '60 seconds'
 WHERE id = (SELECT id FROM ai_task
              WHERE world_id = ANY(:worlds_of_device_owner)
                AND (kind NOT IN ('ask','search_body') OR created_by = :device_owner)   -- 【K15】问答只由提问者的设备处理
                AND (status = 'queued' OR (status = 'running' AND lease_until < now()))
              ORDER BY priority, created_at FOR UPDATE SKIP LOCKED LIMIT 1)
RETURNING id, attempts;
-- 心跳、回传建议、完成：全部带围栏条件，不满足就拒绝（旧 Worker 的迟到回报被丢弃）
UPDATE ai_task SET lease_until = now() + interval '60 seconds'
 WHERE id = :id AND status = 'running' AND worker_id = :me AND attempts = :attempt AND lease_until > now();
INSERT INTO ai_suggestion (world_id, task_id, attempt, seq, kind, target, base_versions, evidence, confidence)
SELECT :w, :id, :attempt, :seq, :kind, :target, :bv, :ev, :conf
 WHERE EXISTS (SELECT 1 FROM ai_task WHERE id = :id AND status = 'running' AND worker_id = :me AND attempts = :attempt AND lease_until > now());
-- 抢占（问答插队）：放回队列且不消耗重试次数
UPDATE ai_task SET status = 'queued', worker_id = NULL, lease_until = NULL, attempts = attempts - 1
 WHERE id = :id AND worker_id = :me AND attempts = :attempt;
