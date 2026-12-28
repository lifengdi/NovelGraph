// 个人偏好（/me/settings 的 prefs）：登录后、刷新后从服务端取一次并应用到界面。
// 字号与行宽写成 documentElement 上的 CSS 变量，编辑器等处用 var(--ng-editor-font-size) / var(--ng-line-width) 读取。
import { ref } from 'vue'
import { api } from '@/api/client'
import { useUiStore } from '@/stores/ui'

export interface UserPrefs {
  theme: 'light' | 'dark' | 'auto'
  editor_font_size: number
  line_width: number
  autosave_seconds: number
  default_page: string
  shortcuts: Record<string, string>
}
export interface UserSettings {
  profile: { nickname: string; avatar: string | null }
  prefs: UserPrefs
  notify: { ai_task: boolean; sync_review: boolean; rule_error: boolean; member_join: boolean; backup_fail: boolean; foreshadow_due: boolean; webhook_url: string | null }
  updated_at: string | null
}

/** 最近一次取到的偏好；自动保存间隔等业务代码可以直接读。 */
export const userPrefs = ref<UserPrefs | null>(null)

export function applyPrefs(p: UserPrefs): void {
  userPrefs.value = p
  const root = document.documentElement
  root.style.setProperty('--ng-editor-font-size', `${p.editor_font_size}px`)
  root.style.setProperty('--ng-line-width', `${p.line_width}px`)
  const ui = useUiStore()
  if (ui.theme !== p.theme) ui.theme = p.theme
}

export async function loadAndApplyPrefs(): Promise<UserSettings | null> {
  try {
    const s = await api.get<UserSettings>('/me/settings', { quiet: true })
    applyPrefs(s.prefs)
    return s
  } catch {
    return null // 未登录或接口暂不可用：保持本地默认
  }
}
