<script setup lang="ts">
import UModal from '@/components/ui/UModal.vue'
// 个人设置 · 加密（演示页 changeEnc / newRecovery）：改口令只重新包裹私钥；恢复码重生成；更换密钥对（危险）。
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useMessage } from 'naive-ui'
import { api } from '@/api/client'
import { buildKeypairUpload, formatFingerprint, newRecoveryWords, type KeypairRecord } from '@/crypto'
import { useKeyringStore } from '@/stores/keyring'
import { useSessionStore } from '@/stores/session'
import { passphraseCheck } from '@/utils/passphrase'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import CodesModal from '@/components/fd/C/CodesModal.vue'
import MeFrame from '@/components/fd/C/MeFrame.vue'
import { rewrapWithNewRecovery, rewrapWithPassphrase } from '@/components/fd/C/keys'
import { errText } from '@/components/fd/C/util'

const ring = useKeyringStore()
const session = useSessionStore()
const router = useRouter()
const msg = useMessage()
const rec = ref<KeypairRecord | null>(null)
const loadErr = ref('')
const uid = () => session.user!.id
const fp = computed(() => (ring.fingerprint ? formatFingerprint(ring.fingerprint) : rec.value?.fingerprint ? formatFingerprint(rec.value.fingerprint.replace(/\s+/g, '')) : '—'))

onMounted(async () => {
  if (!session.hasKeypair) return
  try {
    rec.value = await api.get<KeypairRecord>('/me/keypair')
  } catch (e) {
    loadErr.value = errText(e)
  }
})

// ---- 关闭加密口令 ----
const offPw = ref('')
const offBusy = ref(false)
const offErr = ref('')
const offWorlds = ref<{ id: string; name: string }[]>([])
async function disablePass() {
  offBusy.value = true
  offErr.value = ''
  offWorlds.value = []
  try {
    await api.post('/me/keypair/disable', { password: offPw.value }, { quiet: true })
    ring.lock()
    await session.load()
    offPw.value = ''
    msg.success('已关闭加密口令：以后登录不用再解锁')
  } catch (e) {
    const err = e as { code?: string; details?: { worlds?: { id: string; name: string }[] } }
    if (err.code === 'encrypted_worlds') offWorlds.value = err.details?.worlds ?? []
    offErr.value = errText(e)
  } finally {
    offBusy.value = false
  }
}

// ---- 修改加密口令 ----
const oldP = ref('')
const newP = ref('')
const newP2 = ref('')
const pw1 = ref('')
const busy1 = ref(false)
const err1 = ref('')
const strength = computed(() => passphraseCheck(newP.value, [session.user?.username ?? '']))
async function changeEnc() {
  err1.value = ''
  if (!rec.value) return
  if (!strength.value.ok) return (err1.value = strength.value.message)
  if (newP.value !== newP2.value) return (err1.value = '两次输入的新口令不一致')
  busy1.value = true
  try {
    const body = await rewrapWithPassphrase(uid(), rec.value, oldP.value, newP.value)
    await api.put('/me/keypair', { ...body, password: pw1.value })
    rec.value = await api.get<KeypairRecord>('/me/keypair')
    if (ring.unlocked) await session.unlock(newP.value)
    oldP.value = newP.value = newP2.value = pw1.value = ''
    msg.success('已修改，私钥已重新包裹')
  } catch (e) {
    err1.value = (e as Error).message === 'bad_passphrase' ? '当前加密口令不对' : errText(e)
  } finally {
    busy1.value = false
  }
}

// ---- 重新生成恢复码 ----
const showRec = ref(false)
const recP = ref('')
const recPw = ref('')
const recBusy = ref(false)
const recErr = ref('')
const words = ref<string[]>([])
const showWords = ref(false)
async function newRecovery() {
  recErr.value = ''
  if (!rec.value) return
  recBusy.value = true
  try {
    const w = newRecoveryWords()
    const body = await rewrapWithNewRecovery(uid(), rec.value, recP.value, w)
    await api.post('/me/recovery', { ...body, password: recPw.value })
    rec.value = await api.get<KeypairRecord>('/me/keypair')
    words.value = w
    showRec.value = false
    showWords.value = true
    recP.value = recPw.value = ''
  } catch (e) {
    recErr.value = (e as Error).message === 'bad_passphrase' ? '当前加密口令不对' : errText(e)
  } finally {
    recBusy.value = false
  }
}

