<script setup lang="ts">
import UModal from '@/components/ui/UModal.vue'
// 修订历史（R28）：列表、查看某版（浏览器里解密）、与当前对比、恢复为当前。
import { ref, watch } from 'vue'
import { useMessage } from 'naive-ui'
import { api } from '@/api/client'
import type { Dek } from '@/crypto'
import { openRevision, type Chapter } from './chapterIo'
import { diffParagraphs, renderMd } from './logic'

interface Rev { version: number; key_version: number | null; created_at: string; encrypted: boolean }
const props = defineProps<{ show: boolean; worldId: string; ch: Chapter; current: string; dekOf: (kv: number) => Dek | undefined; canWrite: boolean }>()
const emit = defineEmits<{ 'update:show': [boolean]; restore: [text: string] }>()
const msg = useMessage()
const list = ref<Rev[]>([])
const err = ref('')
const sel = ref<number | null>(null)
const text = ref('')
const mode = ref<'view' | 'diff'>('view')
const loading = ref(false)

watch(() => props.show, async (v) => {
  if (!v) return
  sel.value = null
  text.value = ''
  err.value = ''
  try {
    list.value = await api.get<Rev[]>(`/worlds/${props.worldId}/chapters/${props.ch.id}/revisions`)
  } catch (e) {
    err.value = (e as Error).message
  }
})
async function view(v: number) {
  sel.value = v
  err.value = ''
  loading.value = true
  try {
    const row = await api.get<Parameters<typeof openRevision>[0]>(`/worlds/${props.worldId}/chapters/${props.ch.id}/revisions/${v}`)
    text.value = await openRevision(row, props.ch, props.dekOf)
  } catch (e) {
    text.value = ''
    err.value = (e as Error).message
  } finally {
    loading.value = false
  }
}
const fmt = (s: string) => new Date(s).toLocaleString()
function restore() {
  emit('restore', text.value)
  emit('update:show', false)
  msg.info(`已把第 ${sel.value} 版载入编辑器，保存后生效`)
}
</script>

<template>
  <UModal :show="show" @update:show="emit('update:show', $event)">
    <div class="card" style="width: min(980px, 100%)" role="dialog" aria-label="修订历史">
      <h3>修订历史 <span class="muted small">第 {{ ch.no }} 章 · 共 {{ list.length }} 版</span></h3>
      <div class="rv-split">
        <div class="rv-list">
          <div v-for="r in list" :key="r.version" class="sug" :style="'cursor:pointer;' + (sel === r.version ? 'outline:2px solid var(--brand)' : '')" @click="view(r.version)">
            <b>第 {{ r.version }} 版</b> <span v-if="!r.encrypted" class="pill p-warn">明文</span>
            <div class="small muted">{{ fmt(r.created_at) }}</div>
          </div>
          <div v-if="!list.length" class="muted small">还没有修订</div>
        </div>
        <div style="min-width: 0">
          <div v-if="err" class="banner err small">{{ err }}</div>
          <div v-if="sel == null" class="muted small">点左边（手机上是上面）的一版来查看</div>
          <template v-else>
            <div class="row" style="margin-bottom: 6px">
              <button class="btn sm" :class="{ pri: mode === 'view' }" @click="mode = 'view'">查看</button>
              <button class="btn sm" :class="{ pri: mode === 'diff' }" @click="mode = 'diff'">与当前对比</button>
              <button v-if="canWrite" class="btn sm" :disabled="!text" style="margin-left: auto" @click="restore">恢复为当前</button>
            </div>
            <div v-if="loading" class="muted small">解密中…</div>
            <div v-else-if="mode === 'view'" class="editor-view rv-view" v-html="renderMd(text)" />
            <div v-else class="rv-view">
              <div class="small muted">左：第 {{ sel }} 版　右：当前编辑内容</div>
              <div v-for="(r, i) in diffParagraphs(text, current)" :key="i" class="grid g2" style="gap: 6px; margin-bottom: 4px">
                <div class="small" :style="'padding:4px 6px;white-space:pre-wrap;border:1px solid var(--line);border-radius:6px;' + (r.kind === 'same' ? '' : 'background:var(--errbg)')">{{ r.left ?? '' }}</div>
                <div class="small" :style="'padding:4px 6px;white-space:pre-wrap;border:1px solid var(--line);border-radius:6px;' + (r.kind === 'same' ? '' : 'background:var(--okbg)')">{{ r.right ?? '' }}</div>
              </div>
            </div>
          </template>
        </div>
      </div>
      <div class="row" style="justify-content: flex-end; margin-top: 10px"><button class="btn" @click="emit('update:show', false)">关闭</button></div>
    </div>
  </UModal>
</template>

<style scoped>
.rv-split { display: grid; grid-template-columns: 240px minmax(0, 1fr); gap: 14px; }
.rv-list { max-height: 60vh; overflow: auto; }
.rv-view { max-height: 54vh; overflow: auto; }
@media (max-width: 767px) {
  .rv-split { grid-template-columns: 1fr; gap: 10px; }
  .rv-list { max-height: 26dvh; }
  .rv-view { max-height: 40dvh; }
}
</style>
