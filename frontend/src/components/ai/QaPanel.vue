<script setup lang="ts">
import USelect from '@/components/ui/USelect.vue'
// 设定问答（对照 demo app4.js say()）：问题在浏览器用世界密钥加密，经网关转给你自己的 Worker，回答逐块解密显示。
import { computed, nextTick, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useMessage } from 'naive-ui'
import { api } from '@/api/client'
import { aad, b64d, b64e, openText, sealText } from '@/crypto'
import { useKeyringStore } from '@/stores/keyring'
import { useSessionStore } from '@/stores/session'
import { useWorldStore } from '@/stores/world'
import { startAsk, type Source } from './aiStream'

interface Msg { role: 'u' | 'a'; text: string; sources?: Source[]; state?: 'wait' | 'stream' | 'done' | 'error' | 'cancel'; taskId?: number; noDevice?: boolean; err?: string }
interface Conv { id: string; created_at: string; key_version: number; cipher: string; nonce: string }
interface HistItem { id: string; at: string; q: string; a: string; sources: Source[]; scope?: string }

const props = defineProps<{ worldId: string; settings: Record<string, any> }>()
const world = useWorldStore()
const ring = useKeyringStore()
const session = useSessionStore()
const router = useRouter()
const msg = useMessage()

const chat = ref<Msg[]>([{ role: 'a', text: `你好。我只在「${world.current?.name ?? ''}」里检索，回答会标出处。问题和回答都在浏览器里加密，云端只转发密文。`, state: 'done' }])
const q = ref('')
const scope = ref<'book' | 'world'>('book')
const guard = ref(true)
const maxCh = ref<number | null>(null)
const save = ref(false)
const busy = ref(false)
const box = ref<HTMLElement>()
let cur: { cancel: () => Promise<void> } | null = null

const kv = computed(() => world.current?.rotation?.to_version ?? world.keyVersion)
const dek = computed(() => (ring.version >= 0 ? ring.getDek(props.worldId, kv.value) : undefined))
const unavailable = computed(() => (!world.current?.encrypt_body ? '本世界没有开启正文加密，问答需要世界密钥。' : !dek.value ? '还没有拿到世界密钥（口令未解锁，或所有者还没有授权你）。' : ''))
const entNames = ref<Record<string, string>>({})

onMounted(async () => {
  scope.value = props.settings.ai?.ask_scope === 'world' ? 'world' : 'book'
  guard.value = props.settings.ai?.spoiler_guard !== false
  if (world.bookId) {
    const cs = await api.get<{ no: number }[]>(`/worlds/${props.worldId}/chapters`, { query: { book: world.bookId, limit: 500 }, quiet: true }).catch(() => [])
    maxCh.value = cs.length ? Math.max(...cs.map((c) => c.no)) : null
  }
  await loadHistory()
})

async function names(src: Source[]) {
  await Promise.all(src.filter((s) => s.kind === 'entity' && !entNames.value[s.id]).map(async (s) => {
    try {
      entNames.value[s.id] = (await api.get<{ entity: { name: string } }>(`/worlds/${props.worldId}/entities/${s.id}`, { quiet: true })).entity.name
    } catch {
      entNames.value[s.id] = '（已删除）'
    }
  }))
}
const scroll = () => nextTick(() => box.value && (box.value.scrollTop = box.value.scrollHeight))

async function ask() {
  const text = q.value.trim()
  if (!text || busy.value || !dek.value) return
  q.value = ''
  busy.value = true
  chat.value.push({ role: 'u', text })
  const a: Msg = { role: 'a', text: '', state: 'wait' }
  chat.value.push(a)
  const m = chat.value[chat.value.length - 1]
  void scroll()
  const s = startAsk(
    { worldId: props.worldId, kind: 'ask', dek: dek.value, keyVersion: kv.value, question: text, scope: scope.value, bookId: scope.value === 'book' ? world.bookId : null, maxChapter: guard.value ? maxCh.value : null },
    {
      onTask: (id) => (m.taskId = id),
      onNoDevice: () => (m.noDevice = true),
      onText: (t) => { m.text = t; m.state = 'stream'; void scroll() },
      onDone: async (src) => { m.sources = src; m.state = 'done'; m.noDevice = false; await names(src); if (save.value) await saveConv(text, m.text, src); void scroll() },
      onError: (e) => { m.state = 'error'; m.err = e },
    },
  )
  cur = s
  await s.done
  if (m.state === 'wait' || m.state === 'stream') m.state = m.err ? 'error' : 'cancel'
  busy.value = false
  cur = null
}
async function cancel() {
  await cur?.cancel()
  msg.info('已取消')
}