// ---- 更换密钥对 ----
const showRot = ref(false)
const rotP = ref('')
const rotP2 = ref('')
const rotPw = ref('')
const rotConfirm = ref('')
const rotBusy = ref(false)
const rotErr = ref('')
const rotStrength = computed(() => passphraseCheck(rotP.value, [session.user?.username ?? '']))
async function rotate() {
  rotErr.value = ''
  if (rotConfirm.value !== '更换密钥对') return (rotErr.value = '请输入"更换密钥对"以确认')
  if (!rotStrength.value.ok) return (rotErr.value = rotStrength.value.message)
  if (rotP.value !== rotP2.value) return (rotErr.value = '两次输入的新口令不一致')
  rotBusy.value = true
  try {
    const w = newRecoveryWords()
    const up = await buildKeypairUpload(uid(), rotP.value, w, undefined, (rec.value?.key_no ?? 0) + 1)
    const r = await api.post<{ key_no: number }>('/me/keypair/rotate', { ...up, password: rotPw.value })
    ring.lock()
    await session.load()
    await session.unlock(rotP.value)
    rec.value = await api.get<KeypairRecord>('/me/keypair')
    words.value = w
    showRot.value = false
    showWords.value = true
    rotP.value = rotP2.value = rotPw.value = rotConfirm.value = ''
    msg.success(`已更换，现在使用第 ${r.key_no} 号密钥对`)
  } catch (e) {
    rotErr.value = errText(e)
  } finally {
    rotBusy.value = false
  }
}
</script>

