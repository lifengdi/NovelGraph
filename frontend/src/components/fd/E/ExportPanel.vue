<script setup lang="ts">
import USelect from '@/components/ui/USelect.vue'
// 导出：云端格式直接生成并下载；含正文的 Markdown / docx / EPUB 提交 export_full 任务给本地 Worker（正文只在本机解密）。
import { ref } from 'vue'
import { useMessage } from 'naive-ui'
import { api } from '@/api/client'
import { useWorldStore } from '@/stores/world'
import { useCan } from '@/composables/useCan'
import { errText } from './util'


const CLOUD = [
  { fmt: 'markdown', name: 'Markdown 文件夹（不含正文）', ext: 'zip' }, { fmt: 'json', name: 'JSON 全量（正文只带密文）', ext: 'json' },
  { fmt: 'csv', name: 'CSV（按类型分表）', ext: 'zip' }, { fmt: 'xlsx', name: 'Excel 设定表', ext: 'xlsx' },
  { fmt: 'graphml', name: 'GraphML', ext: 'graphml' }, { fmt: 'cypher', name: 'Cypher', ext: 'cypher' },
]
const LOCAL = [
  { fmt: 'markdown', name: 'Markdown 文件夹（含正文）' }, { fmt: 'docx', name: 'docx 成稿' }, { fmt: 'epub', name: 'EPUB 成稿' },
]

const emit = defineEmits<{ submitted: [] }>()
const world = useWorldStore()
const { write: canWrite } = useCan()
const msg = useMessage()
const book = ref('')
const busy = ref('')
const wid = () => world.current!.id

async function cloud(fmt: string) {
  busy.value = 'c' + fmt
  try {
    const j = await api.post<{ status: string }>(`/worlds/${wid()}/export`, { format: fmt, book: book.value || null })
    msg.success(j.status === 'done' ? '已生成，可以下载' : '云端生成中，完成后在下方下载')
    emit('submitted')
  } catch (e) {
    msg.error(errText(e))
  } finally {
    busy.value = ''
  }
}
async function local(fmt: string) {
  busy.value = 'l' + fmt
  try {
    const title = world.current!.name + (book.value ? '/' + (world.books.find((b) => b.id === book.value)?.name ?? '') : '')
    await api.post(`/worlds/${wid()}/ai/tasks`, { kind: 'export_full', payload: { format: fmt, book_id: book.value || null, title }, dedup_key: `export_full:${wid()}:${fmt}:${book.value || 'all'}` })
    msg.success('已派给本地 Worker，文件会写到 Worker 本地的导出目录')
    emit('submitted')
  } catch (e) {
    msg.error(errText(e))
  } finally {
    busy.value = ''
  }
}
</script>

<template>
  <div class="card">
    <h3>导出</h3>
    <div class="row" style="margin-bottom: 8px">
      <label class="small">范围
        <USelect v-model="book" size="sm" inline aria-label="导出范围"><option value="">整个世界</option><option v-for="b in world.books" :key="b.id" :value="b.id">仅《{{ b.name }}》</option></USelect></label>
    </div>
    <table>
      <thead><tr><th>格式</th><th>在哪生成</th><th></th></tr></thead>
      <tbody>
        <tr v-for="c in CLOUD" :key="c.fmt"><td>{{ c.name }}</td><td>云端</td>
          <td><button class="btn sm" :disabled="!!busy || !canWrite" @click="cloud(c.fmt)">{{ busy === 'c' + c.fmt ? '提交中…' : '导出' }}</button></td></tr>
        <tr v-for="c in LOCAL" :key="'l' + c.fmt"><td>{{ c.name }}</td><td>本地 Worker</td>
          <td><button class="btn sm" :disabled="!!busy || !canWrite" @click="local(c.fmt)">{{ busy === 'l' + c.fmt ? '提交中…' : '导出' }}</button></td></tr>
      </tbody>
    </table>
    <p class="small muted" style="margin-top: 8px">含正文的格式由<b>本地 Worker</b> 领取任务、在本机解密后生成，文件写到 Worker 所在电脑的导出目录（见 Worker 配置的 export_dir），不经过云端，也不在这里下载。需要你的本地 Worker 在线。</p>
  </div>
</template>
