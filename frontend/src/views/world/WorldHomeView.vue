<script setup lang="ts">
// 世界首页（骨架）：世界信息、密钥状态、书目。统计与最近修改等待领域接口接入，见 views/README.md。
import { computed } from 'vue'
import { useWorldStore } from '@/stores/world'
import EmptyState from '@/components/EmptyState.vue'

const world = useWorldStore()
const keyText = computed(
  () =>
    ({
      ready: '已解锁，可读写正文',
      plain: '本世界未开启正文加密',
      locked: '加密口令未解锁',
      waiting_owner: '等待所有者授权正文',
      loading: '正在取世界密钥…',
      verify_owner: '等待核对所有者安全码',
      owner_changed: '所有者安全码变化，已拦截',
      error: '密钥处理失败',
      idle: '',
    })[world.keyState],
)
</script>

<template>
  <div v-if="world.current">
    <h2>{{ world.current.name }}<span v-if="world.book"> · 《{{ world.book.name }}》</span></h2>
    <div class="grid g4">
      <div class="card stat"><div class="n">{{ world.current.n_books ?? world.books.length }}</div><div class="l">书</div></div>
      <div class="card stat"><div class="n">{{ world.current.n_entities ?? '—' }}</div><div class="l">设定</div></div>
      <div class="card stat"><div class="n">v{{ world.keyVersion }}</div><div class="l">密钥版本</div></div>
      <div class="card stat"><div class="n" style="font-size: 16px">{{ keyText }}</div><div class="l">正文密钥</div></div>
    </div>
    <div class="grid g2" style="margin-top: 14px">
      <div class="card">
        <h3>书目</h3>
        <EmptyState v-if="!world.books.length" title="还没有书" hint="用顶部「＋ 新建 → 书」创建。" />
        <table v-else>
          <tr v-for="b in world.books" :key="b.id" class="click" @click="world.selectBook(b.id)">
            <td>{{ b.seq }}</td>
            <td>《{{ b.name }}》</td>
            <td class="muted small">{{ b.summary }}</td>
          </tr>
        </table>
      </div>
      <div class="card">
        <h3>待处理</h3>
        <div class="muted small">最近修改、违规、AI 建议和同步变更：待领域接口接入。</div>
      </div>
    </div>
  </div>
</template>
