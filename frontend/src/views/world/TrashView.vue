<script setup lang="ts">
// 回收站（演示页 app11.js drawTrash）：30 天内软删除的书（连同书里的章节）、实体、关系、章节、伏笔、地图要素；编辑者可恢复，所有者可彻底删除。
import { computed, onMounted, ref } from 'vue'
import { useMessage } from 'naive-ui'
import { api } from '@/api/client'
import { useWorldStore } from '@/stores/world'
import { useCan } from '@/composables/useCan'
import EmptyState from '@/components/EmptyState.vue'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import { errText, fmtTime } from '@/components/fd/E/util'

interface TrashRow { kind: string; id: string; label: string | null; note: string | null; deleted_at: string; days_left: number }
const KIND: Record<string, string> = { book: '书', entity: '设定', relation: '关系', chapter: '章节', foreshadow: '伏笔', map_feature: '地图要素' }

const world = useWorldStore()
const { write: canWrite, owner: isOwner } = useCan()
const msg = useMessage()
const rows = ref<TrashRow[]>([])
const loading = ref(true)
const error = ref('')
const tab = ref('all')
const busy = ref('')
const purgeTarget = ref<TrashRow | null>(null)
const showPurge = computed({ get: () => !!purgeTarget.value, set: (v) => { if (!v) purgeTarget.value = null } })

const wid = () => world.current!.id
const counts = computed(() => {
  const m: Record<string, number> = {}
  for (const r of rows.value) m[r.kind] = (m[r.kind] ?? 0) + 1
  return m
})
const shown = computed(() => (tab.value === 'all' ? rows.value : rows.value.filter((r) => r.kind === tab.value)))
const key = (r: TrashRow) => r.kind + r.id

async function load() {
  loading.value = true
  error.value = ''
  try {
    rows.value = await api.get<TrashRow[]>(`/worlds/${wid()}/trash`)
  } catch (e) {
    error.value = errText(e)
  } finally {
    loading.value = false
  }
}

async function restore(r: TrashRow) {
  busy.value = key(r)
  try {
    const res = await api.post<{ object?: { chapters_restored?: number } }>(`/worlds/${wid()}/trash/${r.kind}/${r.id}/restore`)
    const n = res.object?.chapters_restored
    msg.success(`已恢复「${r.label ?? ''}」${n ? `，连同 ${n} 章` : ''}`)
    rows.value = rows.value.filter((x) => key(x) !== key(r))
    if (r.kind === 'book') await world.loadBooks(wid()).catch(() => undefined) // 顶栏的书切换里重新出现
  } catch (e) {
    msg.error(errText(e))
  } finally {
    busy.value = ''
  }
}

async function purge() {
  const r = purgeTarget.value
  if (!r) return
  busy.value = key(r)
  try {
    await api.del(`/worlds/${wid()}/trash/${r.kind}/${r.id}`)
    msg.success('已彻底删除')
    rows.value = rows.value.filter((x) => key(x) !== key(r))
    purgeTarget.value = null
  } catch (e) {
    msg.error(errText(e))
    purgeTarget.value = null
  } finally {
    busy.value = ''
  }
}

onMounted(load)
</script>

<template>
  <div>
    <h2>回收站 <span class="muted small">保留 30 天，到期自动清除</span></h2>
    <LoadingSkeleton v-if="loading" />
    <EmptyState v-else-if="error" title="回收站加载失败" :hint="error" icon="⚠️"><button class="btn" @click="load">重试</button></EmptyState>
    <div v-else class="card">
      <div class="tabs">
        <button :class="{ on: tab === 'all' }" @click="tab = 'all'">全部 ({{ rows.length }})</button>
        <button v-for="(n, k) in KIND" :key="k" :class="{ on: tab === k }" @click="tab = k">{{ n }} ({{ counts[k] ?? 0 }})</button>
      </div>
      <EmptyState v-if="!shown.length" title="回收站是空的" hint="删除的设定、关系、章节、伏笔和地图要素会在这里保留 30 天" icon="🗑" />
      <div v-if="shown.length" class="tr-cards">
        <div v-for="r in shown" :key="key(r)" class="tr-card">
          <div class="tr-top"><b style="flex: 1; min-width: 0; word-break: break-all">{{ r.label || '（无名称）' }}</b><span class="pill p-info">{{ KIND[r.kind] ?? r.kind }}</span></div>
          <div v-if="r.note" class="small muted" style="margin-top: 4px">{{ r.note }}</div>
          <div class="small muted" style="margin-top: 4px">{{ fmtTime(r.deleted_at) }} 删除 · 剩余 <span :class="['pill', r.days_left <= 3 ? 'p-warn' : 'p-ok']">{{ r.days_left }} 天</span></div>
          <div v-if="canWrite || isOwner" class="tr-ops">
            <button v-if="canWrite" class="btn sm pri" :disabled="busy === key(r)" @click="restore(r)">恢复</button>
            <button v-if="isOwner" class="btn sm" style="color: var(--err)" :disabled="busy === key(r)" @click="purgeTarget = r">彻底删除</button>
          </div>
        </div>
      </div>
      <table v-if="shown.length" class="tr-table">
        <thead><tr><th>名称</th><th>类别</th><th>说明</th><th>删除时间</th><th>剩余</th><th></th></tr></thead>
        <tbody>
          <tr v-for="r in shown" :key="key(r)">
            <td><b>{{ r.label || '（无名称）' }}</b></td>
            <td><span class="pill p-info">{{ KIND[r.kind] ?? r.kind }}</span></td>
            <td class="small muted">{{ r.note || '—' }}</td>
            <td class="small">{{ fmtTime(r.deleted_at) }}</td>
            <td><span :class="['pill', r.days_left <= 3 ? 'p-warn' : 'p-ok']">{{ r.days_left }} 天</span></td>
            <td>
              <div class="row">
                <button v-if="canWrite" class="btn sm pri" :disabled="busy === key(r)" @click="restore(r)">恢复</button>
                <button v-if="isOwner" class="btn sm" style="color: var(--err)" :disabled="busy === key(r)" @click="purgeTarget = r">彻底删除</button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
      <p v-if="!isOwner" class="small muted" style="margin-top: 8px">只有世界所有者可以彻底删除。</p>
    </div>
    <ConfirmDialog v-model:show="showPurge" title="彻底删除？" :content="`彻底删除「${purgeTarget?.label ?? ''}」？不能撤销；如果还有别的对象引用它，会被拒绝。`" ok-text="彻底删除" danger :loading="!!busy" @ok="purge" />
  </div>
</template>

<style scoped>
.tr-cards { display: none; }
.tr-card { border: 1px solid var(--line); border-radius: 10px; padding: 10px 12px; background: var(--panel); }
.tr-top { display: flex; align-items: flex-start; gap: 8px; }
.tr-ops { display: flex; gap: 8px; margin-top: 8px; }
.tr-ops .btn { flex: 1; }
@media (max-width: 767px) { .tr-cards { display: grid; gap: 8px; } .tr-table { display: none !important; } }
</style>
