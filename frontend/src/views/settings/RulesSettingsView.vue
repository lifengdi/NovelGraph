<script setup lang="ts">
import USelect from '@/components/ui/USelect.vue'
import { computed, onMounted, ref } from 'vue'
import { useMessage } from 'naive-ui'
import { api } from '@/api/client'
import { useWorldStore } from '@/stores/world'
import SettingsFrame from '@/components/fd/B/SettingsFrame.vue'
import RuleParams from '@/components/fd/B/RuleParams.vue'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import { deepEq, errText } from '@/components/fd/B/util'

type Sev = 'error' | 'warn' | 'info'
interface Tpl { template: string; default_params: Record<string, unknown>; applies_to: string[] }
interface Rule { id: string; world_id: string | null; template: string; params: Record<string, unknown>; severity: Sev; enabled: boolean; note: string | null }
interface Row { template: string; defaults: Record<string, unknown>; id: string | null; params: Record<string, unknown>; severity: Sev; enabled: boolean }
interface RunRes { new: number; fixed: number; by_rule: Record<string, number>; ran: string[] | number; errors: { template: string; error: string }[] }

const NAMES: Record<string, string> = {
  dead_reappears: '死人复活', realm_regress: '境界倒退', item_after_destroyed: '物品损毁后仍在用', age_mismatch: '年龄与世界历不符',
  cross_realm_kill: '跨大境界击杀（设定本 T4）', foreshadow_overdue: '伏笔超期', exclusive_overlap: '互斥关系重叠', similar_names: '名字过于相似', required_field: '必填字段缺失',
}
const LEVELS: [Sev, string][] = [['error', '错误'], ['warn', '警告'], ['info', '提示']]

const world = useWorldStore()
const msg = useMessage()
const wid = computed(() => world.current!.id)
const rows = ref<Row[]>([])
const orig = ref<Row[]>([])
const loading = ref(true)
const loadErr = ref('')
const saving = ref(false)
const run = ref<RunRes | null>(null)
const readonly = computed(() => !world.isOwner)
const dirty = computed(() => !deepEq(rows.value, orig.value))

async function load() {
  loading.value = true
  try {
    const [tpls, rules] = await Promise.all([api.get<Tpl[]>(`/worlds/${wid.value}/rules/templates`), api.get<Rule[]>(`/worlds/${wid.value}/rules`)])
    // 每个模板对应一条本世界的规则；没有就按默认值显示，保存时才创建
    rows.value = tpls.map((t) => {
      const r = rules.find((x) => x.world_id === wid.value && x.template === t.template) ?? rules.find((x) => x.template === t.template)
      const own = r && r.world_id === wid.value
      return { template: t.template, defaults: t.default_params, id: own ? r!.id : null, params: { ...(r?.params ?? {}) }, severity: r?.severity ?? 'warn', enabled: r ? r.enabled : false }
    })
    orig.value = JSON.parse(JSON.stringify(rows.value))
  } catch (e) {
    loadErr.value = errText(e)
  } finally {
    loading.value = false
  }
}
onMounted(load)

async function save() {
  saving.value = true
  run.value = null
  try {
    for (const r of rows.value) {
      const o = orig.value.find((x) => x.template === r.template)
      if (deepEq(r, o)) continue
      const body = { params: r.params, severity: r.severity, enabled: r.enabled }
      if (r.id) await api.put(`/worlds/${wid.value}/rules/${r.id}`, body)
      else await api.post(`/worlds/${wid.value}/rules`, { template: r.template, ...body })
    }
    await load()
    run.value = await api.post<RunRes>(`/worlds/${wid.value}/rules/run`)
    msg.success('已保存并完成全量检查')
  } catch (e) {
    msg.error(errText(e))
    await load()
  } finally {
    saving.value = false
  }
}
async function runOnly() {
  saving.value = true
  try {
    run.value = await api.post<RunRes>(`/worlds/${wid.value}/rules/run`)
  } catch (e) {
    msg.error(errText(e))
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <SettingsFrame owner-only>
    <LoadingSkeleton v-if="loading" :rows="6" />
    <div v-else-if="loadErr" class="banner err">{{ loadErr }}</div>
    <div v-else class="card">
      <table aria-label="一致性规则">
        <thead><tr><th style="width: 230px">规则</th><th>启用</th><th>级别</th><th>参数</th></tr></thead>
        <tbody>
          <tr v-for="r in rows" :key="r.template">
            <td><code>{{ r.template }}</code><br /><span class="small">{{ NAMES[r.template] ?? r.template }}</span></td>
            <td><input v-model="r.enabled" type="checkbox" :disabled="readonly" :aria-label="`启用 ${r.template}`" /></td>
            <td>
              <USelect v-model="r.severity" inline :disabled="readonly" :aria-label="`${r.template} 级别`">
                <option v-for="[v, l] in LEVELS" :key="v" :value="v">{{ l }}</option>
              </USelect>
            </td>
            <td><RuleParams v-model="r.params" :defaults="r.defaults" :disabled="readonly" /></td>
          </tr>
        </tbody>
      </table>
      <div class="row" style="margin-top: 10px">
        <button class="btn sm pri" :disabled="readonly || !dirty || saving" @click="save">{{ saving ? '检查中…' : '保存并检查' }}</button>
        <button class="btn sm" :disabled="saving" @click="runOnly">只跑一次检查</button>
        <span v-if="dirty" class="pill p-warn">有未保存的修改</span>
        <span class="small muted">参数留空或没改的项使用默认值。保存后会对整个世界跑一次检查。</span>
      </div>
      <div v-if="run" class="sug" style="margin-top: 10px" role="status">
        检查完成：运行 {{ Array.isArray(run.ran) ? run.ran.length : run.ran }} 条规则，新增违规 {{ run.new }}，已修复 {{ run.fixed }}。
        <span v-for="(n, k) in run.by_rule" :key="k" class="tag">{{ NAMES[k as string] ?? k }} {{ n }}</span>
        <div v-for="(e, i) in run.errors" :key="i" class="err-text">{{ e.template }}：{{ e.error }}</div>
        <router-link :to="`/w/${wid}/rules`">去看违规列表</router-link>
      </div>
    </div>
  </SettingsFrame>
</template>
