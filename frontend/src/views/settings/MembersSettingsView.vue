<script setup lang="ts">
// 世界设置 · 成员与邀请（对照演示页 drawWset 的「成员与邀请」、newInvite、safetyCheck）。
// 成员：改角色、移除（移除后必须轮换密钥）、等待授权正文时核对安全码再手动授权。
// 邀请：生成 /invite/<token> 链接（令牌只在生成时返回一次）、撤销、列表。
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { NModal, useMessage } from 'naive-ui'
import { api } from '@/api/client'
import type { Role, World } from '@/api/types'
import { useWorldStore } from '@/stores/world'
import { useSessionStore } from '@/stores/session'
import { useKeyringStore } from '@/stores/keyring'
import SettingsFrame from '@/components/fd/B/SettingsFrame.vue'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import EmptyState from '@/components/EmptyState.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import SafetyGrantDialog from '@/components/fd/A/SafetyGrantDialog.vue'
import { errText, fmtTime } from '@/components/fd/B/util'
import { getMemberTrusted, memberFingerprint, memberKeyState, type MemberEx, type MemberKeyState } from '@/components/fd/A/keys'
import { formatFingerprint } from '@/crypto'

interface Invite {
  id: string
  role: 'editor' | 'viewer'
  expires_at: string
  used_at: string | null
  revoked_at: string | null
  used_by_name: string | null
  created_by: string
}

const world = useWorldStore()
const session = useSessionStore()
const ring = useKeyringStore()
const router = useRouter()
const msg = useMessage()

const members = ref<MemberEx[] | null>(null)
const invites = ref<Invite[] | null>(null)
const codes = ref<Record<string, string>>({}) // 成员 id → 本机重算的安全码（4 位一组）
const trustChanged = ref<Record<string, boolean>>({}) // 我核对过但现在公钥变了的成员
const loadErr = ref('')
const roleBusy = ref('')

const w = computed(() => world.current)
const isOwner = computed(() => world.isOwner)
const encrypted = computed(() => !!w.value?.encrypt_body)
const rotating = computed(() => !!w.value?.rotation)
const meId = computed(() => session.user?.id ?? '')
const ROLE: Record<Role, string> = { owner: '所有者', editor: '编辑', viewer: '只读' }

async function refreshWorld() {
  if (!w.value) return
  const cur = await api.get<World>(`/worlds/${w.value.id}`)
  world.current = cur
}

async function load() {
  loadErr.value = ''
  const id = w.value?.id
  if (!id) return
  try {
    const ms = await api.get<MemberEx[]>(`/worlds/${id}/members`)
    const cs: Record<string, string> = {}
    const ch: Record<string, boolean> = {}
    for (const m of ms) {
      const fp = await memberFingerprint(m)
      if (fp) {
        cs[m.user_id] = formatFingerprint(fp)
        const rec = await getMemberTrusted(m.user_id, id)
        if (rec && rec.fingerprint !== fp) ch[m.user_id] = true
      }
    }
    codes.value = cs
    trustChanged.value = ch
    members.value = ms
    invites.value = isOwner.value ? await api.get<Invite[]>(`/worlds/${id}/invitations`) : []
  } catch (e) {
    loadErr.value = errText(e)
  }
}
onMounted(() => void load())
watch(() => w.value?.id, () => {
  members.value = null
  void load()
})

const stateOf = (m: MemberEx): MemberKeyState => memberKeyState(m, encrypted.value)
/** 对方换了密钥对：服务端已经有旧授权但接收的密钥号不是他现在的，或我记住的安全码与现在的公钥不符。 */
const changed = (m: MemberEx) => stateOf(m) === 'key_changed' || (!!trustChanged.value[m.user_id] && stateOf(m) !== 'plain')
const waitingCount = computed(() => (members.value ?? []).filter((m) => ['waiting', 'key_changed'].includes(stateOf(m))).length)

// 我自己有没有当前版本的世界密钥（没有就没法授权别人）
const iCanGrant = computed(() => isOwner.value && encrypted.value && world.keyState === 'ready' && ring.unlocked)

