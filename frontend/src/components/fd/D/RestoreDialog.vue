<script setup lang="ts">
import UModal from '@/components/ui/UModal.vue'
// 恢复到新库：二次确认，要输入站点名；目标库名只能是新库（后端校验格式，且不覆盖当前库）。
import { computed, ref, watch } from 'vue'

const show = defineModel<boolean>('show', { required: true })
const props = defineProps<{ label: string; siteName: string; busy?: boolean; error?: string }>()
const emit = defineEmits<{ ok: [targetDb: string] }>()
const typed = ref('')
const target = ref('novelgraph_restore')
watch(show, (v) => v && ((typed.value = ''), (target.value = 'novelgraph_restore')))
const dbOk = computed(() => /^[a-z][a-z0-9_]{2,40}$/.test(target.value))
const ok = computed(() => typed.value === props.siteName && dbOk.value)
</script>

<template>
  <UModal v-model:show="show" :mask-closable="!busy">
    <!-- naive-ui 焦点陷阱只把第一个 div 当弹窗内容，根元素必须是 div，否则输入框拿不到焦点 -->
    <div>
    <form class="card" style="width: 460px" role="alertdialog" aria-label="恢复到新库" @submit.prevent="ok && emit('ok', target)">
      <h2>恢复到新库</h2>
      <p>把 {{ label }} 的备份恢复到一个新库，不会覆盖当前库。校验通过后，再把 DATABASE_URL 切过去。</p>
      <label class="field"><span>新库名（小写字母开头，只含小写字母、数字、下划线）</span><input v-model="target" class="input" data-testid="restore-db" /></label>
      <label class="field"><span>输入站点名“{{ siteName }}”确认</span><input v-model="typed" class="input" data-testid="restore-confirm" autocomplete="off" /></label>
      <div class="err-text">{{ error || (!dbOk ? '新库名格式不对' : '') }}</div>
      <div class="row" style="justify-content: flex-end">
        <button type="button" class="btn" :disabled="busy" @click="show = false">取消</button>
        <button class="btn pri" :disabled="!ok || busy" data-testid="restore-ok">开始恢复</button>
      </div>
    </form>
    </div>
  </UModal>
</template>
