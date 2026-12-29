<script setup lang="ts">
import UDrawer from '@/components/ui/UDrawer.vue'
import InlineText from '@/components/ui/InlineText.vue'
import USelect from '@/components/ui/USelect.vue'
// 伏笔详情：对照 demo/app3.js showFs()。内容、怎么埋 / 怎么回收、跨度、进度、伏笔链（可增删）、相关设定（可改）、写作提示。
import { computed, reactive, ref, watch } from 'vue'
import { useMessage } from 'naive-ui'
import { useRouter } from 'vue-router'
import { api, ConflictError } from '@/api/client'
import EntityPicker from '../EntityPicker.vue'
import ConfirmDialog from '../ConfirmDialog.vue'
import { cn, errText, inRange } from './util'
import { STEP_KIND, type Fs, type FsEntity, type FsStep } from './fsTypes'

const show = defineModel<boolean>('show', { required: true })
const props = defineProps<{
  worldId: string; fsId: string | null; current: number; canWrite: boolean
  volumes: { id: string; chapters: (number | null)[] }[]; chapterIds: Record<number, string>
}>()
const emit = defineEmits<{ changed: []; edit: [f: Fs] }>()
const msg = useMessage()
const router = useRouter()
const f = ref<Fs | null>(null)
const loading = ref(false)
const err = ref('')
const pick = ref<string | null>(null)
const step = reactive({ no: '' as string | number, kind: 'reinforce' as FsStep['kind'], note: '' })
const askDel = ref(false)

async function load() {
  if (!props.fsId) return
  loading.value = true
  err.value = ''
  try {
    f.value = await api.get<Fs>(`/worlds/${props.worldId}/foreshadows/${props.fsId}`)
  } catch (e) {
    err.value = errText(e)
  } finally {
    loading.value = false
  }
}
watch(show, (v) => {
  if (!v) return
  f.value = null
  step.no = ''
  step.note = ''
  void load()
}, { immediate: true })

const volName = (n: number | null) => {
  const i = props.volumes.findIndex((v) => inRange(v.chapters, n))
  return i < 0 ? '' : `（第${cn(i)}卷）`
}
const span = computed(() => (f.value?.plant_chapter != null && f.value.due_chapter != null ? f.value.due_chapter - f.value.plant_chapter : null))
const prog = computed(() => {
  const x = f.value
  if (!x) return 0
  if (x.status === 'paid') return 100
  if (!span.value || x.plant_chapter == null) return 0
  return Math.max(0, Math.min(100, ((props.current - x.plant_chapter) / span.value) * 100))
})
const state = computed<[string, string]>(() => {
  const x = f.value!
  if (x.status === 'paid') return ['p-ok', '已回收']
  if (x.status === 'dropped') return ['p-warn', '已放弃']
  if (x.due_chapter != null && x.due_chapter < props.current) return ['p-err', `超期 ${props.current - x.due_chapter} 章`]
  return ['p-info', x.due_chapter != null ? `待回收 · 还有 ${Math.max(0, x.due_chapter - props.current)} 章` : '待回收']
})

