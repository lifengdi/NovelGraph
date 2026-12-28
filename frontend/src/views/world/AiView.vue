<script setup lang="ts">
// AI 助手：设定问答、正文检索、建议审核、批量任务。对照 demo app4.js（say / drawSugs）、app9.js（reviewModal / applyChange）。
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '@/api/client'
import { useWorldStore } from '@/stores/world'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import QaPanel from '@/components/ai/QaPanel.vue'
import BodySearchPanel from '@/components/ai/BodySearchPanel.vue'
import SuggestionsPanel from '@/components/ai/SuggestionsPanel.vue'
import BatchPanel from '@/components/ai/BatchPanel.vue'

const world = useWorldStore()
const route = useRoute()
const wid = computed(() => world.current?.id ?? '')
const TABS = [['qa', '设定问答'], ['search', '正文检索'], ['sug', '建议审核'], ['batch', '批量任务']] as const
const tab = ref<(typeof TABS)[number][0]>(route.query.task ? 'sug' : 'qa')
const settings = ref<Record<string, any> | null>(null)
const pending = ref<number | null>(null)

async function load() {
  if (!wid.value) return
  settings.value = null
  settings.value = await api.get<Record<string, any>>(`/worlds/${wid.value}/settings`).catch(() => ({}))
  const d = await api.get<{ pending_suggestions: number }>(`/worlds/${wid.value}/dashboard`, { quiet: true }).catch(() => null)
  pending.value = d?.pending_suggestions ?? null
}
onMounted(load)
watch(wid, load)
const threshold = computed(() => Number(settings.value?.sync?.threshold ?? 0.8))
</script>

<template>
  <div>
    <div class="row" style="margin-bottom: 8px">
      <h2 style="margin: 0">AI 助手</h2>
      <span class="muted small">本地 AI 只在你自己的设备上运行 · 问题、回答、摘要在浏览器加密后才离开本机</span>
      <router-link class="small" style="margin-left: auto" :to="{ name: 'ai-settings', params: { world: route.params.world as string } }">⚙ 设置</router-link>
    </div>
    <div class="tabs">
      <button v-for="[k, n] in TABS" :key="k" :class="{ on: tab === k }" @click="tab = k">{{ n }}<span v-if="k === 'sug' && pending" class="badge" style="margin-left: 6px">{{ pending }}</span></button>
    </div>
    <LoadingSkeleton v-if="!settings" />
    <template v-else>
      <QaPanel v-if="tab === 'qa'" :world-id="wid" :settings="settings" />
      <BodySearchPanel v-else-if="tab === 'search'" :world-id="wid" />
      <SuggestionsPanel v-else-if="tab === 'sug'" :world-id="wid" :threshold="threshold" @changed="pending = $event" />
      <BatchPanel v-else :world-id="wid" />
    </template>
  </div>
</template>
