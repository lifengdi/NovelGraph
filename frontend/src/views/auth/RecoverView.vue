<script setup lang="ts">
// 恢复码重设加密口令：GET /me/keypair + GET /me/recovery → 恢复码解出私钥 → 新口令与新恢复码重新包裹 → POST /me/recovery
import { computed, ref } from 'vue'
import { useRoute, useRouter, RouterLink } from 'vue-router'
import AuthLayout from '@/components/AuthLayout.vue'
import { api } from '@/api/client'
import { keysFromPlain, newRecoveryWords, normalizeRecovery, openWithRecovery, recoveryValid, rewrapAfterRecovery, type KeypairRecord, type RecoveryRecord, type UnlockedKeys } from '@/crypto'
import { passphraseCheck } from '@/utils/passphrase'
import { useSessionStore } from '@/stores/session'
import { useKeyringStore } from '@/stores/keyring'

const session = useSessionStore()
const ring = useKeyringStore()
const route = useRoute()
const router = useRouter()
const step = ref<'input' | 'newcode'>('input')
const words = ref('')
const pass = ref('')
const pass2 = ref('')
const loginPw = ref('')
const err = ref('')
const busy = ref(false)
const newWords = ref<string[]>([])
const saved = ref(false)
let pending: { keys: UnlockedKeys; rec: KeypairRecord } | null = null
const strength = computed(() => passphraseCheck(pass.value, [session.user?.username ?? '']))

async function submit() {
  err.value = ''
  if (!recoveryValid(words.value)) return (err.value = '恢复码应是 12 个英文单词（BIP39），请检查拼写')
  if (!strength.value.ok) return (err.value = strength.value.message)
  if (pass.value !== pass2.value) return (err.value = '两次口令不一样')
  if (!loginPw.value) return (err.value = '请输入登录密码（后端要求再验证一次）')
  if (!session.user) return (err.value = '会话已失效，请重新登录')
  busy.value = true
  try {
    const [kp, rc] = await Promise.all([api.get<KeypairRecord>('/me/keypair'), api.get<RecoveryRecord>('/me/recovery')])
    const plain = await openWithRecovery(session.user.id, rc, normalizeRecovery(words.value))
    const nw = newRecoveryWords()
    const up = await rewrapAfterRecovery(session.user.id, rc.key_no, plain, pass.value, nw)
    await api.post('/me/recovery', { ...up, password: loginPw.value })
    pending = { keys: await keysFromPlain(plain, kp), rec: { ...kp, ...up, key_no: kp.key_no } as KeypairRecord }
    plain.fill(0)
    newWords.value = nw
    step.value = 'newcode'
  } catch (e) {
    const m = (e as Error).message
    err.value = m === 'bad_recovery' ? '恢复码不对' : m
  } finally {
    busy.value = false
  }
}
async function finish() {
  if (!saved.value) return (err.value = '请先确认已抄写新的恢复码')
  if (pending) await ring.setKeys(pending.keys, pending.rec)
  await router.replace(String(route.query.redirect || '/'))
}
</script>

<template>
  <AuthLayout>
    <form v-if="step === 'input'" @submit.prevent="submit">
      <h3>用恢复码重设加密口令</h3>
      <p class="small muted">输入 12 个词，用空格分开。成功后设置新口令，并生成新的恢复码，旧的作废。正文不用重新加密。</p>
      <label class="field"><span>恢复码（12 个词）</span><textarea v-model="words" class="input" style="min-height: 70px" autocomplete="off" /></label>
      <label class="field"><span>新的加密口令（至少 12 位）</span><input v-model="pass" class="input" type="password" autocomplete="new-password" /></label>
      <label class="field"><span>再输一次</span><input v-model="pass2" class="input" type="password" autocomplete="new-password" /></label>
      <label class="field"><span>登录密码（再验证一次）</span><input v-model="loginPw" class="input" type="password" autocomplete="current-password" /></label>
      <div class="err-text">{{ err }}</div>
      <button class="btn pri" style="width: 100%" type="submit" :disabled="busy">{{ busy ? '正在处理（约几秒）…' : '重设' }}</button>
      <RouterLink class="btn" style="width: 100%; margin-top: 6px; display: block; text-align: center; text-decoration: none" :to="{ path: '/unlock', query: route.query }">返回</RouterLink>
    </form>
    <div v-else>
      <h3>新的恢复码</h3>
      <p class="small muted">加密口令已重设，旧恢复码作废。请抄下新的恢复码。</p>
      <div class="words"><div v-for="(w, i) in newWords" :key="i" class="tag">{{ i + 1 }}. {{ w }}</div></div>
      <label class="small"><input v-model="saved" type="checkbox" /> 我已抄写并妥善保存</label>
      <div class="err-text">{{ err }}</div>
      <button class="btn pri" style="width: 100%" @click="finish">完成</button>
    </div>
  </AuthLayout>
</template>
