<script setup lang="ts">
import UModal from '@/components/ui/UModal.vue'
import USelect from '@/components/ui/USelect.vue'
// ＋经历：事件（章节、标题、说明）+ 参与者（设定 + 角色）；对照 demo/app5.js newEvent。
import { reactive, ref, watch } from 'vue'
import { useMessage } from 'naive-ui'
import { api } from '@/api/client'
import { useWorldStore } from '@/stores/world'
import EntityPicker from '../EntityPicker.vue'
import { loadChapters } from './chapters'
import { errText, type Chapter } from './schemaStore'

const show = defineModel<boolean>('show', { required: true })
const props = defineProps<{ worldId: string; entity: { id: string; name: string }; chapter?: number | null }>()
const emit = defineEmits<{ saved: [] }>()
const world = useWorldStore()
const msg = useMessage()
const chapters = ref<Chapter[]>([])
const form = reactive({ chapter_id: '', title: '', summary: '', role: '主角' })
const others = ref<{ id: string | null; role: string }[]>([])
const err = ref('')
const busy = ref(false)

watch(show, async (v) => {
  if (!v) return
  chapters.value = await loadChapters(props.worldId, world.bookId, true)
  const cur = chapters.value.find((c) => c.no === props.chapter) ?? chapters.value[0]
  Object.assign(form, { chapter_id: cur?.id ?? '', title: '', summary: '', role: '主角' })
  others.value = []
  err.value = ''
})

async function submit() {
  err.value = ''
  if (!form.chapter_id) return (err.value = '请选择章节（当前书还没有章节？先去章节页新建）')
  if (!form.title.trim()) return (err.value = '请填发生了什么')
  busy.value = true
  try {
    await api.post(`/worlds/${props.worldId}/events`, {
      chapter_id: form.chapter_id, title: form.title.trim(), summary: form.summary.trim() || null,
      roles: [{ entity_id: props.entity.id, role: form.role.trim() || '参与' }, ...others.value.filter((o) => o.id).map((o) => ({ entity_id: o.id, role: o.role.trim() || '参与' }))],
    })
    msg.success('已添加经历')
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
      <form class="card" style="width: 560px" @submit.prevent="submit">
        <h2>添加经历 · {{ entity.name }}</h2>
        <label class="field">
          <span>第几章 *（《{{ world.book?.name }}》）</span>
          <USelect v-model="form.chapter_id"><option v-for="c in chapters" :key="c.id" :value="c.id">第 {{ c.no }} 章 {{ c.title }}</option></USelect>
        </label>
        <label class="field"><span>发生了什么 *</span><input v-model="form.title" class="input" /></label>
        <label class="field"><span>说明</span><textarea v-model="form.summary" class="input" style="min-height: 56px" /></label>
        <label class="field"><span>{{ entity.name }} 在事件中的角色</span><input v-model="form.role" class="input" /></label>
        <div class="field">
          <span>其他参与者</span>
          <div v-for="(o, i) in others" :key="i" class="row" style="margin-bottom: 6px">
            <div style="flex: 1"><EntityPicker v-model="o.id" :world-id="worldId" /></div>
            <input v-model="o.role" class="input" style="width: 110px" placeholder="角色" />
            <button type="button" class="btn sm" @click="others.splice(i, 1)">×</button>
          </div>
          <button type="button" class="btn sm" @click="others.push({ id: null, role: '参与' })">＋ 参与者</button>
        </div>
        <div class="err-text">{{ err }}</div>
        <div class="row"><button class="btn pri" type="submit" :disabled="busy">保存</button><button class="btn" type="button" @click="show = false">取消</button></div>
      </form>
    </div>
  </UModal>
</template>
