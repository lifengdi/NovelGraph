<script setup lang="ts">
import UDrawer from '@/components/ui/UDrawer.vue'
// 新建 / 编辑卷纲：对照 demo/app8.js editVolume()。章节区间 [from,to)，用 RangeInput（含两端显示）；重叠时后端返回 409 overlap。
import { reactive, ref, watch } from 'vue'
import { useMessage } from 'naive-ui'
import { api, ApiError, ConflictError } from '@/api/client'
import RangeInput from '../RangeInput.vue'
import { errText } from './util'

export interface VolumeRow {
  id: string; book_id: string; seq: number; name: string; chapters: (number | null)[]; version: number
  map_note: string | null; realm_note: string | null; enemy_note: string | null; goal: string | null; hook: string | null
}
const show = defineModel<boolean>('show', { required: true })
const props = defineProps<{ worldId: string; bookId: string; volume: VolumeRow | null; defaultRange: [number, number | null] }>()
const emit = defineEmits<{ saved: []; conflict: [] }>()
const msg = useMessage()
const form = reactive({ name: '', map: '', realm: '', enemy: '', goal: '', hook: '' })
const range = ref<[number | null, number | null] | null>(null)
const auto = ref(true) // 新建时默认不填范围：接在上一卷后面，写到哪章算哪章
const err = ref('')
const busy = ref(false)

watch(show, (v) => {
  if (!v) return
  const x = props.volume
  Object.assign(form, { name: x?.name ?? '', map: x?.map_note ?? '', realm: x?.realm_note ?? '', enemy: x?.enemy_note ?? '', goal: x?.goal ?? '', hook: x?.hook ?? '' })
  range.value = x ? [x.chapters[0] ?? null, x.chapters[1] ?? null] : [...props.defaultRange]
  auto.value = !x
  err.value = ''
})

async function submit() {
  err.value = ''
  const r = range.value
  if (!form.name.trim()) return (err.value = '卷名不能为空')
  const useAuto = !props.volume && auto.value
  if (!useAuto && (!r || r[0] == null)) return (err.value = '请填起始章，或勾选"自动接在上一卷后面"')
  if (!useAuto && r && r[0] != null && r[1] != null && r[1] <= r[0]) return (err.value = '结束章不能早于起始章')
  const body = { name: form.name.trim(), chapters: useAuto || !r ? null : [r[0], r[1]], map_note: form.map, realm_note: form.realm, enemy_note: form.enemy, goal: form.goal, hook: form.hook }
  busy.value = true
  try {
    if (props.volume) await api.put(`/worlds/${props.worldId}/outline/volumes/${props.volume.id}`, body, { version: props.volume.version, quiet: true })
    else await api.post(`/worlds/${props.worldId}/outline/volumes`, { ...body, book_id: props.bookId }, { quiet: true })
    msg.success('卷纲已保存')
    show.value = false
    emit('saved')
  } catch (e) {
    if (e instanceof ConflictError) {
      show.value = false
      emit('conflict')
    } else err.value = e instanceof ApiError && e.code === 'overlap' ? '章节区间重叠：' + e.message : errText(e)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <UDrawer v-model:show="show" :width="640">
    <template #title>{{ volume ? '编辑卷纲' : '新建卷' }}</template>
    <form id="f-VolumeFormModal" @submit.prevent="submit">
      <label class="field"><span>卷名 *</span><input v-model="form.name" class="input" maxlength="200" /></label>
      <div class="field">
        <span>章节范围</span>
        <label v-if="!volume" class="small row" style="gap: 6px; margin-bottom: 6px"><input v-model="auto" type="checkbox" /> 自动接在上一卷后面（推荐：不用先定章节，新建章节时选这一卷即可）</label>
        <template v-if="volume || !auto"><RangeInput v-model="range" /><div class="small muted" style="margin-top: 4px">结束章留空 = 写到哪章算哪章</div></template>
      </div>
      <div class="grid g2" style="gap: 0 10px">
        <label class="field"><span>地图</span><input v-model="form.map" class="input" /></label>
        <label class="field"><span>主角境界</span><input v-model="form.realm" class="input" /></label>
        <label class="field"><span>本卷大敌</span><input v-model="form.enemy" class="input" /></label>
        <label class="field"><span>本卷目标</span><input v-model="form.goal" class="input" /></label>
      </div>
      <label class="field"><span>卷末钩子</span><textarea v-model="form.hook" class="input" rows="2" /></label>
      <div class="err-text">{{ err }}</div>
    </form>
    <template #footer><button class="btn pri" type="submit" form="f-VolumeFormModal" :disabled="busy">保存</button><button class="btn" type="button" @click="show = false">取消</button></template>
  </UDrawer>
</template>
