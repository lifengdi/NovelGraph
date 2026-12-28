// 公共：puppeteer-core 启动、登录/解锁、控制台与网络收集。依赖取自 E2E_MODULES（默认 /tmp/e2e），不进 frontend 的 package.json。
import { createRequire } from 'node:module'
import fs from 'node:fs'
const require = createRequire((process.env.E2E_MODULES || '/tmp/e2e') + '/')
const puppeteer = require('puppeteer-core')
export const BASE = process.env.E2E_BASE || 'http://localhost:5184'
export const CHROME = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
export const OUT = process.env.E2E_OUT || (process.env.KIROCREW_SCRATCH || '/tmp') + '/e2e-final'
fs.mkdirSync(OUT, { recursive: true })
export const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

export async function launch(vp = { width: 1440, height: 900 }) {
  const b = await puppeteer.launch({ executablePath: CHROME, headless: 'new', args: ['--no-sandbox'] })
  const p = await b.newPage()
  await p.setViewport(vp)
  const bag = { console: [], http: [] } // 当前页的收集；每页开始时 reset()
  p.on('console', (m) => {
    if (m.type() === 'error' || m.type() === 'warning') bag.console.push(`${m.type()}: ${m.text().slice(0, 400)}`)
  })
  p.on('dialog', (d) => { bag.console.push(`dialog(${d.type()}): ${d.message().slice(0, 80)}`); d.accept().catch(() => {}) }) // beforeunload 等：不让它卡住导航，同时记下来
  p.on('pageerror', (e) => bag.console.push('pageerror: ' + e.message.slice(0, 400)))
  p.on('response', (r) => {
    const s = r.status()
    if (s >= 400 && r.url().includes('/api/')) bag.http.push(`${s} ${r.request().method()} ${new URL(r.url()).pathname}`)
  })
  const reset = () => { bag.console.length = 0; bag.http.length = 0 }
  return { b, p, bag, reset, shot: (n) => p.screenshot({ path: `${OUT}/${n}.png` }) }
}

export async function login(p, user, pw, enc) {
  await p.goto(BASE + '/login', { waitUntil: 'networkidle0' })
  await p.waitForSelector('input[autocomplete=username]')
  await p.click('input[autocomplete=username]', { clickCount: 3 }); await p.type('input[autocomplete=username]', user)
  await p.type('input[type=password]', pw)
  await p.click('button[type=submit]')
  await p.waitForFunction(() => !location.pathname.startsWith('/login'), { timeout: 20000 }).catch(() => {})
  await sleep(600)
  if (p.url().includes('/unlock')) {
    await p.type('input[type=password]', enc)
    await p.click('button[type=submit]')
    await p.waitForFunction(() => !location.pathname.startsWith('/unlock'), { timeout: 90000 })
  }
  await sleep(600)
}

/** 页面内带 cookie 调后端（同源 /api/v1）。 */
export const apiIn = (p, method, path, body) =>
  p.evaluate(async (method, path, body) => {
    const csrf = (await (await fetch('/api/v1/auth/session', { credentials: 'same-origin' })).json()).csrf
    const r = await fetch('/api/v1' + path, { method, headers: { 'content-type': 'application/json', ...(csrf ? { 'X-CSRF-Token': csrf } : {}) }, body: body ? JSON.stringify(body) : undefined, credentials: 'same-origin' })
    const t = await r.text(); let j; try { j = JSON.parse(t) } catch { j = t }
    return { status: r.status, body: j }
  }, method, path, body)
