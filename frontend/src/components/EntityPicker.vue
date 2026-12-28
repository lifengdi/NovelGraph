<script setup lang="ts">
// 实体选择器：输入关键字（可以带前导 @）搜索设定，GET /worlds/{w}/entities?q=
import { ref, watch } from 'vue'
import { api } from '@/api/client'

interface Hit {
  id: string
  name: string
  type: string
}
const model = defineModel<string | null>({ default: null })
const props = defineProps<{ worldId: string; type?: string; placeholder?: string }>()
const emit = defineEmits<{ pick: [Hit] }>()

const q = ref('')
const hits = ref<Hit[]>([])
const open = ref(false)
const label = ref('')
let timer: number | undefined
let seq = 0

watch(q, (v) => {
  window.clearTimeout(timer)
  const kw = v.replace(/^@/, '').trim()
  if (!props.worldId || !kw) {
    hits.value = []
    return
  }
  timer = window.setTimeout(async () => {
    const my = ++seq
    try {
      const r = await api.get<Hit[]>(`/worlds/${props.worldId}/entities`, { query: { q: kw, type: props.type, limit: 20 }, quiet: true })
      if (my === seq) hits.value = r
    } catch {
      if (my === seq) hits.value = []
    }
  }, 200)
})

function pick(h: Hit) {
  model.value = h.id
  label.value = h.name
  q.value = ''
  open.value = false
  emit('pick', h)
}
const closeLater = () => window.setTimeout(() => (open.value = false), 150)
function clear() {
  model.value = null
  label.value = ''
}
</script>

<template>
  <div style="position: relative">
    <div v-if="model" class="row" style="gap: 6px">
      <span class="tag" style="margin: 0">{{ label || model }}</span>
      <button type="button" class="btn sm" @click="clear">更换</button>
    </div>
    <template v-else>
      <input v-model="q" class="input" :placeholder="placeholder ?? '输入 @ 或名字搜索设定'" @focus="open = true" @blur="closeLater()" />
      <div v-if="open && hits.length" class="card" style="position: absolute; z-index: 30; left: 0; right: 0; top: 36px; padding: 4px; max-height: 240px; overflow: auto">
        <div v-for="h in hits" :key="h.id" class="sug" style="margin: 2px; cursor: pointer" @mousedown.prevent="pick(h)">
          {{ h.name }} <span class="muted small">{{ h.type }}</span>
        </div>
      </div>
    </template>
  </div>
</template>
