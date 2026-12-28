<script setup lang="ts">
// 规则参数编辑：按默认参数的值类型生成输入（数字、文本、列表用顿号分隔、布尔）。
import { computed } from 'vue'

const params = defineModel<Record<string, unknown>>({ required: true })
const props = defineProps<{ defaults: Record<string, unknown>; disabled?: boolean }>()

const LABEL: Record<string, string> = {
  exempt_roles: '豁免角色', realm_order: '境界顺序', allow_event_tags: '例外事件标签', relation_types: '关系类型', tolerance: '容差（年）',
  max_gap: '最大差距（大境界）', exempt_tag: '豁免标签', killer_roles: '击杀者角色', victim_roles: '被击杀角色', grace_chapters: '宽限（章）',
  relation_type: '关系类型', threshold: '阈值', type: '设定类型', field: '字段',
}
const keys = computed(() => Object.keys(props.defaults))
const val = (k: string) => (k in params.value ? params.value[k] : props.defaults[k])
const isList = (k: string) => Array.isArray(props.defaults[k])
const isNum = (k: string) => typeof props.defaults[k] === 'number'

function set(k: string, raw: string) {
  const v: unknown = isList(k) ? raw.split(/[、,，]/).map((x) => x.trim()).filter(Boolean) : isNum(k) ? (raw === '' ? props.defaults[k] : Number(raw)) : raw
  params.value = { ...params.value, [k]: v }
}
</script>

<template>
  <div class="row" style="gap: 8px 14px">
    <span v-if="!keys.length" class="muted">—</span>
    <label v-for="k in keys" :key="k" class="small muted">
      {{ LABEL[k] ?? k }}
      <input class="input" :style="{ width: isNum(k) ? '80px' : isList(k) ? '230px' : '120px' }" :type="isNum(k) ? 'number' : 'text'" :disabled="disabled"
        :value="isList(k) ? (val(k) as string[]).join('、') : (val(k) as string)" :aria-label="LABEL[k] ?? k" @change="set(k, ($event.target as HTMLInputElement).value)" />
    </label>
  </div>
</template>
