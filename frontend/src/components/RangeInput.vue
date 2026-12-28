<script setup lang="ts">
// 章节区间 [from, to)：null 表示开放。界面按"第 from – to 章"（含两端）显示，to 为空表示至今。
// 对外仍是 JSON 约定的 [from, to) 两元数组。
import { computed } from 'vue'

const model = defineModel<[number | null, number | null] | null>({ default: null })
defineProps<{ label?: string; max?: number }>()

const from = computed({
  get: () => model.value?.[0] ?? null,
  set: (v: number | null) => (model.value = [v, model.value?.[1] ?? null]),
})
// 显示用"含"端点：存储的 to 是开区间，所以显示 to-1
const toIncl = computed({
  get: () => (model.value?.[1] == null ? null : model.value[1] - 1),
  set: (v: number | null) => (model.value = [model.value?.[0] ?? null, v == null ? null : v + 1]),
})
const bad = computed(() => from.value != null && toIncl.value != null && toIncl.value < from.value)
const num = (e: Event) => {
  const s = (e.target as HTMLInputElement).value
  return s === '' ? null : Math.max(1, Math.floor(Number(s)))
}
</script>

<template>
  <div class="row" style="gap: 6px">
    <span v-if="label" class="small muted">{{ label }}</span>
    第 <input class="input" style="width: 80px" type="number" min="1" :max="max" :value="from ?? ''" placeholder="起" @input="from = num($event)" />
    – <input class="input" style="width: 80px" type="number" min="1" :max="max" :value="toIncl ?? ''" placeholder="至今" @input="toIncl = num($event)" /> 章
    <span v-if="bad" class="err-text">结束章不能早于起始章</span>
  </div>
</template>
