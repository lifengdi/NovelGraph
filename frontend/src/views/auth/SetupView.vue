<script setup lang="ts">
// /setup：首次初始化。步骤 1 创建管理员（POST /setup，需要一次性令牌）；步骤 2、3 设置加密口令与恢复码。
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AuthLayout from '@/components/AuthLayout.vue'
import PassphraseSetup from '@/components/PassphraseSetup.vue'
import { useSessionStore } from '@/stores/session'

const session = useSessionStore()
const route = useRoute()
const router = useRouter()
const step = ref<1 | 2>(1)
const token = ref(String(route.query.token ?? ''))
const username = ref('admin')
const pw = ref('')
const pw2 = ref('')
const err = ref('')
const busy = ref(false)

onMounted(() => {
  // 已初始化但还没有密钥对（中途刷新）：直接进步骤 2
  if (session.initialized && session.authenticated && !session.hasKeypair) step.value = 2
})

async function create() {
  err.value = ''
  if (!token.value.trim()) return (err.value = '请填初始化令牌（见后端启动日志或 data/setup-token）')
  if (username.value.trim().length < 2) return (err.value = '用户名至少 2 个字符')
  if (pw.value.length < 10) return (err.value = '登录密码至少 10 位')
  if (pw.value !== pw2.value) return (err.value = '两次密码不一样')
  busy.value = true
  try {
    await session.setup(token.value.trim(), username.value.trim(), pw.value)
    step.value = 2
  } catch (e) {
    err.value = (e as Error).message
  } finally {
    busy.value = false
  }
}
const done = () => router.replace('/')
</script>

<template>
  <AuthLayout>
    <form v-if="step === 1" @submit.prevent="create">
      <h3>首次初始化</h3>
      <p class="small muted">系统里还没有用户。先创建管理员账号。这个页面初始化完成后会永久关闭。</p>
      <label class="field"><span>初始化令牌</span><input v-model="token" class="input" autocomplete="off" /></label>
      <label class="field"><span>管理员用户名</span><input v-model="username" class="input" autocomplete="username" /></label>
      <label class="field"><span>登录密码（至少 10 位）</span><input v-model="pw" class="input" type="password" autocomplete="new-password" /></label>
      <label class="field"><span>再输一次</span><input v-model="pw2" class="input" type="password" autocomplete="new-password" /></label>
      <div class="err-text">{{ err }}</div>
      <button class="btn pri" style="width: 100%" type="submit" :disabled="busy">下一步</button>
    </form>
    <PassphraseSetup v-else @done="done" />
  </AuthLayout>
</template>
