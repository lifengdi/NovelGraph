<script setup lang="ts">
// 二维码：自带的小编码器生成 SVG（src/utils/qr.ts）。内容太长时显示提示，由调用方另外展示密钥。
import { computed } from 'vue'
import { qrSvg } from '@/utils/qr'

const props = withDefaults(defineProps<{ text: string; size?: number }>(), { size: 168 })
const svg = computed(() => {
  try {
    const s = qrSvg(props.text, 1)
    return s.replace(/width="\d+" height="\d+"/, `width="${props.size}" height="${props.size}"`)
  } catch {
    return ''
  }
})
</script>

<template>
  <!-- eslint-disable-next-line vue/no-v-html：svg 由本地编码器生成，只含数字坐标 -->
  <div v-if="svg" class="qr" :style="{ width: size + 'px', height: size + 'px' }" v-html="svg" />
  <div v-else class="qr small muted" :style="{ width: size + 'px', height: size + 'px' }">内容太长，无法生成二维码，请手动输入密钥</div>
</template>

<style scoped>
.qr { border: 1px solid var(--line); border-radius: 6px; overflow: hidden; background: #fff; display: flex; align-items: center; justify-content: center; }
</style>