// ---- 改角色 ----
async function setRole(m: MemberEx, role: Role) {
  roleBusy.value = m.user_id
  try {
    await api.put(`/worlds/${w.value!.id}/members/${m.user_id}`, { role })
    msg.success(`已把 ${m.username} 设为${ROLE[role]}`)
  } catch (e) {
    msg.error(errText(e))
  } finally {
    roleBusy.value = ''
    await load()
  }
}

// ---- 移除 ----
const removing = ref<MemberEx | null>(null)
const showRemove = ref(false)
const removeBusy = ref(false)
const afterRemove = ref<string | null>(null)
function askRemove(m: MemberEx) {
  removing.value = m
  showRemove.value = true
}
async function doRemove() {
  const m = removing.value
  if (!m) return
  removeBusy.value = true
  try {
    await api.del(`/worlds/${w.value!.id}/members/${m.user_id}`)
    showRemove.value = false
    afterRemove.value = m.username
    await Promise.all([load(), refreshWorld()])
  } catch (e) {
    msg.error(errText(e))
  } finally {
    removeBusy.value = false
  }
}
const toEncryption = () => {
  afterRemove.value = null
  void router.push({ name: 'settings-encryption', params: { world: w.value!.id } })
}

// ---- 授权正文 ----
const grantFor = ref<MemberEx | null>(null)
const showGrant = ref(false)
function askGrant(m: MemberEx) {
  grantFor.value = m
  showGrant.value = true
}
const grantVersion = computed(() => w.value?.key_version ?? 1)
async function granted() {
  await load()
}

// ---- 邀请 ----
const invRole = ref<'editor' | 'viewer'>('editor')
const invDays = ref(7)
const invBusy = ref(false)
const links = ref<Record<string, string>>({}) // 邀请 id → 完整链接（只有刚生成的拿得到）
const justMade = ref('')
const fullLink = (path: string) => location.origin + path

async function copy(text: string) {
  try {
    await navigator.clipboard.writeText(text)
    msg.success('链接已复制')
  } catch {
    msg.warning('浏览器不允许自动复制，请手动选中链接复制')
  }
}
async function newInvite() {
  invBusy.value = true
  try {
    const r = await api.post<{ id: string; token: string; path: string }>(`/worlds/${w.value!.id}/invitations`, { role: invRole.value, days: invDays.value })
    links.value = { ...links.value, [r.id]: fullLink(r.path) }
    justMade.value = r.id
    await copy(fullLink(r.path))
    invites.value = await api.get<Invite[]>(`/worlds/${w.value!.id}/invitations`)
  } catch (e) {
    msg.error(errText(e))
  } finally {
    invBusy.value = false
  }
}
const revokeId = ref<string | null>(null)
const showRevoke = ref(false)
const revokeBusy = ref(false)
async function doRevoke() {
  revokeBusy.value = true
  try {
    await api.del(`/worlds/${w.value!.id}/invitations/${revokeId.value}`)
    showRevoke.value = false
    msg.success('邀请已撤销')
    invites.value = await api.get<Invite[]>(`/worlds/${w.value!.id}/invitations`)
  } catch (e) {
    msg.error(errText(e))
  } finally {
    revokeBusy.value = false
  }
}
function inviteState(v: Invite): { text: string; cls: string; live: boolean } {
  if (v.revoked_at) return { text: '已撤销', cls: 'p-err', live: false }
  if (v.used_at) return { text: `已使用${v.used_by_name ? ' · ' + v.used_by_name : ''}`, cls: 'p-info', live: false }
  if (new Date(v.expires_at).getTime() < Date.now()) return { text: '已过期', cls: 'p-warn', live: false }
  return { text: '有效 · 一次性', cls: 'p-ok', live: true }
}
</script>

