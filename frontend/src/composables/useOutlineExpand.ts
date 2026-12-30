// 列表里的章纲 / 钩子只有前 120 字预览；点「展开全文」时才 GET /chapters/{id} 取全文，取过的缓存起来。
// 只用于显示。要编辑请走 ChapterOutlineModal（它自己 GET 单章），绝不要把预览写回。
import { reactive, ref, type Ref } from 'vue'
import { api } from '@/api/client'
import { truncated } from '@/api/brief'
import { errText } from '@/components/fb/util'

interface Row { id: string; outline_preview?: string | null; outline_len?: number; hook_preview?: string | null }

export function useOutlineExpand(worldId: () => string, onError: (m: string) => void) {
  const full = reactive<Record<string, { outline: string | null; hook: string | null }>>({})
  const expanded = ref(new Set<string>())
  const busy = ref(new Set<string>())
  const add = (s: Ref<Set<string>>, id: string) => (s.value = new Set(s.value).add(id))
  const del = (s: Ref<Set<string>>, id: string) => { const n = new Set(s.value); n.delete(id); s.value = n }

  /** 预览被截断了吗（章纲看 outline_len；钩子没有长度，预览满 120 字就当可能被截断） */
  const isCut = (c: Row) => truncated(c.outline_preview, c.outline_len) || (c.hook_preview?.length ?? 0) >= 120
  async function toggle(c: Row) {
    if (expanded.value.has(c.id)) return del(expanded, c.id)
    if (!full[c.id]) {
      add(busy, c.id)
      try {
        const r = await api.get<{ outline: string | null; hook: string | null }>(`/worlds/${worldId()}/chapters/${c.id}`, { quiet: true })
        full[c.id] = { outline: r.outline, hook: r.hook }
      } catch (e) {
        onError('取章纲失败：' + errText(e))
        return
      } finally {
        del(busy, c.id)
      }
    }
    add(expanded, c.id)
  }
  const outlineOf = (c: Row) => (expanded.value.has(c.id) ? full[c.id]?.outline : c.outline_preview) ?? ''
  const hookOf = (c: Row) => (expanded.value.has(c.id) ? full[c.id]?.hook : c.hook_preview) ?? ''
  /** 数据可能变了（编辑 / 删除后）：丢掉缓存的全文 */
  function clear() {
    for (const k of Object.keys(full)) delete full[k]
    expanded.value = new Set()
  }
  return { expanded, busy, isCut, toggle, outlineOf, hookOf, clear }
}
