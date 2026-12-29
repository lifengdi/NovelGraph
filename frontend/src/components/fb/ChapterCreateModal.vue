<script setup lang="ts">
import UModal from '@/components/ui/UModal.vue'
import USelect from '@/components/ui/USelect.vue'
// 新建章节：对照 demo/app5.js newChapter()。no 留空 = 追加到末尾；no 已存在时可勾选"插入到第 N 章之前"（后端 chapter_shift 平移后面的章号）。
// 409 duplicate 时询问是否改为插入。OutlineView 的"新建章纲"也用它（outlineMode：突出"本章事件"）。
import { reactive, ref, watch } from 'vue'
import { useMessage } from 'naive-ui'
import { api, ApiError } from '@/api/client'
import type { Book } from '@/api/types'
import ConfirmDialog from '../ConfirmDialog.vue'
import { errText } from './util'

const show = defineModel<boolean>('show', { required: true })
const props = defineProps<{ worldId: string; books: Book[]; bookId: string | null; nextNo?: number; outlineMode?: boolean }>()
const emit = defineEmits<{ saved: [id: string] }>()
const msg = useMessage()

const vols = ref<{ seq: number; name: string; chapters: (number | null)[] }[]>([])
const form = reactive({ book: '', vol: null as number | null, no: '' as string | number, title: '', year: '' as string | number, outline: '', hook: '', target: '' as string | number, insert: false })
const err = ref('')
const busy = ref(false)
const askInsert = ref(false)

// 选书后取它的卷；默认放进最后一卷（没有卷就不分卷）
async function loadVols() {
  vols.value = form.book ? await api.get<typeof vols.value>(`/worlds/${props.worldId}/outline/volumes`, { query: { book: form.book }, quiet: true }).catch(() => []) : []
  vols.value.sort((a, b) => a.seq - b.seq)
  form.vol = vols.value.length ? vols.value[vols.value.length - 1].seq : null
}
watch(() => form.book, () => void loadVols())
const volLabel = (v: { seq: number; name: string; chapters: (number | null)[] }) =>
  `第 ${v.seq} 卷 · ${v.name}（第 ${v.chapters[0] ?? '?'} 章起${v.chapters[1] != null ? `，到第 ${v.chapters[1] - 1} 章` : ''}）`
watch(show, (v) => {
  if (!v) return
  Object.assign(form, { book: props.bookId ?? props.books[0]?.id ?? '', vol: null, no: '', title: '', year: '', outline: '', hook: '', target: '', insert: false })
  if (props.outlineMode && props.nextNo) form.no = props.nextNo
  err.value = ''
  void loadVols()
})

async function submit(insert = form.insert) {
  err.value = ''
  const no = form.no === '' ? null : Number(form.no)
  if (no !== null && (!Number.isInteger(no) || no < 1)) return (err.value = '章节号要是大于 0 的整数')
  if (!form.book) return (err.value = '请选择所属书')
  if (!props.outlineMode && !form.title.trim()) return (err.value = '章名不能为空')
  if (props.outlineMode && !form.outline.trim()) return (err.value = '请填本章事件')
  busy.value = true
  try {
    const r = await api.post<{ id: string; no: number }>(`/worlds/${props.worldId}/chapters`, {
      book_id: form.book, volume: form.vol, no, title: form.title.trim() || null, outline: form.outline.trim() || null, hook: form.hook.trim() || null,
      target_words: form.target === '' ? null : Number(form.target), world_year: form.year === '' ? null : Number(form.year), insert,
    }, { quiet: true })
    msg.success(insert && no ? `已插入第 ${r.no} 章，后面的章节顺延` : `已新建第 ${r.no} 章`)
    show.value = false
    emit('saved', r.id)
  } catch (e) {
    if (e instanceof ApiError && e.code === 'duplicate' && no !== null && !insert) askInsert.value = true
    else err.value = errText(e)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <UModal v-model:show="show" :mask-closable="false">
    <div>
      <form class="card" style="width: 560px" @submit.prevent="submit()">
        <h2>{{ outlineMode ? '新建章纲' : '新建章节' }}</h2>
        <div class="grid g2" style="gap: 0 10px">
          <label class="field"><span>所属书</span><USelect v-model="form.book"><option v-for="b in books" :key="b.id" :value="b.id">{{ b.name }}</option></USelect></label>
          <label class="field"><span>所属卷</span>
            <USelect v-model="form.vol" :placeholder="vols.length ? '不分卷' : '这本书还没有分卷'">
              <option :value="null">不分卷</option>
              <option v-for="v in vols" :key="v.seq" :value="v.seq">{{ volLabel(v) }}</option>
            </USelect>
          </label>
        </div>
        <div class="grid g2" style="gap: 0 10px">
          <label class="field"><span>章节号{{ outlineMode ? ' *' : form.vol != null ? '（留空 = 接在这一卷最后）' : '（留空 = 追加到末尾）' }}</span><input v-model="form.no" class="input" type="number" min="1" /></label>
          <label class="field"><span>章名{{ outlineMode ? '' : ' *' }}</span><input v-model="form.title" class="input" maxlength="200" /></label>
          <label class="field"><span>世界历（这一章发生在哪一年，跨书比较用）</span><input v-model="form.year" class="input" type="number" /></label>
          <label class="field"><span>目标字数</span><input v-model="form.target" class="input" type="number" min="0" placeholder="例如 3000" /></label>
        </div>
        <label class="field"><span>{{ outlineMode ? '本章事件 *' : '本章大纲' }}</span><textarea v-model="form.outline" class="input" rows="3" /></label>
        <label v-if="outlineMode" class="field"><span>章末钩子</span><input v-model="form.hook" class="input" /></label>
        <label class="small" style="display: block; margin-bottom: 8px">
          <input v-model="form.insert" type="checkbox" :disabled="form.no === ''" />
          插入到第 {{ form.no === '' ? 'N' : form.no }} 章之前（该章及之后的章节章号顺延 +1；该章号还没有章节时无影响）
        </label>
        <div class="err-text">{{ err }}</div>
        <div class="row"><button class="btn pri" type="submit" :disabled="busy">保存</button><button class="btn" type="button" @click="show = false">取消</button></div>
      </form>
    </div>
  </UModal>
  <ConfirmDialog v-model:show="askInsert" title="这个章号已经有章节了" :content="`第 ${form.no} 章已存在。要改为插入到它之前吗？原来的第 ${form.no} 章及之后的章节章号会顺延 +1。`" ok-text="改为插入" :loading="busy" @ok="askInsert = false; submit(true)" />
</template>
