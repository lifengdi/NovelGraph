<script setup lang="ts">
import USelect from '@/components/ui/USelect.vue'
// 个人设置 · 偏好（演示页 drawMe"偏好" + savePref）：改动立即生效并写入 /me/settings。
import { onMounted, ref } from 'vue'
import { useMessage } from 'naive-ui'
import { api } from '@/api/client'
import { useUiStore } from '@/stores/ui'
import { applyPrefs, type UserPrefs, type UserSettings } from '@/composables/useUserPrefs'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import MeFrame from '@/components/fd/C/MeFrame.vue'
import { errText } from '@/components/fd/C/util'

const ui = useUiStore()
const msg = useMessage()
const loading = ref(true)
const error = ref('')
const p = ref<UserPrefs | null>(null)
let timer: number | undefined

const THEMES = [['light', '浅色'], ['dark', '深色'], ['auto', '跟随系统']] as const
const AUTOSAVE = [60, 180, 300, 600]
const PAGES = [['home', '世界首页'], ['editor', '章节编辑（上次的章）'], ['entities', '设定库']]
const KEYS = [['⌘/Ctrl+S', '保存'], ['⌘/Ctrl+K', '搜索'], ['⌘/Ctrl+N', '新建'], ['Esc', '关闭'], ['?', '帮助']]

onMounted(async () => {
  try {
    p.value = (await api.get<UserSettings>('/me/settings')).prefs
  } catch (e) {
    error.value = errText(e)
  } finally {
    loading.value = false
  }
})

/** 立即应用；写服务端稍作合并，避免拖滑块时每个像素一次请求。 */
function change() {
  if (!p.value) return
  applyPrefs({ ...p.value })
  clearTimeout(timer)
  timer = window.setTimeout(save, 400)
}
async function save() {
  if (!p.value) return
  const { theme, editor_font_size, line_width, autosave_seconds, default_page } = p.value
  try {
    await api.put('/me/settings', { prefs: { theme, editor_font_size, line_width, autosave_seconds, default_page } }, { quiet: true })
    msg.success('偏好已保存', { duration: 1200 })
  } catch (e) {
    msg.error(errText(e))
  }
}
function setTheme(t: UserPrefs['theme']) {
  if (!p.value) return
  p.value.theme = t
  ui.theme = t
  change()
}
</script>

<template>
  <MeFrame>
    <LoadingSkeleton v-if="loading" />
    <div v-else-if="error || !p" class="banner err" role="alert">{{ error }}</div>
    <div v-else class="card">
      <div class="kv" style="align-items: center; grid-template-columns: 110px 1fr">
        <div>主题</div>
        <div>
          <label v-for="[k, n] in THEMES" :key="k" style="margin-right: 12px">
            <input type="radio" name="th" :checked="p.theme === k" :data-testid="'theme-' + k" @change="setTheme(k)"> {{ n }}
          </label>
        </div>
        <div>编辑器字号</div>
        <div class="row"><input v-model.number="p.editor_font_size" type="range" min="13" max="22" data-testid="font" @input="change"> <b>{{ p.editor_font_size }}px</b></div>
        <div>正文行宽</div>
        <div class="row"><input v-model.number="p.line_width" type="range" min="560" max="1200" step="20" data-testid="width" @input="change"> <b>{{ p.line_width }}px</b></div>
        <div>云端自动保存</div>
        <div class="row">
          <USelect v-model.number="p.autosave_seconds" inline data-testid="autosave" @change="change">
            <option v-for="s in AUTOSAVE" :key="s" :value="s">每 {{ s / 60 }} 分钟</option>
            <option v-if="!AUTOSAVE.includes(p.autosave_seconds)" :value="p.autosave_seconds">每 {{ p.autosave_seconds }} 秒</option>
          </USelect>
          <span class="muted small">本机草稿停止输入 2 秒就存</span>
        </div>
        <div>登录后打开</div>
        <div>
          <USelect v-model="p.default_page" inline data-testid="home" @change="change">
            <option v-for="[k, n] in PAGES" :key="k" :value="k">{{ n }}</option>
            <option v-if="!PAGES.some(([k]) => k === p!.default_page)" :value="p.default_page">{{ p.default_page }}</option>
          </USelect>
        </div>
        <div>快捷键</div>
        <div class="small"><template v-for="([k, n], i) in KEYS" :key="k">{{ i ? ' · ' : '' }}<code>{{ k }}</code> {{ n }}</template></div>
      </div>
      <p class="small muted" style="margin-top: 12px">改动立即生效，并同步到你的其他设备。通知开关在「通知」页签。</p>
    </div>
  </MeFrame>
</template>
