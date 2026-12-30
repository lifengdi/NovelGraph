<script setup lang="ts">
import USelect from '@/components/ui/USelect.vue'
import { computed, onMounted, ref } from 'vue'
import { useMessage } from 'naive-ui'
import { api, ConflictError } from '@/api/client'
import { useWorldStore } from '@/stores/world'
import SettingsFrame from '@/components/fd/B/SettingsFrame.vue'
import SchemaFieldEditor from '@/components/fd/B/SchemaFieldEditor.vue'
import SchemaReportCard from '@/components/fd/B/SchemaReport.vue'
import SchemaYamlModal from '@/components/fd/B/SchemaYamlModal.vue'
import NewSchemaModal from '@/components/fd/B/NewSchemaModal.vue'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import EmptyState from '@/components/EmptyState.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import { deepEq, errText } from '@/components/fd/B/util'
import type { SchemaField, SchemaReport, SchemaRow } from '@/components/fd/B/types'

const world = useWorldStore()
const msg = useMessage()
const wid = computed(() => world.current!.id)

const list = ref<SchemaRow[]>([])
const loading = ref(true)
const loadErr = ref('')
const sel = ref<string | null>(null)
const cur = ref<SchemaRow | null>(null)
const inheritedNames = ref<string[]>([])
const draft = ref<{ parent: string; group: string; fields: SchemaField[] }>({ parent: '', group: '', fields: [] })
const report = ref<SchemaReport | null>(null)
const saving = ref(false)
const showYaml = ref(false)
const showNew = ref(false)
const showDel = ref(false)
const canWrite = computed(() => world.canWrite)
const clone = <T,>(x: T): T => JSON.parse(JSON.stringify(x))

const groups = computed(() => {
  const m = new Map<string, SchemaRow[]>()
  for (const t of list.value) {
    const g = t.body.group || '未分组'
    m.set(g, [...(m.get(g) ?? []), t])
  }
  return [...m.entries()]
})
const dirty = computed(() => !!cur.value && !deepEq(draft.value, { parent: cur.value.parent ?? '', group: cur.value.body.group ?? '', fields: cur.value.body.fields }))
const colorOf = (t: string) => `hsl(${[...t].reduce((a, c) => a + c.charCodeAt(0), 0) * 37 % 360} 55% 50%)`

async function loadList() {
  list.value = await api.get<SchemaRow[]>(`/worlds/${wid.value}/schemas`)
}
async function open(t: string, keepReport = false, force = false) {
  if (!force && dirty.value && !confirm('当前类型有未保存的修改，放弃修改？')) return
  sel.value = t
  if (!keepReport) report.value = null
  const r = await api.get<SchemaRow & { fields: SchemaField[] }>(`/worlds/${wid.value}/schemas/${encodeURIComponent(t)}`)
  cur.value = r
  const own = new Set(r.body.fields.map((f) => f.name))
  inheritedNames.value = (r.fields ?? []).filter((f) => !own.has(f.name)).map((f) => f.name)
  draft.value = { parent: r.parent ?? '', group: r.body.group ?? '', fields: clone(r.body.fields) }
}
async function init() {
  loading.value = true
  try {
    await loadList()
    if (list.value.length) await open(sel.value && list.value.some((t) => t.type_name === sel.value) ? sel.value : (list.value.find((t) => t.type_name === '人物') ?? list.value[0]).type_name)
  } catch (e) {
    loadErr.value = errText(e)
  } finally {
    loading.value = false
  }
}
onMounted(init)

async function save() {
  const c = cur.value!
  saving.value = true
  try {
    const body = { ...c.body, group: draft.value.group.trim() || null, fields: draft.value.fields }
    const r = await api.put<SchemaRow & { report: SchemaReport }>(`/worlds/${wid.value}/schemas/${encodeURIComponent(c.type_name)}`, { parent: draft.value.parent || null, body }, { version: c.rev })
    report.value = r.report
    await loadList()
    await open(c.type_name, true, true)
    msg.success(`已保存，生成 rev ${r.rev}`)
  } catch (e) {
    if (e instanceof ConflictError) await open(c.type_name, false, true)
    else msg.error(errText(e))
  } finally {
    saving.value = false
  }
}
async function recheck() {
  try {
    report.value = await api.get<SchemaReport>(`/worlds/${wid.value}/schemas/${encodeURIComponent(sel.value!)}/report`)
  } catch (e) {
    msg.error(errText(e))
  }
}
async function remove() {
  try {
    await api.del(`/worlds/${wid.value}/schemas/${encodeURIComponent(sel.value!)}`)
    showDel.value = false
    sel.value = null
    cur.value = null
    report.value = null
    msg.success('已删除类型')
    await init()
  } catch (e) {
    showDel.value = false
    msg.error(errText(e))
  }
}
async function created(name: string) {
  msg.success('已新建类型：' + name)
  await loadList()
  await open(name)
}
async function yamlApplied() {
  await loadList()
  if (sel.value) await open(sel.value, false, true)
}
</script>

