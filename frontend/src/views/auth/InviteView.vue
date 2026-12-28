<script setup lang="ts">
// /invite/:token：已登录则自动接受邀请；未登录可以"注册新账号"（POST /auth/register）或"已有账号，去登录"（登录后回到本页）。
// 注册后还没有密钥对：先设置加密口令（复用 PassphraseSetup），再接受邀请进入世界。
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter, RouterLink } from 'vue-router'
import AuthLayout from '@/components/AuthLayout.vue'
import PassphraseSetup from '@/components/PassphraseSetup.vue'
import { api } from '@/api/client'
import { useSessionStore } from '@/stores/session'

const route = useRoute()
const router = useRouter()
const session = useSessionStore()
const token = computed(() => String(route.params.token))
const step = ref<'anon' | 'passphrase' | 'accept'>('accept')
const err = ref('')
const busy = ref(false)
const username = ref('')
const pw = ref('')
const pw2 = ref('')

async function accept() {
  if (joinedWorld) return void router.replace({ name: 'world-home', params: { world: joinedWorld } })
  err.value = ''
  busy.value = true
  step.value = 'accept'
  try {
    const r = await api.post<{ world_id: string }>(`/invite/${encodeURIComponent(token.value)}/accept`)
    await router.replace({ name: 'world-home', params: { world: r.world_id } })
  } catch (e) {
    err.value = (e as Error).message
    busy.value = false
  }
}

let joinedWorld: string | null = null // 注册接口在同一流程里已接受邀请（令牌已用掉），不能再 accept 一次

async function register() {
  err.value = ''
  const u = username.value.trim()
  if (u.length < 2) return (err.value = '用户名至少 2 个字符（字母、数字、中文、_ . -）')
  if (!/^[A-Za-z0-9_.\-\u4e00-\u9fff]+$/.test(u)) return (err.value = '用户名只能用字母、数字、中文、_ . -')
  if (pw.value.length < 10) return (err.value = '登录密码至少 10 位')
  if (pw.value !== pw2.value) return (err.value = '两次密码不一样')
  busy.value = true
  try {
    const r = await api.post<{ world_id: string | null }>('/auth/register', { invite_token: token.value, username: u, password: pw.value }, { noAuthRedirect: true })
    joinedWorld = r?.world_id ?? null
    await session.load()
    pw.value = pw2.value = ''
    busy.value = false
    step.value = 'passphrase'
  } catch (e) {
    err.value = (e as Error).message
    busy.value = false
  }
}

onMounted(() => {
  if (session.authenticated && session.stage === 'full') void accept()
  else step.value = 'anon'
})
</script>

<template>
  <AuthLayout>
    <form v-if="step === 'anon'" @submit.prevent="register">
      <h3>你被邀请加入一个世界</h3>
      <p class="small muted">创建一个账号即可接受邀请。注册后会先设置<b>加密口令</b>（正文在浏览器里加密，云端只存密文），再进入世界。</p>
      <label class="field"><span>用户名</span><input v-model="username" class="input" autocomplete="username" autofocus /></label>
      <label class="field"><span>登录密码（至少 10 位）</span><input v-model="pw" class="input" type="password" autocomplete="new-password" /></label>
      <label class="field"><span>再输一次</span><input v-model="pw2" class="input" type="password" autocomplete="new-password" /></label>
      <div class="err-text">{{ err }}</div>
      <button class="btn pri" style="width: 100%" type="submit" :disabled="busy">{{ busy ? '正在注册…' : '注册新账号' }}</button>
      <div class="small" style="margin-top: 10px; text-align: center">
        已有账号？<RouterLink :to="{ name: 'login', query: { redirect: route.fullPath } }">去登录</RouterLink>，登录后回到这里接受邀请
      </div>
    </form>
    <template v-else-if="step === 'passphrase'">
      <div class="small muted" style="margin-bottom: 8px">账号已创建 · 下一步设置加密口令，完成后自动加入世界</div>
      <PassphraseSetup @done="accept" />
    </template>
    <template v-else>
      <h3>接受邀请</h3>
      <p v-if="busy" class="muted">正在加入世界…</p>
      <template v-else>
        <div class="err-text">{{ err }}</div>
        <button class="btn" style="width: 100%" @click="router.replace('/')">回到首页</button>
      </template>
    </template>
  </AuthLayout>
</template>
