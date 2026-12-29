<script setup lang="ts">
/**
 * 统一弹窗外壳：NModal + 右上角 ×（统一样式）+ Esc 关闭 + 有未保存输入时关闭前确认。
 *
 * 两种用法：
 *  1. 完整外壳：传 title（可选 width），默认插槽放内容（自动滚动），#footer 放底部按钮区。
 *  2. 兼容旧写法：不传 title，默认插槽里仍是自带 .card 的表单；外壳只补 ×、Esc、滚动和脏检查。
 *
 * 未保存检查：打开后记录弹窗内所有 input/textarea 的值快照，× / Esc 时若与快照不同则先确认。
 * 也可用 dirty 属性显式指定（true = 一定确认）。通过 show=false 程序性关闭（保存成功）不会确认。
 * closable=false：隐藏 × 并忽略 Esc（仅用于必须走完的流程）。
 */
import { computed, ref } from 'vue'
import { NModal } from 'naive-ui'
import { useCloseGuard } from './closeGuard'
import UIcon from './UIcon.vue'

const props = withDefaults(
  defineProps<{
    show?: boolean
    title?: string
    width?: number | string
    maskClosable?: boolean
    closable?: boolean
    dirty?: boolean
    dirtyText?: string
  }>(),
  { show: false, maskClosable: false, closable: true, dirty: false, dirtyText: '有尚未保存的内容，确定关闭吗？' },
)
const emit = defineEmits<{ (e: 'update:show', v: boolean): void; (e: 'close'): void }>()
const shell = ref<HTMLElement>()
const widthCss = computed(() => (props.width === undefined ? undefined : typeof props.width === 'number' ? props.width + 'px' : props.width))
const { requestClose } = useCloseGuard(shell, {
  show: () => props.show,
  closable: () => props.closable,
  dirty: () => props.dirty,
  dirtyText: () => props.dirtyText,
  close: () => { emit('update:show', false); emit('close') },
})
</script>

<template>
  <NModal :show="show" :mask-closable="false" :close-on-esc="false" :auto-focus="true" @update:show="(v: boolean) => (v ? emit('update:show', true) : requestClose())" @mask-click="maskClosable && requestClose()">
    <div ref="shell" class="u-modal" :class="{ 'u-modal--full': !!title }" :style="widthCss ? { width: widthCss } : undefined" role="dialog" aria-modal="true" :aria-label="title">
      <button v-if="closable" type="button" class="u-modal-x" aria-label="关闭" title="关闭（Esc）" @click="requestClose"><UIcon name="close" :size="16" /></button>
      <template v-if="title">
        <div class="u-modal-head"><h2>{{ title }}</h2><slot name="header-extra" /></div>
        <div class="u-modal-body"><slot /></div>
        <div v-if="$slots.footer" class="u-modal-foot"><slot name="footer" /></div>
      </template>
      <slot v-else />
    </div>
  </NModal>
</template>

<style>
.u-modal { position: relative; max-width: calc(100vw - 32px); }
.u-modal > .card, .u-modal > div > .card, .u-modal > form.card { max-height: calc(100vh - 56px); overflow: auto; box-shadow: 0 20px 50px rgba(15, 23, 42, .28); border-radius: 12px; }
.u-modal > .card > h2:first-child, .u-modal > div > .card > h2:first-child, .u-modal > form.card > h2:first-child { padding-right: 32px; }
.u-modal-x { position: absolute; z-index: 3; top: 12px; right: 12px; width: 28px; height: 28px; display: inline-flex; align-items: center; justify-content: center; border: 0; border-radius: 8px; background: none; color: var(--muted); cursor: pointer; transition: background-color .15s, color .15s; }
.u-modal-x:hover { background: var(--panel2); color: var(--text); }
.u-modal-x:focus-visible { outline: none; box-shadow: var(--focus); }
.u-modal--full { display: flex; flex-direction: column; width: 560px; max-height: calc(100vh - 56px); background: var(--panel); border: 1px solid var(--line); border-radius: 12px; box-shadow: 0 20px 50px rgba(15, 23, 42, .28); color: var(--text); }
.u-modal-head { display: flex; align-items: center; gap: 10px; padding: 16px 52px 12px 20px; border-bottom: 1px solid var(--line); }
.u-modal-head h2 { margin: 0; font-size: 17px; }
.u-modal-body { padding: 16px 20px; overflow: auto; flex: 1; min-height: 0; }
.u-modal-foot { display: flex; justify-content: flex-end; gap: 10px; padding: 12px 20px; border-top: 1px solid var(--line); background: var(--panel2); border-radius: 0 0 12px 12px; }
/* 手机：弹窗贴底、占满宽度（底部弹层），按钮区避开 Home 指示条 */
@media (max-width: 767px) {
  .n-modal-container .n-modal-body-wrapper .n-modal-scroll-content { align-items: flex-end !important; }
  .u-modal { width: 100vw !important; max-width: 100vw; margin: 0 !important; align-self: flex-end; }
  .u-modal--full, .u-modal > .card, .u-modal > div > .card, .u-modal > form.card { width: 100% !important; max-height: 92dvh; border-radius: 16px 16px 0 0; border-bottom: 0; }
  .u-modal-head { padding: 14px 52px 10px 16px; }
  .u-modal-body { padding: 14px 16px; }
  .u-modal-foot { padding: 10px 16px calc(10px + env(safe-area-inset-bottom)); border-radius: 0; flex-wrap: wrap; }
  .u-modal-foot .btn { flex: 1 1 auto; }
  .u-modal-x { width: 36px; height: 36px; top: 8px; right: 8px; }
}
</style>
