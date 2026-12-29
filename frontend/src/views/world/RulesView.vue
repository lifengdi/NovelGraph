<script setup lang="ts">
import USelect from '@/components/ui/USelect.vue'
// 一致性检查：对照 demo app3.js drawRules()、index.html #p-rules。
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useMessage } from 'naive-ui'
import { api } from '@/api/client'
import { useWorldStore } from '@/stores/world'
import { useCan } from '@/composables/useCan'
import EmptyState from '@/components/EmptyState.vue'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'

interface Subject { id: string; kind: string; name: string | null; type: string | null }
interface Violation { id: number; rule_id: string; template: string; severity: 'error' | 'warn' | 'info'; message: string; status: 'open' | 'ignored' | 'fixed'; found_at: string; subjects: Subject[] }
interface Rule { id: string; world_id: string | null; template: string; params: Record<string, unknown>; severity: string; enabled: boolean; note: string | null }
interface RunResult { new: number; fixed: number; by_rule: Record<string, number>; ran: string[] | number; errors: unknown[] }

const NAMES: Record<string, string> = {
  dead_reappears: '死人复活', realm_regress: '境界倒退', item_after_destroyed: '物品损毁后仍在用', age_mismatch: '年龄与世界历不符',
  cross_realm_kill: '跨大境界击杀（设定本 T4）', foreshadow_overdue: '伏笔超期', exclusive_overlap: '互斥关系重叠', similar_names: '名字过于相似', required_field: '必填字段缺失',
}
const LV = { error: ['p-err', '错误'], warn: ['p-warn', '警告'], info: ['p-info', '提示'] } as const
const ST = { open: '待处理', ignored: '已忽略', fixed: '已修复' } as const

const world = useWorldStore()
const { write: canWrite, owner: isOwner } = useCan()
const router = useRouter()
const msg = useMessage()
const wid = computed(() => world.current?.id ?? '')
const items = ref<Violation[]>([])
const rules = ref<Rule[]>([])
const status = ref<'open' | 'ignored' | 'fixed'>('open')
const sev = ref<'' | 'error' | 'warn' | 'info'>('')
const loading = ref(true)
const running = ref(false)
const err = ref('')
const lastRun = ref('')
const counts = ref<Record<string, number>>({ open: 0, ignored: 0, fixed: 0 })

async function load() {
  if (!wid.value) return
  loading.value = true
  err.value = ''
  try {
    const q = { status: status.value, severity: sev.value || undefined, limit: 500 }
    const [v, r] = await Promise.all([api.get<Violation[]>(`/worlds/${wid.value}/violations`, { query: q }), api.get<Rule[]>(`/worlds/${wid.value}/rules`)])
    items.value = v
    rules.value = r
    for (const s of ['open', 'ignored', 'fixed']) {
      counts.value[s] = s === status.value && !sev.value ? v.length : (await api.get<Violation[]>(`/worlds/${wid.value}/violations`, { query: { status: s, limit: 500 }, quiet: true })).length
    }
  } catch (e) {
    err.value = (e as Error).message
  } finally {
    loading.value = false
  }
}
onMounted(load)
watch([wid, status, sev], load)

async function runAll() {
  running.value = true
  const t0 = performance.now()
  try {
    const r = await api.post<RunResult>(`/worlds/${wid.value}/rules/run`)
    lastRun.value = `刚刚完成 · 运行 ${Array.isArray(r.ran) ? r.ran.length : r.ran} 条规则 · 新增 ${r.new} 条、修复 ${r.fixed} 条 · 用时 ${((performance.now() - t0) / 1000).toFixed(1)} 秒`
    if (r.errors?.length) msg.warning(`有 ${r.errors.length} 条规则运行出错`)
    else msg.success('全量检查完成')
    await load()
  } finally {
    running.value = false
  }
}
async function act(v: Violation, what: 'ignore' | 'reopen') {
  await api.post(`/worlds/${wid.value}/violations/${v.id}/${what}`)
  msg.success(what === 'ignore' ? '已忽略，之后检查不会再报这一条' : '已重新打开')
  await load()
}
async function toggle(r: Rule) {
  try {
    await api.put(`/worlds/${wid.value}/rules/${r.id}`, { enabled: !r.enabled })
    r.enabled = !r.enabled
  } catch (e) {
    msg.error((e as Error).message)
  }
}
function locate(s: Subject) {
  if (s.kind === 'entity') void router.push({ name: 'entity-detail', params: { world: wid.value, id: s.id } })
  else if (s.kind === 'foreshadow') void router.push({ name: 'foreshadows', params: { world: wid.value } })
}
const tpl = (t: string) => NAMES[t] ?? t
const when = (s: string) => new Date(s).toLocaleString()
const shown = computed(() => [...items.value].sort((a, b) => ['error', 'warn', 'info'].indexOf(a.severity) - ['error', 'warn', 'info'].indexOf(b.severity)))
</script>

