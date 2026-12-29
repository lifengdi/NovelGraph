// 全站验收：新用户 → 加密口令 → 加密世界 → 书/设定/关系/章节 → 各页 → 邀请第二个用户 → 授权 → 第二个用户读正文。
// 运行方式见 e2e/README.md。输出：截图 $E2E_OUT/*.png、汇总表 $E2E_OUT/summary.md。
import fs from 'node:fs'
import { launch, login, apiIn, BASE, OUT, sleep } from './lib.mjs'

const ADMIN = { u: process.env.E2E_ADMIN || 'adminadmin', pw: process.env.E2E_ADMIN_PW || 'admin-password-1', enc: process.env.E2E_ADMIN_ENC || 'correct horse battery staple 7' }
const tag = Date.now().toString(36)
const A = { u: `e2ea${tag}`, pw: 'e2e-password-A1', enc: 'e2e correct horse battery A 42' }
const B = { u: `e2eb${tag}`, pw: 'e2e-password-B1', enc: 'e2e correct horse battery B 42' }
const WNAME = `e2e世界${tag}`
const BODY = '夜色沉沉，沈砚提着灯走进青云宗的藏经阁。这是验收脚本写下的第一段正文。'

// 预期内的 4xx（接口约定）：未登录时取会话、查询不存在的资源等。其余都算“意外”。
const EXPECTED = [/^401 GET \/api\/v1\/auth\/session/, /^401 GET \/api\/v1\/me\b/]

const rows = [] // 汇总表
const problems = []
let step = 0
const pad = (n) => String(n).padStart(2, '0')
const log = (...a) => console.log(...a)

async function visit(ctx, name, fn) {
  const { p, bag, reset, shot } = ctx
  reset()
  let err = ''
  try { await fn() } catch (e) { err = String(e.message || e).split('\n')[0] }
  await sleep(500)
  const file = `${pad(++step)}-${name}`
  await shot(file).catch(() => {})
  const con = [...new Set(bag.console)].filter((l) => l.startsWith('dialog') || l.startsWith('error') || l.startsWith('pageerror') || /modal|slot is empty|Cannot read/.test(l))
  const warn = [...new Set(bag.console)].filter((l) => l.startsWith('warning') && !con.includes(l))
  const http = [...new Set(bag.http)].filter((l) => !EXPECTED.some((r) => r.test(l)))
  rows.push({ step: step, name, url: new URL(p.url()).pathname, err, con, warn, http, file })
  log(`${err ? '✗' : '✓'} ${file} console=${con.length} warn=${warn.length} http=${http.length}${err ? ' ERR ' + err : ''}`)
  for (const l of con) log('   console:', l)
  for (const l of warn) log('   warn:', l)
  for (const l of http) log('   http:', l)
}