<template>
  <MeFrame>
    <div v-if="!session.hasKeypair" class="card">
      <h3>还没有启用正文加密</h3>
      <p class="muted small">你选择了暂不启用加密：只能新建、使用不加密的世界。设置加密口令后，就能新建加密世界、被所有者授权读取加密正文。</p>
      <button class="btn pri" @click="router.push({ name: 'passphrase' })">设置加密口令</button>
    </div>
    <div v-else-if="loadErr" class="banner err" role="alert">{{ loadErr }}</div>
    <LoadingSkeleton v-else-if="!rec" />
    <template v-else>
      <div class="card">
        <div class="kv" style="align-items: center; grid-template-columns: 110px 1fr">
          <div>状态</div>
          <div>
            <span v-if="ring.unlocked" class="pill p-ok" data-testid="enc-state">已解锁</span><span v-else class="pill p-warn" data-testid="enc-state">未解锁</span>
            · 密钥对 ECDH P-256 + ECDSA P-256 · 第 {{ rec.key_no }} 号 · 私钥用加密口令保护
          </div>
          <div>安全码</div>
          <div><span class="fp" data-testid="fingerprint">{{ fp }}</span> <span class="small muted">给世界所有者核对用，换密钥对后会变</span></div>
          <div>修改加密口令</div>
          <div>
            <form class="row" @submit.prevent="changeEnc">
              <input v-model="oldP" type="password" class="input" placeholder="当前口令" autocomplete="off" data-testid="ek0">
              <input v-model="newP" type="password" class="input" placeholder="新口令（至少 12 位）" autocomplete="new-password" data-testid="ek1">
              <input v-model="newP2" type="password" class="input" placeholder="再输一次新口令" autocomplete="new-password" data-testid="ek2">
              <input v-model="pw1" type="password" class="input" placeholder="登录密码（再验证）" autocomplete="current-password" data-testid="ekpw">
              <button class="btn sm pri" :disabled="busy1 || !oldP || !newP || !pw1" data-testid="change-enc">{{ busy1 ? '处理中…' : '修改' }}</button>
            </form>
            <div class="small muted">只重新包裹私钥，不用重新加密正文。</div>
            <div class="err-text" role="alert">{{ err1 }}</div>
          </div>
          <div>恢复码</div>
          <div><button class="btn sm" data-testid="new-recovery" @click="((showRec = true), (recErr = ''))">重新生成恢复码</button> <span class="small muted">旧恢复码立即作废</span></div>
        </div>
      </div>

      <div class="card" style="margin-top: 12px; border-color: var(--err)">
        <h3 style="color: var(--err)">更换密钥对</h3>
        <p class="small">生成全新的密钥对（新的安全码）。<b>别人给你授权过的所有世界密钥会立即失效</b>：你要请每个世界的所有者核对新安全码后重新授权，在那之前这些世界的正文打不开。只有怀疑私钥泄露时才需要这样做；只是忘记口令请用恢复码。</p>
        <button class="btn sm" style="color: var(--err)" data-testid="rotate" @click="((showRot = true), (rotErr = ''))">更换密钥对…</button>
      </div>

      <div class="card" style="margin-top: 12px">
        <h3>关闭加密口令</h3>
        <p class="small muted">关闭后登录不用再解锁，只能使用不加密的世界。要求你在任何加密世界里都没有正文密钥：先在这些世界的「世界设置 → 加密」里关闭正文加密，或退出这些世界。以后可以随时重新设置。</p>
        <div class="row">
          <input v-model="offPw" class="input" type="password" placeholder="输入登录密码确认" style="width: 220px; max-width: 100%" autocomplete="current-password" />
          <button class="btn sm" :disabled="!offPw || offBusy" @click="disablePass">{{ offBusy ? '处理中…' : '关闭加密口令' }}</button>
        </div>
        <div v-if="offErr" class="err-text" style="margin-top: 6px">{{ offErr }}</div>
        <ul v-if="offWorlds.length" class="small" style="margin: 4px 0 0; padding-left: 18px">
          <li v-for="x in offWorlds" :key="x.id"><a href="#" @click.prevent="router.push({ name: 'settings-encryption', params: { world: x.id } })">{{ x.name }}</a></li>
        </ul>
      </div>
    </template>

    <UModal v-model:show="showRec" :mask-closable="!recBusy">
      <div>
        <form class="card" style="width: 420px" role="dialog" aria-label="重新生成恢复码" @submit.prevent="newRecovery">
          <h3>重新生成恢复码</h3>
          <p class="small muted">旧恢复码立即作废。需要先确认当前加密口令和登录密码。</p>
          <label class="field"><span>当前加密口令</span><input v-model="recP" class="input" style="width: 100%" type="password" data-testid="rec-pass"></label>
          <label class="field"><span>登录密码</span><input v-model="recPw" class="input" style="width: 100%" type="password" data-testid="rec-pw"></label>
          <div class="err-text" role="alert">{{ recErr }}</div>
          <div class="row" style="justify-content: flex-end">
            <button type="button" class="btn" :disabled="recBusy" @click="showRec = false">取消</button>
            <button class="btn pri" :disabled="recBusy || !recP || !recPw" data-testid="rec-ok">{{ recBusy ? '处理中…' : '生成' }}</button>
          </div>
        </form>
      </div>
    </UModal>

    <UModal v-model:show="showRot" :mask-closable="!rotBusy">
      <div>
        <form class="card" style="width: 460px" role="alertdialog" aria-label="更换密钥对" @submit.prevent="rotate">
          <h3 style="color: var(--err)">更换密钥对</h3>
          <p class="small">此操作不能撤销。新密钥对会配新的加密口令和新的恢复码。</p>
          <label class="field"><span>新加密口令（至少 12 位）</span><input v-model="rotP" class="input" style="width: 100%" type="password" autocomplete="new-password" data-testid="rot-p"></label>
          <label class="field"><span>再输一次</span><input v-model="rotP2" class="input" style="width: 100%" type="password" autocomplete="new-password" data-testid="rot-p2"></label>
          <label class="field"><span>登录密码</span><input v-model="rotPw" class="input" style="width: 100%" type="password" data-testid="rot-pw"></label>
          <label class="field"><span>输入"更换密钥对"确认</span><input v-model="rotConfirm" class="input" style="width: 100%" data-testid="rot-confirm"></label>
          <div class="err-text" role="alert">{{ rotErr }}</div>
          <div class="row" style="justify-content: flex-end">
            <button type="button" class="btn" :disabled="rotBusy" @click="showRot = false">取消</button>
            <button class="btn pri" style="background: var(--err); border-color: var(--err)" :disabled="rotBusy || !rotP || !rotPw" data-testid="rot-ok">{{ rotBusy ? '处理中…' : '更换' }}</button>
          </div>
        </form>
      </div>
    </UModal>

    <CodesModal v-model:show="showWords" title="新的恢复码" hint="抄在纸上，放在安全的地方。忘记加密口令时只有它能救你，关闭后不会再显示。" :codes="words" numbered :cols="4" />
  </MeFrame>
</template>

<style scoped>
.row > .input { width: auto; flex: 1 1 170px; max-width: 260px; }
</style>
