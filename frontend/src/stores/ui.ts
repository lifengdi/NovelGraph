import { defineStore } from 'pinia'
import { computed, ref, watch } from 'vue'

export type ThemePref = 'light' | 'dark' | 'auto'

export const useUiStore = defineStore('ui', () => {
  const theme = ref<ThemePref>((localStorage.getItem('ng_theme') as ThemePref) || 'auto')
  const mq = window.matchMedia('(prefers-color-scheme: dark)')
  const systemDark = ref(mq.matches)
  mq.addEventListener?.('change', (e) => (systemDark.value = e.matches))
  const dark = computed(() => theme.value === 'dark' || (theme.value === 'auto' && systemDark.value))
  watch(
    [dark, theme],
    () => {
      document.documentElement.classList.toggle('dark', dark.value)
      localStorage.setItem('ng_theme', theme.value)
    },
    { immediate: true },
  )

  const helpOpen = ref(false)
  const guideStep = ref<number | null>(null) // null = 不显示
  const searchFocusTick = ref(0) // ⌘K 递增，顶栏搜索框监听后聚焦
  const newMenuTick = ref(0) // ⌘N
  const saveTick = ref(0) // ⌘S，编辑页监听
  const conflict = ref<{ current: unknown; resolve: (c: 'reload' | 'compare' | 'cancel') => void } | null>(null)

  const askConflict = (current: unknown) =>
    new Promise<'reload' | 'compare' | 'cancel'>((resolve) => {
      conflict.value = { current, resolve }
    })
  const answerConflict = (c: 'reload' | 'compare' | 'cancel') => {
    conflict.value?.resolve(c)
    conflict.value = null
  }

  const guideKey = (w: string) => `ng_guided_${w}`
  const isGuided = (w: string) => !!localStorage.getItem(guideKey(w))
  const markGuided = (w: string) => localStorage.setItem(guideKey(w), '1')

  return { theme, dark, helpOpen, guideStep, searchFocusTick, newMenuTick, saveTick, conflict, askConflict, answerConflict, isGuided, markGuided }
})
