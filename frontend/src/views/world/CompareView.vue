<script setup lang="ts">
import USelect from '@/components/ui/USelect.vue'
// 对比：同一设定在两个时间点（书:章）的状态并排。GET /worlds/{w}/compare?entity=&a=<book>:<chapter>&b=<book>:<chapter>。
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '@/api/client'
import { useWorldStore } from '@/stores/world'
import EntityPicker from '@/components/EntityPicker.vue'
import EmptyState from '@/components/EmptyState.vue'
import { loadChapters } from '@/components/entity/chapters'
import { chapText, errText, type Chapter } from '@/components/entity/schemaStore'

interface Side { book: string; chapter: number; world_year: number | null; state: Record<string, unknown> | null; alive: boolean; relations: { id: string; src: string; dst: string; type: string; chapters: (number | null)[] | null; other_name: string }[] }
interface Cmp { entity: { id: string; name: string; type: string }; a: Side; b: Side; diff: Record<string, [unknown, unknown]>; relations_added: number; relations_removed: number }

const route = useRoute()
const router = useRouter()
const world = useWorldStore()
const w = computed(() => route.params.world as string)
const entity = ref<string | null>((route.query.entity as string) || null)
const pt = reactive({ a: { book: '', no: 1 }, b: { book: '', no: 1 } })
const chs = reactive<Record<string, Chapter[]>>({})
const res = ref<Cmp | null>(null)
const err = ref('')
const parse = (s?: unknown) => {
  const [book, no] = String(s ?? '').split(':')
  return book && no ? { book, no: Number(no) } : null
}
async function ensure(book: string) {
  if (book && !chs[book]) chs[book] = await loadChapters(w.value, book)
}
onMounted(async () => {
  const b0 = world.bookId ?? world.books[0]?.id ?? ''
  const a = parse(route.query.a) ?? { book: b0, no: 1 }
  const b = parse(route.query.b) ?? { book: b0, no: 1 }
  Object.assign(pt.a, a)
  Object.assign(pt.b, b)
  await Promise.all([ensure(a.book), ensure(b.book)])
  if (!route.query.b && chs[b.book]) pt.b.no = Math.max(1, ...chs[b.book].map((c) => c.no))
  if (entity.value) await run()
})
watch(() => [pt.a.book, pt.b.book], () => Promise.all([ensure(pt.a.book), ensure(pt.b.book)]))

async function run() {
  if (!entity.value) return
  err.value = ''
  try {
    res.value = await api.get<Cmp>(`/worlds/${w.value}/compare`, { query: { entity: entity.value, a: `${pt.a.book}:${pt.a.no}`, b: `${pt.b.book}:${pt.b.no}` } })
    void router.replace({ query: { entity: entity.value, a: `${pt.a.book}:${pt.a.no}`, b: `${pt.b.book}:${pt.b.no}` } })
  } catch (e) {
    res.value = null
    err.value = errText(e)
  }
}
const keys = computed(() => (res.value ? [...new Set([...Object.keys(res.value.a.state ?? {}), ...Object.keys(res.value.b.state ?? {})])] : []))
const fmt = (v: unknown) => (v == null ? '—' : typeof v === 'boolean' ? (v ? '是' : '否') : String(v))
const bookName = (id: string) => world.books.find((b) => b.id === id)?.name ?? ''
</script>

<template>
  <div>
    <h2>对比</h2>
    <div class="card" style="margin-bottom: 14px">
      <div class="row cmp-form" style="align-items: flex-end; gap: 14px">
        <div class="field cmp-ent" style="width: 220px; margin: 0"><span>设定</span><EntityPicker v-model="entity" :world-id="w" /></div>
        <div v-for="k in (['a', 'b'] as const)" :key="k" class="field" style="margin: 0">
          <span>时间点 {{ k.toUpperCase() }}</span>
          <div class="row cmp-pt" style="gap: 6px; flex-wrap: nowrap">
            <USelect v-model="pt[k].book" class="cmp-book" style="width: 140px"><option v-for="b in world.books" :key="b.id" :value="b.id">{{ b.name }}</option></USelect>
            第 <USelect v-model.number="pt[k].no" class="cmp-no" style="width: 90px"><option v-for="c in chs[pt[k].book] ?? []" :key="c.id" :value="c.no">{{ c.no }}</option></USelect> 章
          </div>
        </div>
        <button class="btn pri" :disabled="!entity" @click="run">对比</button>
      </div>
    </div>
    <div v-if="err" class="banner err">{{ err }}</div>
    <EmptyState v-if="!res && !err" title="选一个设定和两个时间点" hint="可以是同一本书的两章，也可以是两本书。" icon="⚖" />
    <template v-else-if="res">
      <p>
        <b>{{ res.entity.name }}</b> <span class="muted small">{{ res.entity.type }}</span> ·
        {{ Object.keys(res.diff).length }} 个字段不同，关系 +{{ res.relations_added }} / −{{ res.relations_removed }}
      </p>
      <div class="grid g2">
        <div v-for="k in (['a', 'b'] as const)" :key="k" class="card">
          <h3>《{{ bookName(res[k].book) }}》第 {{ res[k].chapter }} 章 <span v-if="res[k].world_year != null" class="muted small">世界历 {{ res[k].world_year }}</span>
            <span class="pill" :class="res[k].alive ? 'p-ok' : 'p-err'" style="margin-left: 6px">{{ res[k].alive ? '在世' : '已故 / 已毁' }}</span></h3>
          <div v-if="keys.length" class="kv">
            <template v-for="key in keys" :key="key"><div>{{ key }}</div><div :style="res.diff[key] ? 'background:var(--warnbg);font-weight:600' : ''">{{ fmt(res[k].state?.[key]) }}</div></template>
          </div>
          <p v-else class="muted">这个时间点还没有状态记录。</p>
          <h3 style="margin-top: 12px">关系</h3>
          <div><span v-for="r in res[k].relations" :key="r.id" class="tag" :title="chapText(r.chapters)">{{ r.type }} · {{ r.other_name }}</span><span v-if="!res[k].relations.length" class="muted small">无</span></div>
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
@media (max-width: 767px) {
  .cmp-form { flex-direction: column; align-items: stretch !important; gap: 12px !important; }
  .cmp-form > * { width: 100% !important; }
  .cmp-form .btn { min-height: 42px; }
  .cmp-book { flex: 1; width: auto !important; min-width: 0; }
  .cmp-no { width: 96px !important; flex: none; }
}
</style>
