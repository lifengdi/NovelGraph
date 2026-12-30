<script setup lang="ts">
import USelect from '@/components/ui/USelect.vue'
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { api } from '@/api/client'
import AdminFrame from '@/components/fd/D/AdminFrame.vue'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import EmptyState from '@/components/EmptyState.vue'
import { errText, fmtTime } from '@/components/fd/D/util'

interface A { id: number; at: string; username: string | null; action: string; target: string | null; ip: string | null; source: string }
const f = reactive({ q: '', user: '', action: '', since: '', limit: 200 })
const rows = ref<A[]>([])
const actions = ref<string[]>([])
const loading = ref(true)
const err = ref('')

const params = () => ({ q: f.q.trim(), user: f.user.trim() || undefined, action: f.action || undefined, since: f.since ? new Date(f.since).toISOString() : undefined, limit: f.limit })
async function load() {
  loading.value = true
  err.value = ''
  try {
    rows.value = await api.get<A[]>('/admin/audit', { query: params() })
    // 操作下拉：只增不减，换了筛选条件也还能切回别的操作
    for (const a of rows.value) if (!actions.value.includes(a.action)) actions.value.push(a.action)
    actions.value.sort()
  } catch (e) {
    err.value = errText(e)
  } finally {
    loading.value = false
  }
}
let t: ReturnType<typeof setTimeout>
watch(() => [f.q, f.user, f.action, f.since, f.limit], () => (clearTimeout(t), (t = setTimeout(load, 300))))

async function exportCsv() {
  try {
    const text = await api.get<string>('/admin/audit', { query: { ...params(), fmt: 'csv', limit: 5000 } })
    const a = document.createElement('a')
    a.href = URL.createObjectURL(new Blob(['\ufeff' + text], { type: 'text/csv;charset=utf-8' }))
    a.download = 'audit.csv'
    a.click()
    URL.revokeObjectURL(a.href)
  } catch (e) {
    err.value = errText(e)
  }
}
const hint = computed(() => (rows.value.length >= f.limit ? `只显示最近 ${f.limit} 条，缩小筛选范围或导出 CSV（最多 5000 条）` : `共 ${rows.value.length} 条`))
onMounted(load)
</script>

<template>
  <AdminFrame>
    <div class="card">
      <div class="row" style="margin-bottom: 8px; flex-wrap: wrap">
        <input v-model="f.q" class="input" style="width: 200px; max-width: 100%" placeholder="按操作或对象筛选" aria-label="关键字" />
        <input v-model="f.user" class="input" style="width: 130px; max-width: 100%" placeholder="用户名" aria-label="用户" />
        <USelect v-model="f.action" style="width: 170px; max-width: 100%" aria-label="操作">
          <option value="">全部操作</option>
          <option v-for="a in actions" :key="a" :value="a">{{ a }}</option>
        </USelect>
        <input v-model="f.since" class="input" type="date" style="width: 150px; max-width: 100%" aria-label="起始日期" title="起始日期" />
        <USelect v-model.number="f.limit" style="width: 100px; max-width: 100%" aria-label="条数">
          <option :value="100">100 条</option><option :value="200">200 条</option><option :value="500">500 条</option><option :value="1000">1000 条</option>
        </USelect>
        <button class="btn sm" @click="exportCsv">导出 CSV</button>
        <span class="muted small">{{ hint }}</span>
      </div>
      <div v-if="err" class="banner err">{{ err }} <button class="btn sm" @click="load">重试</button></div>
      <LoadingSkeleton v-else-if="loading && !rows.length" />
      <EmptyState v-else-if="!rows.length" title="没有记录" />
      <table v-else>
        <thead><tr><th>时间</th><th>用户</th><th>操作</th><th>对象</th><th>IP</th><th>来源</th></tr></thead>
        <tbody>
          <tr v-for="a in rows" :key="a.id">
            <td class="small">{{ fmtTime(a.at) }}</td>
            <td>{{ a.username ?? '—' }}</td>
            <td>{{ a.action }}</td>
            <td class="small" style="word-break: break-all">{{ a.target }}</td>
            <td class="small">{{ a.ip }}</td>
            <td class="small muted">{{ a.source }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </AdminFrame>
</template>
