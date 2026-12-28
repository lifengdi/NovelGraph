<script setup lang="ts">
defineProps<{ title?: string; hint?: string; icon?: string }>()
</script>

<template>
  <div class="placeholder">
    <div style="font-size: 32px">{{ icon ?? '📭' }}</div>
    <div>{{ title ?? '这里还没有内容' }}</div>
    <div v-if="hint" class="small">{{ hint }}</div>
    <div style="margin-top: 10px"><slot /></div>
  </div>
</template>
