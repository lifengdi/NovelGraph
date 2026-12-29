<script setup lang="ts">
import UModal from '@/components/ui/UModal.vue'
import USelect from '@/components/ui/USelect.vue'
// YAML 查看 / 下载 / 上传（演示页 yamlModal）。GET /schemas/{t}/yaml、GET /schemas/yaml、POST /schemas/yaml。
import { ref, watch } from 'vue'
import { api } from '@/api/client'
import { errText } from './util'
import type { SchemaReport } from './types'

const show = defineModel<boolean>('show', { required: true })
const props = defineProps<{ world: string; type: string | null; canWrite: boolean }>()
const emit = defineEmits<{ applied: [] }>()

const scope = ref<'one' | 'all'>('one')
const text = ref('')
const orig = ref('')
const loading = ref(false)
const busy = ref(false)
const err = ref('')
const result = ref<{ saved: { type_name: string; rev: number }[]; reports: SchemaReport[] } | null>(null)
const fileEl = ref<HTMLInputElement>()

async function load() {
  loading.value = true
  err.value = ''
  result.value = null
  try {
    const path = scope.value === 'all' || !props.type ? `/worlds/${props.world}/schemas/yaml` : `/worlds/${props.world}/schemas/${encodeURIComponent(props.type)}/yaml`
    orig.value = text.value = await api.get<string>(path)
  } catch (e) {
    err.value = errText(e)
  } finally {
    loading.value = false
  }
}
watch([show, scope], () => show.value && void load())
watch(() => props.type, () => (scope.value = 'one'))

function download() {
  const a = document.createElement('a')
  a.href = URL.createObjectURL(new Blob([text.value], { type: 'application/x-yaml' }))
  a.download = scope.value === 'all' || !props.type ? 'schemas.yaml' : `${props.type}.yaml`
  a.click()
  URL.revokeObjectURL(a.href)
}

async function upload(blob: Blob, name: string) {
  busy.value = true
  err.value = ''
  try {
    const fd = new FormData()
    fd.append('file', blob, name)
    result.value = await api.post(`/worlds/${props.world}/schemas/yaml`, fd)
    emit('applied')
  } catch (e) {
    err.value = errText(e)
  } finally {
    busy.value = false
  }
}
const apply = () => upload(new Blob([text.value], { type: 'application/x-yaml' }), 'edit.yaml')
async function pick(ev: Event) {
  const f = (ev.target as HTMLInputElement).files?.[0]
  if (f) await upload(f, f.name)
  if (fileEl.value) fileEl.value.value = ''
}
</script>

<template>
  <UModal v-model:show="show">
    <div class="card" style="width: 720px; max-width: 94vw" role="dialog" aria-label="设定类型 YAML">
      <div class="row">
        <h3 style="margin: 0">{{ scope === 'all' || !type ? '全部类型 · schemas.yaml' : `${type}.yaml` }}</h3>
        <USelect v-if="type" v-model="scope" inline style="margin-left: auto" aria-label="范围">
          <option value="one">当前类型</option><option value="all">全部类型</option>
        </USelect>
      </div>
      <p v-if="err" class="err-text" role="alert">{{ err }}</p>
      <textarea v-model="text" class="input mono" rows="16" spellcheck="false" :disabled="loading || !canWrite" style="margin-top: 8px; white-space: pre; font-size: 12px" aria-label="YAML 内容" />
      <p class="small muted">YAML 里可以放多个类型（用 --- 分隔）。应用后每个类型生成一个新 rev，并对存量设定做校验。<template v-if="!canWrite">你是只读成员，只能查看和下载。</template></p>
      <div v-if="result" class="sug" role="status">
        <b>已应用 {{ result.saved.length }} 个类型</b>
        <div v-for="(r, i) in result.reports" :key="i" class="small">
          {{ result.saved[i].type_name }} → rev {{ result.saved[i].rev }}：检查 {{ r.checked }} 条，{{ r.invalid ? r.invalid + ' 条不合格' : '全部合格' }}
        </div>
      </div>
      <div class="row" style="justify-content: flex-end">
        <button class="btn sm" :disabled="loading" @click="download">下载</button>
        <template v-if="canWrite">
          <input ref="fileEl" type="file" accept=".yaml,.yml,text/yaml" hidden @change="pick" />
          <button class="btn sm" :disabled="busy" @click="fileEl?.click()">上传 YAML 文件</button>
          <button class="btn sm pri" :disabled="busy || loading || text === orig" @click="apply">应用修改</button>
        </template>
        <button class="btn sm" @click="show = false">关闭</button>
      </div>
    </div>
  </UModal>
</template>
