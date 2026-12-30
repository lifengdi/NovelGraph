<script setup lang="ts">
import USelect from '@/components/ui/USelect.vue'
// 连接与模型：我的设备（令牌只显示一次、吊销即断开）与每台设备的模型配置。对照 demo drawAiSet「连接与模型」。
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useMessage } from 'naive-ui'
import { api } from '@/api/client'
import EmptyState from '@/components/EmptyState.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'

interface Cfg { chat_model?: string; num_ctx?: number; keep_alive?: string; max_loaded?: number; night_window?: string; [k: string]: unknown }
interface Device { id: string; name: string; scopes: string[]; config: Cfg; last_seen: string | null; revoked_at: string | null; created_at: string }

defineProps<{ worldId: string }>()
const msg = useMessage()
const devices = ref<Device[]>([])
const loading = ref(true)
const err = ref('')
const MODELS = ['qwen3:4b', 'qwen3:8b', 'qwen3:14b', 'deepseek-r1:8b', 'llama3.1:8b']
const GB: Record<string, number> = { 'qwen3:4b': 3, 'qwen3:8b': 6, 'qwen3:14b': 10, 'deepseek-r1:8b': 6, 'llama3.1:8b': 6 }
const SCOPE_TXT: Record<string, string> = { tasks: '领取任务', 'chapters:read': '读章节密文', 'suggestions:write': '提交建议' }
let timer: number | undefined

async function load() {
  try {
    devices.value = await api.get<Device[]>('/me/devices')
    err.value = ''
  } catch (e) {
    err.value = (e as Error).message
  } finally {
    loading.value = false
  }
}
onMounted(() => {
  void load()
  timer = window.setInterval(load, 15000)
})
onBeforeUnmount(() => window.clearInterval(timer))

const alive = computed(() => devices.value.filter((d) => !d.revoked_at))
const online = (d: Device) => !d.revoked_at && !!d.last_seen && Date.now() - new Date(d.last_seen).getTime() < 120_000
function ago(s: string | null) {
  if (!s) return '从未连接'
  const sec = Math.max(0, (Date.now() - new Date(s).getTime()) / 1000)
  if (sec < 60) return `${Math.round(sec)} 秒前`
  if (sec < 3600) return `${Math.round(sec / 60)} 分钟前`
  if (sec < 86400) return `${Math.round(sec / 3600)} 小时前`
  return `${Math.round(sec / 86400)} 天前`
}

// ---- 添加设备（令牌只显示一次） ----
const adding = ref(false)
const newName = ref('')
const token = ref('')
const busy = ref(false)
async function create() {
  if (!newName.value.trim()) return
  busy.value = true
  try {
    const r = await api.post<{ id: string; token: string }>('/me/devices', { name: newName.value.trim(), config: { chat_model: 'qwen3:8b', model: 'qwen3:8b', embed_model: 'bge-m3', num_ctx: 8192, keep_alive: '10m', max_loaded: 1 } })
    token.value = r.token
    newName.value = ''
    await load()
  } catch (e) {
    msg.error((e as Error).message)
  } finally {
    busy.value = false
  }
}
function closeToken() {
  token.value = ''
  adding.value = false
}
const copy = async () => {
  await navigator.clipboard?.writeText(token.value).catch(() => undefined)
  msg.success('已复制')
}

// ---- 吊销 ----
const revoking = ref<Device | null>(null)
const showRevoke = computed({ get: () => !!revoking.value, set: (v) => !v && (revoking.value = null) })
async function revoke() {
  const d = revoking.value
  if (!d) return
  try {
    await api.del(`/me/devices/${d.id}`)
    msg.success('令牌已吊销，该设备立即断开')
  } catch (e) {
    msg.error((e as Error).message)
  }
  revoking.value = null
  await load()
}

// ---- 设备配置 ----
const editing = ref<string | null>(null)
const form = ref<Cfg>({})
const nightFrom = ref('00:00')
const nightTo = ref('07:00')
const nightOn = ref(false)
function edit(d: Device) {
  editing.value = d.id
  form.value = { chat_model: 'qwen3:8b', num_ctx: 8192, keep_alive: '10m', max_loaded: 1, ...d.config }
  const m = /^(\d\d:\d\d)-(\d\d:\d\d)$/.exec(d.config.night_window ?? '')
  nightOn.value = !!m
  if (m) [nightFrom.value, nightTo.value] = [m[1], m[2]]
}
async function saveCfg(d: Device) {
  const cfg: Cfg = { ...d.config, ...form.value, model: form.value.chat_model, embed_model: 'bge-m3', night_window: nightOn.value ? `${nightFrom.value}-${nightTo.value}` : '' }
  try {
    await api.put(`/me/devices/${d.id}`, { config: cfg })
    msg.success('已保存，Worker 下一次心跳时生效')
    editing.value = null
    await load()
  } catch (e) {
    msg.error((e as Error).message)
  }
}
</script>

