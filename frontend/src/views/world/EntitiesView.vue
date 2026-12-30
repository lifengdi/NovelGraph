<script setup lang="ts">
import USelect from '@/components/ui/USelect.vue'
// 设定库：18 类设定按 5 组分栏，筛选 + 列表卡片 + 新建。对照 demo/app1.js renderEntList()、app5.js entityForm()。
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '@/api/client'
import { useWorldStore } from '@/stores/world'
import { useCan } from '@/composables/useCan'
import EmptyState from '@/components/EmptyState.vue'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import EntityFormModal, { type EntityRow } from '@/components/entity/EntityFormModal.vue'
import type { EntityBrief } from '@/api/brief'
import { useSchemaStore } from '@/components/entity/schemaStore'

const route = useRoute()
const router = useRouter()
const world = useWorldStore()
const { write: canWrite } = useCan()
const sch = useSchemaStore()
const w = computed(() => route.params.world as string)

const PAGE = 60
const curType = ref<string>((route.query.type as string) || '')
const kw = ref((route.query.q as string) || '')
const tag = ref((route.query.tag as string) || '')
const onlyBook = ref(false)
const rows = ref<EntityBrief[]>([]) // 摘要：没有 profile / secret / attrs，简介最多 120 字；详情页才取全文
const counts = ref<Record<string, number>>({})
const loading = ref(true)
const more = ref(false)
const err = ref('')
const showForm = ref(false)
const formType = ref('')
let seq = 0
let timer: number | undefined

const total = computed(() => Object.values(counts.value).reduce((a, b) => a + b, 0))
const allTags = computed(() => [...new Set(rows.value.flatMap((r) => r.tags))].sort())

async function loadCounts() {
  counts.value = await api.get(`/worlds/${w.value}/entities/counts`)
}
async function load(append = false) {
  const my = ++seq
  loading.value = !append
  err.value = ''
  try {
    const r = await api.get<EntityBrief[]>(`/worlds/${w.value}/entities`, {
      query: { fields: 'brief', type: curType.value || undefined, tag: tag.value || undefined, q: kw.value.trim() || undefined, book: onlyBook.value ? world.bookId : undefined, limit: PAGE, after: append ? rows.value[rows.value.length - 1]?.id : undefined },
    })
    if (my !== seq) return
    rows.value = append ? [...rows.value, ...r] : r
    more.value = r.length === PAGE
  } catch (e) {
    err.value = (e as Error).message
  } finally {
    if (my === seq) loading.value = false
  }
}
onMounted(async () => {
  await sch.load(w.value)
  void loadCounts()
  await load()
  if (route.query.new) openForm(curType.value)
})
watch([curType, tag, onlyBook, () => world.bookId], () => load())
watch(kw, () => {
  window.clearTimeout(timer)
  timer = window.setTimeout(() => load(), 250)
})
watch(() => route.query.new, (v) => v && openForm(curType.value))
watch(curType, () => (tag.value = ''))
// 分类、标签、关键字写进地址栏（replace，不增加历史），从详情页返回时停在原来的分类
watch([curType, tag, kw], () => {
  const q = { ...route.query, type: curType.value || undefined, tag: tag.value || undefined, q: kw.value.trim() || undefined }
  delete (q as Record<string, unknown>).new
  void router.replace({ query: q })
})
watch(() => route.query.type, (t) => { if ((t ?? '') !== curType.value) curType.value = (t as string) || '' })

function openForm(t?: string) {
  if (!canWrite.value) return // ?new= 链接或 ⌘N 进来时，只读成员也不弹新建
  formType.value = t || sch.groups[0]?.types[0]?.type_name || ''
  showForm.value = true
}
function saved(e: EntityRow) {
  void router.push({ name: 'entity-detail', params: { world: w.value, id: e.id } })
}
const open = (id: string) => router.push({ name: 'entity-detail', params: { world: w.value, id } })
const typeLabel = computed(() => curType.value || '全部')
</script>