const ENC = new WeakMap() // page -> 加密口令；整页刷新会丢内存里的密钥，go() 遇到解锁页就自动解锁
const go = async (p, path) => {
  await p.goto(BASE + path, { waitUntil: 'networkidle0' }); await sleep(400)
  if (p.url().includes('/unlock') && ENC.get(p)) {
    await p.type('input[type=password]', ENC.get(p)); await p.click('button[type=submit]')
    await p.waitForFunction(() => !location.pathname.startsWith('/unlock'), { timeout: 90000 })
    await p.waitForNetworkIdle({ idleTime: 500, timeout: 20000 }).catch(() => {}); await sleep(400)
  }
}
const clickText = async (p, text, sel = 'button', last = false) => {
  const h = await p.evaluateHandle((t, s, l) => [...document.querySelectorAll(s)][l ? 'findLast' : 'find']((x) => x.textContent.trim().includes(t) && x.offsetParent !== null), text, sel, last)
  const el = h.asElement(); if (!el) throw new Error('找不到按钮：' + text)
  await el.click().catch(() => el.evaluate((e) => e.click()))
}
/** USelect（NSelect）：点开触发器，再按文字点选项。sel 是触发器的 CSS 选择器。 */
async function pickSel(p, sel, text) {
  await p.click(sel); await p.waitForSelector('.u-select-menu .n-base-select-option', { visible: true })
  await clickText(p, text, '.u-select-menu .n-base-select-option')
  await sleep(300)
}
/** NDropdown 菜单项 */
const ddItems = (p) => p.evaluate(() => [...document.querySelectorAll('.n-dropdown-option')].map((b) => b.textContent.trim()))
/** 在最上层弹窗/表单里按字段标签填值。 */
async function fill(p, label, value, scope = '.card') {
  const h = await p.evaluateHandle((l, sc) => {
    const cards = [...document.querySelectorAll(sc)].filter((c) => c.offsetParent !== null)
    for (const c of cards.reverse()) for (const f of c.querySelectorAll('label.field, .field')) if (f.querySelector('span')?.textContent.includes(l)) return f.querySelector('input,textarea,select')
    return null
  }, label, scope)
  const el = h.asElement(); if (!el) throw new Error('找不到字段：' + label)
  await el.click({ clickCount: 3 }).catch(() => {})
  await el.type(value)
}
/** 弹窗里的输入框必须拿得到焦点（本次要修的问题）：点第一个文本框后 activeElement 就是它。 */
async function expectFocusable(p, what) {
  const ok = await p.evaluate(() => {
    const el = [...document.querySelectorAll('.n-modal input:not([type=checkbox]), .n-modal textarea, .n-modal-container input:not([type=checkbox])')].find((e) => e.offsetParent !== null)
    if (!el) return 'no-input'
    el.focus()
    return document.activeElement === el ? 'ok' : 'blur'
  })
  if (ok !== 'ok') { problems.push(`弹窗输入框拿不到焦点：${what}（${ok}）`); throw new Error('弹窗输入框拿不到焦点：' + what) }
}
async function setupPassphrase(p, enc) {
  await p.waitForFunction(() => document.body.innerText.includes('加密口令（至少 12 位）'))
  await sleep(300)
  const pw = await p.$$('input[type=password]'); await pw[0].type(enc); await pw[1].type(enc)
  await clickText(p, '下一步')
  await p.waitForFunction(() => document.body.innerText.includes('保存恢复码'))
  const words = await p.$$eval('.words .tag', (els) => els.map((e) => e.textContent.replace(/^\d+\.\s*/, '').trim()))
  const label = await p.$$eval('form p.small', (els) => els.map((e) => e.textContent).find((t) => t.includes('确认一下')))
  const idx = [...label.matchAll(/\d+/g)].map((m) => +m[0] - 1)
  const fields = await p.$$('form .row input')
  for (let k = 0; k < 3; k++) await fields[k].type(words[idx[k]])
  await p.click('input[type=checkbox]')
  await clickText(p, '完成')
  await p.waitForFunction(() => !location.pathname.startsWith('/passphrase') && !document.body.innerText.includes('正在加密密钥'), { timeout: 90000 })
  await sleep(800)
}

// ------------------------------------------------------------------ 管理员建用户 A
const adm = await launch()
await login(adm.p, ADMIN.u, ADMIN.pw, ADMIN.enc)
ENC.set(adm.p, ADMIN.enc)
for (const u of [A]) { // B 走邀请链接自己注册
  const r = await apiIn(adm.p, 'POST', '/admin/users', { username: u.u, password: u.pw, is_admin: false })
  if (r.status >= 300) { log('建用户失败', r.status, JSON.stringify(r.body)); process.exit(1) }
}
log('已建用户', A.u)

