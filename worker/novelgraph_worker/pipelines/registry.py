from .analyze import classify, dedup, ooc_check, soft_conflict, summarize
from .ask import ask, search_body
from .embed import embed_body, embed_entities
from .export_full import export_full
from .extract import extract_entities, extract_relations
from .sync import sync_chapter

HANDLERS = {
    "ask": ask, "search_body": search_body, "sync_chapter": sync_chapter,
    "extract_entities": extract_entities, "extract_relations": extract_relations,
    "classify": classify, "summarize": summarize, "soft_conflict": soft_conflict, "ooc_check": ooc_check,
    "dedup": dedup, "embed_entities": embed_entities, "embed_body": embed_body, "export_full": export_full,
}
INTERACTIVE_KINDS = {"ask", "search_body"}
# 批量任务（优先级 ≥ 7）：只在夜间时段跑；内存压力时暂停（连同 embed_*）
BATCH_KINDS = {"extract_entities", "extract_relations", "classify", "summarize", "soft_conflict", "ooc_check", "dedup"}
PAUSE_ON_PRESSURE = BATCH_KINDS | {"embed_entities", "embed_body"}
# 世界 AI 设置「任务」页里有开关的任务类型（前端 TASK_KINDS）
GATED_KINDS = BATCH_KINDS | {"embed_entities", "embed_body"}
