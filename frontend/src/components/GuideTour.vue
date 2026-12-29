<script setup lang="ts">
import UModal from '@/components/ui/UModal.vue'
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import { useUiStore } from '@/stores/ui'
import { useWorldStore } from '@/stores/world'

const ui = useUiStore()
const world = useWorldStore()
const router = useRouter()

const STEPS: { title: string; body: string; page: string }[] = [
  { title: '建一本书', body: '顶部"＋ 新建 → 书"。一个世界可以有好几本书。', page: 'world-home' },
  { title: '建人物和地点', body: '设定库里"＋ 新建当前类型"。字段来自设定类型，可以在世界设置里改。', page: 'entities' },
  { title: '写第一章', body: '章节编辑页写正文，用 @ 提及设定。⌘/Ctrl+S 保存，AI 会同步人物状态和关系。', page: 'chapters' },
  { title: '看关系图', body: '拖动章节滑块，看关系怎么变；双击节点换中心。', page: 'graph' },
  { title: '设置 AI', body: '在 AI 设置里选模型、选"自动保存"还是"人工审核"。', page: 'ai-settings' },
]
const step = computed(() => (ui.guideStep == null ? null : STEPS[ui.guideStep]))

function go(i: number) {
  if (i >= STEPS.length) return finish()
  ui.guideStep = i
  if (world.current) void router.push({ name: STEPS[i].page, params: { world: world.current.id } })
}
function finish() {
  if (world.current) ui.markGuided(world.current.id)
  ui.guideStep = null
}
</script>

<template>
  <UModal :show="step !== null" :mask-closable="false" @close="finish">
    <div class="card" style="width: 420px" role="dialog" aria-label="新手引导">
      <template v-if="step">
      <div class="small muted">新手引导 {{ (ui.guideStep ?? 0) + 1 }} / {{ STEPS.length }}</div>
      <h2>{{ step.title }}</h2>
      <p>{{ step.body }}</p>
      <div class="row">
        <button class="btn pri" @click="go((ui.guideStep ?? 0) + 1)">{{ (ui.guideStep ?? 0) + 1 < STEPS.length ? '下一步' : '完成' }}</button>
        <button class="btn" @click="finish">跳过</button>
      </div>
      </template>
    </div>
  </UModal>
</template>
