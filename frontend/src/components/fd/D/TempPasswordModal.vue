<script setup lang="ts">
import { NModal } from 'naive-ui'

const show = defineModel<boolean>('show', { required: true })
defineProps<{ username: string; password: string; created?: boolean }>()
</script>

<template>
  <NModal v-model:show="show" :mask-closable="false">
    <div class="card" style="width: 440px" role="dialog" aria-label="临时密码">
      <h2>{{ username }} 的临时密码</h2>
      <p>{{ created ? '账号已创建。' : '' }}把它发给 {{ username }}，并提醒对方登录后到“个人设置 · 安全”修改。只显示这一次，关闭后无法再查看。</p>
      <pre style="font-size: 18px; user-select: all" data-testid="temp-pw">{{ password }}</pre>
      <button class="btn pri" @click="show = false">好</button>
    </div>
  </NModal>
</template>
