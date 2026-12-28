<script setup lang="ts">
import { reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { NModal, useMessage } from 'naive-ui'
import { useWorldStore } from '@/stores/world'
import { useKeyringStore } from '@/stores/keyring'

const show = defineModel<boolean>('show', { required: true })
const world = useWorldStore()
const ring = useKeyringStore()
const router = useRouter()
const msg = useMessage()
const form = reactive({ name: '', description: '', genre: '修仙', cal: '纪元', epoch: '', book: '', encrypt: true })
const err = ref('')
const busy = ref(false)

async function submit() {
  err.value = ''
  if (!form.name.trim()) return (err.value = '世界名不能为空')
  if (!form.book.trim()) return (err.value = '请填第一本书的书名')
  if (form.encrypt && ring.locked) return (err.value = '正文加密需要先解锁加密口令')
  busy.value = true
  try {
    const w = await world.createWorld({
      name: form.name.trim(),
      description: form.description || undefined,
      genre: form.genre,
      encrypt_body: form.encrypt,
      preset: form.genre === '空白' ? 'blank' : 'xianxia',
      calendar: { name: form.cal, epoch: form.epoch },
      firstBook: form.book,
    })
    show.value = false
    msg.success('已新建世界「' + w.name + '」')
    await router.push({ name: 'world-home', params: { world: w.id } })
  } catch (e) {
    err.value = (e as Error).message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <NModal v-model:show="show" :mask-closable="false">
    <div>
      <form class="card" style="width: 560px" @submit.prevent="submit">
        <h2>新建世界</h2>
        <label class="field"><span>世界名 *</span><input v-model="form.name" class="input" autofocus /></label>
        <label class="field"><span>简介</span><textarea v-model="form.description" class="input" style="min-height: 56px" /></label>
        <label class="field">
          <span>题材预设（决定默认启用哪些设定类型）</span>
          <select v-model="form.genre" class="input"><option>修仙</option><option>武侠</option><option>玄幻</option><option>都市</option><option>科幻</option><option>空白</option></select>
        </label>
        <div class="grid g2" style="gap: 0 10px">
          <label class="field"><span>世界历名称</span><input v-model="form.cal" class="input" /></label>
          <label class="field"><span>元年是</span><input v-model="form.epoch" class="input" /></label>
        </div>
        <label class="field"><span>第一本书的书名 *</span><input v-model="form.book" class="input" /></label>
        <label class="small"><input v-model="form.encrypt" type="checkbox" /> 正文客户端加密（推荐；关掉后云端可以检索正文）</label>
        <div class="err-text">{{ err }}</div>
        <div class="row">
          <button class="btn pri" type="submit" :disabled="busy">{{ busy ? '创建中…' : '创建' }}</button>
          <button class="btn" type="button" :disabled="busy" @click="show = false">取消</button>
        </div>
      </form>
    </div>
  </NModal>
</template>
