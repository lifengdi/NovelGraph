<script setup lang="ts">
// 存量校验报告：保存新 rev 后，按新定义检查已有设定；不自动改数据。
import type { SchemaReport } from './types'

defineProps<{ report: SchemaReport; world: string; rev?: number }>()
</script>

<template>
  <div class="card" style="margin-top: 12px" :style="{ borderColor: report.invalid ? 'var(--warn)' : 'var(--ok)' }" role="status">
    <div class="row">
      <h3 style="margin: 0">存量校验报告</h3>
      <span v-if="rev" class="muted small">按 Schema rev {{ rev }} 检查</span>
      <span class="pill" :class="report.invalid ? 'p-warn' : 'p-ok'">{{ report.invalid ? `${report.invalid} 条不合格` : '全部合格' }}</span>
      <span class="muted small">共检查 {{ report.checked }} 条「{{ report.type }}」设定</span>
    </div>
    <table v-if="report.items.length" style="margin-top: 8px">
      <thead><tr><th>设定</th><th>问题</th></tr></thead>
      <tbody>
        <tr v-for="it in report.items" :key="it.id">
          <td><router-link :to="`/w/${world}/entities/${it.id}`">{{ it.name }}</router-link></td>
          <td><span v-for="(e, i) in it.errors" :key="i" class="pill p-warn" style="margin-right: 4px">{{ e.field }}：{{ e.message }}</span></td>
        </tr>
      </tbody>
    </table>
    <p class="small muted" style="margin-bottom: 0">这只是报告，不会自动改已有数据；请到对应设定里补齐。</p>
  </div>
</template>
