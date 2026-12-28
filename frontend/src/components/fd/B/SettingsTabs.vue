<script setup lang="ts">
// 世界设置的页签条（对应演示页 tabBar）：每个页签是一个路由。
import { useRoute } from 'vue-router'

const route = useRoute()
const tabs = [
  ['settings-basic', '基本信息'],
  ['settings-members', '成员与邀请'],
  ['settings-encryption', '加密'],
  ['settings-schemas', '设定类型'],
  ['settings-relation-types', '关系类型'],
  ['settings-rules', '一致性规则'],
  ['settings-sync', 'AI 与同步'],
  ['settings-danger', '危险操作'],
] as const
</script>

<template>
  <nav class="tabs" aria-label="世界设置">
    <router-link v-for="[name, label] in tabs" :key="name" :to="{ name, params: route.params }" custom v-slot="{ navigate }">
      <button type="button" :class="{ on: route.name === name }" @click="navigate">{{ label }}</button>
    </router-link>
  </nav>
</template>
