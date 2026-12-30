<script setup lang="ts">
import UModal from '@/components/ui/UModal.vue'
import USelect from '@/components/ui/USelect.vue'
// 新建 / 编辑设定：字段由类型的 schema 生成（FormFieldGenerator）；对照 demo/app5.js entityForm。
import { computed, reactive, ref, watch } from 'vue'
import { useMessage } from 'naive-ui'
import { api, ConflictError } from '@/api/client'
import FormFieldGenerator from '../FormFieldGenerator.vue'
import { errText, fieldErrors, useSchemaStore } from './schemaStore'

export interface EntityRow {
  id: string
  type: string
  name: string
  aliases: string[]
  summary: string | null
  attrs: Record<string, unknown>
  tags: string[]
  profile: { background?: string; personality?: string[]; motive?: string; [k: string]: unknown }
  secret: string | null
  version: number
}

const show = defineModel<boolean>('show', { required: true })
const props = defineProps<{ worldId: string; entity?: EntityRow | null; presetType?: string }>()
const emit = defineEmits<{ saved: [EntityRow] }>()
const sch = useSchemaStore()
const msg = useMessage()

const split = (s: string) => s.split(/[、,，\n]/).map((x) => x.trim()).filter(Boolean)
const form = reactive({ type: '人物', name: '', aliases: '', summary: '', tags: '', background: '', personality: '', motive: '', secret: '' })
const attrs = ref<Record<string, unknown>>({})
const err = ref('')
const fErr = ref<Record<string, string>>({})
const busy = ref(false)
const dupAsk = ref('')
const isEdit = computed(() => !!props.entity)
const fields = computed(() => sch.fields(form.type))
const extras = computed(() => Object.entries(props.entity?.attrs ?? {}).filter(([k]) => !fields.value.some((f) => f.name === k)))

watch(show, async (v) => {
  if (!v) return
  await sch.load(props.worldId)
  err.value = dupAsk.value = ''
  fErr.value = {}
  const e = props.entity
  Object.assign(form, {
    type: e?.type ?? props.presetType ?? sch.groups[0]?.types[0]?.type_name ?? '人物',
    name: e?.name ?? '', aliases: (e?.aliases ?? []).join('、'), summary: e?.summary ?? '', tags: (e?.tags ?? []).join('、'),
    background: e?.profile?.background ?? '', personality: (e?.profile?.personality ?? []).join('\n'), motive: e?.profile?.motive ?? '', secret: e?.secret ?? '',
  })
  attrs.value = { ...(e?.attrs ?? {}) }
})

