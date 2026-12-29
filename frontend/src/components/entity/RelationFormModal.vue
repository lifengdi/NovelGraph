<script setup lang="ts">
import UModal from '@/components/ui/UModal.vue'
import USelect from '@/components/ui/USelect.vue'
// 新建关系：起点、终点、关系类型、章节区间；对照 demo/app5.js newRelation。区间用 [from, to)，界面按"含两端"显示（RangeInput）。
import { computed, reactive, ref, watch } from 'vue'
import { useMessage } from 'naive-ui'
import { api, ApiError } from '@/api/client'
import { useWorldStore } from '@/stores/world'
import EntityPicker from '../EntityPicker.vue'
import RangeInput from '../RangeInput.vue'
import { errText, useSchemaStore } from './schemaStore'

const show = defineModel<boolean>('show', { required: true })
const props = defineProps<{ worldId: string; src?: { id: string; name: string } | null; chapter?: number | null }>()
const emit = defineEmits<{ saved: [] }>()
const sch = useSchemaStore()
const world = useWorldStore()
const msg = useMessage()

const form = reactive({ src: null as string | null, dst: null as string | null, type: '', note: '' })
const range = ref<[number | null, number | null] | null>(null)
const err = ref('')
const busy = ref(false)
const meta = computed(() => sch.relTypes.find((r) => r.name === form.type))

watch(show, async (v) => {
  if (!v) return
  await sch.load(props.worldId)
  Object.assign(form, { src: props.src?.id ?? null, dst: null, type: sch.relTypes[0]?.name ?? '', note: '' })
  range.value = [props.chapter ?? 1, null]
  err.value = ''
})

async function submit() {
  err.value = ''
  if (!form.src || !form.dst) return (err.value = '请选择起点和终点')
  if (form.src === form.dst) return (err.value = '起点和终点不能是同一个')
  if (!form.type) return (err.value = '请选择关系类型')
  if (!world.bookId) return (err.value = '请先在顶栏选一本书：关系的章节区间属于某一本书')
  const r = range.value
  if (r && r[0] != null && r[1] != null && r[1] <= r[0]) return (err.value = '结束章不能早于开始章')
  busy.value = true
  try {
    await api.post(`/worlds/${props.worldId}/relations`, {
      src: form.src, dst: form.dst, type: form.type, book_id: world.bookId, chapters: r && (r[0] != null || r[1] != null) ? r : null,
      attrs: form.note.trim() ? { 备注: form.note.trim() } : {},
    })
    msg.success('已新建关系')
    show.value = false
    emit('saved')
  } catch (e) {
    err.value = e instanceof ApiError && e.code === 'exclusive_conflict' ? e.message : errText(e)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <UModal v-model:show="show" :mask-closable="false">
    <div>
      <form class="card" style="width: 600px" @submit.prevent="submit">
        <h2>新建关系</h2>
        <div class="grid g2" style="gap: 10px">
          <div class="field"><span>起点 *</span><div v-if="src" class="tag" style="margin: 0">{{ src.name }}</div><EntityPicker v-else v-model="form.src" :world-id="worldId" /></div>
          <div class="field"><span>终点 *</span><EntityPicker v-model="form.dst" :world-id="worldId" /></div>
        </div>
        <label class="field">
          <span>关系类型</span>
          <USelect v-model="form.type"><option v-for="t in sch.relTypes" :key="t.name" :value="t.name">{{ t.name }}{{ t.symmetric ? '（双向）' : '' }}</option></USelect>
        </label>
        <div v-if="meta" class="small muted" style="margin: -6px 0 8px">
          {{ meta.symmetric ? '双向关系，起点终点可互换' : '起点 → 终点' }}<template v-if="meta.src_types.length">；起点限 {{ meta.src_types.join('/') }}</template><template v-if="meta.dst_types.length">；终点限 {{ meta.dst_types.join('/') }}</template><template v-if="meta.temporal">；必须填章节区间</template><template v-if="meta.exclusive">；同一时间只能有一个</template>
        </div>
        <div class="field"><span>章节区间（《{{ world.book?.name ?? '未选书' }}》；终点章留空 = 至今）</span><RangeInput v-model="range" /></div>
        <label class="field"><span>备注</span><input v-model="form.note" class="input" /></label>
        <div class="err-text">{{ err }}</div>
        <div class="row"><button class="btn pri" type="submit" :disabled="busy">保存</button><button class="btn" type="button" @click="show = false">取消</button></div>
      </form>
    </div>
  </UModal>
</template>
