<script setup lang="ts">
import USelect from '@/components/ui/USelect.vue'
// 正文检索：问题加密后交给 Worker 做向量检索，结果 [{chapter_id, offset, score}] 在浏览器解密，
// 再取对应章节密文本地解密，截取片段显示。
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '@/api/client'
import { b64d, openChapterBody } from '@/crypto'
import { useKeyringStore } from '@/stores/keyring'
import { useWorldStore } from '@/stores/world'
import { startAsk } from './aiStream'

interface Hit { chapter_id: string; offset: number; score: number }
interface Ch { id: string; no: number; title: string; book_id: string; key_version: number; body_rev: number; body_cipher: string | null; body_nonce: string | null; body_plain: string | null }
interface Row extends Hit { no?: number; title?: string; before: string; match: string; after: string; err?: string }

const props = defineProps<{ worldId: string }>()
const world = useWorldStore()
const ring = useKeyringStore()
const router = useRouter()
const q = ref('')
const scope = ref<'book' | 'world'>('world')
const state = ref<'idle' | 'wait' | 'decrypt' | 'done' | 'error'>('idle')
const noDevice = ref(false)
const err = ref('')
const rows = ref<Row[]>([])
let cur: { cancel: () => Promise<void> } | null = null

const kv = computed(() => world.current?.rotation?.to_version ?? world.keyVersion)
const dek = computed(() => (ring.version >= 0 ? ring.getDek(props.worldId, kv.value) : undefined))

async function snippet(h: Hit): Promise<Row> {
  try {
    const c = await api.get<Ch>(`/worlds/${props.worldId}/chapters/${h.chapter_id}`, { quiet: true })
    const d = ring.getDek(props.worldId, c.key_version)
    let text = c.body_plain ?? ''
    if (c.body_cipher && c.body_nonce) {
      if (!d) throw new Error('没有这个章节的密钥版本')
      text = await openChapterBody(d, b64d(c.body_cipher), b64d(c.body_nonce), c.id, c.book_id, c.key_version, c.body_rev)
    }
    const s = Math.max(0, h.offset - 40)
    const len = Math.min(24, Math.max(4, q.value.length))
    return { ...h, no: c.no, title: c.title, before: (s > 0 ? '…' : '') + text.slice(s, h.offset), match: text.slice(h.offset, h.offset + len), after: text.slice(h.offset + len, h.offset + len + 60) + (h.offset + len + 60 < text.length ? '…' : '') }
  } catch (e) {
    return { ...h, before: '', match: '', after: '', err: (e as Error).message }
  }
}
async function run() {
  if (!q.value.trim() || !dek.value) return
  state.value = 'wait'
  noDevice.value = false
  rows.value = []
  err.value = ''
  const s = startAsk(
    { worldId: props.worldId, kind: 'search-body', dek: dek.value, keyVersion: kv.value, question: q.value.trim(), scope: scope.value, bookId: scope.value === 'book' ? world.bookId : null, maxChapter: null },
    {
      onNoDevice: () => (noDevice.value = true),
      onResult: async (plain) => {
        state.value = 'decrypt'
        noDevice.value = false
        const hits = (JSON.parse(plain) as Hit[]).sort((a, b) => b.score - a.score)
        rows.value = await Promise.all(hits.map(snippet))
        state.value = 'done'
      },
      onError: (e) => { state.value = 'error'; err.value = e },
    },
  )
  cur = s
  await s.done
  if (state.value === 'wait') state.value = err.value ? 'error' : 'idle'
  cur = null
}
async function cancel() {
  await cur?.cancel()
  state.value = 'idle'
  noDevice.value = false
}
const open = (r: Row) => router.push({ name: 'chapter-editor', params: { world: props.worldId, id: r.chapter_id } })
</script>

<template>
  <div class="card">
    <h3>正文检索 <span class="muted small">按意思找段落 · 向量库在你自己的电脑上 · 片段在浏览器里解密</span></h3>
    <div v-if="!dek" class="banner">还没有世界密钥，不能检索正文。</div>
    <div class="row">
      <input v-model="q" class="input" style="flex: 1" placeholder="描述你要找的情节，例如：沈砚第一次画出金刚符" aria-label="检索内容" :disabled="!dek" @keydown.enter="run" />
      <USelect v-model="scope" inline aria-label="检索范围"><option value="world">整个世界</option><option value="book">本书</option></USelect>
      <button class="btn pri" :disabled="!dek || !q.trim() || state === 'wait'" @click="run">检索</button>
    </div>
    <div v-if="noDevice" class="banner" style="margin-top: 10px">你的本地 AI 设备未在线，问答需要在你自己的设备上运行。 <button class="btn sm" @click="cancel">取消</button></div>
    <div v-else-if="state === 'wait'" class="muted" style="margin-top: 10px">等待 Worker 检索… <button class="btn sm" @click="cancel">取消</button></div>
    <div v-if="state === 'error'" class="banner err" style="margin-top: 10px">检索失败：{{ err }}</div>
    <div v-if="state === 'done' && !rows.length" class="muted" style="margin-top: 10px">没有找到相近的段落。向量库只包含已执行过「正文向量」任务的章节。</div>
    <div v-for="r in rows" :key="r.chapter_id + r.offset" class="sug" style="margin-top: 10px; cursor: pointer" @click="open(r)">
      <div class="row"><b>第 {{ r.no ?? '?' }} 章</b><span class="muted small">{{ r.title }}</span><span class="pill p-info" style="margin-left: auto">相似度 {{ r.score.toFixed(2) }}</span></div>
      <div v-if="r.err" class="small" style="color: var(--err)">无法解密这一章：{{ r.err }}</div>
      <div v-else class="small" style="margin-top: 4px">{{ r.before }}<mark>{{ r.match }}</mark>{{ r.after }}</div>
    </div>
  </div>
</template>
