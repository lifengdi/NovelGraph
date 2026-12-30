<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useMessage } from 'naive-ui'
import { api } from '@/api/client'
import AdminFrame from '@/components/fd/D/AdminFrame.vue'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import { errText, fmtBytes } from '@/components/fd/D/util'

interface Info { object_store_bytes: number; rate_limits: { global_per_minute: number; ask_per_minute: number; export_per_hour: number } }
const msg = useMessage()
const loading = ref(true)
const loadErr = ref('')
const saving = ref(false)
const saveErr = ref('')
const info = ref<Info | null>(null)

// 后端 system_setting 是键值表，未设置的键用这里的默认值显示；保存时整组写回。
const blank = () => ({
  site_name: 'NovelGraph',
  allow_register: false,
  session_ttl_hours: 12,
  login_lock: { attempts: 5, minutes: 15 },
  object_store: { type: 'S3 兼容', endpoint: '', region: '', bucket: '' },
  ai_defaults: { provider: '', model: '' },
  backup_schedule: { enabled: true, time: '03:00', retention: 14 },
  audit_retention_days: 365,
  webhook_url: '',
})
const form = reactive(blank())
let orig = ''
const snapshot = () => JSON.stringify(form)
const dirty = computed(() => snapshot() !== orig)

function merge(raw: Record<string, unknown>) {
  const d = blank() as Record<string, unknown>
  for (const k of Object.keys(d)) {
    const v = raw[k]
    if (v === undefined || v === null) continue
    d[k] = typeof d[k] === 'object' ? { ...(d[k] as object), ...(v as object) } : v
  }
  Object.assign(form, d)
  orig = snapshot()
}

async function load() {
  loading.value = true
  loadErr.value = ''
  try {
    const [s, i] = await Promise.all([api.get<Record<string, unknown>>('/admin/settings'), api.get<Info>('/admin/info')])
    merge(s)
    info.value = i
  } catch (e) {
    loadErr.value = errText(e)
  } finally {
    loading.value = false
  }
}

function check(): string {
  if (!form.site_name.trim()) return '站点名称不能为空'
  if (!(form.session_ttl_hours >= 1 && form.session_ttl_hours <= 720)) return '会话时长需在 1–720 小时之间'
  if (!(form.login_lock.attempts >= 1) || !(form.login_lock.minutes >= 1)) return '登录锁定的次数和分钟数都要大于 0'
  if (!(form.audit_retention_days >= 30)) return '审计保留不能少于 30 天'
  if (form.webhook_url && !/^https?:\/\//.test(form.webhook_url)) return 'Webhook 要以 http:// 或 https:// 开头'
  return ''
}

async function save() {
  saveErr.value = check()
  if (saveErr.value) return
  saving.value = true
  try {
    const out = await api.put<Record<string, unknown>>('/admin/settings', JSON.parse(snapshot()))
    merge(out)
    msg.success('系统设置已保存')
  } catch (e) {
    saveErr.value = errText(e)
  } finally {
    saving.value = false
  }
}
const reset = () => merge(JSON.parse(orig))

onMounted(load)
</script>

<template>
  <AdminFrame>
    <LoadingSkeleton v-if="loading" />
    <div v-else-if="loadErr" class="banner err">{{ loadErr }} <button class="btn sm" @click="load">重试</button></div>
    <form v-else class="card" @submit.prevent="save">
      <div class="kv" style="align-items: center; grid-template-columns: 130px 1fr">
        <div>站点名称</div>
        <div><input v-model="form.site_name" class="input" style="max-width: 320px" aria-label="站点名称" /></div>
        <div>开放注册</div>
        <div><label><input v-model="form.allow_register" type="checkbox" /> 允许没有邀请的人注册（默认关）</label></div>
        <div>会话时长</div>
        <div><input v-model.number="form.session_ttl_hours" class="input" type="number" min="1" max="720" style="width: 90px; max-width: 100%" aria-label="会话时长" /> 小时</div>
        <div>登录锁定</div>
        <div>
          连续失败 <input v-model.number="form.login_lock.attempts" class="input" type="number" min="1" style="width: 70px; max-width: 100%" aria-label="失败次数" /> 次，锁定
          <input v-model.number="form.login_lock.minutes" class="input" type="number" min="1" style="width: 70px; max-width: 100%" aria-label="锁定分钟" /> 分钟
        </div>
        <div>对象存储</div>
        <div class="row" style="flex-wrap: wrap">
          <input v-model="form.object_store.type" class="input" style="width: 110px; max-width: 100%" aria-label="存储类型" placeholder="类型" />
          <input v-model="form.object_store.endpoint" class="input" style="width: 200px; max-width: 100%" aria-label="Endpoint" placeholder="Endpoint / 区域" />
          <input v-model="form.object_store.bucket" class="input" style="width: 160px; max-width: 100%" aria-label="桶" placeholder="桶名" />
          <span class="muted small">当前占用 {{ fmtBytes(info?.object_store_bytes) }}</span>
        </div>
        <div>默认 AI</div>
        <div class="row">
          <input v-model="form.ai_defaults.provider" class="input" style="width: 160px; max-width: 100%" aria-label="默认 AI 提供方" placeholder="提供方（如 ollama）" />
          <input v-model="form.ai_defaults.model" class="input" style="width: 200px; max-width: 100%" aria-label="默认模型" placeholder="模型（如 qwen3:14b）" />
          <span class="muted small">新用户和新世界的 AI 默认值</span>
        </div>
        <div>备份计划</div>
        <div class="row">
          <label><input v-model="form.backup_schedule.enabled" type="checkbox" /> 每天自动备份</label>
          <input v-model="form.backup_schedule.time" class="input" type="time" style="width: 110px; max-width: 100%" aria-label="备份时间" />
          <span>保留</span><input v-model.number="form.backup_schedule.retention" class="input" type="number" min="1" style="width: 70px; max-width: 100%" aria-label="备份保留天数" /><span>天</span>
        </div>
        <div>审计保留</div>
        <div><input v-model.number="form.audit_retention_days" class="input" type="number" min="30" style="width: 90px; max-width: 100%" aria-label="审计保留天数" /> 天</div>
        <div>Webhook</div>
        <div><input v-model="form.webhook_url" class="input" style="max-width: 420px" placeholder="https://…（系统事件通知，留空不发送）" aria-label="Webhook" /></div>
        <div>限流</div>
        <div class="small">
          <template v-if="info">每用户每分钟 {{ info.rate_limits.global_per_minute }} 次请求 · AI 问答每分钟 {{ info.rate_limits.ask_per_minute }} 次 · 导出每小时 {{ info.rate_limits.export_per_hour }} 次（部署配置，只读）</template>
        </div>
      </div>
      <div class="err-text">{{ saveErr }}</div>
      <div class="row">
        <button class="btn pri" :disabled="!dirty || saving">{{ saving ? '保存中…' : '保存' }}</button>
        <button type="button" class="btn" :disabled="!dirty || saving" @click="reset">还原</button>
        <span v-if="dirty" class="muted small">有未保存的修改</span>
      </div>
    </form>
  </AdminFrame>
</template>
