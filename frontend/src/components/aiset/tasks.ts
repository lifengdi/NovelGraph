// AI 任务类型：名称与优先级（DEVPLAN 第 5 节）
export const TASK_NAME: Record<string, string> = {
  extract_entities: '实体抽取', extract_relations: '关系抽取', classify: '自动归类', summarize: '章节摘要', soft_conflict: '软冲突提示',
  ooc_check: '人设（OOC）检查', dedup: '重复实体判断', embed_entities: '实体向量', embed_body: '正文向量（只存本地）',
  ask: '设定问答', search_body: '正文检索', sync_chapter: '章节同步', export_full: '完整导出',
}
export const TASK_KINDS = ['extract_entities', 'extract_relations', 'classify', 'summarize', 'soft_conflict', 'ooc_check', 'dedup', 'embed_entities', 'embed_body']
/** 每种任务需要的对象：章节（每章一个任务，payload.chapter_id）和/或设定（payload.entity_ids）。 */
export const TASK_NEEDS: Record<string, { chapter?: boolean; entity?: boolean }> = {
  extract_entities: { chapter: true }, extract_relations: { chapter: true }, summarize: { chapter: true }, soft_conflict: { chapter: true }, embed_body: { chapter: true },
  ooc_check: { chapter: true, entity: true }, classify: { entity: true }, dedup: { entity: true }, embed_entities: { entity: true },
}
export interface AiTask {
  id: number; kind: string; status: string; priority: number; attempts: number; max_attempts: number; error: string | null
  created_at: string; finished_at: string | null; payload: Record<string, unknown>; n_pending: number
}
