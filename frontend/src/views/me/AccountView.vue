<script setup lang="ts">
// 个人设置 · 账号：导出我拥有的世界；注销账号（24 小时等待期，可取消）。
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useMessage } from 'naive-ui'
import { api, ApiError } from '@/api/client'
import type { World } from '@/api/types'
import { useSessionStore } from '@/stores/session'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import EmptyState from '@/components/EmptyState.vue'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import MeFrame from '@/components/fd/C/MeFrame.vue'
import ReauthDialog from '@/components/fd/C/ReauthDialog.vue'
import { errText, fmtBytes, fmtTime } from '@/components/fd/C/util'

interface Job { id: string; world_id: string | null; kind: string; status: string; params: Record<string, unknown>; size_bytes: number | null; error: string | null; created_at: string; has_file?: boolean }
interface Member { user_id: string; username: string; role: string }
interface Pending { job_id: string; created_at: string; executes_at: string }

const ST: Record<string, [string, string]> = { queued: ['排队中', 'p-info'], running: ['生成中', 'p-warn'], done: ['已完成', 'p-ok'], failed: ['失败', 'p-err'], cancelled: ['已取消', 'p-info'] }
const FMT: Record<string, string> = { markdown: 'Markdown', json: 'JSON' }

const session = useSessionStore()
const msg = useMessage()
const loading = ref(true)
const err = ref('')
const owned = ref<Array<World & { soleOwner: boolean }>>([])
const jobs = ref<Job[]>([])
const busy = ref('')
let timer: number | undefined
const wname = (id: string | null) => owned.value.find((w) => w.id === id)?.name ?? '（已不在列表）'
const sole = computed(() => owned.value.filter((w) => w.soleOwner))

async function load() {
  try {
    const ws = (await api.get<World[]>('/worlds')).filter((w) => w.role === 'owner')
    owned.value = await Promise.all(
      ws.map(async (w) => {
        const ms = await api.get<Member[]>(`/worlds/${w.id}/members`, { quiet: true }).catch(() => [])
        return { ...w, soleOwner: ms.filter((m) => m.role === 'owner' && m.user_id !== session.user?.id).length === 0 }
      }),
    )
    jobs.value = await api.get<Job[]>('/jobs', { query: { kind: 'export', limit: 30 } })
    pending.value = (await api.get<{ pending: Pending | null }>('/me/delete')).pending
  } catch (e) {
    err.value = errText(e)
  } finally {
    loading.value = false
  }
  clearTimeout(timer)
  if (jobs.value.some((j) => ['queued', 'running'].includes(j.status))) timer = window.setTimeout(load, 3000)
}

async function exportWorld(w: World, format: 'markdown' | 'json') {
  busy.value = w.id + format
  try {
    const j = await api.post<Job>(`/worlds/${w.id}/export`, { format })
    msg.success(j.status === 'done' ? '已生成，可以下载' : '生成中，完成后在下方下载')
    await load()
  } catch (e) {
    msg.error(errText(e))
  } finally {
    busy.value = ''
  }
}
const mine = computed(() => jobs.value.filter((j) => j.world_id && owned.value.some((w) => w.id === j.world_id)))

// ---- 注销 ----
const pending = ref<Pending | null>(null)
const reauth = ref(false)
const reauthBusy = ref(false)
const reauthErr = ref('')
const soleBlock = ref<Array<{ id: string; name: string }>>([])
const cancelAsk = ref(false)

function startDelete() {
  reauthErr.value = ''
  soleBlock.value = []
  reauth.value = true
}
async function doDelete(p: { password?: string; code?: string }) {
  reauthBusy.value = true
  reauthErr.value = ''
  try {
    await api.post('/me/delete', p)
    reauth.value = false
    msg.success('已提交注销申请，24 小时内可以取消')
    await load()
  } catch (e) {
    if (e instanceof ApiError && e.code === 'sole_owner') {
      soleBlock.value = (e.details.worlds as Array<{ id: string; name: string }>) ?? []
      reauth.value = false
    } else reauthErr.value = errText(e)
  } finally {
    reauthBusy.value = false
  }
}
async function cancelDelete() {
  try {
    await api.del('/me/delete')
    msg.success('已取消注销')
  } catch (e) {
    msg.error(errText(e))
  }
  cancelAsk.value = false
  await load()
}

onMounted(load)
onBeforeUnmount(() => clearTimeout(timer))
</script>

