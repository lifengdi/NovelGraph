<script setup lang="ts">
// 个人设置公共外框：标题 + 6 个页签（每个页签一个路由，对应演示页 tabBar）。
import { useRoute } from 'vue-router'

const route = useRoute()
const tabs = [
  ['me-profile', '资料'],
  ['me-prefs', '偏好'],
  ['me-security', '安全'],
  ['me-encryption', '加密'],
  ['me-notifications', '通知'],
  ['me-account', '账号'],
] as const
</script>

<template>
  <div>
    <h2>个人设置</h2>
    <nav class="tabs" aria-label="个人设置">
      <router-link v-for="[name, label] in tabs" :key="name" :to="{ name }" custom v-slot="{ navigate }">
        <button type="button" :class="{ on: route.name === name }" @click="navigate">{{ label }}</button>
      </router-link>
    </nav>
    <slot />
  </div>
</template>
