<script setup lang="ts">
import UModal from '@/components/ui/UModal.vue'
import { computed } from 'vue'
import { useUiStore } from '@/stores/ui'

const ui = useUiStore()
const show = computed(() => !!ui.conflict)
</script>

<template>
  <UModal :show="show" :mask-closable="false" @close="ui.answerConflict('cancel')">
    <div class="card" style="width: min(440px, 100%)" role="alertdialog" aria-label="数据已被修改">
      <h3>数据已被修改</h3>
      <p class="muted">你正在编辑的内容在别处已被更新。可以刷新为最新版本（丢弃本地改动），或打开对比后再决定怎么合并。</p>
      <div class="row" style="justify-content: flex-end">
        <button class="btn" @click="ui.answerConflict('cancel')">稍后处理</button>
        <button class="btn" @click="ui.answerConflict('compare')">对比</button>
        <button class="btn pri" @click="ui.answerConflict('reload')">刷新</button>
      </div>
    </div>
  </UModal>
</template>
