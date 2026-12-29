<script setup lang="ts">
// 世界设置 · 加密（对照演示页 drawWset 的「加密」、rotateKey、ownerCheck）。
// 正文加密开关、大纲/章纲/隐藏设定加密开关、密钥版本、核对所有者安全码、密钥轮换（可暂停、断点续做、取消）。
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useMessage } from 'naive-ui'
import { api, ConflictError } from '@/api/client'
import type { World } from '@/api/types'
import { useWorldStore } from '@/stores/world'
import { useSessionStore } from '@/stores/session'
import { useKeyringStore } from '@/stores/keyring'
import { b64d, fingerprintHex, formatFingerprint, getTrusted, loadDek, newDekBytes, type WorldKeyRow } from '@/crypto'
import SettingsFrame from '@/components/fd/B/SettingsFrame.vue'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import SafetyGrantDialog from '@/components/fd/A/SafetyGrantDialog.vue'
import DecryptPanel from '@/components/fd/A/DecryptPanel.vue'
import { errText } from '@/components/fd/B/util'
import { grantSelf, memberKeyState, type MemberEx } from '@/components/fd/A/keys'
import { beginRotation, cancelRotation, fetchTodo, finishRotation, reencryptAll, RotationError, todoCount, wrapNewKeyForMembers, type Progress, type Todo } from '@/components/fd/A/rotation'

const world = useWorldStore()
const session = useSessionStore()
const ring = useKeyringStore()
const msg = useMessage()

const w = computed(() => world.current)
const isOwner = computed(() => world.isOwner)
const encrypted = computed(() => !!w.value?.encrypt_body)
const rotation = computed(() => w.value?.rotation ?? null)
const outlineEnc = computed(() => !!(w.value?.settings as { encrypt_outline?: boolean } | undefined)?.encrypt_outline)

const members = ref<MemberEx[]>([])
const hasBodies = ref(false)
const loaded = ref(false)

async function refreshWorld() {
  const id = w.value!.id
  world.current = await api.get<World>(`/worlds/${id}`)
}
async function loadMembers() {
  members.value = await api.get<MemberEx[]>(`/worlds/${w.value!.id}/members`)
}
async function load() {
  loaded.value = false
  const id = w.value?.id
  if (!id) return
  try {
    await loadMembers()
    if (isOwner.value) {
      const chs = await api.get<{ has_body: boolean }[]>(`/worlds/${id}/chapters`, { query: { limit: 500 }, quiet: true }).catch(() => [])
      hasBodies.value = chs.some((c) => c.has_body)
      if (rotation.value) await refreshTodo()
    }
  } finally {
    loaded.value = true
  }
}
onMounted(() => void load())
watch(() => w.value?.id, () => void load())

const authorized = computed(() => members.value.filter((m) => m.has_key))
const waiting = computed(() => !isOwner.value ? [] : members.value.filter((m) => ['waiting', 'key_changed'].includes(memberKeyState(m, encrypted.value))))

// ================= 正文加密开关 =================
const showToggle = ref(false)
const toggleBusy = ref(false)
const toggleBlock = computed(() => {
  if (!isOwner.value) return '只有所有者能改'
  if (w.value?.rotation || w.value?.rotation_required) return '要先完成密钥轮换'
  if (w.value?.decryption) return '正在关闭正文加密'
  if (hasBodies.value) return encrypted.value ? '已有正文：用下面的「关闭正文加密…」逐章解密后关闭' : '世界里已经有正文，不能再开启加密（请新建加密世界）'
  return ''
})
async function onDecryptChanged() {
  await world.loadWorlds()
  await refreshWorld()
  await loadMembers()
}
async function toggleBody() {
  const cur = w.value!
  toggleBusy.value = true
  try {
    const next = !cur.encrypt_body
    if (next && (ring.locked || !ring.getKeys())) throw new Error('请先解锁加密口令，再开启正文加密')
    const r = await api.put<World>(`/worlds/${cur.id}`, { encrypt_body: next }, { version: cur.version })
    world.current = { ...cur, ...r, role: cur.role }
    if (next) {
      // 世界以前没有加密过：生成第 1 版世界密钥，只给自己包裹；已有的（以前开过又关掉）就沿用，不能覆盖
      const rows = await api.get<WorldKeyRow[]>(`/worlds/${cur.id}/keys/me`)
      if (!rows.length) {
        const raw = newDekBytes()
        try {
          await grantSelf(cur.id, 1, raw)
          ring.setDek(cur.id, 1, await loadDek(raw.slice()))
        } finally {
          raw.fill(0)
        }
      }
    }
    await world.loadWorlds()
    await world.loadKeys()
    await Promise.all([refreshWorld(), loadMembers()])
    showToggle.value = false
    msg.success(next ? '已开启正文加密' : '已关闭正文加密')
  } catch (e) {
    if (e instanceof ConflictError) await refreshWorld()
    else msg.error(errText(e))
  } finally {
    toggleBusy.value = false
  }
}