// ------------------------------------------------------------------ 用户 A
const a = await launch()
const ap = a.p
ENC.set(ap, A.enc)
let worldId = ''
let inviteUrl = ''
await visit(a, 'a-login', async () => {
  await ap.goto(BASE + '/login', { waitUntil: 'networkidle0' })
  await ap.waitForSelector('input[autocomplete=username]')
  await ap.type('input[autocomplete=username]', A.u); await ap.type('input[type=password]', A.pw)
  await ap.click('button[type=submit]')
  await ap.waitForFunction(() => !location.pathname.startsWith('/login'), { timeout: 20000 })
})
await visit(a, 'a-set-passphrase', async () => {
  await ap.waitForFunction(() => location.pathname.startsWith('/passphrase'), { timeout: 10000 })
  await setupPassphrase(ap, A.enc)
})
await visit(a, 'a-new-world-encrypted', async () => {
  await go(ap, '/')
  await pickSel(ap, 'header .u-select', '新建世界')
  await ap.waitForSelector('.n-modal input'); await sleep(300)
  await expectFocusable(ap, '新建世界')
  await fill(ap, '世界名', WNAME); await fill(ap, '第一本书的书名', '第一卷')
  // 默认勾选“正文客户端加密”
  const enc = await ap.$eval('.n-modal .opt.on', (c) => c.textContent.includes('客户端加密'))
  if (!enc) throw new Error('默认没有勾选正文加密')
  await clickText(ap, '创建')
  await ap.waitForFunction(() => /\/w\/[0-9a-f-]{36}/.test(location.pathname), { timeout: 60000 })
  worldId = ap.url().match(/\/w\/([0-9a-f-]{36})/)[1]
  fs.writeFileSync(OUT + '/ctx.json', JSON.stringify({ A, worldId, wname: WNAME })) // 供 e2e/shots.mjs 复用这个世界
  await sleep(1500)
})
const W = (s) => `/w/${worldId}/${s}`
await visit(a, 'a-new-book', async () => {
  await clickText(ap, '新建', 'header button'); await clickText(ap, '书', '.n-dropdown-option')
  await ap.waitForSelector('.n-modal input'); await sleep(300)
  await expectFocusable(ap, '新建书')
  await fill(ap, '书名', '第二卷'); await clickText(ap, '保存')
  await sleep(1200)
})
await visit(a, 'a-new-entity-1', async () => {
  await go(ap, W('entities'))
  await clickText(ap, '＋ 新建', 'button', true)
  await ap.waitForSelector('.n-modal input'); await sleep(300)
  await expectFocusable(ap, '新建设定')
  await fill(ap, '名称', '沈砚'); await fill(ap, '一句话简介', '青云宗外门弟子')
  await fill(ap, '隐藏设定', '其实是前朝遗孤')
  await clickText(ap, '保存')
  await ap.waitForFunction(() => /\/entities\/[0-9a-f-]{36}/.test(location.pathname), { timeout: 30000 })
})
await visit(a, 'a-new-entity-2', async () => {
  await go(ap, W('entities'))
  await clickText(ap, '＋ 新建', 'button', true)
  await ap.waitForSelector('.n-modal input'); await sleep(300)
  await fill(ap, '名称', '林晚'); await fill(ap, '一句话简介', '藏经阁管事')
  await clickText(ap, '保存')
  await ap.waitForFunction(() => /\/entities\/[0-9a-f-]{36}/.test(location.pathname), { timeout: 30000 })
})
await visit(a, 'a-new-relation', async () => {
  await go(ap, W('graph'))
  await clickText(ap, '＋ 新建关系')
  await ap.waitForSelector('.n-modal input'); await sleep(300)
  await expectFocusable(ap, '新建关系')
  // 起点预填为图中心；终点选另一个人
  const srcName = await ap.$eval('.n-modal .field .tag', (e) => e.textContent.trim())
  const other = srcName === '沈砚' ? '林晚' : '沈砚'
  const ins = await ap.$$('.n-modal input[placeholder*="搜索设定"]')
  await ins[0].click(); await ins[0].type(other); await sleep(900)
  await clickText(ap, other, '.n-modal .dropdown .item')
  await clickText(ap, '保存')
  await sleep(1500)
  const still = await ap.$('.n-modal .err-text')
  const t = still ? await still.evaluate((e) => e.textContent.trim()) : ''
  if (t) throw new Error('建关系失败：' + t)
})
await visit(a, 'a-new-chapter', async () => {
  await go(ap, W('chapters'))
  await clickText(ap, '新建', 'button', true)
  await ap.waitForSelector('.n-modal input'); await sleep(300)
  await expectFocusable(ap, '新建章节')
  await fill(ap, '章名', '第一章 夜入藏经阁'); await fill(ap, '本章大纲', '沈砚夜探藏经阁')
  await clickText(ap, '保存')
  await sleep(1500)
})
await visit(a, 'a-write-chapter', async () => {
  await go(ap, W('chapters'))
  const href = await ap.evaluate(() => [...document.querySelectorAll('a,button,tr')].find((e) => /第一章/.test(e.textContent))?.outerHTML.slice(0, 80))
  // 章节列表点进编辑页：优先找链接，其次按钮
  const ok = await ap.evaluate(() => {
    const el = [...document.querySelectorAll('a,button')].find((e) => /(写|编辑|打开)/.test(e.textContent) && e.closest('tr,li,.card'))
    if (el) { el.click(); return true }
    return false
  })
  if (!ok) throw new Error('章节列表里没找到进入编辑器的入口 ' + href)
  await ap.waitForSelector('[data-testid=editor]', { timeout: 30000 })
  await ap.click('[data-testid=editor]'); await ap.keyboard.type(BODY)
  await ap.click('[data-testid=save-btn]')
  await ap.waitForFunction(() => /加密保存|已保存/.test(document.querySelector('[data-testid=save-state]')?.textContent || '') && !/还没有正文/.test(document.querySelector('[data-testid=save-state]')?.textContent || ''), { timeout: 30000 })
})
const chapterUrl = ap.url()
await visit(a, 'a-editor-prefs', async () => {
  // 偏好：字号 22px、行宽 700px，打开编辑器后应生效
  await apiIn(ap, 'PUT', '/me/settings', { prefs: { theme: 'light', editor_font_size: 22, line_width: 700, autosave_seconds: 60, default_page: 'home' } })
  await go(ap, chapterUrl.replace(BASE, '')); await sleep(1200)
  const r = await ap.evaluate(() => { const e = document.querySelector('[data-testid=editor]'); const cs = e && getComputedStyle(e); return cs ? { fs: cs.fontSize, w: Math.round(e.getBoundingClientRect().width) } : null })
  if (!r || r.fs !== '22px' || r.w > 700) throw new Error('编辑器没有应用偏好：' + JSON.stringify(r))
  await apiIn(ap, 'PUT', '/me/settings', { prefs: { theme: 'light', editor_font_size: 16, line_width: 860, autosave_seconds: 180, default_page: 'home' } })
})