<template>
  <div class="grid g2">
    <div class="card">
      <h3>本地 Worker</h3>
      <div class="kv" style="grid-template-columns: 90px 1fr">
        <div>状态</div>
        <div><span v-if="alive.some(online)" class="pill p-ok">● 在线</span><span v-else class="pill p-warn">● 未在线</span>
          <span class="muted small"> 最后心跳 {{ ago(alive.map((d) => d.last_seen).filter(Boolean).sort().at(-1) ?? null) }}</span></div>
        <div>连接方式</div><div>Worker 主动连到云端（WSS），本机不开端口</div>
        <div>Ollama</div><div><code>http://127.0.0.1:11434</code> <span class="muted small">只监听本机</span></div>
      </div>
      <h3 style="margin-top: 14px">我的设备 <span class="muted small">令牌只属于你，别人看不到</span></h3>
      <div v-if="err" class="banner err">{{ err }}</div>
      <EmptyState v-else-if="!loading && !alive.length" title="还没有设备" hint="添加设备后，在你自己的电脑上运行 Worker，问答和 AI 抽取才能工作。" />
      <div v-for="d in alive" :key="d.id" class="sug">
        <div class="row">
          <b>{{ d.name }}</b>
          <span class="pill" :class="online(d) ? 'p-ok' : ''">{{ online(d) ? '在线' : '离线' }}</span>
          <span class="muted small">最后在线 {{ ago(d.last_seen) }}</span>
          <span style="margin-left: auto" class="row">
            <button class="btn sm" @click="editing === d.id ? (editing = null) : edit(d)">{{ editing === d.id ? '收起' : '模型配置' }}</button>
            <button class="btn sm" style="color: var(--err)" @click="revoking = d">吊销</button>
          </span>
        </div>
        <div class="small muted" style="margin-top: 4px">权限：{{ d.scopes.map((s) => SCOPE_TXT[s] ?? s).join('、') }} · {{ d.config.chat_model ?? '默认模型' }}</div>
        <div v-if="editing === d.id" class="kv" style="align-items: center; margin-top: 10px; grid-template-columns: 90px 1fr">
          <div>对话模型</div>
          <div><USelect v-model="form.chat_model" inline><option v-for="m in MODELS" :key="m">{{ m }}</option></USelect>
            <span class="muted small"> 估算内存 {{ GB[form.chat_model ?? ''] ?? 6 }} GB（Q4）+ 向量模型约 1.2 GB</span></div>
          <div>向量模型</div><div><b>bge-m3</b>（1024 维）<span class="muted small">一期固定，不可更换</span></div>
          <div>上下文</div><div><input v-model.number="form.num_ctx" class="btn" type="number" min="2048" step="1024" style="width: 100px; max-width: 100%" /> token</div>
          <div>常驻内存</div><div><USelect v-model="form.keep_alive" inline><option v-for="k in ['0', '5m', '10m', '30m', '-1']" :key="k">{{ k }}</option></USelect> <span class="muted small">-1 = 一直常驻</span></div>
          <div>同时加载</div><div><input v-model.number="form.max_loaded" class="btn" type="number" min="1" max="4" style="width: 70px; max-width: 100%" /> 个模型 <span class="muted small">本机内存紧，建议 1</span></div>
          <div>夜间窗口</div><div><label><input v-model="nightOn" type="checkbox" /> 批量任务只在</label> <input v-model="nightFrom" class="btn" type="time" /> – <input v-model="nightTo" class="btn" type="time" /> 运行</div>
          <div></div><div><button class="btn sm pri" @click="saveCfg(d)">保存配置</button></div>
        </div>
      </div>
      <button class="btn sm" style="margin-top: 8px" @click="adding = true">＋ 添加设备</button>
    </div>
    <div class="card">
      <h3>模型</h3>
      <div class="kv" style="grid-template-columns: 90px 1fr">
        <div>对话模型</div><div>每台设备单独选择（左侧「模型配置」）；默认 qwen3:8b</div>
        <div>向量模型</div><div><b>bge-m3</b>（1024 维）<span class="muted small">一期固定，不可更换</span></div>
        <div>数据流向</div><div>问题、回答、摘要先在浏览器或 Worker 里用世界密钥加密，再经云端转发；云端只见密文。</div>
        <div>正文向量</div><div>只存在你自己的电脑上，不上传。</div>
      </div>
      <p class="small muted" style="margin-top: 10px">在新设备上运行：<code>novelgraph-worker login &lt;服务器地址&gt;</code>，粘贴上面生成的令牌。</p>
    </div>
  </div>

  <div v-if="adding" class="card" style="position: fixed; z-index: 50; left: 50%; top: 20%; transform: translateX(-50%); width: 460px; max-width: calc(100vw - 24px); max-height: 80vh; overflow: auto; box-shadow: var(--shadow)" role="dialog" aria-label="添加设备">
    <template v-if="!token">
      <h3>添加设备</h3>
      <p class="small muted">给这台电脑起个名字，方便以后辨认。权限为：领取任务、读章节密文、提交建议。</p>
      <input v-model="newName" class="input" placeholder="例如：MacBook Pro（书房）" maxlength="60" @keyup.enter="create" />
      <div class="row" style="justify-content: flex-end; margin-top: 12px"><button class="btn" @click="adding = false">取消</button><button class="btn pri" :disabled="busy || !newName.trim()" @click="create">生成令牌</button></div>
    </template>
    <template v-else>
      <h3>设备令牌 <span class="pill p-warn">只显示这一次</span></h3>
      <div class="fp mono" style="word-break: break-all; word-spacing: 0; font-size: 13px" data-test="token">{{ token }}</div>
      <p class="small muted">关闭后无法再看到。丢了就吊销并重新生成。</p>
      <div class="row" style="justify-content: flex-end"><button class="btn" @click="copy">复制</button><button class="btn pri" @click="closeToken">我已保存</button></div>
    </template>
  </div>
  <ConfirmDialog v-model:show="showRevoke" title="吊销设备令牌" :content="`吊销后「${revoking?.name}」会立即断开，且不能恢复。确定吊销？`" ok-text="吊销" danger @ok="revoke" />
</template>
