export interface FsStep { id: string; foreshadow_id: string; chapter_no: number; kind: 'plant' | 'reinforce' | 'payoff'; note: string | null }
export interface FsEntity { id: string; name: string; type: string }
export interface Fs {
  id: string; title: string; category: string | null; importance: '一般' | '重要' | '核心' | null; description: string | null
  plant_note: string | null; payoff_note: string | null; tip: string | null; book_id: string | null
  plant_chapter: number | null; due_chapter: number | null; status: 'open' | 'paid' | 'dropped'; version: number
  entities: FsEntity[]; steps: FsStep[]
}
/** 摘要模式（board?brief=1 / foreshadows?brief=1）：没有 description / plant_note / payoff_note / tip 全文，只有 *_preview（最多 120 字，仅用于显示）。 */
export type FsBrief = Omit<Fs, 'description' | 'plant_note' | 'payoff_note' | 'tip'> & { description_preview: string | null; tip_preview: string | null }
export interface Board { current_chapter: number; pending: FsBrief[]; overdue: FsBrief[]; paid: FsBrief[]; dropped: FsBrief[]; counts: Record<string, number> }
export const CATEGORIES = ['主线谜题', '世界观', '人物秘密', '金手指', '支线', '人情', '能力']
export const STEP_KIND = { plant: '埋设', reinforce: '强化', payoff: '回收' } as const