// 世界各页
const WORLD_PAGES = [['home', '世界首页'], ['entities', '设定库'], ['graph', '关系图'], ['timeline', '时间线'], ['map', '地图'], ['outline', '大纲'], ['chapters', '章节列表'], ['foreshadows', '伏笔'], ['rules', '规则检查'], ['codex', '设定本'], ['compare', '对比'], ['search', '检索'], ['ai', 'AI助手'], ['ai-settings', 'AI设置'], ['io', '导入导出'], ['trash', '回收站'],
  ['settings/basic', '设置-基本'], ['settings/members', '设置-成员'], ['settings/encryption', '设置-加密'], ['settings/schemas', '设置-设定类型'], ['settings/relation-types', '设置-关系类型'], ['settings/rules', '设置-规则'], ['settings/sync', '设置-同步'], ['settings/danger', '设置-危险操作']]
for (const [path, name] of WORLD_PAGES) await visit(a, `a-${name}`, async () => { await go(ap, W(path)); await sleep(700) })

// 大纲加密提示（encrypt_outline）
await visit(a, 'a-outline-encrypt-notice', async () => {
  const r = await apiIn(ap, 'PUT', `/worlds/${worldId}/settings`, { encrypt_outline: true })
  if (r.status >= 300) throw new Error('开启大纲加密失败 ' + r.status)
  for (const path of ['outline', chapterUrl.replace(BASE, '').replace(/^\//, '')]) {
    await go(ap, path.startsWith('w/') ? '/' + path : W(path)); await sleep(1500)
    const has = await ap.$('[data-testid=outline-enc-notice]')
    if (!has) throw new Error('没有显示大纲加密提示：' + path)
  }
  await go(ap, W('settings/encryption'))
  const txt = await ap.evaluate(() => document.body.innerText)
  if (!txt.includes('一期暂不支持大纲加密')) throw new Error('世界设置开关旁没有写清楚')
  await apiIn(ap, 'PUT', `/worlds/${worldId}/settings`, { encrypt_outline: false })
})

// 暗色模式：弹窗、下拉、抽屉跟随
await visit(a, 'a-dark-mode', async () => {
  await apiIn(ap, 'PUT', '/me/settings', { prefs: { theme: 'dark', editor_font_size: 16, line_width: 860, autosave_seconds: 180, default_page: 'home' } })
  await go(ap, W('entities'))
  await clickText(ap, '＋ 新建', 'button', true); await sleep(600)
  const bg = await ap.evaluate(() => getComputedStyle(document.querySelector('.n-modal .card') || document.body).backgroundColor)
  await ap.screenshot({ path: `${OUT}/${pad(step + 1)}-a-dark-modal.png` })
  await ap.keyboard.press('Escape'); await clickText(ap, '取消').catch(() => {})
  await sleep(400)
  await ap.keyboard.press('?'); await sleep(600)
  await ap.screenshot({ path: `${OUT}/${pad(step + 1)}-a-dark-drawer.png` })
  const drawerBg = await ap.evaluate(() => { const d = document.querySelector('.n-drawer'); return d ? getComputedStyle(d).backgroundColor : 'none' })
  log('   dark modal bg', bg, 'drawer bg', drawerBg)
  if (/rgb\(255, 255, 255\)/.test(drawerBg)) throw new Error('抽屉没有跟随暗色：' + drawerBg)
  await apiIn(ap, 'PUT', '/me/settings', { prefs: { theme: 'light', editor_font_size: 16, line_width: 860, autosave_seconds: 180, default_page: 'home' } })
  await ap.evaluate(() => localStorage.setItem('ng_theme', 'light'))
})

// 个人设置各页
for (const [path, name] of [['profile', '资料'], ['prefs', '偏好'], ['security', '安全'], ['encryption', '加密'], ['notifications', '通知'], ['account', '账号']]) {
  await visit(a, `a-me-${name}`, async () => { await go(ap, '/me/' + path); await sleep(500) })
}

// 邀请第二个用户（只读）
await visit(a, 'a-invite', async () => {
  await go(ap, W('settings/members'))
  await pickSel(ap, '[aria-label="邀请角色"]', '只读')
  await ap.click('[data-test=new-invite]')
  await ap.waitForFunction(() => document.body.innerText.includes('邀请链接已生成'), { timeout: 20000 })
  inviteUrl = await ap.evaluate(() => document.querySelector('.banner .mono')?.textContent.trim())
  if (!inviteUrl) throw new Error('没拿到邀请链接')
  inviteUrl = inviteUrl.replace(/^https?:\/\/[^/]+/, '')
})

// ------------------------------------------------------------------ 用户 B
const bx = await launch()
const bp = bx.p
ENC.set(bp, B.enc)
await visit(bx, 'b-invite-register', async () => {
  await go(bp, inviteUrl)
  await bp.waitForSelector('input[autocomplete=username]')
  await bp.type('input[autocomplete=username]', B.u)
  const pws = await bp.$$('input[type=password]'); await pws[0].type(B.pw); await pws[1].type(B.pw)
  await clickText(bp, '注册新账号')
  await bp.waitForFunction(() => document.body.innerText.includes('设置加密口令'), { timeout: 20000 })
  await setupPassphrase(bp, B.enc)
  await bp.waitForFunction(() => /\/w\/[0-9a-f-]{36}/.test(location.pathname), { timeout: 30000 })
  await sleep(1200)
})
await visit(bx, 'b-before-grant', async () => {
  await go(bp, W('chapters')); await sleep(800)
  // 所有者安全码核对弹窗：按钮“已核对，一致”
  const has = await bp.evaluate(() => document.body.innerText.includes('核对所有者安全码'))
  if (has) { await clickText(bp, '已核对，一致'); await sleep(800) }
})

// A 授权 B
await visit(a, 'a-grant-b', async () => {
  await go(ap, W('settings/members')); await sleep(1000)
  await ap.click('[data-test=open-grant]')
  await ap.waitForSelector('[data-test=safety-code]'); await sleep(500)
  await ap.screenshot({ path: `${OUT}/${pad(step + 1)}-a-grant-dialog.png` })
  await ap.click('[data-test=sure]'); await ap.click('[data-test=grant]')
  await ap.waitForFunction(() => !document.querySelector('[data-test=grant]'), { timeout: 30000 })
  await sleep(800)
})

// B 读正文
await visit(bx, 'b-read-body', async () => {
  await go(bp, chapterUrl.replace(BASE, ''))
  await bp.waitForSelector('[data-testid=editor]', { timeout: 30000 })
  await sleep(1500)
  if (await bp.evaluate(() => document.body.innerText.includes('核对所有者安全码'))) await clickText(bp, '已核对，一致') // 第一次进入：核对所有者安全码
  await bp.waitForFunction((t) => document.querySelector('[data-testid=editor]')?.textContent.includes(t), { timeout: 30000 }, '沈砚提着灯')
})

// B（只读）看不到写入入口；顶栏“＋ 新建”菜单里只剩“世界”
await visit(bx, 'b-viewer-new-menu', async () => {
  await go(bp, W('entities'))
  await clickText(bp, '新建', 'header button'); await sleep(300)
  const items = await ddItems(bp)
  if (items.some((t) => /书|章节|设定/.test(t))) throw new Error('viewer 的新建菜单仍有：' + items.join(' / '))
})
const WRITE_RE = /(＋|新建|编辑|删除|保存|导入|恢复|彻底|授权|邀请|撤销|移除|生成|添加|重命名)/
for (const [path, name] of [['entities', '设定库'], ['graph', '关系图'], ['outline', '大纲'], ['chapters', '章节列表'], ['foreshadows', '伏笔'], ['trash', '回收站'], ['settings/basic', '设置-基本'], ['settings/members', '设置-成员'], ['settings/encryption', '设置-加密'], ['settings/schemas', '设置-设定类型'], ['settings/danger', '设置-危险操作']]) {
  await visit(bx, `b-viewer-${name}`, async () => {
    await go(bp, W(path)); await sleep(1000)
    const btns = await bp.evaluate(() => [...document.querySelectorAll('.content button:not([disabled])')].filter((b) => b.offsetParent !== null).map((b) => b.textContent.trim()).filter(Boolean))
    const bad = [...new Set(btns.filter((t) => /^(＋(?!$)|新建|编辑|删除|保存|导入|恢复|彻底删除|授权|生成|添加|撤销|移除)/.test(t) || /(＋ ?新建|新建章|编辑章纲|删除)/.test(t)))]
    if (bad.length) { problems.push(`viewer 在 ${name} 仍看到写入入口：${bad.join(' / ')}`); throw new Error('viewer 看到写入入口：' + bad.join(' / ')) }
  })
}

// ------------------------------------------------------------------ 系统管理各页（管理员）
for (const [path, name] of [['settings', '系统设置'], ['users', '用户管理'], ['audit', '审计日志'], ['backups', '备份'], ['info', '系统信息']]) {
  await visit(adm, `admin-${name}`, async () => { await go(adm.p, '/admin/' + path); await sleep(700) })
}
// 回收站：A 删除设定后能在回收站看到（走 UI 删除）
await visit(a, 'a-trash-after-delete', async () => {
  const list = await apiIn(ap, 'GET', `/worlds/${worldId}/entities?q=${encodeURIComponent('林晚')}`)
  const id = list.body.find?.((x) => x.name === '林晚')?.id
  if (!id) throw new Error('找不到设定 林晚')
  await go(ap, W('entities/' + id)); await sleep(800)
  await clickText(ap, '删除'); await sleep(500)
  await clickText(ap, '放进回收站', '.n-modal button'); await sleep(1500)
  await go(ap, W('trash')); await sleep(800)
  const t = await ap.evaluate(() => document.body.innerText)
  if (!t.includes('林晚')) throw new Error('回收站里没有刚删除的设定')
})

// ------------------------------------------------------------------ 汇总
const esc = (s) => s.replace(/\|/g, '\\|')
let md = `# 全站验收汇总（${new Date().toISOString()}）\n\n用户 A=${A.u}，用户 B=${B.u}（只读），世界=${WNAME}（${worldId}）\n\n| # | 步骤 | 路径 | 结果 | 控制台 error | 控制台 warning | 失败请求 | 截图 |\n|---|---|---|---|---|---|---|---|\n`
for (const r of rows) md += `| ${r.step} | ${r.name} | ${r.url} | ${r.err ? '✗ ' + esc(r.err) : '✓'} | ${r.con.length ? esc(r.con.join('；')) : 0} | ${r.warn.length} | ${r.http.length ? esc(r.http.join('；')) : 0} | ${r.file}.png |\n`
const bad = rows.filter((r) => r.err || r.con.length || r.http.length)
md += `\n步骤 ${rows.length}，异常 ${bad.length}。\n`
if (problems.length) md += `\n## 发现的问题\n${problems.map((x) => '- ' + x).join('\n')}\n`
fs.writeFileSync(`${OUT}/summary.md`, md)
log('\n' + md)
for (const c of [adm, a, bx]) await c.b.close()
process.exit(bad.length ? 1 : 0)
