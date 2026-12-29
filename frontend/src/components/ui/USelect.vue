<script setup lang="ts">
/**
 * 统一下拉：基于 NSelect，外观与 .input 一致。
 * 选项两种给法：
 *  1. options 属性：{ label, value, disabled?, color?, group?, action? }[]
 *  2. 默认插槽里写 <option>/<optgroup>（含 v-for / v-if），与原生 select 写法一致，便于平滑替换。
 * action 选项（如“＋ 新建…”）不会被选中，而是触发 @action，并以分隔线 + 品牌色显示。
 */
import { computed, h, useAttrs, useSlots, Fragment, Comment, Text, type VNode, type VNodeChild } from 'vue'
import { NSelect } from 'naive-ui'
import type { SelectOption, SelectGroupOption } from 'naive-ui'

type Val = string | number | null
export interface UOption {
  label: string
  value: string | number
  disabled?: boolean
  color?: string
  group?: string
  action?: boolean
}

defineOptions({ inheritAttrs: false })
const props = withDefaults(
  defineProps<{
    modelValue?: Val | undefined
    value?: Val | undefined // 兼容原生 select 的 :value
    options?: UOption[]
    placeholder?: string
    size?: 'sm' | 'md'
    clearable?: boolean
    filterable?: boolean
    width?: string | number
    inline?: boolean // 行内（宽度随内容，最小 120px），默认铺满容器
    disabled?: boolean
  }>(),
  { placeholder: '请选择', size: 'md', filterable: undefined },
)
const emit = defineEmits<{
  (e: 'update:modelValue', v: any): void
  (e: 'change', v: any): void
  (e: 'action', v: string | number): void
}>()
const slots = useSlots()
const attrs = useAttrs()

function textOf(c: unknown): string {
  if (c == null || typeof c === 'boolean') return ''
  if (typeof c === 'string' || typeof c === 'number') return String(c)
  if (Array.isArray(c)) return c.map(textOf).join('')
  const v = c as VNode
  if (v.type === Comment) return ''
  return textOf(v.children)
}
function flat(nodes: VNodeChild[] | undefined, out: VNode[] = []): VNode[] {
  for (const n of nodes ?? []) {
    if (!n || typeof n !== 'object' || Array.isArray(n)) {
      if (Array.isArray(n)) flat(n, out)
      continue
    }
    const v = n as VNode
    if (v.type === Fragment) flat(v.children as VNodeChild[], out)
    else if (v.type !== Comment && v.type !== Text) out.push(v)
  }
  return out
}
function fromSlot(): UOption[] {
  const res: UOption[] = []
  const push = (v: VNode, group?: string) => {
    const p = (v.props ?? {}) as Record<string, any>
    const label = textOf(v.children)
    res.push({
      label,
      value: p.value !== undefined ? p.value : label,
      disabled: p.disabled === '' || p.disabled === true || undefined,
      color: p.color,
      action: p.action === '' || p.action === true || undefined,
      group,
    })
  }
  for (const v of flat(slots.default?.())) {
    if (v.type === 'option') push(v)
    else if (v.type === 'optgroup') {
      const g = String((v.props as any)?.label ?? '')
      for (const o of flat(v.children as VNodeChild[])) if (o.type === 'option') push(o, g)
    }
  }
  return res
}

const all = computed<UOption[]>(() => props.options ?? fromSlot())
const actionVals = computed(() => new Set(all.value.filter((o) => o.action).map((o) => o.value)))

function toNaive(o: UOption): SelectOption {
  return { label: o.label, value: o.value, disabled: o.disabled, color: o.color, class: o.action ? 'u-select-action' : undefined } as SelectOption
}
const naiveOptions = computed<(SelectOption | SelectGroupOption)[]>(() => {
  const out: (SelectOption | SelectGroupOption)[] = []
  const groups = new Map<string, SelectGroupOption>()
  for (const o of all.value) {
    if (o.group) {
      let g = groups.get(o.group)
      if (!g) {
        g = { type: 'group', label: o.group, key: 'g:' + o.group, children: [] }
        groups.set(o.group, g)
        out.push(g)
      }
      g.children!.push(toNaive(o))
    } else out.push(toNaive(o))
  }
  return out
})