async function submit() {
  err.value = ''
  fErr.value = {}
  const name = form.name.trim()
  if (!name) return (err.value = '名称不能为空')
  const miss = fields.value.filter((f) => f.required && (attrs.value[f.name] == null || attrs.value[f.name] === '' || (Array.isArray(attrs.value[f.name]) && !(attrs.value[f.name] as unknown[]).length)))
  if (miss.length) {
    fErr.value = Object.fromEntries(miss.map((f) => [f.name, '必填']))
    return (err.value = '请填写必填字段')
  }
  busy.value = true
  try {
    // 小说里允许同名：提示一次，确认后再保存（演示页同样）
    if (dupAsk.value !== name && (!props.entity || props.entity.name !== name)) {
      const same = (await api.get<EntityRow[]>(`/worlds/${props.worldId}/entities`, { query: { q: name, limit: 20, fields: 'brief' }, quiet: true })).filter((x) => x.name === name && x.id !== props.entity?.id)
      if (same.length) {
        dupAsk.value = name
        err.value = `已有同名${[...new Set(same.map((x) => x.type))].join('、')}「${name}」。小说里允许同名；确认是另一个人/物，再点一次保存。`
        return
      }
    }
    const clean = Object.fromEntries(Object.entries(attrs.value).filter(([, v]) => v !== '' && v != null && !(Array.isArray(v) && !v.length)))
    const profile: Record<string, unknown> = { ...(props.entity?.profile ?? {}) }
    profile.background = form.background.trim() || undefined
    if (form.type === '人物' || props.entity?.profile?.personality) profile.personality = split(form.personality)
    if (form.type === '人物' || props.entity?.profile?.motive) profile.motive = form.motive.trim() || undefined
    const body: Record<string, unknown> = {
      name, aliases: split(form.aliases), summary: form.summary.trim() || null, tags: split(form.tags), profile, secret: form.secret.trim() || null,
    }
    let row: EntityRow
    if (props.entity) {
      // 只有字段真的改了才送 attrs：导入的存量值可能不在枚举里，原样送回会被 schema 校验拒绝
      if (JSON.stringify(clean) !== JSON.stringify(Object.fromEntries(Object.entries(props.entity.attrs).filter(([, v]) => v !== '' && v != null)))) body.attrs = { ...clean }
      row = await api.put<EntityRow>(`/worlds/${props.worldId}/entities/${props.entity.id}`, body, { version: props.entity.version })
      msg.success('已保存（版本 +1，旧版本进历史）')
    } else {
      row = await api.post<EntityRow>(`/worlds/${props.worldId}/entities`, { ...body, type: form.type, attrs: clean })
      msg.success(`已新建${row.type}「${row.name}」`)
    }
    show.value = false
    emit('saved', row)
  } catch (e) {
    if (e instanceof ConflictError) {
      if (e.choice === 'reload') {
        show.value = false
        emit('saved', e.current as EntityRow)
      }
      return
    }
    fErr.value = fieldErrors(e)
    err.value = errText(e)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <UModal v-model:show="show" :mask-closable="false">
    <div>
      <form class="card" style="width: 680px; max-height: 86vh; overflow: auto" @submit.prevent="submit">
        <h2>{{ isEdit ? `编辑 · ${entity?.name}` : `新建${form.type}` }}</h2>
        <label v-if="!isEdit" class="field">
          <span>类型</span>
          <USelect v-model="form.type">
            <optgroup v-for="g in sch.groups" :key="g.name" :label="g.name"><option v-for="t in g.types" :key="t.type_name" :value="t.type_name">{{ t.type_name }}</option></optgroup>
          </USelect>
        </label>
        <div v-else class="small muted" style="margin-bottom: 10px">类型：{{ form.type }}（创建后不能改）</div>
        <div class="grid g2" style="gap: 10px">
          <label class="field"><span>名称 *</span><input v-model="form.name" class="input" autofocus /></label>
          <label class="field"><span>别名（用顿号分隔）</span><input v-model="form.aliases" class="input" /></label>
        </div>
        <label class="field"><span>一句话简介</span><input v-model="form.summary" class="input" /></label>
        <label class="field"><span>标签（用顿号分隔）</span><input v-model="form.tags" class="input" /></label>
        <h3 style="margin-top: 6px">字段 <span class="muted small">（来自「{{ form.type }}」的设定类型）</span></h3>
        <FormFieldGenerator v-if="fields.length" v-model="attrs" :fields="fields" :world-id="worldId" :errors="fErr" />
        <div v-else class="muted small">这个类型没有专有字段。</div>
        <div v-if="extras.length" class="small muted" style="margin-bottom: 8px">另有 {{ extras.length }} 个未在类型里定义的字段（{{ extras.map((x) => x[0]).join('、') }}），保存时原样保留。</div>
        <h3 style="margin-top: 6px">档案</h3>
        <label class="field"><span>背景</span><textarea v-model="form.background" class="input" style="min-height: 64px" /></label>
        <template v-if="form.type === '人物'">
          <label class="field"><span>性格（每行一条）</span><textarea v-model="form.personality" class="input" style="min-height: 56px" /></label>
          <label class="field"><span>动机</span><input v-model="form.motive" class="input" /></label>
        </template>
        <label class="field"><span>隐藏设定（剧透，读者暂时不知道）</span><input v-model="form.secret" class="input" /></label>
        <div class="err-text">{{ err }}</div>
        <div class="row">
          <button class="btn pri" type="submit" :disabled="busy">保存</button>
          <button class="btn" type="button" @click="show = false">取消</button>
        </div>
      </form>
    </div>
  </UModal>
</template>
