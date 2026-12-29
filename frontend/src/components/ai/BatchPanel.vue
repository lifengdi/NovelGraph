<script setup lang="ts">
import USelect from '@/components/ui/USelect.vue'
// 批量任务：对选中的章节 / 设定提交 AI 任务（POST /ai/tasks），下方是任务队列。
import { computed, onMounted, ref } from 'vue'
import { useMessage } from 'naive-ui'
import { api } from '@/api/client'
import { useWorldStore } from '@/stores/world'
import { useCan } from '@/composables/useCan'
import TaskQueue from '@/components/aiset/TaskQueue.vue'
import { TASK_KINDS, TASK_NAME, TASK_NEEDS } from '@/components/aiset/tasks'

interface Ch { id: string; no: number; title: string; book_id: string; word_count: number }
interface En { id: string; name: string; type: string }

const props = defineProps<{ worldId: string }>()
const world = useWorldStore()
const { write: canWrite } = useCan()
const msg = useMessage()
const kind = ref(TASK_KINDS[0])
const chapters = ref<Ch[]>([])
const entities = ref<En[]>([])
const selC = ref<Set<string>>(new Set())
const selE = ref<Set<string>>(new Set())
const type = ref('')
const busy = ref(false)
const refreshKey = ref(0)
const rangeFrom = ref<number | null>(null)
const rangeTo = ref<number | null>(null)

const needs = computed(() => TASK_NEEDS[kind.value])
const types = computed(() => [...new Set(entities.value.map((e) => e.type))])
const shownE = computed(() => entities.value.filter((e) => !type.value || e.type === type.value))
const DESC: Record<string, string> = {
  extract_entities: '从章节正文里抽取新的人物、地点、法宝等设定，作为「新设定」建议', extract_relations: '抽取人物、势力之间的关系，作为「新关系」建议',
  classify: '给选中的设定补全类型、标签', summarize: '生成章节摘要（加密保存）', soft_conflict: '检查这一章与已有设定的软冲突，给出提示（不写库）',
  ooc_check: '检查选中的人物在这一章里的言行是否偏离人设（需要同时选章节和人物）', dedup: '判断选中的设定里有没有重复，给出「合并」建议',
  embed_entities: '为选中的设定生成向量（bge-m3，1024 维），用于语义检索', embed_body: '为章节正文生成向量，只存在你自己的电脑上，用于「正文检索」',
}
onMounted(async () => {
  const [c, e] = await Promise.all([
    api.get<Ch[]>(`/worlds/${props.worldId}/chapters`, { query: { book: world.bookId ?? undefined, limit: 500 }, quiet: true }).catch(() => [] as Ch[]),
    api.get<En[]>(`/worlds/${props.worldId}/entities`, { query: { limit: 500 }, quiet: true }).catch(() => [] as En[]),
  ])
  chapters.value = c.sort((a, b) => a.no - b.no)
  entities.value = e
})
const flip = (s: Set<string>, id: string) => { s.has(id) ? s.delete(id) : s.add(id) }
function pickRange() {
  const [a, b] = [rangeFrom.value ?? 1, rangeTo.value ?? Infinity]
  selC.value = new Set(chapters.value.filter((c) => c.no >= a && c.no <= b).map((c) => c.id))
}
const nTasks = computed(() => {
  const nc = needs.value.chapter ? selC.value.size : 0
  const ne = needs.value.entity ? Math.ceil(selE.value.size / 50) : 0
  return needs.value.chapter ? nc : ne
})
const ready = computed(() => (needs.value.chapter ? selC.value.size > 0 : true) && (needs.value.entity ? selE.value.size > 0 : true))

