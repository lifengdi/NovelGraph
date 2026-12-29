<script setup lang="ts">
// 个人设置 · 资料（演示页 drawMe 的"资料"页签）：用户名只读，昵称、头像可改，显示角色与所在世界。
import { computed, onMounted, ref } from 'vue'
import { useMessage } from 'naive-ui'
import { api } from '@/api/client'
import type { World } from '@/api/types'
import { useSessionStore } from '@/stores/session'
import type { UserSettings } from '@/composables/useUserPrefs'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import MeFrame from '@/components/fd/C/MeFrame.vue'
import { errText } from '@/components/fd/C/util'

const session = useSessionStore()
const msg = useMessage()
const loading = ref(true)
const error = ref('')
const saving = ref(false)
const nickname = ref('')
const avatar = ref('')
const worlds = ref<World[]>([])

const ROLE: Record<string, string> = { owner: '所有者', editor: '编辑', reader: '只读', commenter: '评论' }
const name = computed(() => nickname.value.trim() || session.user?.username || '?')
const isUrl = computed(() => /^https?:\/\//i.test(avatar.value.trim()))
const initial = computed(() => avatar.value.trim() && !isUrl.value ? [...avatar.value.trim()][0] : [...name.value][0])

onMounted(async () => {
  try {
    const [s, ws] = await Promise.all([api.get<UserSettings>('/me/settings'), api.get<World[]>('/worlds', { quiet: true }).catch(() => [] as World[])])
    nickname.value = s.profile.nickname ?? ''
    avatar.value = s.profile.avatar ?? ''
    worlds.value = ws
  } catch (e) {
    error.value = errText(e)
  } finally {
    loading.value = false
  }
})

async function save() {
  saving.value = true
  try {
    await api.put('/me/settings', { profile: { nickname: nickname.value.trim(), avatar: avatar.value.trim() || null } })
    msg.success('已保存')
  } catch (e) {
    msg.error(errText(e))
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <MeFrame>
    <LoadingSkeleton v-if="loading" />
    <div v-else-if="error" class="banner err" role="alert">{{ error }}</div>
    <div v-else class="card">
      <div class="kv" style="align-items: center; grid-template-columns: 90px 1fr">
        <div>用户名</div>
        <div><b>{{ session.user?.username }}</b> <span class="muted small">不能修改</span></div>
        <div>昵称</div>
        <div><input v-model="nickname" class="input" maxlength="40" placeholder="显示给其他成员看的名字" data-testid="nickname"></div>
        <div>头像</div>
        <div class="row">
          <span class="avatar"><img v-if="isUrl" :src="avatar.trim()" alt="头像"><template v-else>{{ initial }}</template></span>
          <input v-model="avatar" class="input" style="flex: 1; min-width: min(220px, 100%)" maxlength="500" placeholder="图片链接（https://…）或一个字 / 表情" data-testid="avatar">
          <button v-if="avatar" class="btn sm" @click="avatar = ''">清除</button>
        </div>
        <div>角色</div>
        <div>
          <span v-if="session.user?.is_admin" class="pill p-info">管理员</span><span v-else>普通用户</span>
          · 所在世界：
          <template v-if="worlds.length">
            <span v-for="(w, i) in worlds" :key="w.id">{{ i ? '、' : '' }}{{ w.name }}<span class="muted small">（{{ ROLE[w.role] ?? w.role }}）</span></span>
          </template>
          <span v-else class="muted">还没有加入任何世界</span>
        </div>
      </div>
      <div class="row" style="margin-top: 14px"><button class="btn pri" :disabled="saving" data-testid="save-profile" @click="save">{{ saving ? '保存中…' : '保存' }}</button></div>
    </div>
  </MeFrame>
</template>

<style scoped>
.avatar { display: inline-flex; align-items: center; justify-content: center; width: 40px; height: 40px; border-radius: 50%; background: var(--brand); color: #fff; overflow: hidden; flex: none; }
.avatar img { width: 100%; height: 100%; object-fit: cover; }
</style>