// ================= 大纲/章纲/隐藏设定加密开关 =================
const outlineBusy = ref(false)
async function toggleOutline() {
  outlineBusy.value = true
  try {
    const next = !outlineEnc.value
    const s = await api.put<Record<string, unknown>>(`/worlds/${w.value!.id}/settings`, { encrypt_outline: next })
    world.current = { ...w.value!, settings: s }
    msg.success(next ? '已记录开关；一期暂不支持大纲加密，这些字段仍为 C 级（明文）' : '已关闭')
  } catch (e) {
    msg.error(errText(e))
  } finally {
    outlineBusy.value = false
  }
}

// ================= 所有者安全码 =================
const myCode = computed(() => (ring.fingerprint ? formatFingerprint(ring.fingerprint) : ''))
const trustedInfo = ref<{ code: string; at: number } | null>(null)
async function loadTrusted() {
  if (!w.value || !session.user) return
  const rec = await getTrusted(session.user.id, w.value.id)
  trustedInfo.value = rec ? { code: formatFingerprint(rec.fingerprint), at: rec.checkedAt } : null
}
watch(() => [w.value?.id, world.keyState], () => void loadTrusted(), { immediate: true })
const rechecking = ref(false)
/** 复用全局的"核对所有者安全码"弹窗（AppShell 里的 OwnerCheckDialog）。 */
async function ownerCheck() {
  const me = session.user!
  try {
    if (world.keyState === 'verify_owner' || world.keyState === 'owner_changed') return // 弹窗已经在了
    const rows = await api.get<WorldKeyRow[]>(`/worlds/${w.value!.id}/keys/me`)
    const foreign = rows.find((r) => r.wrapped_by !== me.id)
    if (!foreign) {
      msg.info('所有者还没有授权正文，授权之后第一次进入世界时会要求核对他的安全码')
      return
    }
    const fp = await fingerprintHex(b64d(foreign.wrapper_ecdh_pub), b64d(foreign.wrapper_sign_pub))
    const rec = await getTrusted(me.id, w.value!.id)
    world.ownerCheck = { name: foreign.wrapper_name, fingerprint: formatFingerprint(fp), expected: rec ? formatFingerprint(rec.fingerprint) : undefined }
    rechecking.value = true
    world.keyState = 'verify_owner'
  } catch (e) {
    msg.error(errText(e))
  }
}
// 重新核对时点了"暂不核对"：回到原来的状态，别把已解开的密钥状态弄丢
watch(() => world.keyState, async (s) => {
  if (rechecking.value && s === 'waiting_owner') {
    rechecking.value = false
    await world.loadKeys()
  } else if (rechecking.value && s === 'ready') {
    rechecking.value = false
    await loadTrusted()
    msg.success('已重新核对所有者安全码')
  }
})

// ================= 密钥轮换 =================
const todo = ref<Todo | null>(null)
const prog = ref<Progress | null>(null)
const running = ref(false)
const stopCtl = ref<AbortController | null>(null)
const rotErr = ref('')
const manualMembers = ref<MemberEx[]>([])
const noKeypair = ref<MemberEx[]>([])
const wrapNote = ref('')
const showBegin = ref(false)
const showCancel = ref(false)
const cancelBusy = ref(false)
const finishBusy = ref(false)
const grantFor = ref<MemberEx | null>(null)
const showGrant = ref(false)

