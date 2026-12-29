<script setup lang="ts">
import UModal from '@/components/ui/UModal.vue'
// 再验证：改私钥密文、关闭两步验证、注销前再输一次登录密码（已开两步验证时也可以输 6 位码）【N24】。
import { ref, watch } from 'vue'
import { useSessionStore } from '@/stores/session'

const show = defineModel<boolean>('show', { required: true })
const props = withDefaults(defineProps<{ title: string; content?: string; okText?: string; danger?: boolean; loading?: boolean; error?: string }>(), { okText: '确认' })
const emit = defineEmits<{ ok: [payload: { password?: string; code?: string }] }>()
const session = useSessionStore()
const password = ref('')
const code = ref('')
watch(show, (v) => v && ((password.value = ''), (code.value = '')))
const valid = () => !!password.value || /^\d{6}$/.test(code.value.trim()) || code.value.trim().length >= 8
function submit() {
  if (!valid()) return
  emit('ok', password.value ? { password: password.value } : { code: code.value.trim() })
}
</script>

<template>
  <UModal v-model:show="show" :mask-closable="!loading">
    <div>
      <form class="card" style="width: 420px" role="dialog" :aria-label="title" @submit.prevent="submit">
        <h3>{{ title }}</h3>
        <p v-if="content" class="small muted">{{ content }}</p>
        <label class="field"><span>登录密码</span><input v-model="password" class="input" style="width: 100%" type="password" autocomplete="current-password" data-testid="reauth-password"></label>
        <label v-if="session.totpEnabled" class="field"><span>或：验证器 6 位码 / 备用码</span><input v-model="code" class="input" style="width: 100%" inputmode="numeric" autocomplete="one-time-code" data-testid="reauth-code"></label>
        <div class="err-text" role="alert">{{ props.error }}</div>
        <div class="row" style="justify-content: flex-end">
          <button type="button" class="btn" :disabled="loading" @click="show = false">取消</button>
          <button type="submit" class="btn pri" :style="danger ? 'background:var(--err);border-color:var(--err)' : ''" :disabled="loading || !valid()">{{ loading ? '处理中…' : okText }}</button>
        </div>
      </form>
    </div>
  </UModal>
</template>
