<script setup lang="ts">
/** 分页器：上一页 / 页码（带省略号）/ 下一页 + 跳页。外观沿用 .btn / .input；手机上请改用"加载更多"，不要用它。 */
import { computed, ref, watch } from 'vue'

const page = defineModel<number>('page', { required: true })
const props = withDefaults(defineProps<{ total: number; pageSize?: number; disabled?: boolean }>(), { pageSize: 50 })
const pages = computed(() => Math.max(1, Math.ceil(props.total / props.pageSize)))
/** 1 … 4 5 [6] 7 8 … 20；null 表示省略号 */
const items = computed<(number | null)[]>(() => {
  const n = pages.value, c = page.value
  if (n <= 7) return Array.from({ length: n }, (_, i) => i + 1)
  const s = new Set([1, n, c - 1, c, c + 1].filter((x) => x >= 1 && x <= n))
  if (c <= 3) [2, 3, 4].forEach((x) => s.add(x))
  if (c >= n - 2) [n - 3, n - 2, n - 1].forEach((x) => s.add(x))
  const a = [...s].sort((x, y) => x - y)
  const out: (number | null)[] = []
  a.forEach((x, i) => { if (i && x - a[i - 1] > 1) out.push(null); out.push(x) })
  return out
})
const go = (p: number) => { if (!props.disabled && p >= 1 && p <= pages.value && p !== page.value) page.value = p }
const jump = ref('')
watch(page, () => (jump.value = ''))
const doJump = () => { const p = Math.round(Number(jump.value)); if (Number.isFinite(p) && p > 0) go(Math.min(p, pages.value)); jump.value = '' }
</script>

<template>
  <nav v-if="pages > 1" class="pager" aria-label="分页">
    <button class="pg" :disabled="disabled || page <= 1" aria-label="上一页" @click="go(page - 1)">‹</button>
    <template v-for="(p, i) in items" :key="i">
      <span v-if="p === null" class="pg-gap">…</span>
      <button v-else class="pg" :class="{ on: p === page }" :disabled="disabled" :aria-current="p === page ? 'page' : undefined" @click="go(p)">{{ p }}</button>
    </template>
    <button class="pg" :disabled="disabled || page >= pages" aria-label="下一页" @click="go(page + 1)">›</button>
    <span class="pg-jump muted small">跳至 <input v-model="jump" class="input" inputmode="numeric" aria-label="跳到第几页" :placeholder="String(page)" @keydown.enter="doJump" @blur="jump && doJump()" /> / {{ pages }} 页</span>
  </nav>
</template>

<style scoped>
.pager { display: flex; flex-wrap: wrap; align-items: center; justify-content: center; gap: 6px; padding: 12px 0 4px; }
.pg { min-width: 34px; height: 34px; padding: 0 10px; font: inherit; border: 1px solid var(--line); border-radius: 8px; background: var(--input-bg); color: var(--text); cursor: pointer; transition: background-color .15s, border-color .15s, color .15s; }
.pg:hover:not(:disabled):not(.on) { border-color: var(--brand); color: var(--brand); background: var(--brand2); }
.pg.on { background: var(--brand); border-color: var(--brand); color: #fff; font-weight: 600; cursor: default; }
.pg:disabled:not(.on) { opacity: .45; cursor: not-allowed; }
.pg:focus-visible { outline: none; box-shadow: var(--focus); }
.pg-gap { min-width: 20px; text-align: center; color: var(--muted); }
.pg-jump { display: inline-flex; align-items: center; gap: 6px; margin-left: 10px; }
.pg-jump .input { width: 58px; min-height: 34px; text-align: center; padding: 4px 6px; }
</style>
