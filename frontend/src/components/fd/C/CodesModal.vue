<script setup lang="ts">
// 只显示一次的备用码 / 恢复码：网格 + 复制 + "我已保存"。
import { NModal, useMessage } from 'naive-ui'

const show = defineModel<boolean>('show', { required: true })
const props = defineProps<{ title: string; hint: string; codes: string[]; numbered?: boolean; cols?: number }>()
const msg = useMessage()

async function copy() {
  try {
    await navigator.clipboard.writeText(props.codes.join(props.numbered ? ' ' : '\n'))
    msg.success('已复制')
  } catch {
    msg.warning('浏览器不允许复制，请手动抄写')
  }
}
</script>

<template>
  <NModal v-model:show="show" :mask-closable="false" :close-on-esc="false">
    <div class="card" style="width: 520px" role="dialog" :aria-label="title">
      <h3>{{ title }}</h3>
      <p class="small">{{ hint }}</p>
      <div class="codes mono" :style="{ gridTemplateColumns: `repeat(${cols ?? 2}, 1fr)` }">
        <div v-for="(c, i) in codes" :key="i" class="tag">{{ numbered ? `${i + 1}. ` : '' }}{{ c }}</div>
      </div>
      <div class="row" style="justify-content: flex-end; margin-top: 12px">
        <button class="btn" @click="copy">复制</button>
        <button class="btn pri" @click="show = false">我已保存</button>
      </div>
    </div>
  </NModal>
</template>

<style scoped>
.codes { display: grid; gap: 6px; }
.codes .tag { text-align: center; padding: 3px 6px; margin: 0; }
</style>
