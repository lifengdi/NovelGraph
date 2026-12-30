<script setup lang="ts">
import USelect from '@/components/ui/USelect.vue'
// 设定类型的字段编辑器（演示页 drawWset 设定类型页签 + addField）。
import { ref } from 'vue'
import { KIND_LABEL, KINDS, type FieldKind, type SchemaField } from './types'

const fields = defineModel<SchemaField[]>({ required: true })
defineProps<{ readonly?: boolean; inherited?: string[] }>()
const emit = defineEmits<{ error: [string] }>()

const nf = ref<{ name: string; kind: FieldKind; options: string }>({ name: '', kind: 'text', options: '' })
const hasOpts = (k: FieldKind) => k === 'enum' || k === 'multi'
const parseOpts = (s: string) => [...new Set(s.split(/[、,，\n]/).map((x) => x.trim()).filter(Boolean))]

function add() {
  const name = nf.value.name.trim()
  if (!name) return emit('error', '请填字段名')
  if (fields.value.some((f) => f.name === name)) return emit('error', `字段名重复：${name}`)
  fields.value = [...fields.value, { name, kind: nf.value.kind, options: hasOpts(nf.value.kind) ? parseOpts(nf.value.options) : [], required: false, indexed: nf.value.kind === 'enum', default: null }]
  nf.value = { name: '', kind: 'text', options: '' }
}
function remove(i: number) {
  fields.value = fields.value.filter((_, j) => j !== i)
}
function move(i: number, d: number) {
  const a = [...fields.value]
  const j = i + d
  if (j < 0 || j >= a.length) return
  ;[a[i], a[j]] = [a[j], a[i]]
  fields.value = a
}
function rename(i: number, v: string) {
  const name = v.trim()
  if (!name || fields.value.some((f, j) => j !== i && f.name === name)) return emit('error', name ? `字段名重复：${name}` : '字段名不能为空')
  fields.value[i].name = name
}
function setKind(f: SchemaField, k: FieldKind) {
  f.kind = k
  if (!hasOpts(k)) f.options = []
  f.default = null
}
function setDefault(f: SchemaField, raw: string) {
  if (raw === '') f.default = null
  else if (f.kind === 'number') f.default = Number.isFinite(Number(raw)) ? Number(raw) : null
  else if (f.kind === 'bool') f.default = raw === 'true'
  else f.default = raw
}
</script>

<template>
  <div>
    <table aria-label="字段列表">
      <thead>
        <tr><th>字段</th><th>类型</th><th>选项（用顿号分隔）</th><th>必填</th><th>建索引</th><th>默认值</th><th style="width: 130px"></th></tr>
      </thead>
      <tbody>
        <tr v-for="(f, i) in fields" :key="i">
          <td><input class="input" :value="f.name" :disabled="readonly" aria-label="字段名" @change="rename(i, ($event.target as HTMLInputElement).value)" /></td>
          <td>
            <USelect :value="f.kind" :disabled="readonly" aria-label="字段类型" @change="setKind(f, ($event.target as HTMLSelectElement).value as FieldKind)">
              <option v-for="k in KINDS" :key="k" :value="k">{{ KIND_LABEL[k] }}</option>
            </USelect>
          </td>
          <td>
            <input v-if="hasOpts(f.kind)" class="input" :value="f.options.join('、')" :disabled="readonly" placeholder="选项" aria-label="选项" @change="f.options = parseOpts(($event.target as HTMLInputElement).value)" />
            <span v-else class="muted">—</span>
          </td>
          <td><input v-model="f.required" type="checkbox" :disabled="readonly" aria-label="必填" /></td>
          <td><input v-model="f.indexed" type="checkbox" :disabled="readonly" aria-label="建索引" /></td>
          <td>
            <USelect v-if="f.kind === 'bool'" :value="f.default === null || f.default === undefined ? '' : String(f.default)" :disabled="readonly" aria-label="默认值" @change="setDefault(f, ($event.target as HTMLSelectElement).value)">
              <option value="">无</option><option value="true">是</option><option value="false">否</option>
            </USelect>
            <USelect v-else-if="f.kind === 'enum'" :value="(f.default as string) ?? ''" :disabled="readonly" aria-label="默认值" @change="setDefault(f, ($event.target as HTMLSelectElement).value)">
              <option value="">无</option><option v-for="o in f.options" :key="o" :value="o">{{ o }}</option>
            </USelect>
            <span v-else-if="f.kind === 'multi' || f.kind === 'ref'" class="muted">—</span>
            <input v-else class="input" :type="f.kind === 'number' ? 'number' : 'text'" :value="(f.default as string) ?? ''" :disabled="readonly" placeholder="无" aria-label="默认值" @change="setDefault(f, ($event.target as HTMLInputElement).value)" />
          </td>
          <td class="row" style="flex-wrap: nowrap; gap: 4px">
            <button class="btn sm" :disabled="readonly || i === 0" aria-label="上移" @click="move(i, -1)">↑</button>
            <button class="btn sm" :disabled="readonly || i === fields.length - 1" aria-label="下移" @click="move(i, 1)">↓</button>
            <button class="btn sm" style="color: var(--err)" :disabled="readonly" @click="remove(i)">删除</button>
          </td>
        </tr>
        <tr v-if="!fields.length"><td colspan="7" class="muted">这个类型还没有自己的字段</td></tr>
      </tbody>
    </table>
    <p v-if="inherited?.length" class="small muted">继承自父类型的字段（在这里不能改）：{{ inherited.join('、') }}</p>
    <div v-if="!readonly" class="row" style="margin-top: 10px">
      <input v-model="nf.name" class="input" style="width: 160px; max-width: 100%" placeholder="新字段名" aria-label="新字段名" @keydown.enter="add" />
      <USelect v-model="nf.kind" style="width: 110px; max-width: 100%" aria-label="新字段类型">
        <option v-for="k in KINDS" :key="k" :value="k">{{ KIND_LABEL[k] }}</option>
      </USelect>
      <input v-if="hasOpts(nf.kind)" v-model="nf.options" class="input" style="width: 240px; max-width: 100%" placeholder="选项，用顿号分隔" aria-label="新字段选项" />
      <button class="btn sm pri" @click="add">＋ 添加字段</button>
    </div>
  </div>
</template>
