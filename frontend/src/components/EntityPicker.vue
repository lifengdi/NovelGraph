<script setup lang="ts">
// 实体选择器：输入关键字（可以带前导 @）搜索设定，GET /worlds/{w}/entities?q=
// 聚焦时先列出最近的设定；↑↓ 选择，回车确认，Esc 关闭。选中后显示为带 × 的标签。
import { nextTick, ref, watch } from 'vue'
import { api } from '@/api/client'
import { useSchemaStore } from '@/components/entity/schemaStore'

interface Hit {
  id: string
  name: string
  type: string
}
const model = defineModel<string | null>({ default: null })
const props = defineProps<{ worldId: string; type?: string; placeholder?: string }>()
const emit = defineEmits<{ pick: [Hit] }>()
const sch = useSchemaStore()

const q = ref('')
const hits = ref<Hit[]>([])
const open = ref(false)
const loading = ref(false)
const act = ref(0)
const label = ref('')
const ltype = ref('')
const inp = ref<HTMLInputElement>()
let timer: number | undefined
let seq = 0

async function search(kw: string) {
  const my = ++seq
  loading.value = true
  try {
    const r = await api.get<Hit[]>(`/worlds/${props.worldId}/entities`, { query: { q: kw || undefined, type: props.type, limit: 20, fields: 'brief' }, quiet: true })
    if (my === seq) {
      hits.value = r
      act.value = 0
    }
  } catch {
    if (my === seq) hits.value = []
  } finally {
    if (my === seq) loading.value = false
  }
}

watch(q, (v) => {
  window.clearTimeout(timer)
  if (!props.worldId) return
  timer = window.setTimeout(() => void search(v.replace(/^@/, '').trim()), 180)
})

// 外部设置了 id（例如从路由带进来）时，补上名字
watch(model, async (id) => {
  if (!id || label.value) return
  try {
    const e = await api.get<Hit>(`/worlds/${props.worldId}/entities/${id}/raw`, { quiet: true })
    label.value = e.name
    ltype.value = e.type
  } catch {
    /* 名字取不到就显示 id */
  }
}, { immediate: true })

function onFocus() {
  open.value = true
  if (!hits.value.length) void search(q.value.replace(/^@/, '').trim())
}
function pick(h: Hit) {
  model.value = h.id
  label.value = h.name
  ltype.value = h.type
  q.value = ''
  open.value = false
  emit('pick', h)
}
function onKey(e: KeyboardEvent) {
  if (!open.value && (e.key === 'ArrowDown' || e.key === 'Enter')) return void (open.value = true)
  if (e.key === 'ArrowDown') { act.value = Math.min(hits.value.length - 1, act.value + 1); e.preventDefault() }
  else if (e.key === 'ArrowUp') { act.value = Math.max(0, act.value - 1); e.preventDefault() }
  else if (e.key === 'Enter') { const h = hits.value[act.value]; if (h) { pick(h); e.preventDefault() } }
  else if (e.key === 'Escape') open.value = false
}
const closeLater = () => window.setTimeout(() => (open.value = false), 150)
async function clear() {
  model.value = null
  label.value = ''
  await nextTick()
  inp.value?.focus()
}
</script>

<template>
  <div style="position: relative">
    <div v-if="model" class="chip">
      <span class="dot" :style="{ background: sch.color(ltype) }" />
      <b>{{ label || model.slice(0, 8) }}</b>
      <button type="button" class="x" title="更换" aria-label="更换" @click="clear">×</button>
    </div>
    <template v-else>
      <input
        ref="inp" v-model="q" class="input" :placeholder="placeholder ?? '输入 @ 或名字搜索设定'" autocomplete="off"
        role="combobox" :aria-expanded="open" @focus="onFocus" @blur="closeLater()" @keydown="onKey"
      />
      <div v-if="open" class="dropdown" role="listbox">
        <div v-if="loading && !hits.length" class="empty">搜索中…</div>
        <div v-else-if="!hits.length" class="empty">{{ q ? '没有匹配的设定' : '世界里还没有设定' }}</div>
        <div
          v-for="(h, i) in hits" :key="h.id" class="item" :class="{ act: i === act }" role="option" :aria-selected="i === act"
          @mouseenter="act = i" @mousedown.prevent="pick(h)"
        >
          <span class="dot" :style="{ background: sch.color(h.type) }" />{{ h.name }}<span class="t">{{ h.type }}</span>
        </div>
      </div>
    </template>
  </div>
</template>
