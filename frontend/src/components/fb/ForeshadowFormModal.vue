<script setup lang="ts">
import UModal from '@/components/ui/UModal.vue'
import USelect from '@/components/ui/USelect.vue'
// 新建 / 编辑伏笔：对照 demo/app5.js newForeshadow()。PUT 带 If-Match；相关设定用 EntityPicker 多选。
import { reactive, ref, watch } from 'vue'
import { useMessage } from 'naive-ui'
import { api, ConflictError } from '@/api/client'
import EntityPicker from '../EntityPicker.vue'
import { errText } from './util'
import { CATEGORIES, type Fs, type FsEntity } from './fsTypes'

const show = defineModel<boolean>('show', { required: true })
const props = defineProps<{ worldId: string; fs: Fs | null; bookId: string | null; currentChapter: number }>()
const emit = defineEmits<{ saved: [f: Fs]; conflict: [] }>()
const msg = useMessage()
const form = reactive({ title: '', category: '', importance: '一般' as string, description: '', plant_note: '', payoff_note: '', tip: '', plant: '' as string | number, due: '' as string | number })
const ents = ref<FsEntity[]>([])
const pick = ref<string | null>(null)
const err = ref('')
const busy = ref(false)

watch(show, (v) => {
  if (!v) return
  const f = props.fs
  Object.assign(form, {
    title: f?.title ?? '', category: f?.category ?? '', importance: f?.importance ?? '一般', description: f?.description ?? '', plant_note: f?.plant_note ?? '',
    payoff_note: f?.payoff_note ?? '', tip: f?.tip ?? '', plant: f ? (f.plant_chapter ?? '') : props.currentChapter || '', due: f?.due_chapter ?? '',
  })
  ents.value = f ? [...f.entities] : []
  pick.value = null
  err.value = ''
}, { immediate: true })

function onPick(h: FsEntity) {
  if (!ents.value.some((e) => e.id === h.id)) ents.value.push({ id: h.id, name: h.name, type: h.type })
  pick.value = null
}

async function submit() {
  err.value = ''
  const p = form.plant === '' ? null : Number(form.plant), d = form.due === '' ? null : Number(form.due)
  if (!form.title.trim()) return (err.value = '伏笔名不能为空')
  if (p == null || d == null || p < 1 || d < 1) return (err.value = '请填埋设章和计划回收章')
  if (d <= p) return (err.value = '回收章要晚于埋设章')
  const body = {
    title: form.title.trim(), category: form.category || null, importance: form.importance, description: form.description, plant_note: form.plant_note,
    payoff_note: form.payoff_note, tip: form.tip, plant_chapter: p, due_chapter: d, entity_ids: ents.value.map((e) => e.id),
  }
  busy.value = true
  try {
    const r = props.fs
      ? await api.put<Fs>(`/worlds/${props.worldId}/foreshadows/${props.fs.id}`, body, { version: props.fs.version })
      : await api.post<Fs>(`/worlds/${props.worldId}/foreshadows`, { ...body, book_id: props.bookId })
    msg.success(props.fs ? '伏笔已保存' : `已新建伏笔「${r.title}」`)
    show.value = false
    emit('saved', r)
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
  <UModal v-model:show="show" :mask-closable="false">
    <div>
      <form class="card" style="width: 620px; max-height: 90vh; overflow: auto" @submit.prevent="submit">
        <h2>{{ fs ? '编辑伏笔' : '新建伏笔' }}</h2>
        <label class="field"><span>伏笔名 *</span><input v-model="form.title" class="input" maxlength="200" /></label>
        <div class="grid g2" style="gap: 0 10px">
          <label class="field"><span>埋设章 *</span><input v-model="form.plant" class="input" type="number" min="1" /></label>
          <label class="field"><span>计划回收章 *</span><input v-model="form.due" class="input" type="number" min="1" /></label>
          <label class="field"><span>类别</span>
            <input v-model="form.category" class="input" list="fs-cats" placeholder="可选，也可自己填" />
            <datalist id="fs-cats"><option v-for="c in CATEGORIES" :key="c" :value="c" /></datalist>
          </label>
          <label class="field"><span>重要度</span><USelect v-model="form.importance"><option>一般</option><option>重要</option><option>核心</option></USelect></label>
        </div>
        <label class="field"><span>内容</span><textarea v-model="form.description" class="input" rows="3" /></label>
        <label class="field"><span>怎么埋</span><input v-model="form.plant_note" class="input" /></label>
        <label class="field"><span>怎么回收</span><input v-model="form.payoff_note" class="input" /></label>
        <label class="field"><span>写作提示</span><input v-model="form.tip" class="input" /></label>
        <div class="field">
          <span>相关设定</span>
          <div class="row" style="gap: 4px; margin-bottom: 4px"><span v-for="e in ents" :key="e.id" class="tag" style="margin: 0">{{ e.name }} <a href="#" aria-label="移除" @click.prevent="ents = ents.filter((x) => x.id !== e.id)">✕</a></span></div>
          <EntityPicker v-model="pick" :world-id="worldId" @pick="onPick" />
        </div>
        <div class="err-text">{{ err }}</div>
        <div class="row"><button class="btn pri" type="submit" :disabled="busy">保存</button><button class="btn" type="button" @click="show = false">取消</button></div>
      </form>
    </div>
  </UModal>
</template>
