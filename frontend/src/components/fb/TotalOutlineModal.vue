<script setup lang="ts">
// 编辑总纲：对照 demo/app8.js editTotal()。PUT /worlds/{w}/books/{id}，If-Match = book.version。
import { reactive, ref, watch } from 'vue'
import { NModal, useMessage } from 'naive-ui'
import { api, ConflictError } from '@/api/client'
import { errText } from './util'

export interface BookOutline {
  id: string; name: string; version: number; core: string | null; theme: string | null; main_line: string | null
  sub_lines: { name: string; text: string }[] | null; writing_rules: string[] | null
}
const show = defineModel<boolean>('show', { required: true })
const props = defineProps<{ worldId: string; book: BookOutline | null }>()
const emit = defineEmits<{ saved: []; conflict: [] }>()
const msg = useMessage()
const form = reactive({ core: '', theme: '', main: '', rules: '' })
const lines = ref<{ name: string; text: string }[]>([])
const err = ref('')
const busy = ref(false)

watch(show, (v) => {
  if (!v || !props.book) return
  const b = props.book
  Object.assign(form, { core: b.core ?? '', theme: b.theme ?? '', main: b.main_line ?? '', rules: (b.writing_rules ?? []).join('\n') })
  lines.value = (b.sub_lines ?? []).map((x) => ({ name: x.name ?? '', text: x.text ?? '' }))
  err.value = ''
})

async function submit() {
  if (!props.book) return
  busy.value = true
  err.value = ''
  try {
    await api.put(`/worlds/${props.worldId}/books/${props.book.id}`, {
      core: form.core.trim(), theme: form.theme.trim(), main_line: form.main.trim(),
      sub_lines: lines.value.filter((l) => l.name.trim() || l.text.trim()).map((l) => ({ name: l.name.trim(), text: l.text.trim() })),
      writing_rules: form.rules.split('\n').map((x) => x.trim()).filter(Boolean),
    }, { version: props.book.version })
    msg.success('总纲已保存')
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
      <form class="card" style="width: 640px; max-height: 90vh; overflow: auto" @submit.prevent="submit">
        <h2>编辑总纲 · {{ book?.name }}</h2>
        <label class="field"><span>一句话核心</span><textarea v-model="form.core" class="input" rows="2" /></label>
        <label class="field"><span>主题</span><input v-model="form.theme" class="input" /></label>
        <label class="field"><span>主线</span><textarea v-model="form.main" class="input" rows="3" /></label>
        <div class="field">
          <span>副线（名称 + 说明）</span>
          <div v-for="(l, i) in lines" :key="i" class="row" style="margin-bottom: 6px; flex-wrap: nowrap">
            <input v-model="l.name" class="input" style="width: 150px" placeholder="名称" />
            <input v-model="l.text" class="input" placeholder="说明" />
            <button type="button" class="btn sm" aria-label="删除这条副线" @click="lines.splice(i, 1)">✕</button>
          </div>
          <button type="button" class="btn sm" @click="lines.push({ name: '', text: '' })">＋ 添加副线</button>
        </div>
        <label class="field"><span>写作总规则（每行一条）</span><textarea v-model="form.rules" class="input" rows="4" /></label>
        <div class="err-text">{{ err }}</div>
        <div class="row"><button class="btn pri" type="submit" :disabled="busy">保存</button><button class="btn" type="button" @click="show = false">取消</button></div>
      </form>
    </div>
  </NModal>
</template>
