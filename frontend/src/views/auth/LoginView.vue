<script setup lang="ts">
import { ref } from 'vue'
import { useRoute, useRouter, RouterLink } from 'vue-router'
import AuthLayout from '@/components/AuthLayout.vue'
import { useSessionStore } from '@/stores/session'

const session = useSessionStore()
const route = useRoute()
const router = useRouter()
const step = ref<'password' | 'totp'>(session.stage === 'password' ? 'totp' : 'password')
const username = ref(localStorage.getItem('ng_last_user') ?? '')
const password = ref('')
const remember = ref(false)
const code = ref('')
const err = ref('')
const busy = ref(false)

const next = () => router.replace(String(route.query.redirect || '/'))

async function login() {
  err.value = ''
  busy.value = true
  try {
    const stage = await session.login(username.value.trim(), password.value, remember.value)
    localStorage.setItem('ng_last_user', username.value.trim())
    if (stage === 'password') step.value = 'totp'
    else await next()
  } catch (e) {
    err.value = (e as Error).message
  } finally {
    busy.value = false
  }
}
async function totp() {
  err.value = ''
  busy.value = true
  try {
    await session.verifyTotp(code.value.trim())
    await next()
  } catch (e) {
    err.value = (e as Error).message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <AuthLayout>
    <form v-if="step === 'password'" @submit.prevent="login">
      <h3>登录</h3>
      <label class="field"><span>用户名</span><input v-model="username" class="input" autocomplete="username" autofocus /></label>
      <label class="field"><span>登录密码</span><input v-model="password" class="input" type="password" autocomplete="current-password" /></label>
      <label class="small"><input v-model="remember" type="checkbox" /> 本设备记住 7 天（有被 XSS 利用的风险，默认关）</label>
      <div class="err-text">{{ err }}</div>
      <button class="btn pri" style="width: 100%" type="submit" :disabled="busy">登录</button>
      <div class="row small" style="margin-top: 10px; justify-content: space-between">
        <RouterLink to="/forgot">忘记登录密码？</RouterLink>
        <span class="muted">没有账号？请向世界所有者要邀请链接</span>
      </div>
    </form>
    <form v-else @submit.prevent="totp">
      <h3>两步验证</h3>
      <p class="small muted">打开验证器 App，输入 6 位验证码。也可以输入一个备用码。</p>
      <label class="field"><span>6 位验证码或备用码</span><input v-model="code" class="input" autocomplete="one-time-code" autofocus /></label>
      <div class="err-text">{{ err }}</div>
      <button class="btn pri" style="width: 100%" type="submit" :disabled="busy">验证</button>
    </form>
  </AuthLayout>
</template>