<template>
  <div class="split ent-split">
    <div class="card cats" style="align-self: start">
      <button class="btn cat-all" :class="{ pri: !curType }" @click="curType = ''">全部设定 <span class="small cat-n">{{ total }}</span></button>
      <div v-for="g in sch.groups" :key="g.name" class="cat-g">
        <div class="cat-gn">{{ g.name }}</div>
        <button v-for="t in g.types" :key="t.type_name" class="btn cat-b" :class="{ pri: curType === t.type_name }" @click="curType = t.type_name">
          <span class="dot" :style="{ background: sch.color(t.type_name) }" /> {{ t.type_name }} {{ counts[t.type_name] ?? 0 }}
        </button>
      </div>
    </div>

    <div style="min-width: 0">
      <div class="row ent-bar" style="margin-bottom: 12px">
        <h2 style="margin: 0">{{ typeLabel }}</h2>
        <input v-model="kw" class="input ent-kw" style="width: 220px" placeholder="关键字（名称、别名、简介）" />
        <USelect v-model="tag" class="ent-tag" style="width: 140px" aria-label="按标签筛选">
          <option value="">全部标签</option>
          <option v-for="t in allTags" :key="t" :value="t">{{ t }}</option>
        </USelect>
        <label class="small"><input v-model="onlyBook" type="checkbox" :disabled="!world.bookId" /> 只看本书出场</label>
        <span style="margin-left: auto" class="row ent-act">
          <button class="btn" @click="router.push({ name: 'codex', params: { world: w } })">📑 设定本</button>
          <button v-if="canWrite" class="btn pri" @click="openForm(curType)">＋ 新建{{ curType }}</button>
        </span>
      </div>
      <div v-if="err" class="banner err">{{ err }}</div>
      <LoadingSkeleton v-if="loading" :rows="6" />
      <EmptyState v-else-if="!rows.length" :title="kw || tag || onlyBook ? '没有符合条件的设定' : `还没有${curType || ''}设定`" hint="可以新建，或从「导入导出」导入设定 Markdown。">
        <button v-if="canWrite" class="btn pri" @click="openForm(curType)">＋ 新建{{ curType }}</button>
      </EmptyState>
      <div v-else class="grid" style="grid-template-columns: repeat(auto-fill, minmax(min(280px, 100%), 1fr)); gap: 10px">
        <div v-for="e in rows" :key="e.id" class="card click" style="cursor: pointer; padding: 12px" tabindex="0" @click="open(e.id)" @keydown.enter="open(e.id)">
          <div class="row" style="gap: 6px">
            <b>{{ e.name }}</b>
            <span class="tag" :style="{ background: sch.color(e.type), color: '#fff', margin: 0 }">{{ e.type }}</span>
          </div>
          <div v-if="e.aliases.length" class="muted small">又名 {{ e.aliases.join('、') }}</div>
          <div class="muted small" style="margin: 4px 0; min-height: 36px; overflow: hidden; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical">{{ e.summary || '（无简介）' }}</div>
          <span v-for="t in e.tags" :key="t" class="tag">{{ t }}</span>
        </div>
      </div>
      <div v-if="more && !loading" style="text-align: center; margin-top: 12px"><button class="btn" @click="load(true)">加载更多</button></div>
    </div>
    <EntityFormModal v-model:show="showForm" :world-id="w" :preset-type="formType" @saved="saved" />
  </div>
</template>

<style scoped>
.ent-split { grid-template-columns: 250px minmax(0, 1fr); }
.cat-all { width: 100%; text-align: left; margin-bottom: 6px; }
.cat-n { float: right; }
.cat-gn { font-size: 11px; color: var(--muted); margin: 8px 0 3px; }
.cat-b { margin: 0 4px 4px 0; padding: 4px 8px; }
@media (max-width: 767px) {
  .ent-split { grid-template-columns: minmax(0, 1fr); }
  /* 手机：分类栏变成可横滑的一条，分组名内联，列表单列 */
  .cats { min-width: 0; display: flex; align-items: center; gap: 6px; overflow-x: auto; padding: 8px 10px; scrollbar-width: none; scroll-snap-type: x proximity; margin: 0 -2px; }
  .cats::-webkit-scrollbar { display: none; }
  .cat-all { width: auto; margin: 0; flex: none; white-space: nowrap; }
  .cat-n { float: none; margin-left: 4px; }
  .cat-g { display: flex; align-items: center; gap: 6px; flex: none; padding-left: 8px; border-left: 1px solid var(--line); }
  .cat-gn { margin: 0; white-space: nowrap; }
  .cat-b { margin: 0; flex: none; white-space: nowrap; min-height: 36px; padding: 4px 12px; scroll-snap-align: start; }
  .ent-bar { gap: 8px; }
  .ent-bar h2 { flex: 1 1 100%; font-size: 18px; }
  .ent-kw { flex: 1 1 100%; width: 100% !important; }
  .ent-tag { flex: 1 1 140px; width: auto !important; min-width: 0; }
  .ent-act { margin-left: 0 !important; flex: 1 1 100%; }
  .ent-act .btn { flex: 1; }
}
</style>
