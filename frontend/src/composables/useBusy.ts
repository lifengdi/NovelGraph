/**
 * 全局"正在加载"计数：路由切换（含懒加载页面代码）和 API 请求都会计入。
 * 顶部进度条（AppShell 里的 .top-progress）读 busy；超过 150ms 才显示，避免快请求闪一下。
 */
import { computed, ref } from 'vue'

const pending = ref(0)
const navigating = ref(false)

export function busyStart() { pending.value++ }
export function busyEnd() { pending.value = Math.max(0, pending.value - 1) }
export function setNavigating(v: boolean) { navigating.value = v }

export const busy = computed(() => navigating.value || pending.value > 0)
export const isNavigating = computed(() => navigating.value)
