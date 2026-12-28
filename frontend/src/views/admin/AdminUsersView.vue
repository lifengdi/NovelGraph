<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { NModal, useMessage } from 'naive-ui'
import { api } from '@/api/client'
import { useSessionStore } from '@/stores/session'
import AdminFrame from '@/components/fd/D/AdminFrame.vue'
import TempPasswordModal from '@/components/fd/D/TempPasswordModal.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import EmptyState from '@/components/EmptyState.vue'
import { errText, fmtTime } from '@/components/fd/D/util'

interface U { id: string; username: string; is_admin: boolean; disabled: boolean; created_at: string; totp: boolean; last_seen: string | null }
const msg = useMessage()
const me = useSessionStore()
const users = ref<U[]>([])
const loading = ref(true)
const loadErr = ref('')
const busy = ref(false)
const actErr = ref('')

async function load() {
  try {
    users.value = await api.get<U[]>('/admin/users')
    loadErr.value = ''
  } catch (e) {
    loadErr.value = errText(e)
  } finally {
    loading.value = false
  }
}

// 临时密码：只显示一次
const pw = reactive({ show: false, name: '', value: '', created: false })
const showPw = (name: string, value: string, created = false) => Object.assign(pw, { show: true, name, value, created })

async function act(fn: () => Promise<void>) {
  busy.value = true
  actErr.value = ''
  try {
    await fn()
  } catch (e) {
    actErr.value = errText(e)
    msg.error(actErr.value)
  } finally {
    busy.value = false
  }
}

const resetTarget = ref<U | null>(null)
const showReset = computed({ get: () => !!resetTarget.value, set: (v) => !v && (resetTarget.value = null) })
const doReset = () => act(async () => {
  const u = resetTarget.value!
  const r = await api.post<{ temp_password: string }>(`/admin/users/${u.id}/reset-password`)
  resetTarget.value = null
  showPw(u.username, r.temp_password)
})

const disableTarget = ref<U | null>(null)
const showDisable = computed({ get: () => !!disableTarget.value, set: (v) => !v && (disableTarget.value = null) })
const doDisable = () => act(async () => {
  const u = disableTarget.value!
  await api.put(`/admin/users/${u.id}`, { disabled: true })
  disableTarget.value = null
  msg.success(`已停用 ${u.username}，其会话已失效`)
  await load()
})
const enable = (u: U) => act(async () => {
  await api.put(`/admin/users/${u.id}`, { disabled: false })
  msg.success(`已启用 ${u.username}`)
  await load()
})
const adminTarget = ref<U | null>(null)
const showAdmin = computed({ get: () => !!adminTarget.value, set: (v) => !v && (adminTarget.value = null) })
const doAdmin = () => act(async () => {
  const u = adminTarget.value!
  await api.put(`/admin/users/${u.id}`, { is_admin: !u.is_admin })
  adminTarget.value = null
  msg.success(u.is_admin ? `${u.username} 不再是管理员` : `${u.username} 已设为管理员`)
  await load()
})

// 新建用户
const nu = reactive({ show: false, username: '', password: '', is_admin: false, err: '' })
const openNew = () => Object.assign(nu, { show: true, username: '', password: '', is_admin: false, err: '' })
async function create() {
  nu.err = ''
  if (!/^[A-Za-z0-9_.\-\u4e00-\u9fff]{2,40}$/.test(nu.username)) return (nu.err = '用户名 2–40 个字符，可用字母、数字、中文和 _ . -')
  if (nu.password && nu.password.length < 10) return (nu.err = '密码至少 10 位，留空则生成临时密码')
  busy.value = true
  try {
    const r = await api.post<{ username: string; temp_password: string | null }>('/admin/users', {
      username: nu.username,
      password: nu.password || null,
      is_admin: nu.is_admin,
    })
    nu.show = false
    if (r.temp_password) showPw(r.username, r.temp_password, true)
    else msg.success(`已创建 ${r.username}`)
    await load()
  } catch (e) {
    nu.err = errText(e)
  } finally {
    busy.value = false
  }
}
onMounted(load)
</script>