async function submit() {
  busy.value = true
  let ok = 0
  let dup = 0
  try {
    const eids = [...selE.value]
    const jobs: { payload: Record<string, unknown>; dedup_key?: string }[] = []
    if (needs.value.chapter) {
      for (const c of chapters.value.filter((x) => selC.value.has(x.id)))
        jobs.push({ payload: { chapter_id: c.id, chapter_no: c.no, ...(needs.value.entity ? { entity_ids: eids } : {}) }, dedup_key: `${kind.value}:${c.id}${needs.value.entity ? ':' + eids.length : ''}` })
    } else {
      for (let i = 0; i < eids.length; i += 50) jobs.push({ payload: { entity_ids: eids.slice(i, i + 50) } })
    }
    for (const j of jobs) {
      const r = await api.post<{ id: number; deduped: boolean }>(`/worlds/${props.worldId}/ai/tasks`, { kind: kind.value, ...j })
      r.deduped ? dup++ : ok++
    }
    msg.success(`已提交 ${ok} 个任务${dup ? `，${dup} 个已在队列中` : ''}`)
    refreshKey.value++
  } catch (e) {
    msg.error((e as Error).message)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div>
    <div class="card" style="margin-bottom: 14px">
      <h3>提交批量任务 <span class="muted small">任务由你自己的 Worker 领取执行；结果以「建议」的形式回到审核队列</span></h3>
      <div class="row" style="margin-bottom: 8px">
        <USelect v-model="kind" inline aria-label="任务类型"><option v-for="k in TASK_KINDS" :key="k" :value="k">{{ TASK_NAME[k] }}（{{ k }}）</option></USelect>
        <span class="small muted">{{ DESC[kind] }}</span>
      </div>
      <div class="grid g2">
        <div v-if="needs.chapter">
          <div class="row small" style="margin-bottom: 4px"><b>章节</b>（{{ selC.size }} / {{ chapters.length }}）
            第 <input v-model.number="rangeFrom" class="btn" type="number" min="1" style="width: 64px" aria-label="起始章" /> – <input v-model.number="rangeTo" class="btn" type="number" min="1" style="width: 64px" aria-label="结束章" /> 章
            <button class="btn sm" @click="pickRange">选这个范围</button><button class="btn sm" @click="selC = new Set()">清空</button></div>
          <div style="max-height: 220px; overflow: auto; border: 1px solid var(--line); border-radius: 6px; padding: 4px 8px">
            <div v-if="!chapters.length" class="muted small">当前书还没有章节。</div>
            <label v-for="c in chapters" :key="c.id" style="display: block" class="small">
              <input type="checkbox" :checked="selC.has(c.id)" @change="flip(selC, c.id); selC = new Set(selC)" /> 第 {{ c.no }} 章 {{ c.title }}
            </label>
          </div>
        </div>
        <div v-if="needs.entity">
          <div class="row small" style="margin-bottom: 4px"><b>设定</b>（{{ selE.size }} / {{ entities.length }}）
            <USelect v-model="type" inline aria-label="设定类型"><option value="">全部类型</option><option v-for="t in types" :key="t">{{ t }}</option></USelect>
            <button class="btn sm" @click="selE = new Set(shownE.map((e) => e.id))">选当前列表</button><button class="btn sm" @click="selE = new Set()">清空</button></div>
          <div style="max-height: 220px; overflow: auto; border: 1px solid var(--line); border-radius: 6px; padding: 4px 8px">
            <div v-if="!shownE.length" class="muted small">没有设定。</div>
            <label v-for="e in shownE" :key="e.id" style="display: block" class="small">
              <input type="checkbox" :checked="selE.has(e.id)" @change="flip(selE, e.id); selE = new Set(selE)" /> {{ e.name }} <span class="muted">{{ e.type }}</span>
            </label>
          </div>
        </div>
      </div>
      <div class="row" style="margin-top: 10px">
        <button class="btn pri" :disabled="busy || !ready || !canWrite" @click="submit">提交 {{ nTasks || '' }} 个任务</button>
        <span v-if="!canWrite" class="small muted">只有编辑者和所有者能提交任务</span>
      </div>
    </div>
    <TaskQueue :world-id="worldId" :can-write="canWrite" :refresh-key="refreshKey" />
  </div>
</template>
