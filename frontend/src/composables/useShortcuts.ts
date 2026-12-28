// 全局快捷键：⌘/Ctrl+S 保存、⌘/Ctrl+K 搜索、⌘/Ctrl+N 新建、Esc 关闭、? 帮助
import { onBeforeUnmount, onMounted } from 'vue'
import { useUiStore } from '@/stores/ui'

export function isTypingTarget(t: EventTarget | null): boolean {
  const el = t as HTMLElement | null
  return !!el && (/^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName) || el.isContentEditable)
}

export function useShortcuts() {
  const ui = useUiStore()
  const onKey = (e: KeyboardEvent) => {
    const m = e.metaKey || e.ctrlKey
    const k = e.key.toLowerCase()
    if (m && k === 's') {
      e.preventDefault()
      ui.saveTick++
    } else if (m && k === 'k') {
      e.preventDefault()
      ui.searchFocusTick++
    } else if (m && k === 'n') {
      e.preventDefault()
      ui.newMenuTick++
    } else if (e.key === 'Escape') {
      ui.helpOpen = false
    } else if (e.key === '?' && !isTypingTarget(e.target)) {
      ui.helpOpen = true
    }
  }
  onMounted(() => window.addEventListener('keydown', onKey))
  onBeforeUnmount(() => window.removeEventListener('keydown', onKey))
}
