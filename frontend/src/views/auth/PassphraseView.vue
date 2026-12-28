<script setup lang="ts">
// 已登录但还没有密钥对（例如新成员、管理员新建的用户）：引导设置加密口令。
import { useRoute, useRouter } from 'vue-router'
import AuthLayout from '@/components/AuthLayout.vue'
import PassphraseSetup from '@/components/PassphraseSetup.vue'

const route = useRoute()
const router = useRouter()
const done = () => router.replace(String(route.query.redirect || '/'))
</script>

<template>
  <AuthLayout>
    <PassphraseSetup @done="done" />
  </AuthLayout>
</template>