<template>
  <div>
    <div class="row" style="margin-bottom: 12px">
      <h2 style="margin: 0">一致性检查</h2>
      <button class="btn pri" :disabled="running || !canWrite" @click="runAll">{{ running ? '检查中…' : '全量检查' }}</button>
      <span class="muted small">{{ lastRun }}</span>
    </div>
    <LoadingSkeleton v-if="loading && !items.length && !rules.length" />
    <div v-else-if="err" class="banner err">加载失败：{{ err }} <button class="btn sm" @click="load">重试</button></div>
    <template v-else>
      <div class="card">
        <div class="row" style="margin-bottom: 8px">
          <div class="tabs rl-tabs" style="margin: 0; border: 0">
            <button v-for="(n, k) in ST" :key="k" :class="{ on: status === k }" @click="status = k">{{ n }} {{ counts[k] || '' }}</button>
          </div>
          <USelect v-model="sev" inline aria-label="按级别筛选" class="rl-sev" style="margin-left: auto">
            <option value="">全部级别</option><option value="error">错误</option><option value="warn">警告</option><option value="info">提示</option>
          </USelect>
        </div>
        <EmptyState v-if="!items.length" :title="status === 'open' ? '没有待处理的问题' : '这里没有记录'" :hint="status === 'open' ? '点「全量检查」重新扫描一遍。' : ''" icon="✅" />
        <div v-else class="rl-cards">
          <div v-for="v in shown" :key="v.id" class="rl-card">
            <div class="rl-top"><span class="pill" :class="LV[v.severity][0]">{{ LV[v.severity][1] }}</span><span class="small muted">{{ tpl(v.template) }}</span><span class="small muted" style="margin-left: auto">{{ when(v.found_at) }}</span></div>
            <div style="margin: 6px 0">{{ v.message }}</div>
            <div><a v-for="s in v.subjects" :key="s.id" href="#" class="tag" style="text-decoration: none" @click.prevent="locate(s)">{{ s.name ?? '（已删除）' }}<span v-if="s.type" class="muted small"> {{ s.type }}</span></a></div>
            <div class="rl-ops">
              <button v-if="v.subjects[0] && v.subjects[0].kind !== 'unknown'" class="btn sm" @click="locate(v.subjects[0])">定位</button>
              <button v-if="v.status === 'open'" class="btn sm" :disabled="!canWrite" @click="act(v, 'ignore')">忽略</button>
              <button v-else class="btn sm" :disabled="!canWrite" @click="act(v, 'reopen')">重新打开</button>
            </div>
          </div>
        </div>
        <table v-if="items.length" class="rl-table">
          <tr><th>级别</th><th>规则</th><th>问题</th><th>位置</th><th>发现时间</th><th></th></tr>
          <tr v-for="v in shown" :key="v.id">
            <td><span class="pill" :class="LV[v.severity][0]">{{ LV[v.severity][1] }}</span></td>
            <td><code>{{ v.template }}</code><div class="small muted">{{ tpl(v.template) }}</div></td>
            <td>{{ v.message }}</td>
            <td>
              <a v-for="s in v.subjects" :key="s.id" href="#" class="tag" style="text-decoration: none" @click.prevent="locate(s)">{{ s.name ?? '（已删除）' }}<span v-if="s.type" class="muted small"> {{ s.type }}</span></a>
            </td>
            <td class="small muted">{{ when(v.found_at) }}</td>
            <td>
              <div class="row" style="flex-wrap: nowrap">
                <button v-if="v.subjects[0] && v.subjects[0].kind !== 'unknown'" class="btn sm" @click="locate(v.subjects[0])">定位</button>
                <button v-if="v.status === 'open'" class="btn sm" :disabled="!canWrite" @click="act(v, 'ignore')">忽略</button>
                <button v-else class="btn sm" :disabled="!canWrite" @click="act(v, 'reopen')">重新打开</button>
              </div>
            </td>
          </tr>
        </table>
      </div>
      <div class="card" style="margin-top: 14px">
        <h3>启用的规则 <span class="muted small">{{ isOwner ? '勾选即启用或停用' : '只有所有者能改规则' }}</span></h3>
        <div class="small">
          <label v-for="r in rules" :key="r.id" class="rl-rule">
            <input type="checkbox" :checked="r.enabled" :disabled="!isOwner" @change="toggle(r)" />
            <code>{{ r.template }}</code> {{ tpl(r.template) }} <span class="pill" :class="LV[r.severity as 'error' | 'warn' | 'info']?.[0]">{{ LV[r.severity as 'error' | 'warn' | 'info']?.[1] }}</span>
          </label>
          <span v-if="!rules.length" class="muted">还没有规则</span>
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.rl-cards { display: none; }
.rl-rule { display: inline-block; width: 32%; margin-bottom: 4px; }
.rl-card { border: 1px solid var(--line); border-radius: 10px; padding: 10px 12px; background: var(--panel); }
.rl-top { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.rl-ops { display: flex; gap: 8px; margin-top: 8px; }
.rl-ops .btn { flex: 1; }
@media (max-width: 1199px) { .rl-rule { width: 48%; } }
@media (max-width: 767px) {
  .rl-cards { display: grid; gap: 8px; }
  .rl-table { display: none; }
  .rl-rule { display: flex; width: 100%; align-items: center; gap: 6px; flex-wrap: wrap; padding: 6px 0; min-height: 40px; }
  .rl-rule code { word-break: break-all; }
  .rl-tabs { width: 100%; }
}
</style>