async function guard(fn: () => Promise<void>, ok?: string) {
  err.value = ''
  try {
    await fn()
    if (ok) msg.success(ok)
  } catch (e) {
    if (e instanceof ConflictError) {
      msg.warning('伏笔已被他人修改，已刷新')
      await load()
      emit('changed')
    } else {
      err.value = errText(e)
      msg.error(errText(e))
    }
  }
}
/** 长文本就地保存：PUT /foreshadows/{id}，If-Match = 当前版本，只送改动的字段。 */
async function saveField(field: 'description' | 'plant_note' | 'payoff_note' | 'tip', text: string) {
  await api.put(`/worlds/${props.worldId}/foreshadows/${f.value!.id}`, { [field]: text.trim() || null }, { version: f.value!.version })
  msg.success('已保存')
  await load()
  emit('changed')
}
async function onConflict() {
  msg.warning('伏笔已被他人修改，已刷新')
  await load()
  emit('changed')
}
const setStatus = (status: 'paid' | 'open') => guard(async () => {
  await api.put(`/worlds/${props.worldId}/foreshadows/${f.value!.id}`, { status }, { version: f.value!.version })
  await load()
  emit('changed')
}, status === 'paid' ? '已标记为已回收' : '已改回待回收')
const addStep = () => guard(async () => {
  const n = Number(step.no)
  if (!Number.isInteger(n) || n < 1) throw new Error('章号要是大于 0 的整数')
  await api.post(`/worlds/${props.worldId}/foreshadows/${f.value!.id}/steps`, { chapter_no: n, kind: step.kind, note: step.note.trim() || null })
  step.no = ''
  step.note = ''
  await load()
  emit('changed')
}, '已添加节点')
const delStep = (s: FsStep) => guard(async () => {
  await api.del(`/worlds/${props.worldId}/foreshadows/${f.value!.id}/steps/${s.id}`)
  await load()
  emit('changed')
})
const setEntities = (list: FsEntity[]) => guard(async () => {
  await api.put(`/worlds/${props.worldId}/foreshadows/${f.value!.id}/entities`, { entity_ids: list.map((e) => e.id) })
  await load()
  emit('changed')
})
function onPick(h: FsEntity) {
  pick.value = null
  if (f.value && !f.value.entities.some((e) => e.id === h.id)) void setEntities([...f.value.entities, { id: h.id, name: h.name, type: h.type }])
}
const doDelete = () => guard(async () => {
  await api.del(`/worlds/${props.worldId}/foreshadows/${f.value!.id}`, { version: f.value!.version })
  askDel.value = false
  show.value = false
  emit('changed')
}, '伏笔已删除（可在回收站恢复）')
function jump(no: number | null) {
  const id = no == null ? undefined : props.chapterIds[no]
  if (!id) return msg.warning(no == null ? '没有埋设章' : `第 ${no} 章还没有创建`)
  show.value = false
  void router.push({ name: 'chapter-editor', params: { world: props.worldId, id } })
}
const stepDone = (s: FsStep) => !(s.chapter_no > props.current && f.value?.status !== 'paid')
</script>

