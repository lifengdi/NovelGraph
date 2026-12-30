<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useMessage } from 'naive-ui'
import { api } from '@/api/client'
import { useWorldStore } from '@/stores/world'
import SettingsFrame from '@/components/fd/B/SettingsFrame.vue'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import { errText, fmtTime } from '@/components/fd/B/util'

interface Purge { job_id: string; created_by: string; created_by_name: string | null; created_at: string; runs_after: string }

const world = useWorldStore()
const msg = useMessage()
const wid = computed(() => world.current!.id)
const pending = ref<Purge[]>([])
const loading = ref(true)
const loadErr = ref('')
const typed = ref('')
const busy = ref(false)
const cancelTarget = ref<Purge | null>(null)
const showCancel = computed({ get: () => !!cancelTarget.value, set: (v) => !v && (cancelTarget.value = null) })
const readonly = computed(() => !world.isOwner)
const matches = computed(() => typed.value === world.current?.name)

async function load() {
  try {
    pending.value = readonly.value ? [] : await api.get<Purge[]>(`/worlds/${wid.value}/purge`)
  } catch (e) {
    loadErr.value = errText(e)
  } finally {
    loading.value = false
  }
}
onMounted(load)

async function request() {
  busy.value = true
  try {
    await api.post(`/worlds/${wid.value}/purge`)
    typed.value = ''
    world.current = await api.get(`/worlds/${wid.value}`)
    await load()
    msg.warning('已提交清除申请，24 小时后执行')
  } catch (e) {
    msg.error(errText(e))
  } finally {
    busy.value = false
  }
}
async function cancel() {
  const p = cancelTarget.value!
  busy.value = true
  try {
    await api.post(`/worlds/${wid.value}/purge/${p.job_id}/cancel`)
    cancelTarget.value = null
    world.current = await api.get(`/worlds/${wid.value}`)
    await load()
    msg.success('已取消清除申请')
  } catch (e) {
    cancelTarget.value = null
    msg.error(errText(e))
    await load()
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <SettingsFrame owner-only>
    <LoadingSkeleton v-if="loading" />
    <div v-else-if="loadErr" class="banner err">{{ loadErr }}</div>
    <template v-else>
      <div class="card" style="border-color: var(--warn)">
        <h3>归档世界</h3>
        <p class="small">归档后变为只读，可以随时恢复。归档和恢复在「基本信息」页操作。</p>
        <router-link class="btn sm" style="text-decoration: none" :to="{ name: 'settings-basic', params: { world: wid } }">去基本信息页</router-link>
      </div>

      <div v-for="p in pending" :key="p.job_id" class="banner err" style="margin-top: 12px" role="alert">
        <div class="row">
          <b>清除申请等待执行</b>
          <span>{{ p.created_by_name ?? '某位所有者' }} 在 {{ fmtTime(p.created_at) }} 申请清除这个世界，将在 <b>{{ fmtTime(p.runs_after) }}</b> 之后执行。</span>
          <button class="btn sm pri" style="margin-left: auto" :disabled="busy" @click="cancelTarget = p">取消清除</button>
        </div>
      </div>

      <div class="card" style="margin-top: 12px; border-color: var(--err)">
        <h3 style="color: var(--err)">清除世界</h3>
        <ul class="small" style="margin: 0 0 8px; padding-left: 18px">
          <li>清除会永久删除这个世界的全部书、章节、设定、关系、地图和密钥，<b>无法恢复</b>。</li>
          <li>提交申请后有 <b>24 小时等待期</b>，期间世界自动归档（只读）。</li>
          <li>系统会通知世界的其他所有者，任何一位所有者都可以在等待期内取消。</li>
          <li>建议先在「导入导出」里导出一份备份。</li>
        </ul>
        <template v-if="pending.length"><p class="small muted">已有等待执行的申请，不能重复提交。</p></template>
        <div v-else class="row">
          <input v-model="typed" class="input" style="width: 240px; max-width: 100%" :placeholder="world.current?.name" :disabled="readonly" aria-label="输入世界名确认" />
          <button class="btn sm" style="color: var(--err)" :disabled="readonly || !matches || busy" @click="request">申请清除</button>
          <span class="small muted">输入世界名确认</span>
        </div>
      </div>
    </template>
    <ConfirmDialog v-model:show="showCancel" title="取消清除申请？" content="世界会继续保留；如果申请前它没有归档，会同时恢复为正常状态。" ok-text="取消清除" :loading="busy" @ok="cancel" />
  </SettingsFrame>
</template>
