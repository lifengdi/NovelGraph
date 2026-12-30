<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useMessage } from 'naive-ui'
import { api, ConflictError } from '@/api/client'
import { useWorldStore } from '@/stores/world'
import type { World } from '@/api/types'
import SettingsFrame from '@/components/fd/B/SettingsFrame.vue'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import { errText } from '@/components/fd/B/util'

const world = useWorldStore()
const msg = useMessage()
const GENRES = ['修仙', '玄幻', '仙侠', '武侠', '都市', '科幻', '历史', '悬疑', '奇幻']

const form = ref({ name: '', description: '', genre: '', calName: '', calEpoch: '' })
const info = ref<World | null>(null)
const saving = ref(false)
const confirmArchive = ref(false)
const archiving = ref(false)

const w = computed(() => world.current)
const archived = computed(() => !!w.value?.archived_at)
const readonly = computed(() => !world.isOwner)

function fill() {
  const c = world.current
  if (!c) return
  const cal = (c.calendar ?? {}) as Record<string, string>
  form.value = { name: c.name, description: c.description ?? '', genre: c.genre ?? '', calName: cal.name ?? '', calEpoch: cal.epoch ?? '' }
}

async function load() {
  info.value = null
  world.current = await api.get<World>(`/worlds/${world.current!.id}`)
  await world.loadWorlds()
  info.value = world.worlds.find((x) => x.id === world.current?.id) ?? world.current
  fill()
}

onMounted(() => void load())
watch(() => world.current?.id, () => void load())

const dirty = computed(() => {
  const c = world.current
  if (!c) return false
  const cal = (c.calendar ?? {}) as Record<string, string>
  const f = form.value
  return f.name !== c.name || f.description !== (c.description ?? '') || f.genre !== (c.genre ?? '') || f.calName !== (cal.name ?? '') || f.calEpoch !== (cal.epoch ?? '')
})

async function save() {
  const c = world.current!
  if (!form.value.name.trim()) return msg.warning('世界名不能为空')
  saving.value = true
  try {
    const f = form.value
    const calendar = { ...(c.calendar ?? {}), name: f.calName.trim(), epoch: f.calEpoch.trim() }
    const r = await api.put<World>(`/worlds/${c.id}`, { name: f.name.trim(), description: f.description, genre: f.genre.trim(), calendar }, { version: c.version })
    world.current = { ...c, ...r, role: c.role }
    await world.loadWorlds()
    fill()
    msg.success('已保存')
  } catch (e) {
    if (e instanceof ConflictError) await load()
    else msg.error(errText(e))
  } finally {
    saving.value = false
  }
}

async function setArchived(v: boolean) {
  archiving.value = true
  try {
    await api.post(`/worlds/${world.current!.id}/archive`, undefined, { query: { archived: v } })
    await load()
    confirmArchive.value = false
    msg.success(v ? '已归档' : '已恢复')
  } catch (e) {
    msg.error(errText(e))
  } finally {
    archiving.value = false
  }
}
</script>

<template>
  <SettingsFrame owner-only>
    <LoadingSkeleton v-if="!info || !w" />
    <template v-else>
      <div v-if="archived" class="banner">这个世界已归档：不出现在默认的世界列表里。可以在下方恢复。</div>
      <div class="card">
        <div class="kv" style="align-items: center; grid-template-columns: 100px 1fr">
          <div>世界名</div>
          <div><input v-model="form.name" class="input" maxlength="80" :disabled="readonly" aria-label="世界名" /></div>
          <div>简介</div>
          <div><textarea v-model="form.description" class="input" rows="3" :disabled="readonly" aria-label="简介" /></div>
          <div>题材预设</div>
          <div class="row">
            <input v-model="form.genre" class="input" style="width: 200px; max-width: 100%" list="fd-genres" :disabled="readonly" aria-label="题材" />
            <datalist id="fd-genres"><option v-for="g in GENRES" :key="g" :value="g" /></datalist>
            <span class="muted small">决定新建时默认的设定类型</span>
          </div>
          <div>世界历</div>
          <div class="row">
            <input v-model="form.calName" class="input" style="width: 140px; max-width: 100%" placeholder="如：修真历" :disabled="readonly" aria-label="历法名" />
            <span>元年 =</span>
            <input v-model="form.calEpoch" class="input" style="width: 200px; max-width: 100%" placeholder="如：主角入宗" :disabled="readonly" aria-label="元年事件" />
          </div>
          <div>书</div>
          <div>
            <span v-for="b in world.books" :key="b.id" class="tag">{{ b.name }}</span>
            <span v-if="!world.books.length" class="muted small">还没有书</span>
          </div>
          <div>统计</div>
          <div>{{ info.n_entities ?? 0 }} 个设定 · {{ info.n_books ?? 0 }} 本书 · 密钥版本 {{ w.key_version }} · {{ w.encrypt_body ? '正文已加密' : '正文未加密' }}</div>
          <div>你的角色</div>
          <div>{{ { owner: '所有者', editor: '编辑', viewer: '只读' }[w.role] }}</div>
        </div>
        <div class="row" style="margin-top: 12px">
          <button class="btn pri" :disabled="readonly || !dirty || saving" @click="save">{{ saving ? '保存中…' : '保存' }}</button>
          <button class="btn" :disabled="!dirty || saving" @click="fill">还原</button>
        </div>
      </div>

      <div class="card" style="margin-top: 12px; border-color: var(--warn)">
        <h3>{{ archived ? '恢复世界' : '归档世界' }}</h3>
        <p class="small">归档后变为只读，不出现在世界列表里，可以随时恢复。</p>
        <button v-if="archived" class="btn sm" :disabled="readonly || archiving" @click="setArchived(false)">恢复</button>
        <button v-else class="btn sm" :disabled="readonly" @click="confirmArchive = true">归档</button>
      </div>
      <ConfirmDialog v-model:show="confirmArchive" title="归档这个世界？" content="归档后世界变为只读，可以随时恢复。" ok-text="归档" :loading="archiving" @ok="setArchived(true)" />
    </template>
  </SettingsFrame>
</template>
