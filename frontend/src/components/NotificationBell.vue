<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { NTooltip } from 'naive-ui'
import UIcon from './ui/UIcon.vue'
import { useNotificationStore } from '@/stores/notifications'
import type { Notice } from '@/api/types'

const store = useNotificationStore()
const router = useRouter()
const open = ref(false)
const root = ref<HTMLElement>()

onMounted(() => {
  store.start()
  document.addEventListener('click', away)
})
onBeforeUnmount(() => {
  store.stop()
  document.removeEventListener('click', away)
})
function away(e: MouseEvent) {
  if (root.value && !root.value.contains(e.target as Node)) open.value = false
}
async function click(n: Notice) {
  void store.markRead([n.id])
  open.value = false
  if (n.link) await router.push(n.link)
}
</script>

<template>
  <div ref="root" style="position: relative">
    <NTooltip placement="bottom" :disabled="open">
      <template #trigger>
        <button class="ibtn" aria-label="通知" @click="open = !open">
          <UIcon name="bell" :size="18" />
          <span v-if="store.unread" class="ibtn-badge">{{ store.unread > 99 ? '99+' : store.unread }}</span>
        </button>
      </template>
      {{ store.unread ? `${store.unread} 条未读通知` : '通知' }}
    </NTooltip>
    <div v-if="open" class="card notice-pop" style="position: absolute; right: 0; top: 42px; width: 340px; box-shadow: 0 10px 30px rgba(15, 23, 42, .16); border-radius: 12px; z-index: 12; padding: 8px; max-height: 60vh; overflow: auto">
      <div class="row" style="padding: 4px 6px">
        <b>通知</b>
        <a href="#" class="small" style="margin-left: auto" @click.prevent="store.markRead()">全部已读</a>
      </div>
      <div v-if="!store.items.length" class="muted small" style="padding: 12px">暂无通知</div>
      <div v-for="n in store.items" :key="n.id" class="sug" :style="{ cursor: 'pointer', margin: '4px', opacity: n.read_at ? 0.5 : 1 }" @click="click(n)">
        <span v-if="!n.read_at" class="dot" style="background: #e11d48" /> {{ n.title }}
        <div class="muted small">{{ new Date(n.created_at).toLocaleString() }}</div>
      </div>
    </div>
  </div>
</template>

<style>
@media (max-width: 767px) {
  /* 手机：通知下拉相对视口铺满全宽，贴在顶栏下方 */
  .notice-pop { position: fixed !important; left: 8px !important; right: 8px !important; top: 56px !important; width: auto !important; max-height: calc(100dvh - 140px) !important; }
}
</style>
