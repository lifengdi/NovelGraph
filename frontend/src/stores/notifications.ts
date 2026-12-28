import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { api, ApiError } from '@/api/client'
import type { Notice } from '@/api/types'

export const useNotificationStore = defineStore('notifications', () => {
  const items = ref<Notice[]>([])
  const unread = computed(() => items.value.filter((n) => !n.read_at).length)
  let timer: number | undefined

  async function refresh() {
    try {
      const r = await api.get<Notice[] | { items: Notice[] }>('/notifications', { quiet: true, noAuthRedirect: true })
      items.value = Array.isArray(r) ? r : r.items
    } catch (e) {
      // 接口还没上线（404）或会话失效时保持静默
      if (!(e instanceof ApiError)) throw e
    }
  }
  async function markRead(ids?: Array<number | string>) {
    const target = ids ?? items.value.filter((n) => !n.read_at).map((n) => n.id)
    if (!target.length) return
    items.value = items.value.map((n) => (target.includes(n.id) ? { ...n, read_at: new Date().toISOString() } : n))
    try {
      await api.post('/notifications/read', { ids: target }, { quiet: true })
    } catch {
      /* 下次轮询会校正 */
    }
  }
  function start() {
    stop()
    void refresh()
    timer = window.setInterval(refresh, 30_000)
  }
  function stop() {
    if (timer) window.clearInterval(timer)
    timer = undefined
  }
  return { items, unread, refresh, markRead, start, stop }
})
