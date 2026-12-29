// 外观截图：复用 final.mjs 建好的世界（读 $E2E_OUT/ctx.json），截顶栏、各下拉、弹窗 ×、就地编辑、图内搜索、深色模式。
// 用法：E2E_BASE=http://localhost:5185 E2E_OUT=<final.mjs 的输出目录> SHOTS=<截图目录> node e2e/shots.mjs
import fs from 'node:fs'
import { launch, login, BASE, sleep } from './lib.mjs'

const OUT = process.env.E2E_OUT
const SH = process.env.SHOTS || OUT + '/../shots'
fs.mkdirSync(SH, { recursive: true })
const { A, worldId } = JSON.parse(fs.readFileSync(OUT + '/ctx.json', 'utf8'))
const { p, bag, shot: _s } = await launch({ width: 1440, height: 900 })
const snap = (n, clip) => p.screenshot({ path: `${SH}/${n}.png`, ...(clip ? { clip } : {}) })
const W = (s) => `/w/${worldId}/${s}`
const go = async (path) => {
  await p.goto(BASE + path, { waitUntil: 'networkidle0' }); await sleep(500)
  if (p.url().includes('/unlock')) {
    await p.type('input[type=password]', A.enc); await p.click('button[type=submit]')
    await p.waitForFunction(() => !location.pathname.startsWith('/unlock'), { timeout: 90000 })
    await p.waitForNetworkIdle({ idleTime: 500, timeout: 20000 }).catch(() => {}); await sleep(500)
  }
}
const clickText = async (text, sel = 'button') => {
  const h = await p.evaluateHandle((t, s) => [...document.querySelectorAll(s)].find((x) => x.textContent.trim().includes(t) && x.offsetParent !== null), text, sel)
  const el = h.asElement(); if (!el) throw new Error('找不到：' + text)
  await el.click()
}
const top = { x: 200, y: 0, width: 1240, height: 130 }
const log = (...a) => console.log(...a)

await login(p, A.u, A.pw, A.enc)
await go(W(''))
await sleep(800)
await snap('01-topbar', { x: 0, y: 0, width: 1440, height: 130 })

await p.click('header .u-select'); await sleep(500)
await snap('02-world-dropdown', { x: 0, y: 0, width: 800, height: 260 })
await p.keyboard.press('Escape'); await sleep(300)
await p.click('header .u-select:nth-of-type(2)').catch(async () => { const s = await p.$$('header .u-select'); await s[1].click() }); await sleep(500)
await snap('03-book-dropdown', { x: 0, y: 0, width: 800, height: 260 })
await p.keyboard.press('Escape'); await sleep(300)

// 用户菜单 / 新建菜单 / 通知 tooltip
await p.click('.userbtn'); await sleep(500)
await snap('04-user-menu', { x: 800, y: 0, width: 640, height: 420 })
await p.keyboard.press('Escape'); await p.mouse.click(600, 600); await sleep(300)
await clickText('新建', 'header button'); await sleep(500)
await snap('05-new-menu', { x: 800, y: 0, width: 640, height: 300 })
await p.mouse.click(600, 600); await sleep(300)
await p.hover('[aria-label=通知]'); await sleep(700)
await snap('06-bell-tooltip', { x: 900, y: 0, width: 540, height: 130 })

// 带 × 的弹窗：新建世界；输入后点 × 触发未保存确认
await clickText('新建', 'header button'); await sleep(300); await clickText('世界', '.n-dropdown-option'); await sleep(600)
await snap('07-modal-with-close')
await p.type('.n-modal input', '临时世界'); await sleep(200)
await p.click('.u-modal-x'); await sleep(600)
await snap('08-modal-dirty-confirm')
await clickText('放弃并关闭', '.n-dialog button'); await sleep(500)
const modalGone = await p.$('.n-modal')
log('modal closed after confirm:', !modalGone)

// 图：下拉、中心搜索、图内查找
await go(W('graph')); await sleep(1500)
const tsel = await p.$$('.toolbar .u-select')
log('graph toolbar selects', tsel.length)
await tsel[tsel.length - 1].click(); await sleep(500)
await snap('09-relation-type-dropdown', { x: 200, y: 100, width: 1000, height: 400 })
await p.keyboard.press('Escape'); await sleep(300)
await p.click('[data-testid=center-search] input'); await p.type('[data-testid=center-search] input', '沈'); await sleep(1200)
await snap('10-graph-center-search', { x: 200, y: 100, width: 1000, height: 400 })
await clickText('沈砚', '[data-testid=center-search] .item'); await sleep(2000)
await snap('11-graph-after-center')
await p.click('[data-testid=graph-find]'); await p.type('[data-testid=graph-find]', '沈'); await sleep(600)
await p.keyboard.press('Enter'); await sleep(900)
await snap('12-graph-find-highlight')
await p.keyboard.press('Escape'); await sleep(300)
log('graph find cleared:', (await p.$eval('[data-testid=graph-find]', (e) => e.value)) === '')

// 设定库 / 设定详情 + 就地编辑
await go(W('entities')); await sleep(800)
await snap('13-entities')
await p.evaluate(() => { const e = [...document.querySelectorAll('.content *')].find((x) => x.children.length === 0 && x.textContent.trim() === '沈砚'); e && e.click() }); await sleep(1500)
await snap('14-entity-detail')
await clickText('编辑', '.itext-edit').catch(() => log('no inline edit btn on entity'))
await sleep(500)
await p.keyboard.type('这是就地编辑写下的一段背景。\n第二段：自动增高的文本框。').catch(() => {})
await snap('15-entity-inline-edit')
await p.keyboard.down('Meta'); await p.keyboard.press('s'); await p.keyboard.up('Meta'); await sleep(1200)
await snap('16-entity-inline-saved')

// 大纲：总纲就地编辑 + 卷纲抽屉
await go(W('outline')); await sleep(1000)
await clickText('总纲', '.tabs button'); await sleep(500)
await snap('17-outline-total')
const ib = await p.$$('.itext-edit'); if (ib.length) { await ib[0].click(); await sleep(400); await p.keyboard.type('一句话核心：少年在青灯下问道。'); }
await snap('18-outline-inline-edit')
await p.keyboard.down('Meta'); await p.keyboard.press('s'); await p.keyboard.up('Meta'); await sleep(1200)
await snap('19-outline-inline-saved')
await clickText('卷纲', '.tabs button'); await sleep(300)
await clickText('＋ 新建卷').catch(() => {}); await sleep(700)
await snap('20-outline-volume-drawer')
await p.keyboard.press('Escape'); await sleep(500)

// 世界设置 / 个人设置
await go(W('settings/basic')); await sleep(800); await snap('21-world-settings')
await go('/me/prefs'); await sleep(800); await snap('22-me-prefs')

// 深色模式
await p.evaluate(() => localStorage.setItem('ng_theme', 'dark'))
await go(W('entities')); await sleep(800)
await p.click('header .u-select'); await sleep(500)
await snap('23-dark-world-dropdown', { x: 0, y: 0, width: 1440, height: 420 })
await p.keyboard.press('Escape'); await sleep(300)
await snap('24-dark-entities')
await go(W('graph')); await sleep(1500); await snap('25-dark-graph')
await p.evaluate(() => localStorage.setItem('ng_theme', 'light'))
log('console/http problems:', JSON.stringify([...new Set(bag.console)].slice(0, 10)), JSON.stringify([...new Set(bag.http)].slice(0, 10)))
await p.browser().close()