const toVersion = computed(() => rotation.value?.to_version ?? 0)
const left = computed(() => (todo.value ? todoCount(todo.value) : 0))
const dataDone = computed(() => !!todo.value && left.value === 0)
const rotationNeeded = computed(() => !!w.value?.rotation_required && !rotation.value)
const canRotate = computed(() => isOwner.value && encrypted.value && !rotation.value)
const noNewKey = computed(() => members.value.filter((m) => !m.has_new_key))
const percent = computed(() => {
  const p = prog.value
  if (p) return p.total ? Math.round((p.done / p.total) * 100) : 100
  return 0
})

async function refreshTodo() {
  try {
    todo.value = await fetchTodo(w.value!.id)
  } catch (e) {
    rotErr.value = errText(e)
  }
}

async function startRotation() {
  showBegin.value = false
  rotErr.value = ''
  try {
    await beginRotation(w.value!)
    await refreshWorld()
    await refreshTodo()
    msg.success('已开始轮换，章节暂时只读')
    await run()
  } catch (e) {
    rotErr.value = errText(e)
    await refreshWorld()
  }
}

async function run() {
  const cur = w.value!
  if (running.value) return
  running.value = true
  rotErr.value = ''
  wrapNote.value = ''
  const ctl = new AbortController()
  stopCtl.value = ctl
  try {
    await reencryptAll({ world: cur, onProgress: (p) => (prog.value = p), signal: ctl.signal })
    await refreshTodo()
    await loadMembers()
    await wrapMembers()
  } catch (e) {
    if (e instanceof RotationError && e.code === 'aborted') rotErr.value = '已暂停。点「继续」会从上次的进度往下做。'
    else rotErr.value = errText(e)
    await refreshTodo()
  } finally {
    running.value = false
    stopCtl.value = null
  }
}
const pause = () => stopCtl.value?.abort()

async function wrapMembers() {
  const cur = w.value!
  if (!cur.rotation) return
  const r = await wrapNewKeyForMembers(cur, cur.rotation.to_version, members.value)
  await loadMembers()
  manualMembers.value = r.manual.filter((m) => !members.value.find((x) => x.user_id === m.user_id)?.has_new_key)
  noKeypair.value = r.noKeypair
  wrapNote.value = r.done.length ? `已用成员的公钥给 ${r.done.join('、')} 包裹新密钥并签名。` : ''
}

function askGrantNew(m: MemberEx) {
  grantFor.value = m
  showGrant.value = true
}
async function grantedNew() {
  await loadMembers()
  manualMembers.value = manualMembers.value.filter((m) => !members.value.find((x) => x.user_id === m.user_id)?.has_new_key)
}

async function doFinish() {
  finishBusy.value = true
  rotErr.value = ''
  try {
    await finishRotation(w.value!)
    await refreshWorld()
    await world.loadWorlds()
    await world.loadKeys()
    prog.value = null
    todo.value = null
    manualMembers.value = []
    noKeypair.value = []
    await loadMembers()
    msg.success(`轮换完成：key_version = ${w.value!.key_version}`)
    if (w.value!.rotation_required) msg.warning('轮换途中又有成员被移除，需要再轮换一次')
  } catch (e) {
    rotErr.value = errText(e)
  } finally {
    finishBusy.value = false
  }
}

async function doCancel() {
  cancelBusy.value = true
  try {
    await cancelRotation(w.value!.id)
    showCancel.value = false
    prog.value = null
    todo.value = null
    await refreshWorld()
    await world.loadKeys()
    msg.success('已取消轮换')
  } catch (e) {
    showCancel.value = false
    rotErr.value = errText(e) + '（已经有数据换成新密钥时不能取消，请继续完成轮换）'
  } finally {
    cancelBusy.value = false
  }
}

// 轮换过程中不要关页面：提示一下
const beforeUnload = (e: BeforeUnloadEvent) => {
  if (running.value) e.preventDefault()
}
window.addEventListener('beforeunload', beforeUnload)
onBeforeUnmount(() => {
  window.removeEventListener('beforeunload', beforeUnload)
  stopCtl.value?.abort()
})

