/**
 * 屏幕尺寸断点（与 styles/app.css 的 @media 保持一致）：
 *   手机 phone  < 768px
 *   平板 tablet 768–1199px
 *   电脑 pc     ≥ 1200px
 * touch：主要输入是手指（pointer: coarse），用来放大点击区域、关掉悬停才出现的操作。
 */
import { computed, ref } from 'vue'

export const BP_PHONE = 768
export const BP_PC = 1200

const width = ref(typeof window === 'undefined' ? 1440 : window.innerWidth)
const coarse = ref(typeof window !== 'undefined' && !!window.matchMedia?.('(pointer: coarse)').matches)
if (typeof window !== 'undefined') {
  window.addEventListener('resize', () => (width.value = window.innerWidth), { passive: true })
  window.matchMedia?.('(pointer: coarse)').addEventListener?.('change', (e) => (coarse.value = e.matches))
}

export function useViewport() {
  const isPhone = computed(() => width.value < BP_PHONE)
  const isTablet = computed(() => width.value >= BP_PHONE && width.value < BP_PC)
  const isPc = computed(() => width.value >= BP_PC)
  /** 手机或平板：侧栏收起、弹窗加宽 */
  const isCompact = computed(() => width.value < BP_PC)
  return { width, isPhone, isTablet, isPc, isCompact, isTouch: coarse }
}
