<script setup lang="ts">
import { RouterView, useRouter } from 'vue-router'
import { useMessage } from 'naive-ui'
import { hooks } from '@/api/client'
import { useUiStore } from '@/stores/ui'
import { useSessionStore } from '@/stores/session'
import { useKeyringStore } from '@/stores/keyring'
import ConflictDialog from '@/components/ConflictDialog.vue'

const router = useRouter()
const ui = useUiStore()
const session = useSessionStore()
const ring = useKeyringStore()
const message = useMessage()

hooks.onUnauthenticated = () => {
  // 会话过期：清掉内存里的密钥，回登录页并带上当前位置
  ring.lock()
  session.authenticated = false
  const cur = router.currentRoute.value
  if (cur.name !== 'login') void router.replace({ name: 'login', query: { redirect: cur.fullPath } })
}
hooks.onMfaRequired = () => {
  session.stage = 'password'
  void router.replace({ name: 'login' })
}
hooks.onConflict = (current) => ui.askConflict(current)
hooks.onNotice = (type, msg) => message[type](msg)
</script>

<template>
  <RouterView />
  <ConflictDialog />
</template>
