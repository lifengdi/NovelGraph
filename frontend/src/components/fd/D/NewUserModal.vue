<script setup lang="ts">
import UModal from '@/components/ui/UModal.vue'
import { reactive, ref, watch } from 'vue'
import { api } from '@/api/client'
import { errText } from './util'

const show = defineModel<boolean>('show', { required: true })
const emit = defineEmits<{ created: [username: string, tempPassword: string | null] }>()
const form = reactive({ username: '', password: '', is_admin: false })
const err = ref('')
const busy = ref(false)
watch(show, (v) => v && (Object.assign(form, { username: '', password: '', is_admin: false }), (err.value = '')))

async function submit() {
  err.value = ''
  if (!/^[A-Za-z0-9_.\-\u4e00-\u9fff]{2,40}$/.test(form.username)) return (err.value = '用户名 2–40 个字符，可用字母、数字、中文和 _ . -')
  if (form.password && form.password.length < 10) return (err.value = '密码至少 10 位，留空则生成临时密码')
  busy.value = true
  try {
    const r = await api.post<{ username: string; temp_password: string | null }>('/admin/users', { username: form.username, password: form.password || null, is_admin: form.is_admin })
    show.value = false
    emit('created', r.username, r.temp_password)
  } catch (e) {
    err.value = errText(e)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <UModal v-model:show="show" :mask-closable="false">
    <!-- naive-ui 焦点陷阱只把第一个 div 当弹窗内容，根元素必须是 div，否则输入框拿不到焦点 -->
    <div>
    <form class="card" style="width: 440px" @submit.prevent="submit">
      <h2>新建用户</h2>
      <label class="field"><span>用户名 *</span><input v-model="form.username" class="input" autocomplete="off" data-testid="nu-name" /></label>
      <label class="field"><span>初始密码（留空则生成一次性临时密码）</span><input v-model="form.password" class="input" type="password" autocomplete="new-password" /></label>
      <label class="field"><input v-model="form.is_admin" type="checkbox" /> 设为管理员</label>
      <div class="err-text">{{ err }}</div>
      <div class="row" style="justify-content: flex-end">
        <button type="button" class="btn" :disabled="busy" @click="show = false">取消</button>
        <button class="btn pri" :disabled="busy" data-testid="nu-ok">创建</button>
      </div>
    </form>
    </div>
  </UModal>
</template>
