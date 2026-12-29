<script setup lang="ts">
import USelect from '@/components/ui/USelect.vue'
// 多选类型：已选的显示成可点掉的标签，下拉里选新的。空 = 不限。
const model = defineModel<string[]>({ required: true })
defineProps<{ options: string[]; disabled?: boolean; label: string }>()
function add(ev: Event) {
  const el = ev.target as HTMLSelectElement
  if (el.value && !model.value.includes(el.value)) model.value = [...model.value, el.value]
  el.value = ''
}
</script>

<template>
  <div>
    <span v-for="t in model" :key="t" class="tag">
      {{ t }} <button v-if="!disabled" type="button" style="border: 0; background: none; cursor: pointer; color: inherit; padding: 0 0 0 2px" :aria-label="`移除 ${t}`" @click="model = model.filter((x) => x !== t)">×</button>
    </span>
    <span v-if="!model.length" class="muted small">不限 </span>
    <USelect v-if="!disabled" size="sm" inline :aria-label="label" @change="add">
      <option value="">＋ 添加</option>
      <option v-for="o in options.filter((x) => !model.includes(x))" :key="o" :value="o">{{ o }}</option>
    </USelect>
  </div>
</template>