// ---------- 问答历史（浏览器加密后保存） ----------
const hist = ref<HistItem[]>([])
const histErr = ref('')
async function loadHistory() {
  try {
    const rows = await api.get<Conv[]>(`/worlds/${props.worldId}/ai/conversations`, { quiet: true })
    const out: HistItem[] = []
    let bad = 0
    for (const r of rows) {
      const d = ring.getDek(props.worldId, r.key_version)
      if (!d || !session.user) { bad++; continue }
      try {
        const j = JSON.parse(await openText(d, b64d(r.cipher), b64d(r.nonce), aad.conversation(r.id, session.user.id, r.key_version)))
        out.push({ id: r.id, at: r.created_at, q: j.q, a: j.a, sources: j.sources ?? [], scope: j.scope })
      } catch {
        bad++
      }
    }
    hist.value = out
    histErr.value = bad ? `有 ${bad} 条历史无法解密（密钥版本不匹配）` : ''
  } catch {
    hist.value = []
  }
}
async function saveConv(question: string, answer: string, sources: Source[]) {
  if (!dek.value || !session.user) return
  const id = crypto.randomUUID()
  const s = await sealText(dek.value, JSON.stringify({ q: question, a: answer, sources, scope: scope.value }), aad.conversation(id, session.user.id, kv.value))
  try {
    await api.post(`/worlds/${props.worldId}/ai/conversations`, { id, cipher: b64e(s.cipher), nonce: b64e(s.nonce), key_version: kv.value })
    await loadHistory()
  } catch (e) {
    msg.error('保存问答历史失败：' + (e as Error).message)
  }
}
async function delConv(id: string) {
  await api.del(`/worlds/${props.worldId}/ai/conversations/${id}`)
  hist.value = hist.value.filter((h) => h.id !== id)
}
function replay(h: HistItem) {
  chat.value = [...chat.value, { role: 'u', text: h.q }, { role: 'a', text: h.a, sources: h.sources, state: 'done' }]
  void names(h.sources)
  void scroll()
}
function link(s: Source) {
  if (s.kind === 'entity') void router.push({ name: 'entity-detail', params: { world: props.worldId, id: s.id } })
  else if (s.kind === 'chapter') void router.push({ name: 'chapter-editor', params: { world: props.worldId, id: s.id } })
}
const srcLabel = (s: Source) => (s.kind === 'chapter' ? `第${s.no ?? '?'}章` : entNames.value[s.id] ?? '设定')
</script>

