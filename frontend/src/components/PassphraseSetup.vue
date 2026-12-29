<script setup lang="ts">
// 设置加密口令（步骤 2）→ 显示 12 词恢复码并回填 3 个词（步骤 3）→ 上传密钥对。首次初始化与"首次登录没有密钥对"共用。
import { computed, ref } from 'vue'
import { api } from '@/api/client'
import { buildKeypairUpload, newRecoveryWords } from '@/crypto'
import { passphraseCheck } from '@/utils/passphrase'
import { useSessionStore } from '@/stores/session'

const emit = defineEmits<{ done: [] }>()
const session = useSessionStore()
const step = ref<'pass' | 'code'>('pass')
const pass = ref('')
const pass2 = ref('')
const err = ref('')
const busy = ref(false)
const words = ref<string[]>([])
const ask = ref<number[]>([])
const answers = ref<string[]>(['', '', ''])
const saved = ref(false)
async function skipEnc() {
  busy.value = true
  err.value = ''
  try {
    await session.optOutEncryption()
    emit('done')
  } catch (e) {
    err.value = e instanceof Error ? e.message : '保存失败'
  } finally {
    busy.value = false
  }
}

const strength = computed(() => passphraseCheck(pass.value, [session.user?.username ?? '']))
const labels = ['很弱', '弱', '一般', '好', '很好']

function next() {
  err.value = ''
  if (!strength.value.ok) return (err.value = strength.value.message)
  if (pass.value !== pass2.value) return (err.value = '两次口令不一样')
  words.value = newRecoveryWords()
  const idx = new Set<number>()
  while (idx.size < 3) idx.add(crypto.getRandomValues(new Uint32Array(1))[0] % 12)
  ask.value = [...idx].sort((a, b) => a - b)
  answers.value = ['', '', '']
  saved.value = false
  step.value = 'code'
}

async function finish() {
  err.value = ''
  if (ask.value.some((i, k) => answers.value[k].trim().toLowerCase() !== words.value[i])) return (err.value = '恢复码没对上，再看一眼')
  if (!saved.value) return (err.value = '请先确认已抄写恢复码')
  if (!session.user) return (err.value = '会话已失效，请重新登录')
  busy.value = true
  try {
    const up = await buildKeypairUpload(session.user.id, pass.value, words.value)
    await api.post('/me/keypair', up)
    await session.load()
    await session.unlock(pass.value)
    emit('done')
  } catch (e) {
    err.value = (e as Error).message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <form v-if="step === 'pass'" @submit.prevent="next">
    <h3>设置加密口令</h3>
    <p class="small muted">正文在浏览器里加密，云端只存密文。加密口令和登录密码是<b>两回事</b>：重置登录密码不影响正文；忘了加密口令只能用恢复码。</p>
    <label class="field"><span>加密口令（至少 12 位）</span><input v-model="pass" class="input" type="password" autocomplete="new-password" autofocus /></label>
    <div v-if="pass" class="small" :style="{ color: strength.ok ? 'var(--ok)' : 'var(--warn)', marginTop: '-6px', marginBottom: '8px' }">强度：{{ labels[strength.score] }}</div>
    <label class="field"><span>再输一次</span><input v-model="pass2" class="input" type="password" autocomplete="new-password" /></label>
    <div class="err-text">{{ err }}</div>
    <button class="btn pri" style="width: 100%" type="submit">下一步</button>
    <div class="skip-enc">
      <button class="linkbtn" type="button" :disabled="busy" @click="skipEnc">暂不启用加密</button>
      <div class="small muted">正文以明文存在云端，靠账号权限保护，云端也能检索正文。以后可在「个人设置 → 加密」里再开启。</div>
    </div>
  </form>

  <form v-else @submit.prevent="finish">
    <h3>保存恢复码</h3>
    <p class="small muted">忘了加密口令时，只有它能找回正文。抄在纸上，放在安全的地方。</p>
    <div class="words"><div v-for="(w, i) in words" :key="i" class="tag">{{ i + 1 }}. {{ w }}</div></div>
    <label class="small"><input v-model="saved" type="checkbox" /> 我已抄写并妥善保存</label>
    <p class="small">确认一下：第 {{ ask.map((i) => i + 1).join('、') }} 个词是？</p>
    <div class="row"><input v-for="(_, k) in ask" :key="k" v-model="answers[k]" class="input" style="width: 30%" :placeholder="`第 ${ask[k] + 1} 个`" autocomplete="off" /></div>
    <div class="err-text">{{ err }}</div>
    <button class="btn pri" style="width: 100%" type="submit" :disabled="busy">{{ busy ? '正在加密密钥（约几秒）…' : '完成' }}</button>
    <button class="btn" style="width: 100%; margin-top: 6px" type="button" :disabled="busy" @click="step = 'pass'">返回</button>
  </form>
</template>

<style scoped>
.skip-enc { margin-top: 14px; padding-top: 12px; border-top: 1px dashed var(--line); text-align: center; }
.skip-enc .small { margin-top: 4px; line-height: 1.5; }
</style>
