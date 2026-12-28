<script setup lang="ts">
// 设置页公共外框：标题 + 页签 + 只读提示。
import { useWorldStore } from '@/stores/world'
import { useCan } from '@/composables/useCan'
import SettingsTabs from './SettingsTabs.vue'

defineProps<{ ownerOnly?: boolean }>()
const world = useWorldStore()
const { owner: isOwner } = useCan()
</script>

<template>
  <div>
    <h2>世界设置 · {{ world.current?.name }}</h2>
    <SettingsTabs />
    <div v-if="ownerOnly && !isOwner" class="banner">你不是这个世界的所有者，这一页只能查看。</div>
    <slot />
  </div>
</template>