<template>
  <MeFrame>
    <LoadingSkeleton v-if="loading" />
    <div v-else-if="err" class="banner err" role="alert">{{ err }}</div>
    <template v-else>
      <div class="card">
        <h3>导出我的数据</h3>
        <p class="small muted">导出我拥有的世界。云端导出的 JSON 里正文只带密文；要正文成稿请在世界的「导入导出」页交给本地 Worker 解密生成。</p>
        <EmptyState v-if="!owned.length" title="你还没有拥有的世界" />
        <table v-else data-testid="owned">
          <thead><tr><th>世界</th><th>正文加密</th><th>书 / 设定</th><th>导出</th></tr></thead>
          <tbody>
            <tr v-for="w in owned" :key="w.id">
              <td>{{ w.name }}<span v-if="w.archived_at" class="pill p-info" style="margin-left: 6px">已归档</span></td>
              <td><span v-if="w.encrypt_body" class="pill p-ok">已加密</span><span v-else class="muted small">未开启</span></td>
              <td class="small">{{ w.n_books ?? '—' }} 本 / {{ w.n_entities ?? '—' }} 条</td>
              <td class="row">
                <button v-for="(n, f) in FMT" :key="f" class="btn sm" :disabled="!!busy" :data-testid="`export-${w.name}-${f}`" @click="exportWorld(w, f as 'markdown' | 'json')">{{ busy === w.id + f ? '提交中…' : n }}</button>
              </td>
            </tr>
          </tbody>
        </table>
        <template v-if="mine.length">
          <h4 style="margin: 14px 0 4px">导出记录</h4>
          <table data-testid="export-jobs">
            <thead><tr><th>世界</th><th>格式</th><th>状态</th><th>大小</th><th>时间</th><th></th></tr></thead>
            <tbody>
              <tr v-for="j in mine" :key="j.id">
                <td>{{ wname(j.world_id) }}</td>
                <td>{{ FMT[String(j.params.format)] ?? j.params.format }}</td>
                <td><span class="pill" :class="ST[j.status]?.[1]">{{ ST[j.status]?.[0] ?? j.status }}</span><span v-if="j.error" class="small muted" :title="j.error"> {{ j.error.slice(0, 30) }}</span></td>
                <td>{{ fmtBytes(j.size_bytes) }}</td>
                <td>{{ fmtTime(j.created_at) }}</td>
                <td><a v-if="j.status === 'done' && j.has_file !== false" :href="`/api/v1/jobs/${j.id}/download`" download>下载</a></td>
              </tr>
            </tbody>
          </table>
        </template>
      </div>

      <div class="card" style="margin-top: 12px; border-color: var(--err)">
        <h3 style="color: var(--err)">注销账号</h3>
        <div v-if="pending" class="banner" style="background: var(--warnbg); color: var(--warn)" role="status" data-testid="pending">
          已提交注销申请（{{ fmtTime(pending.created_at) }}）。<b>{{ fmtTime(pending.executes_at) }}</b> 之后账号会被匿名化，不能再登录。
          <button class="btn sm" style="margin-left: 8px" data-testid="cancel-delete" @click="cancelAsk = true">取消注销</button>
        </div>
        <p class="small">
          提交后有 24 小时等待期，期间可以取消；到期后账号被匿名化，不能恢复。注销前，你必须把自己是<b>唯一所有者</b>的世界转移给别人，或者删除。
        </p>
        <p v-if="sole.length" class="small" data-testid="sole-list">
          当前这些世界只有你一个所有者：
          <router-link v-for="(w, i) in sole" :key="w.id" :to="{ name: 'settings-members', params: { world: w.id } }">{{ i ? '、' : '' }}{{ w.name }}</router-link>
          。先到「世界设置 → 成员与邀请」里转移所有权。
        </p>
        <p v-else-if="owned.length" class="small muted">你拥有的世界都还有别的所有者，可以注销。</p>
        <div v-if="soleBlock.length" class="banner err" role="alert" data-testid="sole-block">
          不能注销：先转移或删除你是唯一所有者的世界：
          <router-link v-for="(w, i) in soleBlock" :key="w.id" :to="{ name: 'settings-members', params: { world: w.id } }">{{ i ? '、' : '' }}{{ w.name }}</router-link>
        </div>
        <button class="btn sm" style="color: var(--err)" :disabled="!!pending" data-testid="delete-account" @click="startDelete">注销…</button>
      </div>
    </template>

    <ReauthDialog v-model:show="reauth" title="注销账号" content="提交后有 24 小时等待期，期间可以取消。请再验证一次身份。" ok-text="提交注销申请" danger :loading="reauthBusy" :error="reauthErr" @ok="doDelete" />
    <ConfirmDialog v-model:show="cancelAsk" title="取消注销？" content="账号会保持正常使用。" ok-text="取消注销" @ok="cancelDelete" />
  </MeFrame>
</template>
