<script setup lang="ts">
/**
 * 就地编辑长文本：显示态是排好版的文字（可按 Markdown 渲染），点“编辑”就地变成自动增高的文本框
 * （至少 6 行、长文字号/行高）、可切“预览”，底部 保存 / 取消；⌘/Ctrl+S 保存，Esc 取消。
 *
 * 保存逻辑由父组件给：save(text) 返回 Promise，走原来的接口和 If-Match。
 * - 抛 ConflictError：组件收起错误提示并触发 @conflict（父组件按原流程弹版本冲突）。
 * - 抛其他错误：在底部显示错误文字，保持编辑态。
 * 外部通过 v-model:editing 也能控制进入/退出编辑。
 */
import { computed, nextTick, ref, watch } from 'vue'
import { NButton, useDialog } from 'naive-ui'
import { ConflictError } from '@/api/client'
import { renderMd } from '@/components/editor/logic'
import UIcon from './UIcon.vue'

const props = withDefaults(
  defineProps<{
    modelValue: string | null | undefined
    save: (text: string) => Promise<void>
    label?: string
    placeholder?: string
    canEdit?: boolean
    minRows?: number
    markdown?: boolean // 显示态按 Markdown 渲染（默认开）
    emptyText?: string
    mono?: boolean
  }>(),
  { canEdit: true, minRows: 6, markdown: true, placeholder: '写点什么…（支持 Markdown）', emptyText: '（空）' },
)
const emit = defineEmits<{ (e: 'saved', v: string): void; (e: 'conflict'): void }>()
const editing = defineModel<boolean>('editing', { default: false })
const dialog = useDialog()

const draft = ref('')
const tab = ref<'edit' | 'preview'>('edit')
const busy = ref(false)
const err = ref('')
const ta = ref<HTMLTextAreaElement>()
const original = computed(() => props.modelValue ?? '')
const dirty = computed(() => editing.value && draft.value !== original.value)
const html = computed(() => (props.markdown ? renderMd(original.value) : ''))
const previewHtml = computed(() => renderMd(draft.value))

function grow() {
  const el = ta.value
  if (!el) return
  el.style.height = 'auto'
  el.style.height = el.scrollHeight + 2 + 'px'
}
function start() {
  if (!props.canEdit) return
  draft.value = original.value
  err.value = ''
  tab.value = 'edit'
  editing.value = true
}
watch(editing, (v) => {
  if (v) {
    draft.value = original.value
    err.value = ''
    tab.value = 'edit'
    void nextTick(() => { grow(); ta.value?.focus() })
  }
})
watch(draft, () => void nextTick(grow))

async function doSave() {
  if (busy.value) return
  busy.value = true
  err.value = ''
  try {
    await props.save(draft.value)
    editing.value = false
    emit('saved', draft.value)
  } catch (e) {
    if (e instanceof ConflictError) {
      editing.value = false
      emit('conflict')
    } else err.value = e instanceof Error ? e.message : String(e)
  } finally {
    busy.value = false
  }
}
function cancel() {
  if (busy.value) return
  if (!dirty.value) return void (editing.value = false)
  dialog.warning({ title: '放弃修改？', content: '这段文字有尚未保存的修改。', positiveText: '放弃修改', negativeText: '继续编辑', onPositiveClick: () => { editing.value = false } })
}
function onKey(e: KeyboardEvent) {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 's') {
    e.preventDefault()
    e.stopPropagation()
    void doSave()
  } else if (e.key === 'Escape') {
    e.preventDefault()
    e.stopPropagation()
    cancel()
  }
}
defineExpose({ start })
</script>

