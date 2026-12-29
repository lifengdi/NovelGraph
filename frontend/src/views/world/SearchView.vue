<script setup lang="ts">
import USelect from '@/components/ui/USelect.vue'
// 检索：一个搜索框，结果分组 设定 / 章节 / 语义命中；入口：顶栏 ⌘K（回车跳到这里，带 ?q=）。疑似重复列表：GET /duplicates。
// 加密正文：服务端只有密文，这里不做解密索引，提示去 AI 助手的"正文检索"。
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '@/api/client'
import { useWorldStore } from '@/stores/world'
import EmptyState from '@/components/EmptyState.vue'
import { errText, useSchemaStore } from '@/components/entity/schemaStore'

interface Hit { id: string; type: string; name: string; summary: string | null; tags: string[] | null; score: number; sources: string[] }
interface ChHit { id: string; book_id: string; no: number; title: string | null; outline: string }
interface Res { query: string; tokens: string[]; settings: Hit[]; chapters: ChHit[]; semantic: Hit[] }
interface Pair { a: { id: string; type: string; name: string }; b: { id: string; type: string; name: string }; score: number; reason: string; cross_type: boolean }

const route = useRoute()
const router = useRouter()
const world = useWorldStore()
const sch = useSchemaStore()
const w = computed(() => route.params.world as string)
const q = ref((route.query.q as string) || '')
const type = ref('')
const res = ref<Res | null>(null)
const err = ref('')
const busy = ref(false)
const dups = ref<Pair[] | null>(null)
const threshold = ref(88)
const encrypted = computed(() => !!world.current?.encrypt_body)

async function run() {
  err.value = ''
  if (!q.value.trim() && !type.value) return (res.value = null)
  busy.value = true
  try {
    res.value = await api.post<Res>(`/worlds/${w.value}/search`, { q: q.value.trim(), types: type.value ? [type.value] : null, limit: 30 })
  } catch (e) {
    err.value = errText(e)
  } finally {
    busy.value = false
  }
}
async function loadDups() {
  dups.value = (await api.get<{ pairs: Pair[] }>(`/worlds/${w.value}/duplicates`, { query: { threshold: threshold.value } })).pairs
}
onMounted(async () => {
  await sch.load(w.value)
  if (q.value) await run()
})
watch(() => route.query.q, (v) => {
  q.value = (v as string) || ''
  void run()
})
watch(type, run)
const submit = () => router.replace({ query: { ...route.query, q: q.value } }).then(run)
const open = (id: string) => router.push({ name: 'entity-detail', params: { world: w.value, id } })
const mk = (s: string | null) => {
  const t = (s ?? '').replace(/[&<>]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' })[c]!)
  const kws = [...(res.value?.tokens ?? []), q.value.trim()].filter(Boolean).sort((a, b) => b.length - a.length)
  if (!kws.length) return t
  const re = new RegExp('(' + kws.map((k) => k.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/[&<>]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' })[c]!)).join('|') + ')', 'g')
  return t.replace(re, '<mark>$1</mark>')
}
</script>

<template>
  <div>
    <h2>检索</h2>
    <form class="row sr-form" style="margin-bottom: 14px" @submit.prevent="submit">
      <input v-model="q" class="input sr-q" style="max-width: 460px" placeholder="搜索设定、章节、意思相近的内容……" autofocus />
      <USelect v-model="type" class="sr-type" style="width: 130px" aria-label="限定类型"><option value="">所有类型</option><option v-for="s in sch.schemas" :key="s.type_name" :value="s.type_name">{{ s.type_name }}</option></USelect>
      <button class="btn pri" type="submit" :disabled="busy">搜索</button>
      <button class="btn" type="button" @click="loadDups">疑似重复设定</button>
    </form>
    <div v-if="err" class="banner err">{{ err }}</div>

    <div v-if="dups" class="card" style="margin-bottom: 14px">
      <div class="row"><h3 style="margin: 0">疑似重复（{{ dups.length }}）</h3>
        <label class="small">相似度 ≥ <input v-model.number="threshold" type="number" min="50" max="100" class="input" style="width: 70px; display: inline-block" @change="loadDups" /></label>
        <button class="btn sm" @click="dups = null">收起</button></div>
      <EmptyState v-if="!dups.length" title="没有发现疑似重复" icon="✅" />
      <table v-else>
        <tr><th>设定 A</th><th>设定 B</th><th>相似度</th><th>原因</th></tr>
        <tr v-for="p in dups" :key="p.a.id + p.b.id">
          <td><a href="#" @click.prevent="open(p.a.id)">{{ p.a.name }}</a> <span class="muted small">{{ p.a.type }}</span></td>
          <td><a href="#" @click.prevent="open(p.b.id)">{{ p.b.name }}</a> <span class="muted small">{{ p.b.type }}</span></td>
          <td>{{ p.score }}</td><td>{{ p.reason }}{{ p.cross_type ? '（跨类型）' : '' }}</td>
        </tr>
      </table>
    </div>

    <EmptyState v-if="!res && !dups" title="输入关键字开始检索" hint="按 ⌘K 可以随时跳到顶栏搜索框。" icon="🔎" />
    <template v-if="res">
      <h3 v-if="res.query">「{{ res.query }}」的搜索结果</h3>
      <div class="grid g2">
        <div class="card">
          <h3>设定（{{ res.settings.length }}）<span class="muted small">云端全文检索</span></h3>
          <div v-for="h in res.settings" :key="h.id" class="sug" style="cursor: pointer" @click="open(h.id)">
            <span class="tag" :style="{ background: sch.color(h.type), color: '#fff' }">{{ h.type }}</span><b v-html="mk(h.name)" />
            <div class="small muted" v-html="mk(h.summary)" />
          </div>
          <span v-if="!res.settings.length" class="muted">无</span>
        </div>
        <div class="card">
          <h3>章节（{{ res.chapters.length }}）<span class="muted small">章节标题与大纲</span></h3>
          <div v-if="encrypted" class="banner" style="margin-bottom: 8px">本世界正文已加密，服务端没有正文明文：加密正文请在 AI 助手里用「正文检索」。这里只匹配章节大纲。</div>
          <div v-for="c in res.chapters" :key="c.id" class="sug" style="cursor: pointer" @click="router.push({ name: 'chapter-editor', params: { world: w, id: c.id } })">
            <b>第 {{ c.no }} 章 <span v-html="mk(c.title)" /></b><div class="small muted" v-html="mk(c.outline)" />
          </div>
          <span v-if="!res.chapters.length" class="muted">无</span>
          <h3 style="margin-top: 14px">语义命中（{{ res.semantic.length }}）<span class="muted small">意思相近</span></h3>
          <div v-for="h in res.semantic" :key="h.id" class="sug" style="cursor: pointer" @click="open(h.id)"><b>{{ h.name }}</b> <span class="muted small">{{ h.type }} · 相似度 {{ h.score }}</span></div>
          <div v-if="!res.semantic.length" class="small muted">暂无。语义检索需要 Worker 生成的向量（见「AI 设置」），向量就绪后这里会出现意思相近、但字面不同的设定。</div>
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
@media (max-width: 767px) {
  .sr-form { gap: 8px; }
  .sr-q { flex: 1 1 100%; max-width: none !important; }
  .sr-type { flex: 1 1 120px; width: auto !important; min-width: 0; }
  .sr-form .btn { flex: none; }
}
</style>
