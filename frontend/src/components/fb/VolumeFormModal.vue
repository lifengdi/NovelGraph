<script setup lang="ts">
// 新建 / 编辑卷纲：对照 demo/app8.js editVolume()。章节区间 [from,to)，用 RangeInput（含两端显示）；重叠时后端返回 409 overlap。
import { reactive, ref, watch } from 'vue'
import { NModal, useMessage } from 'naive-ui'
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
const err = ref('')
const busy = ref(false)

watch(show, (v) => {
  if (!v) return
  const x = props.volume
  Object.assign(form, { name: x?.name ?? '', map: x?.map_note ?? '', realm: x?.realm_note ?? '', enemy: x?.enemy_note ?? '', goal: x?.goal ?? '', hook: x?.hook ?? '' })
  range.value = x ? [x.chapters[0] ?? null, x.chapters[1] ?? null] : [...props.defaultRange]
  err.value = ''
})

async function submit() {
  err.value = ''
  const r = range.value
  if (!form.name.trim()) return (err.value = '卷名不能为空')
  if (!r || r[0] == null) return (err.value = '请填起始章')
  if (r[1] != null && r[1] <= r[0]) return (err.value = '结束章不能早于起始章')
  const body = { name: form.name.trim(), chapters: [r[0], r[1]], map_note: form.map, realm_note: form.realm, enemy_note: form.enemy, goal: form.goal, hook: form.hook }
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
  <NModal v-model:show="show" :mask-closable="false">
    <div>
      <form class="card" style="width: 600px; max-height: 90vh; overflow: auto" @submit.prevent="submit">
        <h2>{{ volume ? '编辑卷纲' : '新建卷' }}</h2>
        <label class="field"><span>卷名 *</span><input v-model="form.name" class="input" maxlength="200" /></label>
        <div class="field"><span>章节范围 *（结束章留空 = 至今）</span><RangeInput v-model="range" /></div>
        <div class="grid g2" style="gap: 0 10px">
          <label class="field"><span>地图</span><input v-model="form.map" class="input" /></label>
          <label class="field"><span>主角境界</span><input v-model="form.realm" class="input" /></label>
          <label class="field"><span>本卷大敌</span><input v-model="form.enemy" class="input" /></label>
          <label class="field"><span>本卷目标</span><input v-model="form.goal" class="input" /></label>
        </div>
        <label class="field"><span>卷末钩子</span><textarea v-model="form.hook" class="input" rows="2" /></label>
        <div class="err-text">{{ err }}</div>
        <div class="row"><button class="btn pri" type="submit" :disabled="busy">保存</button><button class="btn" type="button" @click="show = false">取消</button></div>
      </form>
    </div>
  </NModal>
</template>