<template>
  <UDrawer v-model:show="show" :width="720">
    <template #title>伏笔详情</template>
    <div>
      <div v-if="loading && !f" class="muted">加载中…</div>
      <div v-if="err && !f" class="banner err">{{ err }}</div>
      <template v-if="f">
        <div class="row">
          <h2 style="margin: 0">{{ f.title }}</h2>
          <span class="pill" :class="state[0]">{{ state[1] }}</span>
          <span v-if="f.category" class="tag">{{ f.category }}</span>
          <span v-if="f.importance" class="tag">重要度：{{ f.importance }}</span>
        </div>
        <InlineText style="margin-top: 12px" label="内容" :model-value="f.description" :can-edit="canWrite" :save="(t) => saveField('description', t)" @conflict="onConflict" />
        <InlineText label="怎么埋" :model-value="f.plant_note" :can-edit="canWrite" :min-rows="6" :save="(t) => saveField('plant_note', t)" @conflict="onConflict" />
        <InlineText label="怎么回收" :model-value="f.payoff_note" :can-edit="canWrite" :min-rows="6" :save="(t) => saveField('payoff_note', t)" @conflict="onConflict" />
        <div class="kv">
          <div>埋设</div><div>第 {{ f.plant_chapter ?? '—' }} 章{{ volName(f.plant_chapter) }}<template v-if="f.plant_note"></template></div>
          <div>计划回收</div><div>第 {{ f.due_chapter ?? '—' }} 章{{ volName(f.due_chapter) }}<template v-if="f.payoff_note"></template></div>
          <div>跨度</div><div>{{ span ?? '—' }} 章<template v-if="span"> · 约 {{ (span * 0.3).toFixed(0) }} 万字</template></div>
          <div>进度</div>
          <div>
            <div style="background: var(--line); border-radius: 4px; height: 8px; margin-top: 8px"><div :style="{ width: prog + '%', background: 'var(--brand)', height: '8px', borderRadius: '4px' }" /></div>
            <span class="muted small">当前第 {{ current }} 章</span>
          </div>
        </div>

        <h3 style="margin-top: 14px">伏笔链（埋设 → 强化 → 回收）</h3>
        <div class="steps">
          <div v-for="s in f.steps" :key="s.id" :class="{ todo: !stepDone(s) }">
            <b>第 {{ s.chapter_no }} 章</b> · {{ STEP_KIND[s.kind] }}<template v-if="s.note">：{{ s.note }}</template><span v-if="!stepDone(s)" class="muted small">（未写）</span>
            <button v-if="canWrite" class="btn sm" style="margin-left: 8px" :aria-label="`删除第 ${s.chapter_no} 章节点`" @click="delStep(s)">✕</button>
          </div>
          <div v-if="!f.steps.length" class="todo muted small">还没有节点</div>
        </div>
        <div v-if="canWrite" class="row" style="gap: 6px; flex-wrap: nowrap">
          <input v-model="step.no" class="input" type="number" min="1" style="width: 90px" placeholder="章号" />
          <USelect v-model="step.kind" style="width: 90px"><option value="plant">埋设</option><option value="reinforce">强化</option><option value="payoff">回收</option></USelect>
          <input v-model="step.note" class="input" placeholder="说明（可选）" @keyup.enter="addStep" />
          <button class="btn sm" style="white-space: nowrap" @click="addStep">＋ 节点</button>
        </div>

        <h3 style="margin-top: 12px">相关设定</h3>
        <div class="row" style="gap: 4px">
          <span v-for="e in f.entities" :key="e.id" class="tag" style="margin: 0">
            <a href="#" @click.prevent="show = false; router.push({ name: 'entity-detail', params: { world: worldId, id: e.id } })">{{ e.name }}</a>
            <span class="muted small">{{ e.type }}</span>
            <a v-if="canWrite" href="#" aria-label="移除" @click.prevent="setEntities(f.entities.filter((x) => x.id !== e.id))"> ✕</a>
          </span>
          <span v-if="!f.entities.length" class="muted small">—</span>
        </div>
        <div v-if="canWrite" style="margin-top: 6px; max-width: 320px"><EntityPicker v-model="pick" :world-id="worldId" placeholder="添加相关设定：输入 @ 或名字" @pick="onPick" /></div>

        <InlineText style="margin-top: 12px" label="写作提示" :model-value="f.tip" :can-edit="canWrite" :save="(t) => saveField('tip', t)" @conflict="onConflict" />
        <div class="err-text">{{ err }}</div>
        <div class="row" style="margin-top: 10px">
          <button v-if="canWrite && f.status !== 'paid'" class="btn sm pri" @click="setStatus('paid')">标记已回收</button>
          <button v-if="canWrite && f.status !== 'open'" class="btn sm" @click="setStatus('open')">改回待回收</button>
          <button class="btn sm" @click="jump(f.plant_chapter)">跳到埋设章</button>
          <button v-if="canWrite" class="btn sm" @click="emit('edit', f)">编辑</button>
          <button v-if="canWrite" class="btn sm" style="color: var(--err); margin-left: auto" @click="askDel = true">删除</button>
        </div>
      </template>
      <ConfirmDialog v-model:show="askDel" title="删除这条伏笔？" content="会进入回收站，可以恢复。" ok-text="删除" danger @ok="doDelete" />
    </div>
  </UDrawer>
</template>

<style scoped>
.steps { border-left: 2px solid var(--line); margin: 6px 0 10px 6px; padding-left: 14px; }
.steps > div { position: relative; margin-bottom: 8px; }
.steps > div::before { content: ''; position: absolute; left: -20px; top: 7px; width: 10px; height: 10px; border-radius: 50%; background: var(--brand); }
.steps > div.todo::before { background: var(--panel); border: 2px solid var(--muted); }
</style>