<template>
  <div class="itext" :class="{ editing }">
    <div v-if="label || (canEdit && !editing)" class="itext-head">
      <span class="itext-label">{{ label }}</span>
      <button v-if="canEdit && !editing" type="button" class="itext-edit" @click="start"><UIcon name="edit" :size="13" /> 编辑</button>
    </div>
    <template v-if="!editing">
      <div v-if="original.trim()" class="itext-view" :class="{ md: markdown, mono }" @dblclick="start">
        <div v-if="markdown" v-html="html" />
        <div v-else style="white-space: pre-wrap">{{ original }}</div>
      </div>
      <div v-else class="itext-empty" :class="{ clickable: canEdit }" @click="start">{{ canEdit ? '还没有内容，点击编辑…' : emptyText }}</div>
    </template>
    <template v-else>
      <div class="itext-tabs">
        <button type="button" :class="{ on: tab === 'edit' }" @click="tab = 'edit'; nextTick(grow)">编辑</button>
        <button v-if="markdown" type="button" :class="{ on: tab === 'preview' }" @click="tab = 'preview'"><UIcon name="eye" :size="13" /> 预览</button>
        <span class="itext-hint">⌘S 保存 · Esc 取消</span>
      </div>
      <textarea v-show="tab === 'edit'" ref="ta" v-model="draft" class="itext-ta" :class="{ mono }" :style="{ minHeight: minRows * 1.85 + 'em' }" :placeholder="placeholder" :aria-label="label || '编辑文本'" @keydown="onKey" @input="grow" />
      <div v-if="tab === 'preview'" class="itext-view md itext-preview" :style="{ minHeight: minRows * 1.85 + 'em' }" @keydown="onKey"><div v-if="draft.trim()" v-html="previewHtml" /><span v-else class="muted">（没有内容）</span></div>
      <div v-if="err" class="err-text" role="alert">{{ err }}</div>
      <div class="itext-foot">
        <NButton type="primary" size="small" :loading="busy" @click="doSave">保存</NButton>
        <NButton size="small" :disabled="busy" @click="cancel">取消</NButton>
        <span v-if="dirty" class="small muted">有未保存的修改</span>
        <slot name="foot" />
      </div>
    </template>
  </div>
</template>

<style>
.itext { margin-bottom: 14px; }
.itext-head { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; }
.itext-label { font-size: 12px; font-weight: 600; color: var(--muted); }
.itext-edit { margin-left: auto; display: inline-flex; align-items: center; gap: 4px; border: 0; background: none; color: var(--brand); font: inherit; font-size: 12px; cursor: pointer; padding: 2px 8px; border-radius: 6px; opacity: .85; }
.itext-edit:hover { background: var(--brand2); opacity: 1; }
.itext-view { font-size: 15px; line-height: 1.85; color: var(--text); overflow-wrap: anywhere; }
.itext-view.md p { margin: 0 0 .7em; }
.itext-view.md ul, .itext-view.md ol { margin: 0 0 .7em; padding-left: 1.4em; }
.itext-view.md h1, .itext-view.md h2, .itext-view.md h3 { margin: .8em 0 .4em; font-size: 1.05em; }
.itext-view.md blockquote { margin: 0 0 .7em; padding-left: 12px; border-left: 3px solid var(--line); color: var(--muted); }
.itext-view.md > div > :last-child { margin-bottom: 0; }
.itext-empty { color: var(--muted); font-size: 13px; padding: 10px 12px; border: 1px dashed var(--line); border-radius: 8px; }
.itext-empty.clickable { cursor: pointer; }
.itext-empty.clickable:hover { border-color: var(--brand); color: var(--brand); }
.itext.editing { padding: 10px; border: 1px solid var(--brand); border-radius: 10px; background: var(--panel); box-shadow: var(--focus); }
.itext-tabs { display: flex; align-items: center; gap: 4px; margin-bottom: 8px; }
.itext-tabs button { display: inline-flex; align-items: center; gap: 4px; font: inherit; font-size: 12px; border: 0; background: none; color: var(--muted); padding: 3px 10px; border-radius: 6px; cursor: pointer; }
.itext-tabs button.on { background: var(--brand2); color: var(--brand); font-weight: 600; }
.itext-hint { margin-left: auto; font-size: 11px; color: var(--muted); }
.itext-ta { display: block; width: 100%; resize: none; overflow: hidden; border: 0; outline: none; background: transparent; color: var(--text); font: inherit; font-size: 15px; line-height: 1.85; padding: 2px 2px; }
.itext-ta.mono { font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 13.5px; }
.itext-preview { padding: 2px; }
.itext-foot { display: flex; align-items: center; gap: 8px; margin-top: 10px; padding-top: 10px; border-top: 1px solid var(--line); }
</style>
