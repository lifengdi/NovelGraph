<script setup lang="ts">
// /invite/:token：登录后接受邀请（路由守卫保证走到这里时已登录）。成功后进入世界；第一次进入会弹"核对所有者安全码"。
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AuthLayout from '@/components/AuthLayout.vue'
import { api } from '@/api/client'

const route = useRoute()
const router = useRouter()
const err = ref('')
const busy = ref(true)

async function accept() {
  err.value = ''
  busy.value = true
  try {
    const r = await api.post<{ world_id: string }>(`/invite/${encodeURIComponent(String(route.params.token))}/accept`)
    await router.replace({ name: 'world-home', params: { world: r.world_id } })
  } catch (e) {
    err.value = (e as Error).message
    busy.value = false
  }
}
onMounted(accept)
</script>

<template>
  <AuthLayout>
    <h3>接受邀请</h3>
    <p v-if="busy" class="muted">正在加入世界…</p>
    <template v-else>
      <div class="err-text">{{ err }}</div>
      <button class="btn" style="width: 100%" @click="router.replace('/')">回到首页</button>
    </template>
  </AuthLayout>
</template>