const cur = computed<Val>(() => (props.modelValue !== undefined ? props.modelValue : (props.value ?? null)))
// 当前值不在选项里（例如 '' 且没有“全部”项）时按未选择显示，避免露出原始值
const shown = computed<Val>(() => {
  const v = cur.value
  if (v === null || v === undefined) return null
  return all.value.some((o) => o.value === v && !o.action) ? v : null
})
const isFilterable = computed(() => props.filterable ?? all.value.length > 8)
// 空值选项（value 为 ''，如“全部”）作为占位显示，不再在清除按钮上重复
const emptyOpt = computed(() => all.value.find((o) => o.value === ''))
const ph = computed(() => emptyOpt.value?.label ?? props.placeholder)

function onUpdate(v: Val) {
  if (v !== null && actionVals.value.has(v)) return emit('action', v)
  const nv = v === null && emptyOpt.value ? '' : v
  emit('update:modelValue', nv)
  emit('change', { target: { value: nv == null ? '' : String(nv) }, value: nv })
}

const rootStyle = computed(() => {
  const w = props.width
  const s: Record<string, string> = {}
  if (w !== undefined) s.width = typeof w === 'number' || /^\d+$/.test(w) ? w + 'px' : w
  if (w !== undefined) s.flex = 'none'
  else if (props.inline) {
    s.width = 'auto'
    s.minWidth = '120px'
  }
  return s
})
const sizeCls = computed(() => (props.size === 'sm' ? 'u-select--sm' : ''))

const renderLabel = (o: SelectOption) => {
  const c = (o as any).color as string | undefined
  return h('span', { class: 'u-select-lbl' }, [c ? h('i', { class: 'u-select-dot', style: { background: c } }) : null, String(o.label ?? '')])
}
const clsAttr = computed(() => {
  // 兼容替换前遗留的 input/btn/sm 样式类：这些类属于原生控件，套在包裹层上会出现双重边框
  const raw = (attrs.class as any) ?? ''
  const s = (typeof raw === 'string' ? raw : Array.isArray(raw) ? raw.join(' ') : Object.keys(raw).filter((k) => raw[k]).join(' ')).split(/\s+/)
  return s.filter((c) => c && !['input', 'btn', 'sm', 'pri'].includes(c))
})
const rest = computed(() => {
  const { class: _c, style: _s, ...r } = attrs as Record<string, unknown>
  return r
})
</script>

<template>
  <NSelect
    v-bind="rest"
    :class="['u-select', sizeCls, props.inline ? 'u-select--inline' : '', clsAttr]"
    :style="[rootStyle, attrs.style as any]"
    :value="shown"
    :options="naiveOptions"
    :placeholder="ph"
    :size="props.size === 'sm' ? 'small' : 'medium'"
    :clearable="props.clearable"
    :filterable="isFilterable"
    :disabled="props.disabled"
    :render-label="renderLabel"
    :consistent-menu-width="false"
    :menu-props="{ class: 'u-select-menu' }"
    @update:value="onUpdate"
  />
</template>

<style>
.u-select { width: 100%; --n-height: var(--ctl-h); }
.u-select--inline { width: auto; min-width: 120px; }
.u-select--sm { --n-height: 28px; }
.u-select .n-base-selection { border-radius: var(--ctl-r); }
.u-select-lbl { display: inline-flex; align-items: center; gap: 8px; min-width: 0; }
.u-select-dot { width: 8px; height: 8px; border-radius: 50%; flex: none; display: inline-block; }
.u-select-menu { border-radius: 10px !important; box-shadow: 0 10px 30px rgba(15, 23, 42, .16), 0 0 0 1px var(--line) !important; min-width: 160px; overflow: hidden; }
.u-select-menu .n-base-select-option { border-radius: 6px; margin: 1px 4px; font-size: 13px; }
.u-select-menu .n-base-select-option.u-select-action { color: var(--brand); font-weight: 600; margin-top: 6px; position: relative; }
.u-select-menu .n-base-select-option.u-select-action::before { content: ''; position: absolute; left: -4px; right: -4px; top: -4px; border-top: 1px solid var(--line); }
.u-select-menu .n-base-select-option.u-select-action .n-base-select-option__check { display: none; }
</style>
