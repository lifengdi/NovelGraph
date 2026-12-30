<script setup lang="ts">
import USelect from '@/components/ui/USelect.vue'
// 建议审核队列（对照 demo app4.js drawSugs、app9.js reviewModal）。AI 只给建议，采纳后才由服务端写入；高风险永远人工审核。
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useMessage } from 'naive-ui'
import { api, ApiError } from '@/api/client'
import { fetchAllChaptersBrief, type ChapterBrief } from '@/api/brief'
import { aad, b64d, openText, openChapterBody, splitParagraphs } from '@/crypto'
import { useKeyringStore } from '@/stores/keyring'
import { useWorldStore } from '@/stores/world'

interface Sug {
  id: number; task_id: number; attempt: number; seq: number; kind: string; target: Record<string, any>; base_versions: Record<string, number>
  evidence: { chapter_id?: string; paras?: number[]; offsets?: number[][] } | null; confidence: number | null; status: string; high_risk: boolean; decided_at: string | null
}
interface Chap { id: string; no: number; title: string; book_id: string; key_version: number; body_rev: number; body_cipher?: string | null; body_nonce?: string | null; body_plain?: string | null }
interface Res { id: number; ok: boolean; code?: string; message?: string }

const props = defineProps<{ worldId: string; threshold: number }>()
const emit = defineEmits<{ changed: [pending: number] }>()
const world = useWorldStore()
const ring = useKeyringStore()
const router = useRouter()
const msg = useMessage()

const KIND: Record<string, string> = {
  new_entity: '新设定', set_attr: '改属性', set_state: '人物状态', new_relation: '新关系', end_relation: '结束关系', delete_relation: '删除关系',
  new_event: '新事件', map_stop: '地图路线', destroy: '物品损毁', merge: '合并设定', rename: '改名', summary: '章节摘要', warning: '人设提示',
}
const STATUS: Record<string, string> = { pending: '待审核', accepted: '已采纳', rejected: '已拒绝', stale: '已过期' }

const items = ref<Sug[]>([])
const chapters = ref<ChapterBrief[]>([]) // 摘要：下拉和章号只要 no / title
const chMap = computed(() => new Map(chapters.value.map((c) => [c.id, c])))
const names = reactive<Record<string, string>>({})
const plain = reactive<Record<number, string>>({})      // 解密后的摘要 / 警告说明
const status = ref('pending')
const kind = ref('')
const chapter = ref('')
const onlyRisk = ref(false)
const loading = ref(true)
const err = ref('')
const picked = ref<Set<number>>(new Set())
const busy = ref(false)
const results = ref<Record<number, string>>({})
const lastBatch = ref<{ id: string; n: number } | null>(null)
const open = ref<number | null>(null)
const evid = ref<{ no: number; paras: string[]; err?: string } | null>(null)

async function load() {
  loading.value = true
  err.value = ''
  try {
    const [s, c] = await Promise.all([
      api.get<Sug[]>(`/worlds/${props.worldId}/ai/suggestions`, { query: { status: status.value || undefined, kind: kind.value || undefined, chapter: chapter.value || undefined, limit: 500 } }),
      chapters.value.length ? Promise.resolve(chapters.value) : fetchAllChaptersBrief(props.worldId).catch(() => [] as ChapterBrief[]),
    ])
    chapters.value = c
    // 低置信度排后面，高风险排前面
    items.value = s.sort((a, b) => Number(b.high_risk) - Number(a.high_risk) || (b.confidence ?? 0) - (a.confidence ?? 0))
    picked.value = new Set(items.value.filter((x) => x.status === 'pending' && !x.high_risk && (x.confidence ?? 0) >= props.threshold && x.kind !== 'warning').map((x) => x.id))
    await resolve(items.value)
    if (status.value === 'pending') emit('changed', s.length)
  } catch (e) {
    err.value = (e as Error).message
  } finally {
    loading.value = false
  }
}
onMounted(load)
watch([status, kind, chapter], load)

