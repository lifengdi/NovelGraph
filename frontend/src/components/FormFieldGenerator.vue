<script setup lang="ts">
import USelect from '@/components/ui/USelect.vue'
// 按 schema 字段 kind 渲染：text / longtext / number / enum / multi / bool / ref
import { NSwitch } from 'naive-ui'
import EntityPicker from './EntityPicker.vue'

export interface FieldDef {
  name: string
  kind: 'text' | 'longtext' | 'number' | 'enum' | 'multi' | 'bool' | 'ref'
  options?: string[]
  required?: boolean
  default?: unknown
  /** ref 字段限定的设定类型 */
  refType?: string
}

const model = defineModel<Record<string, unknown>>({ required: true })
defineProps<{ fields: FieldDef[]; worldId?: string; errors?: Record<string, string> }>()

const set = (k: string, v: unknown) => (model.value = { ...model.value, [k]: v })
const arr = (k: string) => (Array.isArray(model.value[k]) ? (model.value[k] as string[]) : [])
const toggle = (k: string, o: string) => set(k, arr(k).includes(o) ? arr(k).filter((x) => x !== o) : [...arr(k), o])
</script>

<template>
  <div>
    <label v-for="f in fields" :key="f.name" class="field">
      <span>{{ f.name }}<b v-if="f.required" style="color: var(--err)"> *</b></span>
      <textarea v-if="f.kind === 'longtext'" class="input" style="min-height: 64px" :value="(model[f.name] as string) ?? ''" @input="set(f.name, ($event.target as HTMLTextAreaElement).value)" />
      <input v-else-if="f.kind === 'number'" class="input" type="number" :value="(model[f.name] as number) ?? ''" @input="set(f.name, ($event.target as HTMLInputElement).value === '' ? null : Number(($event.target as HTMLInputElement).value))" />
      <USelect v-else-if="f.kind === 'enum'" :value="(model[f.name] as string) ?? ''" @change="set(f.name, ($event.target as HTMLSelectElement).value || null)">
        <option value="">（未选）</option>
        <option v-for="o in f.options ?? []" :key="o" :value="o">{{ o }}</option>
      </USelect>
      <div v-else-if="f.kind === 'multi'" class="row" style="gap: 6px">
        <label v-for="o in f.options ?? []" :key="o" class="small"><input type="checkbox" :checked="arr(f.name).includes(o)" @change="toggle(f.name, o)" /> {{ o }}</label>
      </div>
      <NSwitch v-else-if="f.kind === 'bool'" :value="!!model[f.name]" @update:value="(v: boolean) => set(f.name, v)" />
      <EntityPicker v-else-if="f.kind === 'ref'" :world-id="worldId ?? ''" :type="f.refType" :model-value="(model[f.name] as string) ?? null" @update:model-value="(v) => set(f.name, v)" />
      <input v-else class="input" :value="(model[f.name] as string) ?? ''" @input="set(f.name, ($event.target as HTMLInputElement).value)" />
      <span v-if="errors?.[f.name]" class="err-text">{{ errors[f.name] }}</span>
    </label>
  </div>
</template>
