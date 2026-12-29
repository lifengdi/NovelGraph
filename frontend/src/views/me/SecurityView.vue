<script setup lang="ts">
// 个人设置 · 安全（演示页 changePw / totpOn / totpOff / backupCodes + 登录设备）。
import { computed, onMounted, ref } from 'vue'
import { useMessage } from 'naive-ui'
import { api } from '@/api/client'
import { useSessionStore } from '@/stores/session'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import EmptyState from '@/components/EmptyState.vue'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import CodesModal from '@/components/fd/C/CodesModal.vue'
import MeFrame from '@/components/fd/C/MeFrame.vue'
import QrCode from '@/components/fd/C/QrCode.vue'
import ReauthDialog from '@/components/fd/C/ReauthDialog.vue'
import { ago, errText, fmtTime, uaName } from '@/components/fd/C/util'

interface Sess { id: string; stage: string; ip: string | null; user_agent: string | null; created_at: string; last_seen_at: string; current: boolean }
interface Device { id: string; name: string; scopes: string[]; last_seen: string | null; revoked_at: string | null; created_at: string }

const session = useSessionStore()
const msg = useMessage()

// ---- 登录密码 ----
const oldPw = ref('')
const newPw = ref('')
const newPw2 = ref('')
const pwBusy = ref(false)
const pwErr = ref('')
async function changePw() {
  pwErr.value = ''
  if (newPw.value.length < 10) return (pwErr.value = '新密码至少 10 位')
  if (newPw.value !== newPw2.value) return (pwErr.value = '两次输入的新密码不一致')
  pwBusy.value = true
  try {
    await api.put('/me/password', { old_password: oldPw.value, new_password: newPw.value })
    oldPw.value = newPw.value = newPw2.value = ''
    msg.success('已修改，其他设备已退出')
    await loadSessions()
  } catch (e) {
    pwErr.value = errText(e)
  } finally {
    pwBusy.value = false
  }
}

// ---- 两步验证 ----
const setup = ref<{ secret: string; uri: string } | null>(null)
const totpCode = ref('')
const totpBusy = ref(false)
const totpErr = ref('')
const codes = ref<string[]>([])
const showCodes = ref(false)
async function startSetup() {
  totpErr.value = ''
  totpCode.value = ''
  try {
    setup.value = await api.post<{ secret: string; uri: string }>('/auth/totp/setup')
  } catch (e) {
    totpErr.value = errText(e)
  }
}
async function enableTotp() {
  totpBusy.value = true
  totpErr.value = ''
  try {
    const r = await api.post<{ backup_codes: string[] }>('/auth/totp/enable', { code: totpCode.value.trim() })
    codes.value = r.backup_codes
    showCodes.value = true
    setup.value = null
    await session.load()
    msg.success('两步验证已开启')
  } catch (e) {
    totpErr.value = errText(e)
  } finally {
    totpBusy.value = false
  }
}
const reauth = ref<'off' | 'codes' | null>(null)
const reauthShow = computed({ get: () => reauth.value !== null, set: (v) => !v && (reauth.value = null) })
const reauthBusy = ref(false)
const reauthErr = ref('')
async function doReauth(p: { password?: string; code?: string }) {
  reauthBusy.value = true
  reauthErr.value = ''
  try {
    if (reauth.value === 'off') {
      await api.post('/auth/totp/disable', p)
      await session.load()
      msg.success('两步验证已关闭')
      void startSetup()
    } else {
      codes.value = (await api.post<{ backup_codes: string[] }>('/auth/backup-codes', p)).backup_codes
      showCodes.value = true
    }
    reauth.value = null
  } catch (e) {
    reauthErr.value = errText(e)
  } finally {
    reauthBusy.value = false
  }
}
const openReauth = (k: 'off' | 'codes') => {
  reauthErr.value = ''
  reauth.value = k
}

