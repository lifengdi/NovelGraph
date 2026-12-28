<script setup lang="ts">
// 编辑章纲：对照 demo/app8.js editChapterOutline()。GET /chapters/{id} 取最新 version，PUT 带 If-Match。
import { reactive, ref, watch } from 'vue'
import { NModal, useMessage } from 'naive-ui'
import { api, ConflictError } from '@/api/client'
import EntityPicker from '../EntityPicker.vue'
import { errText } from './util'

interface Full { id: string; no: number; title: string | null; outline: string | null; hook: string | null; requirements: string[] | null; pov_entity: string | null; target_words: number | null; version: number }
const show = defineModel<boolean>('show', { required: true })
const props = defineProps<{ worldId: string; chapterId: string | null }>()
const emit = defineEmits<{ saved: []; conflict: [] }>()
const msg = useMessage()
const cur = ref<Full | null>(null)
const form = reactive({ title: '', outline: '', hook: '', req: '', target: '' as string | number })
const pov = ref<string | null>(null)
const povName = ref('')
const err = ref('')
const busy = ref(false)
const loading = ref(false)

watch(show, async (v) => {
  if (!v || !props.chapterId) return
  err.value = ''
  loading.value = true
  cur.value = null
  try {
    const c = await api.get<Full>(`/worlds/${props.worldId}/chapters/${props.chapterId}`)
    cur.value = c
    Object.assign(form, { title: c.title ?? '', outline: c.outline ?? '', hook: c.hook ?? '', req: (c.requirements ?? []).join('\n'), target: c.target_words ?? '' })
    pov.value = c.pov_entity
    povName.value = ''
    if (c.pov_entity) {
      try {
        povName.value = (await api.get<{ name: string }>(`/worlds/${props.worldId}/entities/${c.pov_entity}`, { quiet: true })).name
      } catch {
        povName.value = c.pov_entity
      }
    }
  } catch (e) {
    err.value = errText(e)
  } finally {
    loading.value = false
  }
})

async function submit() {
  const c = cur.value
  if (!c) return
  if (!form.outline.trim()) return (err.value = '请填本章事件')
  busy.value = true
  err.value = ''
  try {
    await api.put(`/worlds/${props.worldId}/chapters/${c.id}`, {
      title: form.title.trim() || null, outline: form.outline.trim(), hook: form.hook.trim() || null,
      requirements: form.req.split('\n').map((x) => x.trim()).filter(Boolean),
      target_words: form.target === '' ? null : Number(form.target), pov_entity: pov.value,
    }, { version: c.version })
    msg.success('章纲已保存')
    show.value = false
    emit('saved')
  } catch (e) {
    if (e instanceof ConflictError) {
      show.value = false
      emit('conflict')
    } else err.value = errText(e)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <NModal v-model:show="show" :mask-closable="false">
    <div>
      <form class="card" style="width: 580px; max-height: 90vh; overflow: auto" @submit.prevent="submit">
        <h2>编辑第 {{ cur?.no ?? '…' }} 章章纲</h2>
        <div v-if="loading" class="muted">加载中…</div>
        <template v-if="cur">
          <label class="field"><span>章名</span><input v-model="form.title" class="input" /></label>
          <label class="field"><span>本章事件 *</span><textarea v-model="form.outline" class="input" rows="3" /></label>
          <label class="field"><span>章末钩子</span><input v-model="form.hook" class="input" /></label>
          <label class="field"><span>写作要求（每行一条）</span><textarea v-model="form.req" class="input" rows="3" /></label>
          <div class="grid g2" style="gap: 0 10px">
            <div class="field">
              <span>视角人物</span>
              <div v-if="pov && povName" class="row" style="gap: 6px"><span class="tag" style="margin: 0">{{ povName }}</span><button type="button" class="btn sm" @click="pov = null">更换</button></div>
              <EntityPicker v-else v-model="pov" :world-id="worldId" type="人物" />
            </div>
            <label class="field"><span>目标字数</span><input v-model="form.target" class="input" type="number" min="0" /></label>
          </div>
        </template>
        <div class="err-text">{{ err }}</div>
        <div class="row"><button class="btn pri" type="submit" :disabled="busy || !cur">保存</button><button class="btn" type="button" @click="show = false">取消</button></div>
      </form>
    </div>
  </NModal>
</template>
