<script setup lang="ts">
// 新建书；传入 book 时是编辑这本书（书名、顺序、简介）。
import UModal from '@/components/ui/UModal.vue'
import { reactive, ref, watch } from 'vue'
import { useMessage } from 'naive-ui'
import { ConflictError } from '@/api/client'
import type { Book } from '@/api/types'
import { useWorldStore } from '@/stores/world'

const show = defineModel<boolean>('show', { required: true })
const props = defineProps<{ book?: Book | null }>()
const emit = defineEmits<{ saved: [Book] }>()
const world = useWorldStore()
const msg = useMessage()
const form = reactive({ name: '', seq: 1, summary: '' })
const err = ref('')
const busy = ref(false)
watch(show, (v) => {
  if (!v) return
  err.value = ''
  const b = props.book
  Object.assign(form, b ? { name: b.name, seq: b.seq, summary: b.summary ?? '' } : { name: '', seq: world.books.length + 1, summary: '' })
})

async function submit() {
  err.value = ''
  const name = form.name.trim()
  if (!name) return (err.value = '书名不能为空')
  if (world.books.some((b) => b.name === name && b.id !== props.book?.id)) return (err.value = '这个世界里已经有同名的书')
  if (!Number.isInteger(form.seq) || form.seq < 1) return (err.value = '顺序要是不小于 1 的整数')
  if (!world.current) return
  busy.value = true
  try {
    if (props.book) {
      const b = await world.updateBook(props.book.id, { name, seq: form.seq, summary: form.summary.trim() || null })
      msg.success('已保存《' + name + '》')
      emit('saved', b)
    } else {
      const b = await world.createBook(world.current.id, name, form.seq, form.summary || undefined)
      msg.success('已新建《' + name + '》')
      emit('saved', b)
    }
    show.value = false
  } catch (e) {
    if (e instanceof ConflictError) {
      // 别人刚改过这本书：重新取书单，关掉弹窗让用户看过最新内容再改
      await world.loadBooks(world.current.id).catch(() => undefined)
      show.value = false
      msg.warning('这本书刚被别人改过，已刷新，请看过最新内容再改')
    } else err.value = (e as Error).message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <UModal v-model:show="show" :mask-closable="false">
    <div>
      <form class="card" style="width: min(480px, 100%)" @submit.prevent="submit">
        <h2>{{ book ? '编辑书' : '新建书' }}</h2>
        <label class="field"><span>书名 *</span><input v-model="form.name" class="input" maxlength="200" /></label>
        <label class="field"><span>在本世界里的顺序</span><input v-model.number="form.seq" class="input" type="number" min="1" /></label>
        <label class="field"><span>简介</span><textarea v-model="form.summary" class="input" style="min-height: 96px" /></label>
        <div class="err-text">{{ err }}</div>
        <div class="row">
          <button class="btn pri" type="submit" :disabled="busy">保存</button>
          <button class="btn" type="button" :disabled="busy" @click="show = false">取消</button>
        </div>
      </form>
    </div>
  </UModal>
</template>