// ---- 登录设备 ----
const sessions = ref<Sess[] | null>(null)
const sessErr = ref('')
async function loadSessions() {
  try {
    sessions.value = (await api.get<Sess[]>('/me/sessions')).filter((s) => s.stage === 'full')
  } catch (e) {
    sessErr.value = errText(e)
  }
}
async function kill(id: string) {
  try {
    await api.del(`/me/sessions/${id}`)
    msg.success('该设备已退出')
  } catch (e) {
    msg.error(errText(e))
  }
  await loadSessions()
}
const confirmAll = ref(false)
async function killOthers() {
  for (const s of (sessions.value ?? []).filter((x) => !x.current)) await api.del(`/me/sessions/${s.id}`).catch(() => undefined)
  confirmAll.value = false
  msg.success('其他设备都已退出')
  await loadSessions()
}

// ---- 设备令牌 ----
const devices = ref<Device[] | null>(null)
const loadDevices = async () => (devices.value = await api.get<Device[]>('/me/devices', { quiet: true }).catch(() => []))
async function revoke(d: Device) {
  try {
    await api.del(`/me/devices/${d.id}`)
    msg.success('设备令牌已吊销')
  } catch (e) {
    msg.error(errText(e))
  }
  await loadDevices()
}

onMounted(async () => {
  await session.load().catch(() => undefined)
  void loadSessions()
  void loadDevices()
  if (!session.totpEnabled) void startSetup()
})
</script>