<template>
  <SettingsFrame>
    <LoadingSkeleton v-if="loading" :rows="6" />
    <div v-else-if="loadErr" class="banner err">{{ loadErr }}</div>
    <EmptyState v-else-if="!list.length" title="还没有设定类型" hint="新建一个，或上传 YAML。">
      <button v-if="canWrite" class="btn sm pri" @click="showNew = true">＋ 新建类型</button>
    </EmptyState>
    <div v-else class="split">
      <div class="card">
        <div class="list">
          <template v-for="[g, ts] in groups" :key="g">
            <div class="small muted" style="margin-top: 6px">{{ g }}</div>
            <div v-for="t in ts" :key="t.type_name" class="sug" role="button" tabindex="0" style="cursor: pointer" :style="t.type_name === sel ? 'outline: 2px solid var(--brand)' : ''"
              @click="open(t.type_name)" @keydown.enter="open(t.type_name)">
              <span class="dot" :style="{ background: colorOf(t.type_name) }" /> {{ t.type_name }}
              <span class="muted small">{{ t.body.fields.length }} 个字段 · {{ t.n_entities ?? 0 }} 条</span>
            </div>
          </template>
        </div>
        <button v-if="canWrite" class="btn sm pri" style="margin-top: 8px" @click="showNew = true">＋ 新建类型</button>
      </div>

      <div v-if="cur">
        <div class="card">
          <div class="row">
            <h3 style="margin: 0">{{ cur.type_name }}</h3>
            <span class="muted small">Schema rev {{ cur.rev }}</span>
            <span v-if="dirty" class="pill p-warn">有未保存的修改</span>
            <button class="btn sm" style="margin-left: auto" @click="showYaml = true">查看 / 下载 / 上传 YAML</button>
          </div>
          <div class="row" style="margin: 10px 0">
            <label class="small muted">分组 <input v-model="draft.group" class="input" style="width: 130px; max-width: 100%" :disabled="!canWrite" aria-label="分组" /></label>
            <label class="small muted">继承自
              <USelect v-model="draft.parent" style="width: 140px; max-width: 100%" :disabled="!canWrite" aria-label="父类型">
                <option value="">不继承</option>
                <option v-for="t in list.filter((x) => x.type_name !== cur!.type_name)" :key="t.type_name" :value="t.type_name">{{ t.type_name }}</option>
              </USelect>
            </label>
          </div>
          <SchemaFieldEditor v-model="draft.fields" :readonly="!canWrite" :inherited="inheritedNames" @error="msg.warning" />
          <p class="small muted">保存后会生成新的 Schema 版本，并检查已有数据，不合格的列成报告（不自动改数据）。固定字段：名称、别名、简介、标签、背景、隐藏设定。</p>
          <div class="row">
            <button class="btn pri" :disabled="!canWrite || !dirty || saving" @click="save">{{ saving ? '保存中…' : '保存（生成新 rev）' }}</button>
            <button class="btn" :disabled="!dirty" @click="open(cur!.type_name, false, true)">还原</button>
            <button class="btn" @click="recheck">重新校验存量</button>
            <button v-if="world.isOwner" class="btn" style="margin-left: auto; color: var(--err)" @click="showDel = true">删除类型</button>
          </div>
        </div>
        <SchemaReportCard v-if="report" :report="report" :world="wid" :rev="cur.rev" />
      </div>
    </div>

    <NewSchemaModal v-model:show="showNew" :world="wid" :types="list" @created="created" />
    <SchemaYamlModal v-model:show="showYaml" :world="wid" :type="sel" :can-write="canWrite" @applied="yamlApplied" />
    <ConfirmDialog v-model:show="showDel" :title="`删除类型「${sel}」？`" content="还有设定在用，或被别的类型继承时会被拒绝。历史 rev 一并删除。" ok-text="删除" danger @ok="remove" />
  </SettingsFrame>
</template>
