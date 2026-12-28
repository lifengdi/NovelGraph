// 各类密文的 AAD（crypto.md 第 5 节）。全部用 | 连接。
export const aad = {
  chapter: (chapterId: string, bookId: string, keyVersion: number, bodyRev: number) => `chapter|${chapterId}|${bookId}|${keyVersion}|${bodyRev}`,
  chapterSummary: (chapterId: string, keyVersion: number) => `chapter.summary|${chapterId}|${keyVersion}`,
  revision: (chapterId: string, version: number, keyVersion: number) => `revision|${chapterId}|${version}|${keyVersion}`,
  eventSummary: (eventId: string, keyVersion: number) => `event.summary|${eventId}|${keyVersion}`,
  stateNote: (entityId: string, chapterId: string, keyVersion: number) => `state.note|${entityId}|${chapterId}|${keyVersion}`,
  conversation: (id: string | number, userId: string, keyVersion: number) => `conversation|${id}|${userId}|${keyVersion}`,
  /** 块序号：提问 payload 为 0，回答第 i 块 i≥1，search_body 结果为 1。 */
  task: (taskId: number | string, seq: number, keyVersion: number) => `task|${taskId}|${seq}|${keyVersion}`,
  suggestion: (taskId: number | string, attempt: number, seq: number, keyVersion: number) => `suggestion|${taskId}|${attempt}|${seq}|${keyVersion}`,
  index: (worldId: string, shard: number) => `index|${worldId}|${shard}`,
}
