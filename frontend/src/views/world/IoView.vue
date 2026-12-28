<script setup lang="ts">
// 导入导出（演示页 index.html #p-io）。
import { ref } from 'vue'
import ImportPanel from '@/components/fd/E/ImportPanel.vue'
import ExportPanel from '@/components/fd/E/ExportPanel.vue'
import ExportJobs from '@/components/fd/E/ExportJobs.vue'

const jobs = ref<InstanceType<typeof ExportJobs> | null>(null)
</script>

<template>
  <div>
    <h2>导入导出</h2>
    <div class="grid g2" style="align-items: start">
      <ImportPanel />
      <ExportPanel @submitted="jobs?.load()" />
    </div>
    <ExportJobs ref="jobs" style="margin-top: 14px" />
  </div>
</template>
