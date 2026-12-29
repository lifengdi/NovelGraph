<script setup lang="ts">
// 关闭正文加密：确认 → 开始 → 进度（可暂停、断点续做）→ 完成；还没写回明文时可取消。
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useMessage } from 'naive-ui'
import type { World } from '@/api/types'
import { useKeyringStore } from '@/stores/keyring'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import { errText } from '@/components/fd/B/util'
import { beginDecrypt, cancelDecrypt, decryptCount, fetchDecryptTodo, finishDecrypt, runDecrypt, type DecryptProgress } from './decrypt'

const props = defineProps<{ world: World & { decryption?: unknown }; hasBodies: boolean }>()
const emit = defineEmits<{ changed: [] }>()
const ring = useKeyringStore()
const msg = useMessage()

const active = computed(() => !!props.world.decryption)
const remaining = ref<number | null>(null)
const prog = ref<DecryptProgress | null>(null)
const running = ref(false)
const err = ref('')
const showBegin = ref(false)
const showCancel = ref(false)
const ack = ref(false)
const busy = ref(false)
let ctl: AbortController | null = null

const pct = computed(() => (prog.value && prog.value.total ? Math.round((prog.value.done / prog.value.total) * 100) : 0))
const blocked = computed(() => {
  if (!ring.unlocked) return '先解锁加密口令（浏览器要用世界密钥解密正文）'
  if (props.world.rotation || props.world.rotation_required) return '先完成密钥轮换'
  return ''
})

async function refresh() {
  if (!active.value) return
  try {
    remaining.value = decryptCount(await fetchDecryptTodo(props.world.id))
  } catch (e) {
    err.value = errText(e)
  }
}
onMounted(refresh)
onBeforeUnmount(() => ctl?.abort())

async function start() {
  busy.value = true
  err.value = ''
  try {
    await beginDecrypt(props.world.id)
    showBegin.value = false
    emit('changed')
    await run()
  } catch (e) {
    err.value = errText(e)
  } finally {
    busy.value = false
  }
}

async function run() {
  if (blocked.value) return void (err.value = blocked.value)
  running.value = true
  err.value = ''
  ctl = new AbortController()
  try {
    await runDecrypt(props.world.id, (p) => (prog.value = p), ctl.signal)
    await finishDecrypt(props.world.id)
    msg.success('已关闭正文加密：正文现在以明文保存')
    emit('changed')
  } catch (e) {
    if ((e as Error).name === 'AbortError') msg.info('已暂停，可以随时继续')
    else err.value = errText(e)
  } finally {
    running.value = false
    ctl = null
    await refresh()
  }
}

async function doCancel() {
  busy.value = true
  try {
    await cancelDecrypt(props.world.id)
    showCancel.value = false
    msg.success('已取消，世界保持加密')
    emit('changed')
  } catch (e) {
    err.value = errText(e)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="dec">
    <template v-if="!active">
      <div class="row">
        <button class="btn sm danger-outline" :disabled="!!blocked" :title="blocked" @click="showBegin = true">关闭正文加密…</button>
        <span class="small muted">{{ blocked || '已有正文也可以关闭：浏览器逐章解密后改存明文，可以随时暂停、接着做。' }}</span>
      </div>
    </template>
    <div v-else class="box">
      <div class="row" style="justify-content: space-between">
        <b>正在关闭正文加密</b>
        <span v-if="remaining != null && !running" class="small muted">还剩 {{ remaining }} 项密文</span>
      </div>
      <div class="bar"><div :style="{ width: (running ? pct : remaining === 0 ? 100 : 0) + '%' }" /></div>
      <div class="small muted">{{ running ? `${prog?.label ?? '准备中…'}（${prog?.done ?? 0} / ${prog?.total ?? '…'}）` : '期间只能写明文；完成前不要切换设备上的加密口令。' }}</div>
      <div class="row" style="margin-top: 8px">
        <button v-if="!running" class="btn sm pri" :disabled="!!blocked" :title="blocked" @click="run">{{ remaining === 0 ? '完成' : '继续' }}</button>
        <button v-else class="btn sm" @click="ctl?.abort()">暂停</button>
        <button v-if="!running" class="btn sm" @click="showCancel = true">取消</button>
      </div>
    </div>
    <div v-if="err" class="err-text">{{ err }}</div>

    <ConfirmDialog v-model:show="showBegin" title="关闭这个世界的正文加密？" ok-text="开始关闭" danger :loading="busy" :ok-disabled="!ack" @ok="start">
      <ul class="small" style="padding-left: 18px; margin: 0 0 10px">
        <li>浏览器会逐章解密正文、历史版本、事件摘要和状态说明，再以<b>明文</b>存到云端。</li>
        <li>之后云端（以及能访问数据库和备份的人）都能看到正文，正文也可以在云端检索。</li>
        <li>AI 生成的章节摘要和所有成员的问答历史会被删除（可以重新生成）。</li>
        <li>全部成员的世界密钥会删除；以后想重新加密，需要新建加密世界。</li>
        <li>可以暂停，关掉页面后回来能接着做；还没有写回任何明文时可以取消。</li>
      </ul>
      <label class="small row" style="gap: 6px"><input v-model="ack" type="checkbox" /> 我明白正文将不再加密</label>
    </ConfirmDialog>
    <ConfirmDialog v-model:show="showCancel" title="取消关闭加密？" content="只有还没有任何章节写回明文时才能取消；否则请继续完成。" ok-text="取消关闭" :loading="busy" @ok="doCancel" />
  </div>
</template>

<style scoped>
.dec { margin-top: 8px; }
.box { border: 1px solid var(--line); border-radius: 10px; padding: 12px; background: var(--panel2); }
.bar { height: 8px; border-radius: 4px; background: var(--line); overflow: hidden; margin: 8px 0 6px; }
.bar > div { height: 100%; background: var(--brand); transition: width .3s; }
.danger-outline { color: var(--err); border-color: color-mix(in srgb, var(--err) 40%, var(--line)); }
.danger-outline:hover:not(:disabled) { background: var(--errbg); border-color: var(--err); }
</style>
