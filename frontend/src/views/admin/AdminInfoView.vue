<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { api } from '@/api/client'
import AdminFrame from '@/components/fd/D/AdminFrame.vue'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import { errText, fmtBytes } from '@/components/fd/D/util'

interface Info { app_version: string; git_sha?: string; build_at?: string; postgres: string; python: string; users: number; db_size_bytes: number; object_store_bytes: number; workers_online: number; pgvector: string | null; db_ok: boolean }
const info = ref<Info | null>(null)
const err = ref('')
async function load() {
  err.value = ''
  try {
    info.value = await api.get<Info>('/admin/info')
  } catch (e) {
    err.value = errText(e)
  }
}
const pg = (v: string) => v.split(',')[0]
onMounted(load)
</script>

<template>
  <AdminFrame>
    <div v-if="err" class="banner err">{{ err }} <button class="btn sm" @click="load">重试</button></div>
    <LoadingSkeleton v-else-if="!info" />
    <div v-else class="card">
      <div class="kv" style="grid-template-columns: 110px 1fr">
        <div>版本</div><div>NovelGraph {{ info.app_version }} · Python {{ info.python }}</div>
        <div>构建</div><div>{{ info.git_sha ? '提交 ' + info.git_sha : '本地开发' }}<template v-if="info.build_at"> · {{ new Date(info.build_at).toLocaleString() }}</template></div>
        <div>数据库</div><div>{{ pg(info.postgres) }}<template v-if="info.pgvector"> · pgvector {{ info.pgvector }}</template></div>
        <div>用户数</div><div>{{ info.users }}</div>
        <div>在线 Worker</div><div>{{ info.workers_online }} 台<span class="muted small">（3 分钟内有心跳）</span></div>
        <div>存储</div><div>数据库 {{ fmtBytes(info.db_size_bytes) }} · 对象存储 {{ fmtBytes(info.object_store_bytes) }}</div>
        <div>健康检查</div>
        <div>
          <span class="pill p-ok" style="margin-right: 6px">API 正常</span>
          <span class="pill" :class="info.db_ok ? 'p-ok' : 'p-err'">数据库 {{ info.db_ok ? '正常' : '异常' }}</span>
        </div>
      </div>
      <button class="btn sm" style="margin-top: 10px" @click="load">刷新</button>
    </div>
  </AdminFrame>
</template>
