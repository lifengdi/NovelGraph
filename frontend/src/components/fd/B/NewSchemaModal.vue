<script setup lang="ts">
import UModal from '@/components/ui/UModal.vue'
import USelect from '@/components/ui/USelect.vue'
import { ref, watch } from 'vue'
import { api } from '@/api/client'
import { errText } from './util'
import type { SchemaRow } from './types'

const show = defineModel<boolean>('show', { required: true })
const props = defineProps<{ world: string; types: SchemaRow[] }>()
const emit = defineEmits<{ created: [string] }>()

const name = ref('')
const group = ref('')
const parent = ref('')
const busy = ref(false)
const err = ref('')
watch(show, (v) => v && ((name.value = ''), (group.value = ''), (parent.value = ''), (err.value = '')))

const groups = () => [...new Set(props.types.map((t) => t.body.group).filter(Boolean))] as string[]

async function create() {
  const n = name.value.trim()
  if (!n) return (err.value = '请填类型名')
  busy.value = true
  err.value = ''
  try {
    await api.post(`/worlds/${props.world}/schemas`, {
      type_name: n,
      parent: parent.value || null,
      body: { group: group.value.trim() || null, fields: [{ name: '说明', kind: 'text', options: [], required: false, indexed: false, default: null }] },
    })
    show.value = false
    emit('created', n)
  } catch (e) {
    err.value = errText(e)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <UModal v-model:show="show">
    <div>
      <form class="card" style="width: 420px" role="dialog" aria-label="新建设定类型" @submit.prevent="create">
        <h3>新建设定类型</h3>
        <label class="field"><span>类型名（例如：法则、血脉、秘境）</span><input v-model="name" class="input" maxlength="40" autofocus /></label>
        <label class="field"><span>分组</span><input v-model="group" class="input" list="fd-groups" placeholder="例如：物品、生灵" /></label>
        <datalist id="fd-groups"><option v-for="g in groups()" :key="g" :value="g" /></datalist>
        <label class="field"><span>继承自（可选）</span>
          <USelect v-model="parent"><option value="">不继承</option><option v-for="t in types" :key="t.type_name" :value="t.type_name">{{ t.type_name }}</option></USelect>
        </label>
        <p class="small muted">新类型会带一个「说明」字段，之后在编辑器里改。</p>
        <p v-if="err" class="err-text" role="alert">{{ err }}</p>
        <div class="row" style="justify-content: flex-end">
          <button type="button" class="btn" @click="show = false">取消</button>
          <button class="btn pri" :disabled="busy">创建</button>
        </div>
      </form>
    </div>
  </UModal>
</template>
