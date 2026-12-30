<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useMessage } from 'naive-ui'
import { api } from '@/api/client'
import { useWorldStore } from '@/stores/world'
import SettingsFrame from '@/components/fd/B/SettingsFrame.vue'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import { deepEq, errText } from '@/components/fd/B/util'

interface Sync { mode: 'auto' | 'review' | 'off'; threshold: number; scope: string[]; [k: string]: unknown }
interface Settings { sync?: Partial<Sync>; ai?: { extract_threshold?: number; ask_scope?: string; spoiler_guard?: boolean; [k: string]: unknown }; [k: string]: unknown }

const MODES: [Sync['mode'], string, string][] = [
  ['review', '人工审核后保存', '保存章节后，AI 把设定变化列成清单，由你勾选后写入。'],
  ['auto', '自动保存', '置信度不低于阈值的变化自动写入；死亡、损毁、跌境、合并等高风险变化仍要审核。'],
  ['off', '关闭', '保存章节只加密保存正文，不做同步。'],
]
const SCOPES: [string, string][] = [['entity', '新设定'], ['state', '人物状态'], ['relation', '关系'], ['event', '事件'], ['map', '地图地点'], ['item', '物品']]
const ASK: Record<string, string> = { book: '当前书', world: '整个世界', chapter: '到当前章为止' }

const world = useWorldStore()
const msg = useMessage()
const wid = computed(() => world.current!.id)
const settings = ref<Settings>({})
const form = ref<Sync>({ mode: 'review', threshold: 0.8, scope: [] })
const base = ref<Sync>({ mode: 'review', threshold: 0.8, scope: [] })
const loading = ref(true)
const loadErr = ref('')
const saving = ref(false)
const readonly = computed(() => !world.isOwner)
const dirty = computed(() => !deepEq(form.value, base.value))
const pct = computed({ get: () => Math.round(form.value.threshold * 100), set: (v: number) => (form.value.threshold = Math.min(100, Math.max(0, Number(v) || 0)) / 100) })

function apply(s: Settings) {
  settings.value = s
  const sy = s.sync ?? {}
  base.value = { ...sy, mode: sy.mode ?? 'review', threshold: sy.threshold ?? 0.8, scope: [...(sy.scope ?? SCOPES.map((x) => x[0]))] }
  form.value = JSON.parse(JSON.stringify(base.value))
}
onMounted(async () => {
  try {
    apply(await api.get<Settings>(`/worlds/${wid.value}/settings`))
  } catch (e) {
    loadErr.value = errText(e)
  } finally {
    loading.value = false
  }
})

function toggle(k: string) {
  const s = form.value.scope
  form.value.scope = s.includes(k) ? s.filter((x) => x !== k) : [...s, k]
}
async function save() {
  saving.value = true
  try {
    apply(await api.put<Settings>(`/worlds/${wid.value}/settings`, { sync: { ...settings.value.sync, ...form.value } }))
    msg.success('已保存')
  } catch (e) {
    msg.error(errText(e))
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <SettingsFrame owner-only>
    <LoadingSkeleton v-if="loading" />
    <div v-else-if="loadErr" class="banner err">{{ loadErr }}</div>
    <template v-else>
      <div class="card">
        <h3>保存章节后的设定同步（世界默认）</h3>
        <p class="small muted" style="margin-top: -4px">个人在编辑器里也可以临时切换；这里是世界的默认值，只有所有者能改。</p>
        <div class="kv" style="grid-template-columns: 100px 1fr; align-items: start">
          <div>同步模式</div>
          <div>
            <label v-for="[v, l, d] in MODES" :key="v" style="display: block; margin-bottom: 6px">
              <input v-model="form.mode" type="radio" name="sync-mode" :value="v" :disabled="readonly" /> <b>{{ l }}</b>
              <span class="small muted"> · {{ d }}</span>
            </label>
          </div>
          <div>自动阈值</div>
          <div class="row">
            <input v-model.number="pct" type="range" min="0" max="100" step="5" style="width: 220px; max-width: 100%" :disabled="readonly || form.mode !== 'auto'" aria-label="自动保存的置信度阈值" />
            <b>{{ pct }}%</b>
            <span class="small muted">AI 置信度达到阈值才自动写入{{ form.mode !== 'auto' ? '（仅自动模式生效）' : '' }}</span>
          </div>
          <div>自动范围</div>
          <div>
            <label v-for="[k, l] in SCOPES" :key="k" style="display: inline-block; min-width: 110px">
              <input type="checkbox" :checked="form.scope.includes(k)" :disabled="readonly || form.mode !== 'auto'" @change="toggle(k)" /> {{ l }}
            </label>
            <div class="small muted">没勾选的类别即使置信度够高也进审核清单。</div>
          </div>
        </div>
        <div class="row" style="margin-top: 12px">
          <button class="btn pri" :disabled="readonly || !dirty || saving" @click="save">{{ saving ? '保存中…' : '保存' }}</button>
          <button class="btn" :disabled="!dirty" @click="form = JSON.parse(JSON.stringify(base))">还原</button>
        </div>
      </div>

      <div class="card" style="margin-top: 12px">
        <h3>AI 设置概览</h3>
        <div class="kv" style="grid-template-columns: 140px 1fr">
          <div>设定抽取阈值</div><div>{{ Math.round((settings.ai?.extract_threshold ?? 0.6) * 100) }}%</div>
          <div>问答范围</div><div>{{ ASK[settings.ai?.ask_scope ?? 'book'] ?? settings.ai?.ask_scope }}</div>
          <div>防剧透</div><div><span class="pill" :class="settings.ai?.spoiler_guard !== false ? 'p-ok' : 'p-warn'">{{ settings.ai?.spoiler_guard !== false ? '已开启' : '已关闭' }}</span></div>
        </div>
        <p class="small muted">模型、提示词、设备与任务队列在 AI 设置页里配置。</p>
        <router-link class="btn sm pri" style="text-decoration: none" :to="`/w/${wid}/ai-settings`">打开 AI 设置</router-link>
      </div>
    </template>
  </SettingsFrame>
</template>
