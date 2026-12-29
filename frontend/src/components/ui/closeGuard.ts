// UModal / UDrawer 共用：Esc 关闭（只有最上层响应）、有未保存输入时关闭前确认、textarea 自动增高。
import { nextTick, onBeforeUnmount, watch, type Ref } from 'vue'
import { useDialog } from 'naive-ui'

interface Opts { show: () => boolean; closable: () => boolean; dirty: () => boolean; dirtyText: () => string; close: () => void }

export function useCloseGuard(shell: Ref<HTMLElement | undefined>, o: Opts) {
  const dialog = useDialog()
  let snap = ''
  let confirming = false
  const stack: symbol[] = ((globalThis as any).__uModalStack ??= [])
  const id = Symbol('u-layer')

  function fields() {
    return shell.value?.querySelectorAll<HTMLInputElement>('input:not([type=button]):not([type=submit]), textarea') ?? []
  }
  const snapshot = () => JSON.stringify([...fields()].map((e) => (e.type === 'checkbox' || e.type === 'radio' ? e.checked : e.value)))
  const isDirty = () => o.dirty() || (snap !== '' && snapshot() !== snap)

  function requestClose() {
    if (!o.closable() || confirming) return
    if (!isDirty()) return o.close()
    confirming = true
    const done = () => { confirming = false }
    dialog.warning({
      title: '放弃未保存的内容？',
      content: o.dirtyText(),
      positiveText: '放弃并关闭',
      negativeText: '继续编辑',
      onPositiveClick: () => { done(); o.close() },
      onNegativeClick: done,
      onClose: done,
      onMaskClick: done,
      onEsc: done,
    })
  }
  function onKey(e: KeyboardEvent) {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 's' && stack[stack.length - 1] === id) {
      const b = shell.value?.querySelector<HTMLButtonElement>('button[type=submit]:not([disabled])')
      if (b) { e.preventDefault(); e.stopPropagation(); b.click() }
      return
    }
    if (e.key !== 'Escape' || stack[stack.length - 1] !== id || confirming) return
    if (document.querySelector('.n-base-select-menu, .n-dropdown-menu, .n-popover')) return // 下拉/浮层先吃掉 Esc
    e.stopPropagation()
    requestClose()
  }
  function grow(el: HTMLTextAreaElement) {
    el.style.height = 'auto'
    el.style.height = Math.min(el.scrollHeight + 2, window.innerHeight * 0.7) + 'px'
  }
  const onInput = (e: Event) => {
    const t = e.target as HTMLElement
    if (t instanceof HTMLTextAreaElement) grow(t)
  }
  function leave() {
    const i = stack.indexOf(id)
    if (i >= 0) stack.splice(i, 1)
    document.removeEventListener('keydown', onKey, true)
    document.removeEventListener('input', onInput, true)
  }
  watch(
    o.show,
    (v) => {
      if (v) {
        stack.push(id)
        document.addEventListener('keydown', onKey, true)
        document.addEventListener('input', onInput, true)
        snap = ''
        // 表单常在 watch(show) 里异步填初值，等一会儿再取快照并撑开已有文字的文本框
        void nextTick(() => setTimeout(() => {
          if (!o.show()) return
          snap = snapshot()
          shell.value?.querySelectorAll('textarea').forEach((t) => grow(t))
        }, 150))
      } else leave()
    },
    { immediate: true },
  )
  onBeforeUnmount(leave)
  return { requestClose }
}
