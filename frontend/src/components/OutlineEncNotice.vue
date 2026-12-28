<script setup lang="ts">
// 世界开启了 settings.encrypt_outline 时的提示。一期不支持大纲加密，章纲、钩子、隐藏设定仍按 C 级（明文）存放。
import { computed } from 'vue'
import { useWorldStore } from '@/stores/world'

const world = useWorldStore()
const on = computed(() => !!(world.current?.settings as { encrypt_outline?: boolean } | undefined)?.encrypt_outline)
</script>

<template>
  <div v-if="on" class="banner warn" role="status" data-testid="outline-enc-notice">此世界开启了大纲加密：一期暂不支持，字段仍为 C 级（章纲、钩子、隐藏设定以明文存放）。</div>
</template>
