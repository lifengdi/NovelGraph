<script setup lang="ts">
import UModal from '@/components/ui/UModal.vue'
import USelect from '@/components/ui/USelect.vue'
// ＋状态变化：从某章起的 entity_state（attrs 只填变化的字段，其余沿用上一条）；note 为明文 C 级说明。对照 demo/app5.js newState。
import { reactive, ref, watch } from 'vue'
import { useMessage } from 'naive-ui'
import { api } from '@/api/client'
import { useWorldStore } from '@/stores/world'
import { loadChapters } from './chapters'
import { errText, type Chapter } from './schemaStore'

const show = defineModel<boolean>('show', { required: true })
const props = defineProps<{ worldId: string; entity: { id: string; name: string }; current: Record<string, unknown>; chapter?: number | null }>()
const emit = defineEmits<{ saved: [] }>()
const world = useWorldStore()
const msg = useMessage()
const chapters = ref<Chapter[]>([])
const chapterId = ref('')
const keys = ref<string[]>([])
const vals = reactive<Record<string, string>>({})
const extra = reactive({ k: '', v: '' })
const note = ref('')
const err = ref('')
const busy = ref(false)

watch(show, async (v) => {
  if (!v) return
  chapters.value = await loadChapters(props.worldId, world.bookId, true)
  chapterId.value = (chapters.value.find((c) => c.no === props.chapter) ?? chapters.value[0])?.id ?? ''
  keys.value = [...new Set(['境界', '所在', '身份', '持有', '状态', ...Object.keys(props.current)])]
  for (const k of Object.keys(vals)) delete vals[k]
  Object.assign(extra, { k: '', v: '' })
  note.value = err.value = ''
})
const conv = (s: string): unknown => (/^-?\d+(\.\d+)?$/.test(s) ? Number(s) : s)

async function submit() {
  err.value = ''
  if (!chapterId.value) return (err.value = '请选择章节')
  const attrs: Record<string, unknown> = Object.fromEntries(Object.entries(vals).filter(([, v]) => v.trim()).map(([k, v]) => [k, conv(v.trim())]))
  if (extra.k.trim() && extra.v.trim()) attrs[extra.k.trim()] = conv(extra.v.trim())
  if (!Object.keys(attrs).length) return (err.value = '至少填一个字段')
  busy.value = true
  try {
    // 同一章已有状态时，PUT 会整条覆盖：先取出来合并，免得丢掉这一章原有的字段
    const old = await api.get<{ chapter_id: string; attrs: Record<string, unknown>; note: string | null }[]>(`/worlds/${props.worldId}/states`, { query: { entity: props.entity.id, chapter: chapterId.value }, quiet: true })
    await api.put(`/worlds/${props.worldId}/states`, { entity_id: props.entity.id, chapter_id: chapterId.value, attrs: { ...(old[0]?.attrs ?? {}), ...attrs }, note: note.value.trim() || old[0]?.note || null })
    msg.success('已记录状态变化')
    show.value = false
    emit('saved')
  } catch (e) {
    err.value = errText(e)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <UModal v-model:show="show" :mask-closable="false">
    <div>
      <form class="card" style="width: 600px; max-height: 86vh; overflow: auto" @submit.prevent="submit">
        <h2>记录状态变化 · {{ entity.name }}</h2>
        <label class="field">
          <span>从第几章起 *（《{{ world.book?.name }}》）</span>
          <USelect v-model="chapterId"><option v-for="c in chapters" :key="c.id" :value="c.id">第 {{ c.no }} 章 {{ c.title }}</option></USelect>
        </label>
        <div class="small muted" style="margin-bottom: 8px">只填变化的字段，其余沿用上一条。输入框里的灰字是当前值。</div>
        <div class="grid g2" style="gap: 0 10px">
          <label v-for="k in keys" :key="k" class="field"><span>{{ k }}</span><input v-model="vals[k]" class="input" :placeholder="current[k] == null ? '' : String(current[k])" /></label>
        </div>
        <div class="grid g2" style="gap: 0 10px">
          <label class="field"><span>新字段名（可空）</span><input v-model="extra.k" class="input" /></label>
          <label class="field"><span>新字段值</span><input v-model="extra.v" class="input" /></label>
        </div>
        <label class="field"><span>状态说明（明文，所有成员可见）</span><input v-model="note" class="input" /></label>
        <div class="err-text">{{ err }}</div>
        <div class="row"><button class="btn pri" type="submit" :disabled="busy">保存</button><button class="btn" type="button" @click="show = false">取消</button></div>
      </form>
    </div>
  </UModal>
</template>