<template>
  <div class="grid qa-grid">
    <div class="card">
      <h3 class="qa-title">设定问答 <span class="muted small">只在「{{ world.current?.name }}」里检索 · 回答经加密转发</span></h3>
      <div v-if="unavailable" class="banner">{{ unavailable }}</div>
      <div ref="box" class="chat" aria-live="polite">
        <div v-for="(m, i) in chat" :key="i" class="msg" :class="m.role">
          <div class="bub" :class="{ err: m.state === 'error' }">
            <template v-if="m.role === 'a' && m.state === 'wait' && !m.noDevice"><span class="muted">等待 Worker：全文 + 语义 + 关系图一跳…</span></template>
            <span class="txt">{{ m.text }}</span>
            <div v-if="m.noDevice && m.state !== 'done'" class="banner" style="margin: 6px 0 0">
              你的本地 AI 设备未在线，问答需要在你自己的设备上运行。
              <button class="btn sm" @click="cancel">取消</button>
              <router-link :to="{ name: 'ai-settings', params: { world: worldId } }" class="small">去添加设备</router-link>
            </div>
            <div v-if="m.state === 'error'" class="small" style="color: var(--err)">出错：{{ m.err }}</div>
            <div v-if="m.state === 'cancel'" class="small muted">（已取消）</div>
            <div v-if="m.state === 'stream' || (m.state === 'wait' && !m.noDevice && m.taskId)" class="small"><button class="btn sm" @click="cancel">停止</button></div>
            <div v-if="m.sources?.length" class="small" style="margin-top: 6px">
              出处：<a v-for="s in m.sources" :key="s.kind + s.id" href="#" class="cite" @click.prevent="link(s)">[{{ srcLabel(s) }}]</a>
              <span class="muted"> 依据：设定 {{ m.sources.filter((s) => s.kind === 'entity').length }} 条、章节 {{ m.sources.filter((s) => s.kind === 'chapter').length }} 条</span>
            </div>
          </div>
        </div>
      </div>
      <div class="row" style="margin: 8px 0 4px">
        <USelect v-model="scope" inline aria-label="检索范围"><option value="book">本书{{ world.book ? `《${world.book.name}》` : '' }}</option><option value="world">整个世界</option></USelect>
        <label class="small"><input v-model="guard" type="checkbox" /> 防剧透：只用第
          <input v-model.number="maxCh" class="btn" type="number" min="0" style="width: 70px" :disabled="!guard" aria-label="最大章节" /> 章及之前的设定</label>
        <label class="small" style="margin-left: auto"><input v-model="save" type="checkbox" /> 保存到问答历史（浏览器加密）</label>
      </div>
      <div class="row ask-bar">
        <input v-model="q" class="input" style="flex: 1" placeholder="问点什么，例如：沈砚在结丹前用过哪些防御法宝？" aria-label="问题" :disabled="!!unavailable" @keydown.enter="ask" />
        <button class="btn pri" :disabled="busy || !q.trim() || !!unavailable" @click="ask">提问</button>
      </div>
    </div>
    <div class="card">
      <h3>问答历史 <span class="muted small">只有你自己能看</span></h3>
      <div v-if="histErr" class="small muted">{{ histErr }}</div>
      <div v-if="!hist.length" class="small muted">没有保存的问答。勾选「保存到问答历史」后，问答会加密保存。</div>
      <div v-for="h in hist" :key="h.id" class="sug" style="cursor: pointer" @click="replay(h)">
        <div class="small"><b>{{ h.q.length > 40 ? h.q.slice(0, 40) + '…' : h.q }}</b></div>
        <div class="small muted">{{ new Date(h.at).toLocaleString() }}
          <button class="btn sm" style="float: right" aria-label="删除这条问答" @click.stop="delConv(h.id)">删除</button></div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.chat { height: 380px; overflow: auto; border: 1px solid var(--line); border-radius: 8px; padding: 10px; background: var(--panel2); }
.msg { display: flex; margin-bottom: 8px; }
.msg.u { justify-content: flex-end; }
.bub { max-width: 86%; padding: 8px 12px; border-radius: 10px; background: var(--panel); border: 1px solid var(--line); }
.msg.u .bub { background: var(--brand); color: #fff; border-color: var(--brand); }
.bub.err { border-color: var(--err); }
.qa-grid { grid-template-columns: minmax(0, 1fr) 260px; align-items: start; }
.ask-bar { flex-wrap: nowrap; }
.ask-bar .input { min-width: 0; }
@media (max-width: 1199px) { .qa-grid { grid-template-columns: minmax(0, 1fr) 220px; } }
@media (max-width: 767px) {
  .qa-grid { grid-template-columns: minmax(0, 1fr); }
  .qa-title .small { display: block; margin-top: 2px; }
  .chat { height: auto; min-height: 200px; max-height: calc(100dvh - 400px); }
  .bub { max-width: 94%; }
  /* 输入框固定在底部标签栏上方 */
  .qa-grid > .card:first-child { padding-bottom: 76px; }
  .ask-bar { position: fixed; z-index: 25; left: 0; right: 0; bottom: calc(58px + env(safe-area-inset-bottom)); margin: 0; padding: 8px 12px; background: var(--panel); border-top: 1px solid var(--line); box-shadow: 0 -4px 12px rgba(15, 23, 42, .06); }
  .ask-bar .input { max-width: none !important; }
}
.txt { white-space: pre-wrap; }
.cite { color: var(--info); margin-right: 4px; text-decoration: none; }
</style>
