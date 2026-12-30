<script setup lang="ts">
import { ref } from 'vue'
import { useRoute, useRouter, RouterLink } from 'vue-router'
import AuthLayout from '@/components/AuthLayout.vue'
import { useSessionStore } from '@/stores/session'
import { useKeyringStore } from '@/stores/keyring'

const session = useSessionStore()
const ring = useKeyringStore()
const route = useRoute()
const router = useRouter()
const pass = ref('')
const err = ref('')
const busy = ref(false)
const target = () => String(route.query.redirect || '/')
// 没设过加密口令就没有可解锁的内容：直接去「个人设置 → 加密」
if (!session.hasKeypair) void router.replace({ name: 'me-encryption' })

async function unlock() {
  err.value = ''
  busy.value = true
  try {
    await session.unlock(pass.value)
    await router.replace(target())
  } catch (e) {
    err.value = (e as Error).message === 'bad_passphrase' ? '加密口令不对' : (e as Error).message
  } finally {
    busy.value = false
  }
}
function skip() {
  ring.skipped = true
  void router.replace(target())
}
async function logout() {
  await session.logout()
  await router.replace('/login')
}
</script>

<template>
  <AuthLayout>
    <form @submit.prevent="unlock">
      <h3>解锁正文</h3>
      <p class="small muted">输入加密口令，在本机浏览器里解出密钥。口令不会发给服务器。</p>
      <label class="field"><span>加密口令</span><input v-model="pass" class="input" type="password" autocomplete="current-password" autofocus /></label>
      <div class="err-text">{{ err }}</div>
      <button class="btn pri" style="width: 100%" type="submit" :disabled="busy">{{ busy ? '正在解密…' : '解锁' }}</button>
      <div class="row small" style="margin-top: 10px; justify-content: space-between">
        <RouterLink :to="{ path: '/recover', query: route.query }">忘记加密口令？用恢复码</RouterLink>
        <a href="#" @click.prevent="skip">先不解锁</a>
      </div>
      <div class="small" style="margin-top: 8px"><a href="#" @click.prevent="logout">退出登录</a></div>
    </form>
  </AuthLayout>
</template>