<template>
  <AdminFrame>
    <LoadingSkeleton v-if="loading" />
    <div v-else-if="loadErr" class="banner err">{{ loadErr }} <button class="btn sm" @click="load">重试</button></div>
    <div v-else class="card">
      <EmptyState v-if="!users.length" title="还没有用户" />
      <table v-else>
        <thead><tr><th>用户</th><th>角色</th><th>两步验证</th><th>状态</th><th>最近活动</th><th>创建时间</th><th></th></tr></thead>
        <tbody>
          <tr v-for="u in users" :key="u.id">
            <td><b>{{ u.username }}</b></td>
            <td><span v-if="u.is_admin" class="pill p-info">管理员</span><template v-else>普通</template></td>
            <td><template v-if="u.totp">已开</template><span v-else class="muted">未开</span></td>
            <td><span class="pill" :class="u.disabled ? 'p-err' : 'p-ok'">{{ u.disabled ? '已停用' : '正常' }}</span></td>
            <td class="small">{{ fmtTime(u.last_seen) }}</td>
            <td class="small">{{ fmtTime(u.created_at) }}</td>
            <td class="row">
              <span v-if="u.id === me.user?.id" class="muted small">你自己</span>
              <template v-else>
                <button class="btn sm" :disabled="busy" @click="resetTarget = u">重置密码</button>
                <button class="btn sm" :disabled="busy" @click="adminTarget = u">{{ u.is_admin ? '取消管理员' : '设为管理员' }}</button>
                <button v-if="u.disabled" class="btn sm" :disabled="busy" @click="enable(u)">启用</button>
                <button v-else class="btn sm" :disabled="busy" @click="disableTarget = u">停用</button>
              </template>
            </td>
          </tr>
        </tbody>
      </table>
      <button class="btn sm pri" style="margin-top: 8px" @click="openNew">新建用户</button>
      <span class="muted small" style="margin-left: 8px">邀请进入某个世界，请到该世界的“设置 · 成员与邀请”。</span>
    </div>

    <ConfirmDialog v-model:show="showReset" title="重置密码" :content="`为 ${resetTarget?.username} 生成临时密码？旧密码立即失效，其所有会话下线。重置登录密码不影响正文。`" ok-text="重置" :loading="busy" @ok="doReset" />
    <ConfirmDialog v-model:show="showDisable" title="停用用户" :content="`停用 ${disableTarget?.username}？其会话立即失效，无法登录。`" ok-text="停用" danger :loading="busy" @ok="doDisable" />
    <ConfirmDialog v-model:show="showAdmin" :title="adminTarget?.is_admin ? '取消管理员' : '设为管理员'" :content="`${adminTarget?.is_admin ? '收回' : '授予'} ${adminTarget?.username} 的系统管理权限？`" :loading="busy" @ok="doAdmin" />
    <TempPasswordModal v-model:show="pw.show" :username="pw.name" :password="pw.value" :created="pw.created" />

    <NModal v-model:show="nu.show" :mask-closable="false">
      <form class="card" style="width: 440px" @submit.prevent="create">
        <h2>新建用户</h2>
        <label class="field"><span>用户名 *</span><input v-model="nu.username" class="input" autocomplete="off" data-testid="nu-name" /></label>
        <label class="field"><span>初始密码（留空则生成一次性临时密码）</span><input v-model="nu.password" class="input" type="password" autocomplete="new-password" /></label>
        <label class="field"><input v-model="nu.is_admin" type="checkbox" /> 设为管理员</label>
        <div class="err-text">{{ nu.err }}</div>
        <div class="row" style="justify-content: flex-end">
          <button type="button" class="btn" :disabled="busy" @click="nu.show = false">取消</button>
          <button class="btn pri" :disabled="busy" data-testid="nu-ok">创建</button>
        </div>
      </form>
    </NModal>
  </AdminFrame>
</template>
