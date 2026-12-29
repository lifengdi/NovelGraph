<script setup lang="ts">
import UModal from '@/components/ui/UModal.vue'
import { reactive, ref, watch } from 'vue'
import { useMessage } from 'naive-ui'
import { useWorldStore } from '@/stores/world'

const show = defineModel<boolean>('show', { required: true })
const world = useWorldStore()
const msg = useMessage()
const form = reactive({ name: '', seq: 1, summary: '' })
const err = ref('')
const busy = ref(false)
watch(show, (v) => v && Object.assign(form, { name: '', seq: world.books.length + 1, summary: '' }))

async function submit() {
  err.value = ''
  if (!form.name.trim()) return (err.value = '书名不能为空')
  if (world.books.some((b) => b.name === form.name.trim())) return (err.value = '这个世界里已经有同名的书')
  if (!world.current) return
  busy.value = true
  try {
    await world.createBook(world.current.id, form.name.trim(), form.seq, form.summary || undefined)
    show.value = false
    msg.success('已新建《' + form.name.trim() + '》')
  } catch (e) {
    err.value = (e as Error).message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <UModal v-model:show="show" :mask-closable="false">
    <div>
      <form class="card" style="width: 480px" @submit.prevent="submit">
        <h2>新建书</h2>
        <label class="field"><span>书名 *</span><input v-model="form.name" class="input" /></label>
        <label class="field"><span>在本世界里的顺序</span><input v-model.number="form.seq" class="input" type="number" min="1" /></label>
        <label class="field"><span>简介</span><textarea v-model="form.summary" class="input" style="min-height: 56px" /></label>
        <div class="err-text">{{ err }}</div>
        <div class="row">
          <button class="btn pri" type="submit" :disabled="busy">保存</button>
          <button class="btn" type="button" @click="show = false">取消</button>
        </div>
      </form>
    </div>
  </UModal>
</template>
