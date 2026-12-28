<script setup lang="ts">
withDefaults(defineProps<{ rows?: number }>(), { rows: 4 })
</script>

<template>
  <div aria-busy="true">
    <div v-for="i in rows" :key="i" class="skeleton" :style="{ height: '18px', width: i % 3 === 0 ? '60%' : '100%', margin: '10px 0' }" />
  </div>
</template>