const idsOf = (t: Record<string, any>) => [t.entity_id, t.src, t.dst, t.keep_id, t.drop_id, t.traveler_id, t.place_id, t.location_id, ...(t.roles ?? []).map((r: any) => r.entity_id)].filter(Boolean) as string[]
async function resolve(list: Sug[]) {
  const need = [...new Set(list.flatMap((s) => idsOf(s.target)))].filter((id) => !names[id]).slice(0, 80)
  await Promise.all(need.map(async (id) => {
    try {
      names[id] = (await api.get<{ entity: { name: string } }>(`/worlds/${props.worldId}/entities/${id}`, { quiet: true })).entity.name
    } catch {
      names[id] = '（已删除）'
    }
  }))
  // 摘要与警告说明：浏览器解密
  for (const s of list) {
    const t = s.target
    if (!t.cipher || plain[s.id] !== undefined) continue
    const d = ring.getDek(props.worldId, t.key_version)
    if (!d) { plain[s.id] = '（没有这个密钥版本，无法解密）'; continue }
    try {
      const a = s.kind === 'summary' ? aad.chapterSummary(t.chapter_id, t.key_version) : aad.suggestion(s.task_id, s.attempt, s.seq, t.key_version)
      plain[s.id] = await openText(d, b64d(t.cipher), b64d(t.nonce), a)
    } catch {
      plain[s.id] = '（解密失败）'
    }
  }
}
const n = (id?: string) => (id ? names[id] ?? '…' : '—')
const chLabel = (id?: string) => { const c = id ? chMap.value.get(id) : undefined; return c ? `第 ${c.no} 章` : '' }
const kvs = (o: Record<string, any> | undefined) => Object.entries(o ?? {}).map(([k, v]) => `${k}：${typeof v === 'object' ? JSON.stringify(v) : v}`).join('；')

function describe(s: Sug): { title: string; detail?: string } {
  const t = s.target
  switch (s.kind) {
    case 'new_entity': return { title: `新建${t.type ?? ''}「${t.name}」`, detail: [t.summary, kvs(t.attrs)].filter(Boolean).join(' · ') }
    case 'set_attr': return { title: `「${n(t.entity_id)}」属性更新`, detail: kvs(t.attrs) }
    case 'set_state': return { title: `「${n(t.entity_id)}」${chLabel(t.chapter_id) || '本章'}状态变化`, detail: Object.entries(t.attrs ?? {}).map(([k, v]) => `${k}：${t.before?.[k] ?? '—'} → ${v}`).join('；') }
    case 'new_relation': return { title: `「${n(t.src)}」—${t.type}→「${n(t.dst)}」`, detail: t.chapters ? `从第 ${t.chapters[0] ?? '?'} 章起` : undefined }
    case 'end_relation': return { title: `结束关系 ${String(t.relation_id).slice(0, 8)}…`, detail: `在第 ${t.end_chapter} 章结束` }
    case 'delete_relation': return { title: `删除关系 ${String(t.relation_id).slice(0, 8)}…` }
    case 'new_event': return { title: `新事件「${t.title}」`, detail: [chLabel(t.chapter_id), t.location_id ? '地点：' + n(t.location_id) : '', (t.roles ?? []).map((r: any) => `${n(r.entity_id)}（${r.role}）`).join('、')].filter(Boolean).join(' · ') }
    case 'map_stop': return { title: `「${n(t.traveler_id)}」第 ${t.chapter_no} 章到达「${n(t.place_id)}」`, detail: '加到该人物的地图路线末尾' }
    case 'destroy': return { title: `「${n(t.entity_id)}」损毁`, detail: chLabel(t.chapter_id) }
    case 'merge': return { title: `把「${n(t.drop_id)}」合并进「${n(t.keep_id)}」`, detail: '被合并的设定会被软删除，关联的关系、出场改指向保留的设定' }
    case 'rename': return { title: `「${n(t.entity_id)}」改名为「${t.name}」`, detail: t.aliases?.length ? '别名：' + t.aliases.join('、') : undefined }
    case 'summary': return { title: `${chLabel(t.chapter_id)}摘要`, detail: plain[s.id] }
    case 'warning': return { title: `${t.category === 'ooc' ? '人设（OOC）提示' : '软冲突提示'}：${(t.subject_ids ?? []).map(n).join('、')}`, detail: plain[s.id] }
    default: return { title: s.kind }
  }
}

// ---------- 依据（在浏览器里解密章节取段落） ----------
async function showEvidence(s: Sug) {
  if (open.value === s.id) { open.value = null; return }
  open.value = s.id
  evid.value = null
  const cid = s.evidence?.chapter_id
  if (!cid) { evid.value = { no: 0, paras: [], err: '这条建议没有给出章节依据' }; return }
  try {
    const c = await api.get<Chap>(`/worlds/${props.worldId}/chapters/${cid}`, { quiet: true })
    let text = c.body_plain ?? ''
    if (c.body_cipher && c.body_nonce) {
      const d = ring.getDek(props.worldId, c.key_version)
      if (!d) throw new Error('没有这个章节的密钥版本')
      text = await openChapterBody(d, b64d(c.body_cipher), b64d(c.body_nonce), c.id, c.book_id, c.key_version, c.body_rev)
    }
    const ps = splitParagraphs(text)
    evid.value = { no: c.no, paras: (s.evidence?.paras ?? []).map((i) => ps[i]).filter(Boolean) }
  } catch (e) {
    evid.value = { no: 0, paras: [], err: (e as Error).message }
  }
}

