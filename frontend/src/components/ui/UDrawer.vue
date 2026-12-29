<script setup lang="ts">
/**
 * 右侧宽抽屉：多字段、长文本的编辑区（替代居中小弹窗）。
 * 标题栏 + × + 可滚动内容 + 底部按钮区（#footer）；Esc 关闭；有未保存输入时关闭前确认；文本框自动增高。
 */
import { computed, ref } from 'vue'
import { NDrawer } from 'naive-ui'
import UIcon from './UIcon.vue'
import { useCloseGuard } from './closeGuard'
import { useViewport } from '@/composables/useViewport'

const props = withDefaults(
  defineProps<{ show?: boolean; title?: string; width?: number | string; closable?: boolean; dirty?: boolean; dirtyText?: string }>(),
  { show: false, width: 640, closable: true, dirty: false, dirtyText: '有尚未保存的内容，确定关闭吗？' },
)
const emit = defineEmits<{ (e: 'update:show', v: boolean): void; (e: 'close'): void }>()
const shell = ref<HTMLElement>()
// 可拖动左边缘调宽；宽度记在本机（所有抽屉共用），下次打开沿用
const KEY = 'ng_drawer_width'
const saved = Number(localStorage.getItem(KEY)) || 0
const base = typeof props.width === 'number' ? props.width : 640
const w = ref(Math.min(Math.max(saved || Math.max(base, Math.round(window.innerWidth * 0.5)), 420), window.innerWidth - 80))
function onWidth(v: number) {
  w.value = v
  localStorage.setItem(KEY, String(Math.round(v)))
}
const maxW = computed(() => window.innerWidth - 80)
// 手机：抽屉占满屏幕、不能拖宽；平板：至少占 70%
const vp = useViewport()
const drawerW = computed(() => (vp.isPhone.value ? vp.width.value : vp.isTablet.value ? Math.max(w.value, Math.round(vp.width.value * 0.7)) : w.value))
const { requestClose } = useCloseGuard(shell, {
  show: () => props.show,
  closable: () => props.closable,
  dirty: () => props.dirty,
  dirtyText: () => props.dirtyText,
  close: () => { emit('update:show', false); emit('close') },
})
</script>

<template>
  <NDrawer :show="show" :width="vp.isPc.value ? undefined : drawerW" :default-width="w" :resizable="vp.isPc.value" :min-width="vp.isPhone.value ? 0 : 420" :max-width="maxW" placement="right" @update:width="onWidth" :mask-closable="false" :close-on-esc="false" :trap-focus="false" @update:show="(v: boolean) => !v && requestClose()">
    <div ref="shell" class="u-drawer" role="dialog" aria-modal="true" :aria-label="title">
      <div class="u-drawer-head">
        <h2><slot name="title">{{ title }}</slot></h2>
        <slot name="header-extra" />
        <button v-if="closable" type="button" class="u-modal-x" style="position: static; margin-left: auto" aria-label="关闭" title="关闭（Esc）" @click="requestClose"><UIcon name="close" :size="16" /></button>
      </div>
      <div class="u-drawer-body"><slot /></div>
      <div v-if="$slots.footer" class="u-drawer-foot"><slot name="footer" /></div>
    </div>
  </NDrawer>
</template>

<style>
.n-drawer .n-drawer__resize-trigger { width: 6px; }
.n-drawer .n-drawer__resize-trigger:hover { background: color-mix(in srgb, var(--brand) 25%, transparent); }
.u-drawer { height: 100%; display: flex; flex-direction: column; background: var(--panel); color: var(--text); }
.u-drawer-head { display: flex; align-items: center; gap: 10px; padding: 14px 16px 12px 22px; border-bottom: 1px solid var(--line); }
.u-drawer-head h2 { margin: 0; font-size: 17px; }
.u-drawer-body { flex: 1; min-height: 0; overflow: auto; padding: 18px 22px; }
.u-drawer-foot { display: flex; align-items: center; gap: 10px; padding: 12px 22px; border-top: 1px solid var(--line); background: var(--panel2); }
@media (max-width: 767px) {
  .u-drawer-head { padding: 10px 8px 10px 16px; padding-top: max(10px, env(safe-area-inset-top)); }
  .u-drawer-head .u-modal-x { width: 40px; height: 40px; }
  .u-drawer-body { padding: 14px 16px; }
  .u-drawer-foot { padding: 10px 16px calc(10px + env(safe-area-inset-bottom)); flex-wrap: wrap; }
}
.u-drawer textarea.input, .u-modal textarea.input { min-height: 8.5em; font-size: 15px; line-height: 1.8; resize: vertical; }
</style>
