import { defineStore } from 'pinia'
import { ref } from 'vue'
import { api, setCsrf } from '@/api/client'
import type { SessionInfo, User } from '@/api/types'
import { useKeyringStore } from './keyring'
import { unlockWithPassphrase, type KeypairRecord } from '@/crypto'

export const useSessionStore = defineStore('session', () => {
  const loaded = ref(false)
  const initialized = ref(true)
  const authenticated = ref(false)
  const stage = ref<'password' | 'full' | null>(null)
  const user = ref<User | null>(null)
  const hasKeypair = ref(false)
  const totpEnabled = ref(false)
  const noEncryption = ref(false) // 用户选了"暂不启用加密"（没有密钥对也不再强制设置口令）

  function apply(s: SessionInfo) {
    initialized.value = s.initialized
    authenticated.value = !!s.authenticated
    stage.value = s.stage ?? null
    user.value = s.user ?? null
    hasKeypair.value = !!s.has_keypair
    totpEnabled.value = !!s.totp_enabled
    if (s.csrf) setCsrf(s.csrf)
    loaded.value = true
  }

  async function load() {
    apply(await api.get<SessionInfo>('/auth/session', { noAuthRedirect: true }))
    noEncryption.value = false
    if (authenticated.value && stage.value === 'full' && !hasKeypair.value) {
      const s = await api.get<{ prefs?: { no_encryption?: boolean } }>('/me/settings', { quiet: true, noAuthRedirect: true }).catch(() => null)
      noEncryption.value = !!s?.prefs?.no_encryption
    }
  }
  /** 选择暂不启用加密：记进个人偏好，之后可在 个人设置 → 加密 里再设置口令。 */
  async function optOutEncryption() {
    await api.put('/me/settings', { prefs: { no_encryption: true } })
    noEncryption.value = true
  }

  async function setup(token: string, username: string, password: string) {
    const r = await api.post<{ user: User; csrf: string }>('/setup', { token, username, password }, { noAuthRedirect: true })
    setCsrf(r.csrf)
    await load()
  }

  async function login(username: string, password: string, remember: boolean) {
    const r = await api.post<{ stage: 'password' | 'full'; csrf: string; user: User }>(
      '/auth/login',
      { username, password, remember },
      { noAuthRedirect: true },
    )
    if (remember) localStorage.setItem('ng_remember_until', String(Date.now() + 7 * 864e5))
    else localStorage.removeItem('ng_remember_until')
    setCsrf(r.csrf)
    await load()
    return r.stage
  }

  async function verifyTotp(code: string) {
    const r = await api.post<{ csrf: string }>('/auth/totp/verify', { code }, { noAuthRedirect: true })
    setCsrf(r.csrf)
    await load()
  }

  async function logout() {
    try {
      await api.post('/auth/logout', undefined, { noAuthRedirect: true, quiet: true })
    } catch {
      /* 会话可能已过期 */
    }
    useKeyringStore().lock()
    if (!localStorage.getItem('ng_remember_until')) indexedDB.deleteDatabase('novelgraph-index')
    setCsrf('')
    authenticated.value = false
    user.value = null
    stage.value = null
  }

  /** 取私钥密文并用加密口令解开；错口令抛 Error('bad_passphrase')。 */
  async function unlock(passphrase: string) {
    if (!user.value) throw new Error('not logged in')
    const rec = await api.get<KeypairRecord>('/me/keypair')
    const keys = await unlockWithPassphrase(user.value.id, rec, passphrase)
    await useKeyringStore().setKeys(keys, rec)
  }

  return { loaded, initialized, authenticated, stage, user, hasKeypair, totpEnabled, noEncryption, optOutEncryption, load, setup, login, verifyTotp, logout, unlock, apply }
})
