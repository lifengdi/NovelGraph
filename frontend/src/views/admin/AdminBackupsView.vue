<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useMessage } from 'naive-ui'
import { api } from '@/api/client'
import AdminFrame from '@/components/fd/D/AdminFrame.vue'
import RestoreDialog from '@/components/fd/D/RestoreDialog.vue'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import EmptyState from '@/components/EmptyState.vue'
import { errText, fmtBytes, fmtTime } from '@/components/fd/D/util'

interface B { id: string; kind: 'backup' | 'restore'; status: string; size_bytes: number | null; error: string | null; created_at: string; result_key: string | null; params: { target_db?: string; manual?: boolean; scheduled?: boolean } | null }
const msg = useMessage()
const rows = ref<B[]>([])
const siteName = ref('NovelGraph')
const loading = ref(true)
const err = ref('')
const busy = ref(false)

async function load() {
  try {
    rows.value = await api.get<B[]>('/admin/backups')
    err.value = ''
  } catch (e) {
    err.value = errText(e)
  } finally {
    loading.value = false
  }
}
async function loadSite() {
  const s = await api.get<Record<string, unknown>>('/admin/settings')
  if (typeof s.site_name === 'string' && s.site_name) siteName.value = s.site_name
}
// 有排队或运行中的任务时 4 秒刷新一次
const active = computed(() => rows.value.some((r) => r.status === 'queued' || r.status === 'running'))
const timer = setInterval(() => active.value && load(), 4000)
onBeforeUnmount(() => clearInterval(timer))

async function backupNow() {
  busy.value = true
  try {
    await api.post('/admin/backups')
    msg.success('已提交备份任务，完成后列表会更新')
    await load()
  } catch (e) {
    msg.error(errText(e))
  } finally {
    busy.value = false
  }
}

const pill = (s: string) => ({ done: ['p-ok', '成功'], failed: ['p-err', '失败'], running: ['p-info', '进行中'], queued: ['p-warn', '排队中'], cancelled: ['p-warn', '已取消'] })[s] ?? ['p-info', s]
const source = (b: B) => (b.params?.scheduled ? '定时' : b.params?.manual ? '手动' : '管理员')

const target = ref<B | null>(null)
const showRestore = computed({ get: () => !!target.value, set: (v) => !v && (target.value = null) })
const restoreErr = ref('')
async function restore(db: string) {
  busy.value = true
  restoreErr.value = ''
  try {
    await api.post(`/admin/backups/${target.value!.id}/restore`, { site_name: siteName.value, target_db: db })
    target.value = null
    msg.success(`已提交恢复任务，目标新库 ${db}，完成后会通知你`)
    await load()
  } catch (e) {
    restoreErr.value = errText(e)
  } finally {
    busy.value = false
  }
}
onMounted(async () => {
  await Promise.all([load(), loadSite().catch(() => {})])
})
</script>

<template>
  <AdminFrame>
    <div class="card">
      <div class="row">
        <h3 style="margin: 0">备份</h3>
        <span class="muted small">每天定时逻辑备份到对象存储（文件里正文仍是密文）· 数据库自带的时间点恢复由托管方负责</span>
        <button class="btn sm pri" style="margin-left: auto" :disabled="busy" @click="backupNow">立即备份</button>
      </div>
      <div v-if="err" class="banner err" style="margin-top: 8px">{{ err }} <button class="btn sm" @click="load">重试</button></div>
      <LoadingSkeleton v-else-if="loading" />
      <EmptyState v-else-if="!rows.length" title="还没有备份" hint="点右上角“立即备份”，或等待定时任务" />
      <table v-else style="margin-top: 8px">
        <thead><tr><th>时间</th><th>类型</th><th>来源</th><th>大小</th><th>状态</th><th>加密</th><th></th></tr></thead>
        <tbody>
          <tr v-for="b in rows" :key="b.id">
            <td>{{ fmtTime(b.created_at) }}</td>
            <td>{{ b.kind === 'backup' ? '备份' : '恢复 → ' + (b.params?.target_db ?? '') }}</td>
            <td class="small">{{ b.kind === 'backup' ? source(b) : '' }}</td>
            <td>{{ fmtBytes(b.size_bytes) }}</td>
            <td>
              <span class="pill" :class="pill(b.status)[0]">{{ pill(b.status)[1] }}</span>
              <span v-if="b.error" class="small" style="color: var(--err); margin-left: 6px">{{ b.error }}</span>
            </td>
            <td class="small">{{ b.kind === 'backup' && b.result_key ? (b.result_key.endsWith('.age') ? '是' : '否') : '' }}</td>
            <td><div class="row">
              <button v-if="b.kind === 'backup' && b.status === 'done'" class="btn sm" @click="((restoreErr = ''), (target = b))">恢复到新库</button>
            </div></td>
          </tr>
        </tbody>
      </table>
      <p class="small muted">恢复不会覆盖当前库：先恢复到新库，校验通过后，再把 DATABASE_URL 切过去。</p>
    </div>
    <RestoreDialog v-model:show="showRestore" :label="target ? fmtTime(target.created_at) : ''" :site-name="siteName" :busy="busy" :error="restoreErr" @ok="restore" />
  </AdminFrame>
</template>