// ---------- 采纳 / 拒绝 ----------
const pendingPicked = computed(() => [...picked.value].filter((id) => items.value.find((x) => x.id === id)?.status === 'pending'))
function toggle(id: number) {
  const s = new Set(picked.value)
  s.has(id) ? s.delete(id) : s.add(id)
  picked.value = s
}
const allSel = computed({
  get: () => items.value.filter((x) => x.status === 'pending').every((x) => picked.value.has(x.id)) && items.value.some((x) => x.status === 'pending'),
  set: (v: boolean) => (picked.value = new Set(v ? items.value.filter((x) => x.status === 'pending').map((x) => x.id) : [])),
})
async function accept(ids: number[]) {
  if (!ids.length) return
  const risky = ids.filter((id) => items.value.find((x) => x.id === id)?.high_risk)
  if (risky.length && !confirm(`其中 ${risky.length} 条是高风险变更（死亡、损毁、跌境、合并、改名、删除关系等），确认写入？`)) return
  busy.value = true
  try {
    if (ids.length === 1) {
      const r = await api.post<{ batch_id: string | null }>(`/worlds/${props.worldId}/ai/suggestions/${ids[0]}/accept`)
      msg.success('已采纳')
      lastBatch.value = r.batch_id ? { id: r.batch_id, n: 1 } : null
    } else {
      const r = await api.post<{ batch_id: string | null; accepted: number; results: Res[] }>(`/worlds/${props.worldId}/ai/suggestions/accept`, { ids })
      const bad = r.results.filter((x) => !x.ok)
      for (const b of bad) results.value[b.id] = b.code === 'version_conflict' ? '冲突：设定已被修改，建议基于旧版本' : (b.message ?? b.code ?? '失败')
      lastBatch.value = r.batch_id ? { id: r.batch_id, n: r.accepted } : null
      msg[bad.length ? 'warning' : 'success'](bad.length ? `已采纳 ${r.accepted} 条，${bad.length} 条失败（见各条提示）` : `已采纳 ${r.accepted} 条`)
    }
    await load()
  } catch (e) {
    if (e instanceof ApiError && e.status === 409) {
      results.value[ids[0]] = e.code === 'version_conflict' || e.code === 'target_gone' ? '冲突：设定已被修改或已不存在，请拒绝这条或重新分析' : e.message
      msg.warning(results.value[ids[0]])
    } else msg.error((e as Error).message)
  } finally {
    busy.value = false
  }
}
async function reject(ids: number[]) {
  if (!ids.length) return
  busy.value = true
  try {
    if (ids.length === 1) await api.post(`/worlds/${props.worldId}/ai/suggestions/${ids[0]}/reject`)
    else await api.post(`/worlds/${props.worldId}/ai/suggestions/reject`, { ids })
    msg.success(`已拒绝 ${ids.length} 条`)
    await load()
  } catch (e) {
    msg.error((e as Error).message)
  } finally {
    busy.value = false
  }
}
async function undo() {
  if (!lastBatch.value || !confirm(`撤销刚才写入的 ${lastBatch.value.n} 条变更？之后对这些设定的手动修改也可能一起回退。`)) return
  try {
    await api.post(`/worlds/${props.worldId}/sync-batches/${lastBatch.value.id}/undo`)
    msg.success('已撤销')
    lastBatch.value = null
  } catch (e) {
    msg.error((e as Error).message)
  }
}
const shown = computed(() => items.value.filter((x) => !onlyRisk.value || x.high_risk))
const goChapter = (id?: string) => id && router.push({ name: 'chapter-editor', params: { world: props.worldId, id } })
const canWrite = computed(() => world.canWrite)
</script>

