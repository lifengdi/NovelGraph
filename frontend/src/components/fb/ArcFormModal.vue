<script setup lang="ts">
import UDrawer from '@/components/ui/UDrawer.vue'
// 新建 / 编辑 / 删除分段：对照 demo/app8.js editArc()。区间必须落在所属卷之内。
import { reactive, ref, watch } from 'vue'
import { useMessage } from 'naive-ui'
import { api, ConflictError } from '@/api/client'
import RangeInput from '../RangeInput.vue'
import { errText, rangeText } from './util'

export interface ArcRow { id: string; volume_id: string; name: string; summary: string | null; chapters: (number | null)[]; version: number }
const show = defineModel<boolean>('show', { required: true })
const props = defineProps<{ worldId: string; volumeId: string; volumeName: string; volumeRange: (number | null)[]; arc: ArcRow | null; defaultRange: [number, number | null] }>()
const emit = defineEmits<{ saved: []; conflict: [] }>()
const msg = useMessage()
const form = reactive({ name: '', summary: '' })
const range = ref<[number | null, number | null] | null>(null)
const err = ref('')
const busy = ref(false)
const delOn = ref(false)

watch(show, (v) => {
  if (!v) return
  form.name = props.arc?.name ?? ''
  form.summary = props.arc?.summary ?? ''
  range.value = props.arc ? [props.arc.chapters[0] ?? null, props.arc.chapters[1] ?? null] : [...props.defaultRange]
  delOn.value = false
  err.value = ''
}, { immediate: true })

async function submit() {
  err.value = ''
  busy.value = true
  try {
    if (delOn.value && props.arc) {
      await api.del(`/worlds/${props.worldId}/outline/arcs/${props.arc.id}`, { version: props.arc.version })
      msg.success('分段已删除')
    } else {
      const r = range.value, v = props.volumeRange
      if (!form.name.trim()) return (err.value = '请填分段名')
      if (!r || r[0] == null) return (err.value = '请填起始章')
      if (r[1] != null && r[1] <= r[0]) return (err.value = '结束章不能早于起始章')
      if ((v[0] != null && r[0] < v[0]) || (v[1] != null && (r[1] == null || r[1] > v[1]))) return (err.value = `范围要在本卷（${rangeText(v)}）之内`)
      const body = { name: form.name.trim(), summary: form.summary, chapters: [r[0], r[1]] }
      if (props.arc) await api.put(`/worlds/${props.worldId}/outline/arcs/${props.arc.id}`, body, { version: props.arc.version })
      else await api.post(`/worlds/${props.worldId}/outline/arcs`, { ...body, volume_id: props.volumeId })
      msg.success('分段已保存')
    }
    show.value = false
    emit('saved')
  } catch (e) {
    if (e instanceof ConflictError) {
      show.value = false
      emit('conflict')
    } else err.value = errText(e)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <UDrawer v-model:show="show" :width="640">
    <template #title>{{ volumeName }} · {{ arc ? '编辑分段' : '新建分段' }}</template>
    <form id="f-ArcFormModal" @submit.prevent="submit">
      <div class="field"><span>章节范围（本卷 {{ rangeText(volumeRange) }}）</span><RangeInput v-model="range" /></div>
      <label class="field"><span>分段名 *</span><input v-model="form.name" class="input" maxlength="200" /></label>
      <label class="field"><span>分段概要</span><textarea v-model="form.summary" class="input" rows="3" /></label>
      <label v-if="arc" class="small" style="display: block; margin-bottom: 8px"><input v-model="delOn" type="checkbox" /> 删除这一段</label>
      <div class="err-text">{{ err }}</div>
    </form>
    <template #footer><button class="btn pri" type="submit" form="f-ArcFormModal" :disabled="busy">{{ delOn ? '确认删除' : '保存' }}</button><button class="btn" type="button" @click="show = false">取消</button></template>
  </UDrawer>
</template>
