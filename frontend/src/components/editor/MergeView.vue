<script setup lang="ts">
import UModal from '@/components/ui/UModal.vue'
// 合并视图（16.5）：左云端、右本地，按段落对比；每个有差异的段落选"云端"或"本地"，也可整篇保留一边。
import { computed, ref, watch } from 'vue'
import { diffParagraphs } from './logic'

const props = defineProps<{ show: boolean; cloud: string; mine: string; cloudLabel: string; mineLabel: string; title: string }>()
const emit = defineEmits<{ 'update:show': [boolean]; choose: [kind: 'cloud' | 'mine' | 'merged', text: string] }>()

const rows = computed(() => diffParagraphs(props.cloud, props.mine))
const pick = ref<('L' | 'R')[]>([])
watch(rows, (r) => (pick.value = r.map((x) => (x.kind === 'del' ? 'L' : 'R'))), { immediate: true })
const nDiff = computed(() => rows.value.filter((r) => r.kind !== 'same').length)
const merged = computed(() =>
  rows.value
    .map((r, i) => (r.kind === 'same' ? r.left : pick.value[i] === 'L' ? r.left : r.right))
    .filter((x): x is string => !!x)
    .join('\n\n'),
)
const bg = (k: string, side: 'L' | 'R') => (k === 'same' ? '' : k === 'mod' ? 'background:var(--warnbg)' : (k === 'del') === (side === 'L') ? (k === 'del' ? 'background:var(--errbg)' : 'background:var(--okbg)') : '')
</script>

<template>
  <UModal :show="show" :mask-closable="false" @update:show="emit('update:show', $event)">
    <div class="card" style="width: min(1100px, 100%)" role="dialog" :aria-label="title">
      <h3>{{ title }} <span class="muted small">{{ nDiff }} 处差异</span></h3>
      <div class="grid g2 mv-head" style="gap: 8px; margin-bottom: 4px">
        <b class="small">{{ cloudLabel }}</b><b class="small">{{ mineLabel }}</b>
      </div>
      <div class="mv-rows" data-testid="merge-rows">
        <div v-for="(r, i) in rows" :key="i" class="grid g2" style="gap: 8px; margin-bottom: 6px">
          <div class="small" :style="bg(r.kind, 'L') + ';padding:6px 8px;border:1px solid var(--line);border-radius:6px;white-space:pre-wrap;min-height:30px'">
            <span class="mv-side">{{ cloudLabel }}</span><label v-if="r.kind !== 'same'" style="display: flex; align-items: center; gap: 4px; font-size: 12px; min-height: 28px"><input v-model="pick[i]" type="radio" :name="'p' + i" value="L" /> 用这一段</label>{{ r.left ?? '（无）' }}
          </div>
          <div class="small" :style="bg(r.kind, 'R') + ';padding:6px 8px;border:1px solid var(--line);border-radius:6px;white-space:pre-wrap;min-height:30px'">
            <span class="mv-side">{{ mineLabel }}</span><label v-if="r.kind !== 'same'" style="display: flex; align-items: center; gap: 4px; font-size: 12px; min-height: 28px"><input v-model="pick[i]" type="radio" :name="'p' + i" value="R" /> 用这一段</label>{{ r.right ?? '（无）' }}
          </div>
        </div>
      </div>
      <div class="row mv-foot" style="margin-top: 10px; justify-content: flex-end">
        <button class="btn" @click="emit('update:show', false)">稍后再说</button>
        <button class="btn" @click="emit('choose', 'cloud', cloud)">全部保留{{ cloudLabel }}</button>
        <button class="btn" @click="emit('choose', 'mine', mine)">全部保留{{ mineLabel }}</button>
        <button class="btn pri" @click="emit('choose', 'merged', merged)">按上面的选择合并</button>
      </div>
    </div>
  </UModal>
</template>

<style scoped>
.mv-side { display: none; font-size: 11px; color: var(--muted); }
.mv-rows { max-height: 56vh; overflow: auto; }
@media (max-width: 767px) {
  .mv-head { display: none; }
  .mv-side { display: block; }
  .mv-rows { max-height: 58dvh; }
  .mv-foot .btn { flex: 1 1 45%; }
}
</style>
