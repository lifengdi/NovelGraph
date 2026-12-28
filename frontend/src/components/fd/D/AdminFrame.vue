<script setup lang="ts">
// 系统管理公共外框：标题 + 页签（每个页签一个路由）+ 非管理员 403。
import { useRoute } from 'vue-router'
import { useSessionStore } from '@/stores/session'

const route = useRoute()
const session = useSessionStore()
const tabs = [
  ['admin-settings', '系统设置'],
  ['admin-users', '用户管理'],
  ['admin-audit', '审计日志'],
  ['admin-backups', '备份'],
  ['admin-info', '系统信息'],
] as const
</script>

<template>
  <div v-if="!session.user?.is_admin" class="card">403：只有管理员能访问。</div>
  <div v-else>
    <h2>系统管理</h2>
    <nav class="tabs" aria-label="系统管理">
      <router-link v-for="[name, label] in tabs" :key="name" :to="{ name }" custom v-slot="{ navigate }">
        <button type="button" :class="{ on: route.name === name }" @click="navigate">{{ label }}</button>
      </router-link>
    </nav>
    <slot />
  </div>
</template>