<template>
  <MeFrame>
    <div class="card">
      <h3>登录密码</h3>
      <form class="row" @submit.prevent="changePw">
        <input v-model="oldPw" type="password" class="input" placeholder="当前密码" autocomplete="current-password" data-testid="old-pw">
        <input v-model="newPw" type="password" class="input" placeholder="新密码（至少 10 位）" autocomplete="new-password" data-testid="new-pw">
        <input v-model="newPw2" type="password" class="input" placeholder="再输一次新密码" autocomplete="new-password" data-testid="new-pw2">
        <button class="btn sm pri" :disabled="pwBusy || !oldPw || !newPw" data-testid="change-pw">{{ pwBusy ? '修改中…' : '修改' }}</button>
      </form>
      <div class="err-text" role="alert">{{ pwErr }}</div>
      <p class="small muted">修改后其他设备的会话全部失效。</p>
    </div>

    <div class="card" style="margin-top: 12px">
      <h3>两步验证 <span v-if="session.totpEnabled" class="pill p-ok">已开启</span><span v-else class="pill p-warn">未开启</span></h3>
      <template v-if="session.totpEnabled">
        <p class="small">登录时要输入验证器 App 里的 6 位码。手机丢了可以用备用码登录，每个备用码只能用一次。</p>
        <div class="row">
          <button class="btn sm" data-testid="regen-codes" @click="openReauth('codes')">重新生成备用码</button>
          <button class="btn sm" style="color: var(--err)" data-testid="totp-off" @click="openReauth('off')">关闭两步验证</button>
        </div>
      </template>
      <template v-else>
        <div v-if="setup" class="row" style="align-items: flex-start">
          <QrCode :text="setup.uri" :size="168" />
          <div class="small" style="flex: 1; min-width: min(260px, 100%)">
            1. 用验证器 App（如 Google Authenticator、Microsoft Authenticator）扫左边的码<br>
            2. 扫不了就手动输入密钥：<code class="mono" data-testid="totp-secret">{{ setup.secret }}</code><br>
            3. 输入 App 显示的 6 位码确认<br><br>
            <form class="row" @submit.prevent="enableTotp">
              <input v-model="totpCode" class="input" inputmode="numeric" maxlength="6" placeholder="6 位码" autocomplete="one-time-code" data-testid="totp-code">
              <button class="btn sm pri" :disabled="totpBusy || totpCode.trim().length !== 6" data-testid="totp-on">{{ totpBusy ? '验证中…' : '开启' }}</button>
              <button type="button" class="btn sm" @click="startSetup">换一个二维码</button>
            </form>
            <details style="margin-top: 8px"><summary class="muted">otpauth 链接</summary><code class="mono" style="word-break: break-all">{{ setup.uri }}</code></details>
          </div>
        </div>
        <LoadingSkeleton v-else-if="!totpErr" :rows="2" />
        <div class="err-text" role="alert">{{ totpErr }}</div>
      </template>
    </div>

    <div class="card" style="margin-top: 12px">
      <h3>登录设备</h3>
      <div v-if="sessErr" class="banner err" role="alert">{{ sessErr }}</div>
      <LoadingSkeleton v-else-if="!sessions" :rows="3" />
      <EmptyState v-else-if="!sessions.length" title="没有登录中的设备" />
      <table v-else data-testid="sessions">
        <thead><tr><th>设备</th><th>IP</th><th>登录时间</th><th>最后活动</th><th></th></tr></thead>
        <tbody>
          <tr v-for="s in sessions" :key="s.id">
            <td :title="s.user_agent ?? ''">{{ uaName(s.user_agent) }}<span v-if="s.current" class="pill p-ok" style="margin-left: 6px">当前</span></td>
            <td class="mono">{{ s.ip ?? '—' }}</td>
            <td>{{ fmtTime(s.created_at) }}</td>
            <td>{{ ago(s.last_seen_at) }}</td>
            <td><span v-if="s.current" class="muted small">当前</span><button v-else class="btn sm" @click="kill(s.id)">退出</button></td>
          </tr>
        </tbody>
      </table>
      <button v-if="sessions?.some((s) => !s.current)" class="btn sm" style="margin-top: 8px" data-testid="kill-others" @click="confirmAll = true">退出其他全部设备</button>
    </div>

    <div class="card" style="margin-top: 12px">
      <h3>本地 Worker 设备令牌</h3>
      <LoadingSkeleton v-if="!devices" :rows="2" />
      <p v-else-if="!devices.length" class="small muted">还没有设备令牌。在「AI 设置 → 连接与模型」里创建。</p>
      <table v-else data-testid="devices">
        <thead><tr><th>名称</th><th>权限</th><th>创建</th><th>最后连接</th><th>状态</th><th></th></tr></thead>
        <tbody>
          <tr v-for="d in devices" :key="d.id">
            <td>{{ d.name }}</td>
            <td><span v-for="s in d.scopes" :key="s" class="tag">{{ s }}</span></td>
            <td>{{ fmtTime(d.created_at) }}</td>
            <td>{{ ago(d.last_seen) }}</td>
            <td><span v-if="d.revoked_at" class="pill p-err">已吊销</span><span v-else class="pill p-ok">有效</span></td>
            <td><button v-if="!d.revoked_at" class="btn sm" style="color: var(--err)" @click="revoke(d)">吊销</button></td>
          </tr>
        </tbody>
      </table>
      <p v-if="devices?.length" class="small muted">设备令牌在世界的「AI 设置 → 连接与模型」里创建和管理。</p>
    </div>

    <ReauthDialog
      v-model:show="reauthShow"
      :title="reauth === 'off' ? '关闭两步验证' : '重新生成备用码'"
      :content="reauth === 'off' ? '关闭后登录只需要密码，账号安全性会降低。请再验证一次身份。' : '旧备用码会立即作废。请再验证一次身份。'"
      :ok-text="reauth === 'off' ? '关闭' : '生成'"
      :danger="reauth === 'off'"
      :loading="reauthBusy"
      :error="reauthErr"
      @ok="doReauth"
    />
    <ConfirmDialog v-model:show="confirmAll" title="退出其他全部设备？" content="除当前设备外，其他设备上的登录会立即失效。" ok-text="全部退出" danger @ok="killOthers" />
    <CodesModal v-model:show="showCodes" title="备用码" hint="每个只能用一次。手机丢了时用它登录。现在就抄下来，关闭后不会再显示。" :codes="codes" :cols="2" />
  </MeFrame>
</template>

<style scoped>
.row > .input { width: auto; flex: 1 1 170px; max-width: 260px; }
</style>