<template>
  <div class="card">
    <div class="row" style="margin-bottom: 8px">
      <h3 style="margin: 0">待审核建议 <span class="muted small">AI 只给建议，确认后才写入</span></h3>
      <span style="margin-left: auto" class="row">
        <USelect v-model="status" inline aria-label="状态"><option value="pending">待审核</option><option value="accepted">已采纳</option><option value="rejected">已拒绝</option><option value="stale">已过期</option><option value="">全部</option></USelect>
        <USelect v-model="kind" inline aria-label="类型"><option value="">全部类型</option><option v-for="(n2, k) in KIND" :key="k" :value="k">{{ n2 }}</option></USelect>
        <USelect v-model="chapter" inline aria-label="章节"><option value="">全部章节</option><option v-for="c in chapters" :key="c.id" :value="c.id">第 {{ c.no }} 章 {{ c.title }}</option></USelect>
        <label class="small"><input v-model="onlyRisk" type="checkbox" /> 只看高风险</label>
      </span>
    </div>
    <div v-if="lastBatch" class="banner" style="display: flex; gap: 8px; align-items: center">
      已写入 {{ lastBatch.n }} 条，记为一个批次。<button class="btn sm" @click="undo">撤销这一批</button>
    </div>
    <div v-if="err" class="banner err">加载失败：{{ err }} <button class="btn sm" @click="load">重试</button></div>
    <div v-else-if="!loading && !shown.length" class="placeholder" style="padding: 30px 0">没有{{ STATUS[status] ?? '' }}的建议。保存章节或提交批量任务后，AI 的建议会出现在这里。</div>
    <template v-else>
      <div v-if="status === 'pending' && canWrite" class="row" style="margin-bottom: 8px">
        <label class="small"><input v-model="allSel" type="checkbox" /> 全选</label>
        <button class="btn sm pri" :disabled="busy || !pendingPicked.length" @click="accept(pendingPicked)">采纳选中的（{{ pendingPicked.length }}）</button>
        <button class="btn sm" :disabled="busy || !pendingPicked.length" @click="reject(pendingPicked)">拒绝选中的</button>
        <span class="muted small">置信度低于 {{ Math.round(threshold * 100) }}% 或高风险的默认不勾选</span>
      </div>
      <div v-for="s in shown" :key="s.id" class="sug" :class="{ done: s.status !== 'pending' }" :style="s.high_risk ? 'border-color: var(--err)' : ''">
        <div class="row sug-row" style="align-items: flex-start; flex-wrap: nowrap">
          <input v-if="s.status === 'pending' && canWrite" type="checkbox" :checked="picked.has(s.id)" :aria-label="'选择建议 ' + s.id" @change="toggle(s.id)" />
          <div style="flex: 1; min-width: 0">
            <div class="row" style="gap: 6px">
              <span class="pill" :class="s.kind === 'warning' ? 'p-warn' : 'p-info'">{{ KIND[s.kind] ?? s.kind }}</span>
              <span v-if="s.high_risk" class="pill p-err">高风险 · 必须人工确认</span>
              <b>{{ describe(s).title }}</b>
            </div>
            <div v-if="describe(s).detail" class="small" style="margin-top: 4px; white-space: pre-wrap">{{ describe(s).detail }}</div>
            <div class="row small muted" style="margin-top: 4px">
              <span>依据：<a v-if="s.evidence?.chapter_id" href="#" @click.prevent="goChapter(s.evidence.chapter_id)">{{ chLabel(s.evidence.chapter_id) || '章节' }}</a><template v-if="s.evidence?.paras?.length"> 第 {{ s.evidence.paras.map((p) => p + 1).join('、') }} 段</template></span>
              <a href="#" @click.prevent="showEvidence(s)">{{ open === s.id ? '收起依据' : '查看依据原文' }}</a>
              <span v-if="s.confidence != null">置信度 {{ Math.round(s.confidence * 100) }}%</span>
              <span class="muted">任务 #{{ s.task_id }}</span>
            </div>
            <div v-if="open === s.id" class="small" style="margin-top: 6px; padding: 6px 8px; background: var(--panel2); border-radius: 6px">
              <div v-if="!evid" class="muted">解密中…</div>
              <div v-else-if="evid.err" style="color: var(--err)">{{ evid.err }}</div>
              <div v-else-if="!evid.paras.length" class="muted">没有标出具体段落。</div>
              <template v-else><p v-for="(p, i) in evid.paras" :key="i" style="margin: 2px 0">「{{ p.length > 160 ? p.slice(0, 160) + '…' : p }}」</p></template>
            </div>
            <div v-if="results[s.id]" class="small" style="color: var(--err); margin-top: 4px">{{ results[s.id] }}</div>
          </div>
          <div v-if="s.status === 'pending' && canWrite" class="row sug-act" style="flex-wrap: nowrap">
            <button class="btn sm pri" :disabled="busy" @click="accept([s.id])">{{ s.kind === 'warning' ? '知道了' : '采纳' }}</button>
            <button class="btn sm" :disabled="busy" @click="reject([s.id])">{{ s.kind === 'warning' ? '忽略' : '拒绝' }}</button>
          </div>
          <span v-else class="pill" :class="s.status === 'accepted' ? 'p-ok' : ''">{{ STATUS[s.status] ?? s.status }}</span>
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
@media (max-width: 767px) {
  .sug-row { flex-wrap: wrap !important; }
  .sug-act { width: 100%; }
  .sug-act .btn { flex: 1; min-height: 40px; }
}
</style>