const PART_LABEL = { chapters: '章节正文与摘要', revisions: '历史修订', events: '事件摘要', states: '状态说明' } as const
const parts = computed(() => {
  const p = prog.value?.parts
  if (p) return (Object.keys(PART_LABEL) as (keyof typeof PART_LABEL)[]).map((k) => ({ key: k, label: PART_LABEL[k], ...p[k] }))
  const t = todo.value
  if (!t) return []
  const n = { chapters: t.chapters?.length ?? 0, revisions: t.revisions?.length ?? 0, events: t.events?.length ?? 0, states: t.states?.length ?? 0 }
  return (Object.keys(PART_LABEL) as (keyof typeof PART_LABEL)[]).map((k) => ({ key: k, label: PART_LABEL[k], done: 0, total: n[k] }))
})
</script>

<template>
  <SettingsFrame owner-only>
    <LoadingSkeleton v-if="!w || !loaded" />
    <template v-else>
      <div v-if="rotationNeeded" class="banner err" role="alert" data-test="rotation-required">
        ⚠ 有成员被移除（或注销了账号）：必须立刻轮换世界密钥。完成之前不能写正文、事件摘要和状态说明，也不能切换加密开关。
        <button v-if="canRotate" class="btn sm pri" style="margin-left: 8px" @click="showBegin = true">立即轮换</button>
      </div>

      <div class="card">
        <div class="kv" style="align-items: center; grid-template-columns: 130px 1fr">
          <div>正文加密</div>
          <div>
            <span class="pill" :class="encrypted ? 'p-ok' : 'p-warn'">{{ encrypted ? '已开启' : '未开启' }}</span>
            <span v-if="encrypted"> AES-256-GCM · 云端只存密文</span>
            <span v-else> 正文以明文存在云端，可在云端检索</span>
            <button class="btn sm" style="margin-left: 8px" :disabled="!!toggleBlock" :title="toggleBlock" data-test="toggle-body" @click="showToggle = true">
              {{ encrypted ? '关闭加密' : '开启加密' }}
            </button>
            <div class="small muted">还没有正文时可以直接切换；关闭后云端可检索正文。{{ toggleBlock ? '（现在：' + toggleBlock + '）' : '' }}</div>
            <DecryptPanel v-if="w && isOwner && encrypted && (hasBodies || w.decryption)" :world="w" :has-bodies="hasBodies" @changed="onDecryptChanged" />
          </div>

          <div>大纲、章纲、隐藏设定</div>
          <div>
            <label class="row" style="gap: 6px; display: inline-flex">
              <input type="checkbox" :checked="outlineEnc" :disabled="!isOwner || outlineBusy" aria-label="把大纲、章纲、隐藏设定也加密" data-test="toggle-outline" @change="toggleOutline" />
              把大纲、章纲、隐藏设定也加密
            </label>
            <div class="small muted">
              这些内容默认是明文存在云端（靠访问控制保护），但会泄露剧情梗概（谁在第几章死、谁和谁结为道侣）。
              <b>一期暂不支持大纲加密：</b>打开开关只会记录你的意愿，章纲、钩子、隐藏设定的字段仍为 C 级（明文存放），大纲页和编辑器侧栏会显示提示。
            </div>
          </div>

          <div>密钥版本</div>
          <div>
            key_version = {{ w.key_version }}
            <span v-if="rotation" class="pill p-warn" style="margin-left: 6px">轮换中 → v{{ rotation.to_version }}</span>
          </div>

          <div>密钥轮换</div>
          <div>
            <button class="btn sm" :class="{ pri: rotationNeeded }" :disabled="!canRotate || running" data-test="rotate" @click="showBegin = true">立即轮换</button>
            <span class="small muted"> 移除成员后必须轮换；轮换期间章节只读，只有所有者能写</span>
            <div v-if="!encrypted" class="small muted">这个世界没有开启正文加密，没有世界密钥可轮换。</div>
          </div>

          <div>已授权成员</div>
          <div>
            <span v-if="encrypted && !isOwner" class="muted small">只有所有者能看到每位成员的授权情况{{ world.keyState === 'ready' ? '；你自己已经拿到世界密钥' : '；你还在等待所有者授权' }}</span>
            <template v-else-if="encrypted">
              <span v-for="m in authorized" :key="m.user_id" class="tag">{{ m.username }}</span>
              <span v-if="!authorized.length" class="muted small">还没有</span>
              <span v-if="waiting.length" class="small" style="color: var(--warn)"> · 等待授权：{{ waiting.map((m) => m.username).join('、') }}（在「成员与邀请」里核对安全码并授权）</span>
            </template>
            <span v-else class="muted small">未开启加密，所有成员直接看正文</span>
          </div>

          <div>所有者安全码</div>
          <div>
            <template v-if="isOwner">
              <div class="fp" style="text-align: left; display: inline-block" data-test="my-code">{{ myCode || '（解锁加密口令后显示）' }}</div>
              <div class="small muted">这是你自己的安全码（本机按你的公钥重算）。新成员第一次进入世界时会请你念给他核对。</div>
            </template>
            <template v-else>
              <button class="btn sm" data-test="owner-check" :disabled="!encrypted" @click="ownerCheck">核对所有者安全码</button>
              <span class="small muted"> 新成员第一次进入世界时必须做一次，结果存在本机</span>
              <div v-if="trustedInfo" class="small" style="margin-top: 4px">已核对：<span class="mono">{{ trustedInfo.code }}</span>（{{ new Date(trustedInfo.at).toLocaleString('zh-CN', { hour12: false }) }}）</div>
              <div v-else-if="encrypted" class="small muted" style="margin-top: 4px">本机还没有核对记录。</div>
            </template>
          </div>
        </div>
      </div>

      <!-- 轮换进度 -->
      <div v-if="rotation && isOwner" class="card" style="margin-top: 12px; border-color: var(--warn)" data-test="rotation-card">
        <h3>密钥轮换进行中 <span class="muted small">v{{ w.key_version }} → v{{ rotation.to_version }}</span></h3>
        <p class="small muted" style="margin: 0 0 8px">
          浏览器用新密钥把全部密文重新加密后上传，服务端不会看到明文。期间所有成员的章节都是只读的；中途关掉页面没有关系，回来点「继续」会接着做。
        </p>
        <div v-if="rotErr" class="banner err" role="alert">{{ rotErr }}</div>
        <div class="bar" role="progressbar" :aria-valuenow="percent" aria-valuemin="0" aria-valuemax="100" aria-label="轮换进度">
          <div class="fill" :style="{ width: (dataDone && !prog ? 100 : percent) + '%' }" />
          <span class="bar-t">{{ dataDone && !prog ? '密文已全部换成新密钥' : prog ? `${prog.done} / ${prog.total}` : left ? `还剩 ${left} 项` : '' }}</span>
        </div>
        <div v-if="prog && running" class="small muted" style="margin-top: 4px">正在处理：{{ prog.label }}</div>
        <table v-if="parts.length" style="margin-top: 8px" aria-label="轮换明细">
          <thead><tr><th>类别</th><th style="width: 160px">进度</th></tr></thead>
          <tbody>
            <tr v-for="p in parts" :key="p.key">
              <td>{{ p.label }}</td>
              <td>{{ p.total ? `${p.done} / ${p.total}` : '没有需要处理的' }} <span v-if="p.total && p.done >= p.total" class="pill p-ok">完成</span></td>
            </tr>
          </tbody>
        </table>

        <div class="row" style="margin-top: 10px">
          <button v-if="!running && !dataDone" class="btn pri" data-test="rotate-go" @click="run">继续重加密</button>
          <button v-if="running" class="btn" data-test="rotate-pause" @click="pause">暂停</button>
          <button v-if="dataDone && !running" class="btn" @click="wrapMembers">检查成员的新密钥</button>
          <button class="btn" style="color: var(--err)" :disabled="running" data-test="rotate-cancel" @click="showCancel = true">取消轮换</button>
        </div>

        <template v-if="dataDone || (prog && prog.phase === 'members')">
          <h4 style="margin: 14px 0 6px">给成员授权新密钥</h4>
          <p class="small muted" style="margin: 0 0 6px">
            已经授权过旧密钥的成员（安全码此前核对过）会自动用他们的公钥包裹新密钥；还在等待授权、或换了密钥对的成员不会被自动包裹，要你核对安全码后手动授权，或者先把他们移除。
          </p>
          <div v-if="wrapNote" class="small" style="color: var(--ok)">{{ wrapNote }}</div>
          <table aria-label="新密钥授权">
            <thead><tr><th>成员</th><th>新密钥</th><th></th></tr></thead>
            <tbody>
              <tr v-for="m in members" :key="m.user_id">
                <td>{{ m.username }}</td>
                <td>
                  <span v-if="m.has_new_key" class="pill p-ok">已授权</span>
                  <span v-else-if="m.key_no == null" class="pill p-warn">未设置加密口令</span>
                  <span v-else class="pill p-warn">需要手动授权</span>
                </td>
                <td>
                  <button v-if="!m.has_new_key && m.key_no != null" class="btn sm pri" @click="askGrantNew(m)">核对安全码并授权</button>
                </td>
              </tr>
            </tbody>
          </table>
          <div v-if="noKeypair.length" class="small" style="color: var(--warn); margin-top: 6px">
            {{ noKeypair.map((m) => m.username).join('、') }} 还没有设置加密口令，没法给他们包裹新密钥。让他们先设置，或在「成员与邀请」里把他们移除，否则不能完成轮换。
          </div>
          <div class="row" style="margin-top: 10px">
            <button class="btn pri" :disabled="!dataDone || noNewKey.length > 0 || finishBusy || running" data-test="rotate-finish" @click="doFinish">
              {{ finishBusy ? '完成中…' : '完成轮换' }}
            </button>
            <span v-if="noNewKey.length" class="small muted">还有 {{ noNewKey.length }} 位成员没有新密钥</span>
          </div>
        </template>
      </div>

      <ConfirmDialog v-model:show="showBegin" title="轮换世界密钥？" ok-text="开始轮换" @ok="startRotation">
        <ul class="small" style="padding-left: 18px; margin: 6px 0">
          <li style="color: var(--err)"><b>轮换会清空所有成员的问答历史</b>（旧密钥加密的问答没法跟着换）。排队中的问答和正文检索任务会取消，待审的 AI 建议会作废。</li>
          <li>浏览器会用新密钥重新加密全部正文、修订、事件摘要和状态说明，章节多时要几分钟，期间请保持页面打开。</li>
          <li>期间所有章节只读，只有所有者能写。</li>
          <li>中途可以暂停；关掉页面后回来能接着做。还没有数据换成新密钥时可以取消。</li>
        </ul>
      </ConfirmDialog>
      <ConfirmDialog v-model:show="showCancel" title="取消轮换？" content="已经换成新密钥的数据不能撤回：只有还没有任何数据换成新密钥时才能取消，否则请继续完成。" ok-text="取消轮换" danger :loading="cancelBusy" @ok="doCancel" />
      <ConfirmDialog
        v-model:show="showToggle"
        :title="encrypted ? '关闭正文加密？' : '开启正文加密？'"
        :content="encrypted ? '关闭后新写的正文以明文存在云端，可以在云端检索。世界里没有正文时才允许关闭。' : '开启后正文在浏览器加密，云端只存密文，无法在云端检索正文。世界里没有正文时才允许开启。'"
        :ok-text="encrypted ? '关闭加密' : '开启加密'"
        :danger="encrypted"
        :loading="toggleBusy"
        @ok="toggleBody"
      />
      <SafetyGrantDialog v-model:show="showGrant" :world="w" :member="grantFor" :version="toVersion" @done="grantedNew" />
    </template>
  </SettingsFrame>
</template>

<style scoped>
.bar { position: relative; height: 22px; border-radius: 11px; background: var(--panel2); border: 1px solid var(--line); overflow: hidden; }
.fill { height: 100%; background: var(--brand); transition: width .2s; }
.bar-t { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; font-size: 12px; color: var(--text); }
</style>