<template>
  <SettingsFrame owner-only>
    <LoadingSkeleton v-if="!w || (!members && !loadErr)" />
    <EmptyState v-else-if="loadErr" title="成员加载失败" :hint="loadErr" icon="⚠️">
      <button class="btn" @click="load">重试</button>
    </EmptyState>
    <template v-else-if="members">
      <div v-if="w.rotation_required && !rotating" class="banner err" role="alert">
        ⚠ 有成员被移除（或注销了账号），必须先做一次密钥轮换，被移除者才真正失去读正文的能力。
        <button class="btn sm pri" style="margin-left: 8px" @click="toEncryption">去轮换密钥</button>
      </div>
      <div v-if="encrypted && isOwner && !iCanGrant" class="banner" role="status">
        {{ ring.locked ? '加密口令还没解锁，不能授权新成员。' : '你还没有取得这个世界的密钥，暂时不能授权新成员。' }}
        <router-link v-if="ring.locked" to="/unlock" style="margin-left: 6px">去解锁</router-link>
      </div>

      <div class="card">
        <h3>成员 <span class="muted small">{{ members.length }} 人</span></h3>
        <table aria-label="成员列表">
          <thead>
            <tr><th>用户</th><th>角色</th><th>正文权限</th><th></th></tr>
          </thead>
          <tbody>
            <tr v-for="m in members" :key="m.user_id" :data-user="m.username">
              <td>
                <b>{{ m.username }}</b><span v-if="m.user_id === meId" class="muted small"> （你）</span>
                <div v-if="codes[m.user_id]" class="small muted mono" :title="'安全码（本机按公钥重算）：' + codes[m.user_id]">
                  密钥 #{{ m.key_no }} · {{ codes[m.user_id]!.slice(0, 14) }}…
                </div>
                <div v-else class="small muted">还没有设置加密口令</div>
              </td>
              <td>
                <span v-if="m.role === 'owner'" class="pill p-info">所有者</span>
                <select
                  v-else
                  class="btn"
                  :value="m.role"
                  :disabled="!isOwner || roleBusy === m.user_id"
                  :aria-label="`${m.username} 的角色`"
                  @change="setRole(m, ($event.target as HTMLSelectElement).value as Role)"
                >
                  <option value="editor">编辑</option>
                  <option value="viewer">只读</option>
                </select>
              </td>
              <td>
                <template v-if="!isOwner && m.user_id !== meId"><span class="muted small">—</span></template>
                <template v-else-if="!isOwner"><span class="pill" :class="world.keyState === 'ready' ? 'p-ok' : 'p-warn'">{{ encrypted ? (world.keyState === 'ready' ? '已授权' : '等待授权') : '未加密' }}</span></template>
                <template v-else>
                <span v-if="stateOf(m) === 'plain'" class="pill p-info" title="这个世界没有开启正文加密">未加密</span>
                <span v-else-if="stateOf(m) === 'owner'" class="pill p-ok">已授权</span>
                <template v-else-if="stateOf(m) === 'granted' && !changed(m)"><span class="pill p-ok">已授权</span></template>
                <template v-else-if="changed(m)">
                  <span class="pill p-err">密钥对已更换</span>
                  <div class="small" style="color: var(--err); margin-top: 4px">
                    {{ m.username }} 换了密钥对，之前核对的结果和旧授权都不再有效，必须重新带外核对安全码。
                  </div>
                  <button v-if="isOwner" class="btn sm pri" style="margin-top: 4px" :disabled="!iCanGrant" @click="askGrant(m)">重新核对安全码并授权</button>
                </template>
                <template v-else-if="stateOf(m) === 'waiting'">
                  <span class="pill p-warn">等待授权</span>
                  <button v-if="isOwner" class="btn sm pri" style="margin-left: 6px" :disabled="!iCanGrant" data-test="open-grant" @click="askGrant(m)">核对安全码并授权</button>
                </template>
                <template v-else-if="stateOf(m) === 'no_keypair'">
                  <span class="pill p-warn">未设置加密口令</span>
                  <div class="small muted">对方在「个人设置 · 加密」设置口令后才能授权</div>
                </template>
                </template>
              </td>
              <td>
                <button
                  v-if="isOwner && m.role !== 'owner' && m.user_id !== meId"
                  class="btn sm"
                  style="color: var(--err)"
                  :aria-label="`移除 ${m.username}`"
                  @click="askRemove(m)"
                >移除</button>
              </td>
            </tr>
          </tbody>
        </table>
        <p class="small muted">
          编辑：能改设定和正文；只读：只能看。新成员接受邀请后，要等所有者核对安全码并授权，才能读正文。
          <template v-if="waitingCount && isOwner">现在有 <b>{{ waitingCount }}</b> 位成员在等待授权。</template>
        </p>
      </div>

      <div v-if="isOwner" class="card" style="margin-top: 12px">
        <h3>邀请</h3>
        <div class="row">
          <select v-model="invRole" class="btn" aria-label="邀请角色">
            <option value="editor">编辑</option>
            <option value="viewer">只读</option>
          </select>
          <select v-model.number="invDays" class="btn" aria-label="有效期">
            <option :value="1">1 天内有效</option>
            <option :value="7">7 天内有效</option>
            <option :value="30">30 天内有效</option>
          </select>
          <button class="btn sm pri" :disabled="invBusy" data-test="new-invite" @click="newInvite">{{ invBusy ? '生成中…' : '生成邀请链接' }}</button>
        </div>
        <div v-if="justMade && links[justMade]" class="banner" style="margin: 10px 0 0; background: var(--okbg); color: var(--ok)" role="status">
          邀请链接已生成并复制。这个链接只在此刻显示一次，离开页面后无法再找回，需要的话请撤销后重新生成。
          <div class="mono small" style="margin-top: 4px; word-break: break-all">{{ links[justMade] }}</div>
        </div>
        <table style="margin-top: 8px" aria-label="邀请列表">
          <thead>
            <tr><th>链接</th><th>角色</th><th>到期</th><th>状态</th><th></th></tr>
          </thead>
          <tbody>
            <tr v-for="v in invites ?? []" :key="v.id">
              <td class="small">
                <template v-if="links[v.id]">
                  <code style="word-break: break-all">{{ links[v.id] }}</code>
                  <button class="btn sm" style="margin-left: 6px" @click="copy(links[v.id]!)">复制</button>
                </template>
                <span v-else class="muted">/invite/•••• <span title="服务器只存令牌的哈希，生成时之外无法再显示">（链接已不可见）</span></span>
              </td>
              <td>{{ v.role === 'editor' ? '编辑' : '只读' }}</td>
              <td class="small">{{ fmtTime(v.expires_at) }}</td>
              <td><span class="pill" :class="inviteState(v).cls">{{ inviteState(v).text }}</span></td>
              <td>
                <button v-if="inviteState(v).live" class="btn sm" :aria-label="'撤销邀请'" @click="revokeId = v.id; showRevoke = true">撤销</button>
              </td>
            </tr>
            <tr v-if="!(invites ?? []).length"><td colspan="5" class="muted">还没有邀请</td></tr>
          </tbody>
        </table>
      </div>

      <SafetyGrantDialog v-model:show="showGrant" :world="w" :member="grantFor" :version="grantVersion" :key-changed="grantFor ? stateOf(grantFor) === 'key_changed' : false" @done="granted" />
      <ConfirmDialog
        v-model:show="showRemove"
        :title="`移除 ${removing?.username ?? ''}？`"
        :content="encrypted ? '移除后他读不了之后的内容，但他手里可能还有旧的世界密钥：必须随后做一次密钥轮换，并重新加密全部正文。他的问答历史也会被删除。' : '移除后他不能再访问这个世界。'"
        ok-text="移除"
        danger
        :loading="removeBusy"
        @ok="doRemove"
      />
      <ConfirmDialog v-model:show="showRevoke" title="撤销这个邀请？" content="撤销后这个链接立刻失效，还没使用的人打不开它。" ok-text="撤销" danger :loading="revokeBusy" @ok="doRevoke" />
      <NModal :show="!!afterRemove" :mask-closable="false">
        <div class="card" style="width: 460px" role="alertdialog" aria-label="必须轮换密钥">
          <h3>已移除 {{ afterRemove }}</h3>
          <template v-if="encrypted">
            <p style="color: var(--err)"><b>下一步必须做密钥轮换。</b></p>
            <p class="small">在轮换完成之前，所有人都不能写正文、事件摘要和状态说明；被移除的人手里的旧密钥也没有作废。轮换由你的浏览器用新密钥把全部密文重新加密一遍，章节多时要几分钟。</p>
          </template>
          <p v-else class="small muted">这个世界没有开启正文加密，不需要轮换密钥。</p>
          <div class="row" style="justify-content: flex-end; margin-top: 12px">
            <button class="btn" @click="afterRemove = null">稍后再说</button>
            <button v-if="encrypted" class="btn pri" data-test="go-rotate" @click="toEncryption">去轮换密钥</button>
          </div>
        </div>
      </NModal>
    </template>
  </SettingsFrame>
</template>

<style scoped>
code { background: var(--panel2); padding: 1px 4px; border-radius: 4px; }
</style>
