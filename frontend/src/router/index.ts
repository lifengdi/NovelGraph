import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'
import { useSessionStore } from '@/stores/session'
import { useKeyringStore } from '@/stores/keyring'
import { setNavigating } from '@/composables/useBusy'
import { adminRoutes, meRoutes, worldRoutes } from './routes'

const authRoutes: RouteRecordRaw[] = [
  { path: '/setup', name: 'setup', component: () => import('@/views/auth/SetupView.vue'), meta: { public: true } },
  { path: '/login', name: 'login', component: () => import('@/views/auth/LoginView.vue'), meta: { public: true } },
  { path: '/forgot', name: 'forgot', component: () => import('@/views/auth/ForgotView.vue'), meta: { public: true } },
  { path: '/passphrase', name: 'passphrase', component: () => import('@/views/auth/PassphraseView.vue') },
  { path: '/unlock', name: 'unlock', component: () => import('@/views/auth/UnlockView.vue'), meta: { noUnlock: true } },
  { path: '/recover', name: 'recover', component: () => import('@/views/auth/RecoverView.vue'), meta: { noUnlock: true } },
  { path: '/invite/:token', name: 'invite', component: () => import('@/views/auth/InviteView.vue') },
]

export const routes: RouteRecordRaw[] = [
  ...authRoutes,
  {
    path: '/',
    component: () => import('@/components/AppShell.vue'),
    children: [
      { path: '', name: 'home', component: () => import('@/views/HomeView.vue') },
      { path: 'w/:world', children: worldRoutes },
      { path: 'me', children: meRoutes },
      { path: 'admin', meta: { admin: true }, children: adminRoutes },
    ],
  },
  { path: '/:rest(.*)*', redirect: '/' },
]

export const router = createRouter({ history: createWebHistory(), routes })

// 顶部进度条：路由切换开始到完成（含懒加载页面代码）
router.beforeEach(() => { setNavigating(true) })
router.afterEach(() => setNavigating(false))
router.onError(() => setNavigating(false))

router.beforeEach(async (to) => {
  const session = useSessionStore()
  const ring = useKeyringStore()
  if (!session.loaded) await session.load().catch(() => undefined)

  // 还没初始化：只能去 /setup
  if (!session.initialized) return to.name === 'setup' ? true : { name: 'setup' }
  if (to.name === 'setup') return session.authenticated && !session.hasKeypair ? true : { name: session.authenticated ? 'home' : 'login' }

  const redirect = to.fullPath === '/' ? undefined : to.fullPath
  if (to.meta.public) return session.authenticated && session.stage === 'full' && to.name === 'login' ? { path: '/' } : true

  // /invite/:token 未登录也能进：页面里提供“注册新账号 / 已有账号去登录”
  if (to.name === 'invite' && !session.authenticated) return true
  // 需要登录（含只过了密码、待两步验证）
  if (!session.authenticated || session.stage !== 'full') return { name: 'login', query: redirect ? { redirect } : {} }
  // 首次登录没有密钥对：引导设置加密口令
  // 首次登录没有密钥对：引导设置加密口令；用户选了"暂不启用加密"就不再强制（随时可以回来设置）
  if (!session.hasKeypair) {
    if (to.name === 'passphrase') return true
    if (!session.noEncryption) return { name: 'passphrase', query: redirect ? { redirect } : {} }
    return to.matched.some((r) => r.meta.admin) && !session.user?.is_admin ? { name: 'home' } : true
  }
  if (to.name === 'passphrase') return { name: 'home' }
  // 没解锁：去解锁页（可选"先不解锁"）
  if (!ring.unlocked && !ring.skipped && !to.meta.noUnlock) return { name: 'unlock', query: redirect ? { redirect } : {} }
  if (to.matched.some((r) => r.meta.admin) && !session.user?.is_admin) return { name: 'home' }
  return true
})
