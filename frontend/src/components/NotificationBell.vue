<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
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
    <button class="btn" aria-label="通知" @click="open = !open">🔔 <span v-if="store.unread" class="badge" style="position: static">{{ store.unread }}</span></button>
    <div v-if="open" class="card" style="position: absolute; right: 0; top: 40px; width: 340px; z-index: 12; padding: 8px; max-height: 60vh; overflow: auto">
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
