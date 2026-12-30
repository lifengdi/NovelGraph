<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useMessage } from 'naive-ui'
import { api } from '@/api/client'
import { useWorldStore } from '@/stores/world'
import SettingsFrame from '@/components/fd/B/SettingsFrame.vue'
import TypeMultiSelect from '@/components/fd/B/TypeMultiSelect.vue'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import EmptyState from '@/components/EmptyState.vue'
import { deepEq, errText } from '@/components/fd/B/util'

interface Rel { name: string; symmetric: boolean; temporal: boolean; exclusive: boolean; src_types: string[]; dst_types: string[]; color: string; n_relations?: number; isNew?: boolean }

const world = useWorldStore()
const msg = useMessage()
const wid = computed(() => world.current!.id)
const rows = ref<Rel[]>([])
const saved = ref<Rel[]>([])
const typeNames = ref<string[]>([])
const loading = ref(true)
const loadErr = ref('')
const saving = ref(false)
const newName = ref('')
const readonly = computed(() => !world.isOwner)
const strip = (r: Rel) => ({ name: r.name, symmetric: r.symmetric, temporal: r.temporal, exclusive: r.exclusive, src_types: r.src_types, dst_types: r.dst_types, color: r.color })
const dirty = computed(() => !deepEq(rows.value.map(strip), saved.value.map(strip)))

async function load() {
  loading.value = true
  loadErr.value = ''
  try {
    const [rel, sch] = await Promise.all([api.get<Rel[]>(`/worlds/${wid.value}/relation-types`), api.get<{ type_name: string }[]>(`/worlds/${wid.value}/schemas`)])
    saved.value = rel
    rows.value = JSON.parse(JSON.stringify(rel))
    typeNames.value = sch.map((s) => s.type_name)
  } catch (e) {
    loadErr.value = errText(e)
  } finally {
    loading.value = false
  }
}
onMounted(load)

function add() {
  const n = newName.value.trim()
  if (!n) return
  if (rows.value.some((r) => r.name === n)) return msg.warning('已有同名关系类型')
  rows.value.push({ name: n, symmetric: false, temporal: true, exclusive: false, src_types: [], dst_types: [], color: '#888888', n_relations: 0, isNew: true })
  newName.value = ''
}
function remove(i: number) {
  rows.value.splice(i, 1)
}
async function save() {
  saving.value = true
  try {
    await api.put(`/worlds/${wid.value}/relation-types`, rows.value.map(strip))
    msg.success('已保存')
    await load()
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
    <div v-else class="card">
      <EmptyState v-if="!rows.length" title="还没有关系类型" hint="在下面添加第一个。" />
      <div v-else style="overflow-x: auto">
        <table aria-label="关系类型">
          <thead>
            <tr><th>关系</th><th>颜色</th><th>双向</th><th style="min-width: 90px">必须带章节区间</th><th style="min-width: 90px">互斥（同一时间只能一个）</th><th>允许的起点</th><th>允许的终点</th><th>使用次数</th><th></th></tr>
          </thead>
          <tbody>
            <tr v-for="(r, i) in rows" :key="r.name">
              <td style="white-space: nowrap"><b>{{ r.name }}</b></td>
              <td><input v-model="r.color" type="color" :disabled="readonly" :aria-label="`${r.name} 的颜色`" style="width: 36px; max-width: 100%; height: 26px; padding: 0; border: 1px solid var(--line); background: none" /></td>
              <td><input v-model="r.symmetric" type="checkbox" :disabled="readonly" :aria-label="`${r.name} 双向`" /></td>
              <td><input v-model="r.temporal" type="checkbox" :disabled="readonly" :aria-label="`${r.name} 必须带章节区间`" /></td>
              <td><input v-model="r.exclusive" type="checkbox" :disabled="readonly" :aria-label="`${r.name} 互斥`" /></td>
              <td><TypeMultiSelect v-model="r.src_types" :options="typeNames" :disabled="readonly" :label="`${r.name} 起点类型`" /></td>
              <td><TypeMultiSelect v-model="r.dst_types" :options="typeNames" :disabled="readonly" :label="`${r.name} 终点类型`" /></td>
              <td style="white-space: nowrap">{{ r.n_relations ?? 0 }}</td>
              <td style="white-space: nowrap">
                <button class="btn sm" style="color: var(--err)" :disabled="readonly || (r.n_relations ?? 0) > 0" :title="(r.n_relations ?? 0) > 0 ? '还有关系在使用，不能删除' : ''" @click="remove(i)">删除</button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-if="!readonly" class="row" style="margin-top: 8px">
        <input v-model="newName" class="input" style="width: 200px; max-width: 100%" maxlength="30" placeholder="新关系类型" aria-label="新关系类型" @keydown.enter="add" />
        <button class="btn sm pri" @click="add">＋ 添加</button>
      </div>
      <p class="small muted">起点 / 终点留空表示不限类型。已有关系在使用的类型不能删除；改名请新建后迁移。</p>
      <div class="row">
        <button class="btn pri" :disabled="readonly || !dirty || saving" @click="save">{{ saving ? '保存中…' : '保存' }}</button>
        <button class="btn" :disabled="!dirty" @click="load">还原</button>
        <span v-if="dirty" class="pill p-warn">有未保存的修改</span>
      </div>
    </div>
  </SettingsFrame>
</template>
