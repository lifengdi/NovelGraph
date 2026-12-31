<script setup lang="ts">
import USelect from '@/components/ui/USelect.vue'
import UDrawer from '@/components/ui/UDrawer.vue'
import { useViewport } from '@/composables/useViewport'
// 章节编辑（app3.js loadCh/updateAppear/mentionHTML、app5.js renderEdPanel、app9.js 同步与审核、app10.js 草稿）。
// 正文只在浏览器里加解密（crypto.md）；草稿存 IndexedDB 且用 DEK 加密；保存后按段落哈希算出改动段落触发 AI 同步。
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import { useMessage } from 'naive-ui'
import { EditorContent, useEditor } from '@tiptap/vue-3'
import StarterKit from '@tiptap/starter-kit'
import Placeholder from '@tiptap/extension-placeholder'
import { Markdown } from 'tiptap-markdown'
import { api } from '@/api/client'
import { fetchAllChaptersBrief, fetchAllEntitiesBrief, type ChapterBrief } from '@/api/brief'
import { useWorldStore } from '@/stores/world'
import { useKeyringStore } from '@/stores/keyring'
import { useUiStore } from '@/stores/ui'
import { userPrefs } from '@/composables/useUserPrefs'
import { b64d, b64e, openText, paragraphHashes, sealText, splitParagraphs, type Dek } from '@/crypto'
import LoadingSkeleton from '@/components/LoadingSkeleton.vue'
import ChapterSidePanel from '@/components/editor/ChapterSidePanel.vue'
import SyncPanel from '@/components/editor/SyncPanel.vue'
import MergeView from '@/components/editor/MergeView.vue'
import RevisionsPanel from '@/components/editor/RevisionsPanel.vue'
import { buildSave, fetchChapter, NoDek, putBody, readBody, type Chapter } from '@/components/editor/chapterIo'
import { delDraft, draftKey, getDraft, getSeen, putDraft, putSeen, type Draft } from '@/components/editor/drafts'
import { changedParas, countWords, hexToB64, renderMd } from '@/components/editor/logic'
import { linkMentions, makeMention } from '@/components/editor/mention'
import ChapterCreateModal from '@/components/fb/ChapterCreateModal.vue'

const route = useRoute()
const router = useRouter()
const msg = useMessage()
const world = useWorldStore()
const ring = useKeyringStore()
const ui = useUiStore()
const { isCompact, isPhone } = useViewport()
const sideShow = ref(false) // 手机 / 平板：章节资料放进抽屉

const wid = computed(() => String(route.params.world))
const cid = computed(() => String(route.params.id))
const encrypted = computed(() => !!world.current?.encrypt_body)
const kvSave = computed(() => world.current?.rotation?.to_version ?? world.keyVersion) // 轮换进行中用 to_version 加密
const dekOf = (kv: number): Dek | undefined => ring.getDek(wid.value, kv)
const dekSave = computed(() => (ring.version, dekOf(kvSave.value)))

const ch = ref<Chapter | null>(null)
const chapters = ref<ChapterBrief[]>([]) // 摘要：下拉只要章号 / 标题 / 字数；上一章 / 下一章纲给侧栏用预览
const loading = ref(true)
const loadErr = ref('')
const noKey = ref('')
const saving = ref(false)
const state = ref<'saved' | 'dirty' | 'draft' | 'saving' | 'offline' | 'error'>('saved')
const stateText = ref('')
const dirty = ref(false)
const rollbackWarn = ref('')
const sideTick = ref(0)
const mentionIdsNow = ref<string[]>([])
const appearIds = ref<string[]>([])
const covered = ref<Set<string>>(new Set())
const paragraphs = ref<string[]>([])
const syncRef = ref<InstanceType<typeof SyncPanel> | null>(null)
const syncMode = computed(() => String((world.current?.settings as { sync?: { mode?: string } } | undefined)?.sync?.mode ?? 'review'))

// 实体名册：@ 提及与侧栏显示名字用
const idName = ref(new Map<string, string>())
const entType = ref(new Map<string, string>())
const nameToId = computed(() => new Map([...idName.value].map(([id, n]) => [n, id])))
async function loadNames() {
  const got = new Map<string, string>()
  const types = new Map<string, string>()
  // 只要名字和类型：摘要模式（不含档案 / 隐藏设定 / 属性），每页 500，最多 6 页
  ;(await fetchAllEntitiesBrief(wid.value, {}, 6)).forEach((e) => (got.set(e.id, e.name), types.set(e.id, e.type)))
  idName.value = got
  entType.value = types
}

const readonlyReason = computed(() => {
  if (!world.canWrite) return '你在这个世界里是只读成员，不能编辑正文。'
  if (encrypted.value) {
    const k = world.keyState
    if (k === 'waiting_owner') return '正文已加密，你还在等待所有者授权正文，现在只能阅读章纲与设定。'
    if (k === 'locked' || ring.locked) return '加密口令还没解锁，不能查看或编辑正文。'
    if (k !== 'ready') return '正文密钥还没准备好（' + k + '），暂时只读。'
    if (!dekSave.value) return `缺少第 ${kvSave.value} 版密钥（正在轮换密钥），暂时只读。`
  }
  return ''
})
const readonly = computed(() => !!readonlyReason.value)

// ---- 编辑器 ----
const mention = makeMention(() => wid.value)
const editor = useEditor({
  extensions: [StarterKit.configure({ heading: { levels: [1, 2, 3] } }), Placeholder.configure({ placeholder: '在这里写正文。输入 @ 加名字可以提及设定，提及会自动记进"出场"。' }), Markdown.configure({ html: true, breaks: false, tightLists: true }), mention],
  content: '',
  editorProps: { attributes: { class: 'editor', spellcheck: 'false', 'data-testid': 'editor' } },
  onUpdate: () => onEdit(),
})
const getMd = (): string => (editor.value ? (editor.value.storage.markdown.getMarkdown() as string) : '')
function setMd(md: string) {
  const e = editor.value
  if (!e) return
  e.commands.setContent(renderMd(md), false) // 所有展示的正文都先过 DOMPurify
  linkMentions(e, nameToId.value)
  refreshMentions()
}
function refreshMentions() {
  const ids = new Set<string>()
  editor.value?.state.doc.descendants((n) => {
    if (n.type.name === 'mention') ids.add(n.attrs.id)
  })
  mentionIdsNow.value = [...ids]
  appearIds.value = [...new Set([...ids, ...covered.value])]
}
watch(readonly, (r) => editor.value?.setEditable(!r), { immediate: true })
watch(editor, (e) => e?.setEditable(!readonly.value))

let baseMd = '' // 已知的云端正文（规范化后）
let syncHashes: string[] = [] // 上次同步到 AI 的段落哈希
const stamp = () => new Date().toLocaleTimeString().slice(0, 5)

// ---- 载入 ----
const draftBar = ref<Draft | null>(null)
let draftText = ''
let loadSeq = 0
async function load() {
  const my = ++loadSeq
  loading.value = true
  loadErr.value = ''
  noKey.value = ''
  rollbackWarn.value = ''
  draftBar.value = null
  dirty.value = false
  try {
    if (!world.current || world.current.id !== wid.value) await world.enter(wid.value)
    const [row] = await Promise.all([fetchChapter(wid.value, cid.value), loadNames()])
    if (my !== loadSeq) return
    ch.value = row
    // 章节下拉：只取这本书的摘要（先前是整世界全量，含每章章纲）；后台取，不阻塞编辑
    // 先放当前章，下拉马上有内容；整本书的名单到了再替换
    if (!chapters.value.some((c) => c.id === row.id && c.book_id === row.book_id)) chapters.value = [row as unknown as ChapterBrief]
    void fetchAllChaptersBrief(wid.value, row.book_id).then((l) => { if (my === loadSeq && l.length) chapters.value = l }).catch(() => undefined)
    let md = ''
    try {
      md = await readBody(row, encrypted.value, dekOf)
    } catch (e) {
      if (e instanceof NoDek) noKey.value = e.message
      else throw e
    }
    // 回滚检测：服务端返回的版本比本机最近看到的更旧
    const seen = await getSeen(draftKey(wid.value, row.id)).catch(() => undefined)
    if (seen && (row.body_rev < seen.bodyRev || (row.body_rev === seen.bodyRev && seen.bodyHash && row.body_hash && seen.bodyHash !== row.body_hash)))
      rollbackWarn.value = `服务器返回的是第 ${row.body_rev} 版正文，而你上次在本机看到的是第 ${seen.bodyRev} 版。这一章可能被回滚或篡改，请先别覆盖保存，联系所有者核对。`
    syncHashes = seen?.syncHashes ?? []
    await nextTick()
    setMd(md)
    baseMd = getMd()
    paragraphs.value = splitParagraphs(baseMd)
    if (!seen?.syncHashes) syncHashes = await hashesOf(baseMd)
    if (!rollbackWarn.value || !seen || row.body_rev >= seen.bodyRev) void putSeen({ key: draftKey(wid.value, row.id), bodyRev: row.body_rev, bodyHash: row.body_hash, syncHashes })
    state.value = 'saved'
    stateText.value = row.has_body ? `已保存 · 第 ${row.body_rev} 版 · ${new Date(row.updated_at).toLocaleString()}` : '还没有正文'
    await loadAppearances(row)
    refreshMentions()
    await checkDraft(row, md)
    loading.value = false
  } catch (e) {
    if (my !== loadSeq) return
    loadErr.value = (e as Error).message
    loading.value = false
  }
}
async function loadAppearances(row: Chapter) {
  try {
    const rs = await api.get<{ entity_id: string; chapters: [number, number | null] }[]>(`/worlds/${wid.value}/appearances`, { query: { book: row.book_id }, quiet: true })
    covered.value = new Set(rs.filter((a) => row.no >= a.chapters[0] && (a.chapters[1] == null || row.no < a.chapters[1])).map((a) => a.entity_id))
  } catch {
    covered.value = new Set()
  }
}

// ---- 草稿（16.5）----
async function sealDraft(md: string): Promise<Partial<Draft>> {
  if (!encrypted.value) return { plain: md }
  const kv = kvSave.value
  const dek = dekOf(kv)
  if (!dek) throw new NoDek('没有密钥')
  const s = await sealText(dek, md, `draft|${cid.value}|${kv}`)
  return { kv, cipher: b64e(s.cipher), nonce: b64e(s.nonce) }
}
async function openDraft(d: Draft): Promise<string> {
  if (d.plain != null) return d.plain
  const dek = dekOf(d.kv ?? 1)
  if (!dek) throw new NoDek('没有密钥')
  return openText(dek, b64d(d.cipher!), b64d(d.nonce!), `draft|${cid.value}|${d.kv}`)
}
let t2: number | undefined
let tMax: number | undefined
async function saveDraft() {
  window.clearTimeout(t2)
  window.clearTimeout(tMax)
  tMax = undefined
  if (!ch.value || !dirty.value || readonly.value) return
  try {
    const md = getMd()
    await putDraft({ key: draftKey(wid.value, ch.value.id), at: Date.now(), baseRev: ch.value.body_rev, baseVersion: ch.value.version, kv: null, ...(await sealDraft(md)) })
    if (state.value === 'dirty' || state.value === 'draft') {
      state.value = 'draft'
      stateText.value = `草稿已存本机 ${stamp()}${navigator.onLine ? '' : '（离线，联网后自动上传）'}`
    }
  } catch {
    /* 本地草稿失败不影响编辑 */
  }
}
function onEdit() {
  refreshMentions()
  if (!ch.value) return
  const d = getMd() !== baseMd
  dirty.value = d
  if (!d) return
  if (state.value !== 'saving') {
    state.value = 'dirty'
    stateText.value = navigator.onLine ? '未保存' : '未保存（离线）'
  }
  window.clearTimeout(t2)
  t2 = window.setTimeout(saveDraft, 2000) // 停止输入 2 秒后
  if (tMax === undefined) tMax = window.setTimeout(saveDraft, 30000) // 至少每 30 秒
}
async function checkDraft(row: Chapter, cloudMd: string) {
  const d = await getDraft(draftKey(wid.value, row.id)).catch(() => undefined)
  if (!d) return
  let t = ''
  try {
    t = await openDraft(d)
  } catch {
    return
  }
  if (t.trim() === cloudMd.trim() || d.at <= new Date(row.updated_at).getTime()) {
    void delDraft(d.key)
    return
  }
  draftText = t
  draftBar.value = d
}
function restoreDraft() {
  setMd(draftText)
  onEdit()
  state.value = 'dirty'
  stateText.value = '已恢复本机草稿，尚未保存'
  draftBar.value = null
}
function useCloud() {
  void delDraft(draftKey(wid.value, cid.value))
  draftBar.value = null
}

// ---- 保存 ----
const mergeShow = ref(false)
const merge = ref({ cloud: '', mine: '', cloudLabel: '云端版本', mineLabel: '我的版本', title: '版本冲突：选择保留哪一边' })
let cloudAhead: Chapter | null = null
let mergeFor: 'conflict' | 'draft' = 'conflict'
async function hashesOf(md: string): Promise<string[]> {
  const dek = dekSave.value ?? dekOf(world.keyVersion)
  return dek ? paragraphHashes(dek, md) : Promise.all(splitParagraphs(md).map((p) => plainHash(p)))
}
async function plainHash(p: string): Promise<string> {
  const d = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(p))
  return Array.from(new Uint8Array(d), (x) => x.toString(16).padStart(2, '0')).join('')
}
async function recordAppearances(row: Chapter) {
  if (!world.canWrite) return
  for (const id of mentionIdsNow.value) {
    if (covered.value.has(id)) continue
    try {
      await api.put(`/worlds/${wid.value}/appearances`, { entity_id: id, book_id: row.book_id, chapters: [row.no, row.no + 1] }, { quiet: true })
      covered.value.add(id)
    } catch {
      /* 出场记录失败不影响保存 */
    }
  }
  refreshMentions()
}

let again = false
async function save(mode: 'manual' | 'auto', retried = false): Promise<boolean> {
  if (!ch.value || readonly.value || rollbackWarn.value && mode === 'auto') return false
  if (saving.value) {
    again = again || mode === 'manual'
    return false
  }
  const md = getMd()
  const changed = md !== baseMd
  if (!changed && mode === 'auto') return true
  saving.value = true
  state.value = 'saving'
  stateText.value = '保存中…'
  try {
    if (changed) {
      const body = await buildSave({ encrypted: encrypted.value, dek: dekSave.value, kv: kvSave.value, ch: ch.value, md, words: countWords(md), auto: mode === 'auto', nextRevision: ch.value.next_revision_version ?? 1 })
      const r = await putBody(wid.value, ch.value.id, ch.value.version, body)
      if (r.status === 'offline') {
        state.value = 'offline'
        stateText.value = '网络断开，继续写：联网后自动上传（草稿已存本机）'
        void saveDraft()
        return false
      }
      if (r.status === 'conflict') {
        const cloud = await fetchChapter(wid.value, ch.value.id)
        if (!retried && cloud.body_rev === ch.value.body_rev && cloud.body_hash === ch.value.body_hash) {
          // 只是别处改了章纲等元数据，正文没变：换上新版本号再存一次
          ch.value = { ...ch.value, ...pickMeta(cloud), version: cloud.version, next_revision_version: cloud.next_revision_version }
          saving.value = false
          return save(mode, true)
        }
        let cloudMd = ''
        try {
          cloudMd = await readBody(cloud, encrypted.value, dekOf)
        } catch {
          cloudMd = '（云端版本解不开：缺少密钥）'
        }
        cloudAhead = cloud
        mergeFor = 'conflict'
        merge.value = { cloud: cloudMd, mine: md, cloudLabel: '云端版本', mineLabel: '我的版本', title: r.code === 'stale_body_rev' ? '云端的正文版本比本机新：选择保留哪一边' : '版本冲突：这一章在别处被改过' }
        mergeShow.value = true
        state.value = 'error'
        stateText.value = '版本冲突，需要合并'
        return false
      }
      if (r.status === 'error') {
        state.value = 'error'
        stateText.value = '保存失败：' + r.message
        if (mode === 'manual') msg.error('保存失败：' + r.message)
        return false
      }
      ch.value = { ...ch.value, ...r.data }
      baseMd = md
      paragraphs.value = splitParagraphs(md)
      dirty.value = false
      void delDraft(draftKey(wid.value, ch.value.id))
      void putSeen({ key: draftKey(wid.value, ch.value.id), bodyRev: ch.value.body_rev, bodyHash: ch.value.body_hash, syncHashes })
      hashesOf(md).then((hs) => api.put(`/worlds/${wid.value}/chapters/${ch.value!.id}/para-hash`, { hashes: hs.map(hexToB64), version: ch.value!.body_rev }, { quiet: true })).catch(() => undefined)
      state.value = 'saved'
      stateText.value = `${mode === 'auto' ? '已自动保存到云端' : (encrypted.value ? '已加密保存' : '已保存')} · 第 ${ch.value.body_rev} 版 · ${stamp()}`
      if (mode === 'manual') msg.success(encrypted.value ? '正文已在浏览器加密后上传（云端只存密文）' : '正文已保存')
      await recordAppearances(ch.value)
    }
    if (mode === 'manual') await triggerSync(md)
    return true
  } catch (e) {
    state.value = 'error'
    stateText.value = '保存失败：' + (e as Error).message
    if (mode === 'manual') msg.error(stateText.value)
    return false
  } finally {
    saving.value = false
    if (again) {
      again = false
      void save('manual')
    }
  }
}
const pickMeta = (c: Chapter) => ({ title: c.title, outline: c.outline, hook: c.hook, requirements: c.requirements, pov_entity: c.pov_entity, target_words: c.target_words, no: c.no, volume: c.volume })

async function triggerSync(md: string) {
  if (!ch.value) return
  const now = await hashesOf(md)
  const paras = changedParas(syncHashes, now)
  try {
    const r = await syncRef.value?.trigger(paras)
    if (r && r.taskId != null) {
      syncHashes = now
      void putSeen({ key: draftKey(wid.value, ch.value.id), bodyRev: ch.value.body_rev, bodyHash: ch.value.body_hash, syncHashes })
    } else if (r?.mode !== 'off' && !paras.length) syncHashes = now
  } catch (e) {
    msg.warning('正文已保存，但提交同步失败：' + (e as Error).message)
  }
}

function onMergeChoose(kind: 'cloud' | 'mine' | 'merged', text: string) {
  mergeShow.value = false
  if (mergeFor === 'draft') {
    if (kind === 'cloud') return useCloud()
    setMd(text)
    onEdit()
    state.value = 'dirty'
    stateText.value = '已载入所选内容，尚未保存'
    draftBar.value = null
    return
  }
  if (cloudAhead) {
    ch.value = { ...ch.value!, ...cloudAhead } // 换上云端的版本号和 body_rev，之后保存会 +1 覆盖
    cloudAhead = null
  }
  if (kind === 'cloud') {
    baseMd = ''
    setMd(text)
    baseMd = getMd()
    dirty.value = false
    void delDraft(draftKey(wid.value, cid.value))
    state.value = 'saved'
    stateText.value = '已改用云端版本'
    draftBar.value = null
    return
  }
  baseMd = '\u0000cloud' // 让 save 认为有改动
  setMd(text)
  void save('manual')
}
function compareDraft() {
  merge.value = { cloud: baseMd, mine: draftText, cloudLabel: '云端版本', mineLabel: '本机草稿', title: '对比云端版本与本机草稿' }
  cloudAhead = null
  mergeFor = 'draft'
  mergeShow.value = true
}

// ---- 生命周期：云端自动保存（默认 3 分钟，读个人偏好 autosave_seconds）、切章/离开时保存、联网后上传、⌘S ----
let autoTimer: number | undefined
function startTimers() {
  window.clearInterval(autoTimer)
  autoTimer = window.setInterval(() => {
    if (dirty.value && !saving.value && !mergeShow.value && navigator.onLine) void save('auto')
  }, (userPrefs.value?.autosave_seconds ?? 180) * 1000)
}
watch(() => userPrefs.value?.autosave_seconds, startTimers) // 偏好晚到或在别处改了，重新计时
async function flush() {
  window.clearTimeout(t2)
  window.clearTimeout(tMax)
  tMax = undefined
  if (dirty.value && !readonly.value) await saveDraft() // 先落本地，云端失败也不丢
  // 正在保存时等它结束再切章：否则新写的内容不会上传，保存结果还会写到下一章的状态上。最多等 15 秒，不让断网卡住跳转
  const until = Date.now() + 15000
  while (saving.value && Date.now() < until) await new Promise((r) => setTimeout(r, 50))
  if (!dirty.value || readonly.value) return
  if (navigator.onLine) await save('auto')
}
const onOnline = () => {
  if (dirty.value) {
    stateText.value = '网络已恢复，正在上传…'
    void save('auto')
  }
}
const onOffline = () => {
  if (dirty.value) {
    state.value = 'offline'
    stateText.value = '网络断开，继续写：联网后自动上传'
  }
}
const onUnload = (e: BeforeUnloadEvent) => {
  if (dirty.value) {
    void saveDraft()
    e.preventDefault()
  }
}
window.addEventListener('online', onOnline)
window.addEventListener('offline', onOffline)
window.addEventListener('beforeunload', onUnload)
startTimers()
onBeforeUnmount(() => {
  window.clearInterval(autoTimer)
  window.removeEventListener('online', onOnline)
  window.removeEventListener('offline', onOffline)
  window.removeEventListener('beforeunload', onUnload)
  void flush()
})
onBeforeRouteUpdate(async () => {
  await flush()
})
onBeforeRouteLeave(async () => {
  await flush()
})
watch(cid, () => void load(), { immediate: true })
watch(() => ui.saveTick, () => void save('manual'))
watch(() => [world.keyState, ring.version], (n, o) => {
  if (ch.value && n[0] === 'ready' && (o?.[0] !== 'ready' || noKey.value)) void load()
})

// ---- 工具栏 ----
const revShow = ref(false)
const goto = (id: string) => router.push({ name: 'chapter-editor', params: { world: wid.value, id } })
// 上一章 / 下一章：同一本书里章号最接近的一章（换页时 onBeforeRouteUpdate 会先保存）
const near = (dir: 1 | -1) => computed(() => {
  const cur = ch.value
  if (!cur) return null
  return chapters.value.reduce<ChapterBrief | null>((a, c) => (c.book_id === cur.book_id && (c.no - cur.no) * dir > 0 && (!a || (a.no - c.no) * dir > 0) ? c : a), null)
})
const prevCh = near(-1)
const nextCh = near(1)
const tip = (c: ChapterBrief | null, none: string) => (c ? `第 ${c.no} 章 ${c.title ?? ''}` : none)
const go = (c: ChapterBrief | null) => { if (c) void goto(c.id) }
const newShow = ref(false)
const openEntity = (id: string) => router.push({ name: 'entity-detail', params: { world: wid.value, id }, query: { book: ch.value?.book_id, chapter: ch.value?.no } })
function onRestore(text: string) {
  setMd(text)
  onEdit()
  state.value = 'dirty'
  stateText.value = '已载入历史版本，保存后生效'
}
function onMeta(row: Chapter) {
  if (!ch.value) return
  ch.value = { ...ch.value, ...pickMeta(row), version: row.version }
  // 顶部章节下拉、上一章 / 下一章提示用的是章节摘要列表：改名后同步
  chapters.value = chapters.value.map((c) => (c.id === row.id ? { ...c, title: row.title, no: row.no } : c))
  sideTick.value++
}
const words = computed(() => (dirty.value || ch.value ? countWords(getMd()) : 0))
const wordNow = ref(0)
watch([dirty, ch, mentionIdsNow], () => (wordNow.value = countWords(getMd())), { immediate: true })
const stateCls = computed(() => ({ saved: 'p-ok', dirty: 'p-warn', draft: 'p-warn', saving: 'p-info', offline: 'p-err', error: 'p-err' })[state.value])
void words
</script>

<template>
  <div>
    <LoadingSkeleton v-if="loading" :rows="8" />
    <div v-else-if="loadErr" class="banner err">{{ loadErr }} <button class="btn sm" @click="load">重试</button></div>
    <div v-else-if="ch" class="ed-grid">
      <div style="min-width: 0">
        <div class="ed-bar">
          <div class="ed-pick">
          <USelect class="ed-sel" :width="isPhone ? undefined : 340" :value="ch.id" data-testid="ch-select" @change="goto(($event.target as HTMLSelectElement).value)">
            <option v-for="c in chapters" :key="c.id" :value="c.id">第 {{ c.no }} 章 {{ c.title }}（{{ c.word_count }} 字）</option>
          </USelect>
          <button v-if="world.canWrite" class="btn" data-testid="new-ch-btn" @click="newShow = true">＋ 新建章节</button>
          </div>
          <div class="ed-status">
            <span v-if="encrypted" class="lock">🔒 {{ isPhone ? '已加密' : '保存时在浏览器加密（AES-256-GCM）' }}</span>
            <span v-else class="lock off">{{ isPhone ? '明文存放' : '未加密的世界：正文明文存放，云端可检索' }}</span>
            <span class="pill" :class="stateCls" data-testid="save-state">{{ stateText }}</span>
            <span class="muted small">{{ wordNow }} 字<template v-if="ch.target_words"> / 目标 {{ ch.target_words }}</template></span>
          </div>
          <div class="ed-actions">
            <SyncPanel ref="syncRef" :world-id="wid" :chapter-id="ch.id" :paragraphs="paragraphs" :id-name="idName" :dek-of="dekOf" :world-kv="world.keyVersion" :can-write="world.canWrite" :mode="syncMode" @changed="sideTick++" />
            <button v-if="isCompact" class="btn" data-testid="side-btn" @click="sideShow = true">章节资料</button>
            <button class="btn" @click="revShow = true">修订历史</button>
            <button class="btn pri" :disabled="readonly || saving" data-testid="save-btn" @click="save('manual')">{{ isPhone ? '保存' : '保存（⌘S）' }}</button>
            <button class="btn" :disabled="!prevCh" :title="tip(prevCh, '没有上一章了')" data-testid="prev-btn" @click="go(prevCh)">← 上一章</button>
            <button class="btn" :disabled="!nextCh" :title="tip(nextCh, '没有下一章了')" data-testid="next-btn" @click="go(nextCh)">下一章 →</button>
          </div>
        </div>

        <div v-if="rollbackWarn" class="banner err" role="alert" data-testid="rollback-warn">{{ rollbackWarn }}</div>
        <div v-if="readonlyReason" class="banner" data-testid="readonly-note">{{ readonlyReason }}</div>
        <div v-else-if="noKey" class="banner">{{ noKey }}，这一章的正文暂时看不了。</div>
        <div v-if="draftBar" class="card" data-testid="draft-bar" style="background: var(--warnbg); margin-bottom: 8px; padding: 8px 12px">
          发现本机草稿（{{ new Date(draftBar.at).toLocaleString() }}），比云端版本新。
          <button class="btn sm pri" @click="restoreDraft">恢复本地草稿</button>
          <button class="btn sm" @click="useCloud">用云端版本</button>
          <button class="btn sm" @click="compareDraft">对比</button>
        </div>

        <EditorContent :editor="editor" />
        <div v-if="!isPhone" class="muted small" style="margin-top: 6px">输入 @ 加名字可以提及设定，例如 @沈砚。提及会在保存时自动记进"出场"。停止输入 2 秒后存本机草稿，按个人偏好的间隔自动保存到云端。</div>
        <div class="ed-foot">
          <span class="pill" :class="stateCls">{{ stateText }}</span>
          <button class="btn pri" :disabled="readonly || saving" data-testid="save-btn-bottom" @click="save('manual')">保存</button>
          <button class="btn" :disabled="!prevCh" :title="tip(prevCh, '没有上一章了')" data-testid="prev-btn-bottom" @click="go(prevCh)">← 上一章</button>
          <button class="btn" :disabled="!nextCh" :title="tip(nextCh, '没有下一章了')" data-testid="next-btn-bottom" @click="go(nextCh)">下一章 →</button>
        </div>
      </div>

      <div v-if="!isCompact" class="card ed-side">
        <ChapterSidePanel :world-id="wid" :ch="ch" :can-write="world.canWrite" :mention-ids="mentionIdsNow" :appear-ids="appearIds" :id-name="idName" :ent-type="entType" :dek-of="dekOf" :world-kv="world.keyVersion" :tick="sideTick" :siblings="chapters" @meta="onMeta" @open-entity="openEntity" />
      </div>
    </div>

    <UDrawer v-if="isCompact && ch" v-model:show="sideShow" :title="`第 ${ch.no} 章 · 章节资料`" :width="460">
      <ChapterSidePanel :world-id="wid" :ch="ch" :can-write="world.canWrite" :mention-ids="mentionIdsNow" :appear-ids="appearIds" :id-name="idName" :ent-type="entType" :dek-of="dekOf" :world-kv="world.keyVersion" :tick="sideTick" :siblings="chapters" @meta="onMeta" @open-entity="(id: string) => { sideShow = false; openEntity(id) }" />
    </UDrawer>
    <ChapterCreateModal v-if="ch" v-model:show="newShow" :world-id="wid" :books="world.books" :book-id="ch.book_id" @saved="goto" />
    <MergeView v-model:show="mergeShow" v-bind="merge" @choose="onMergeChoose" />
    <RevisionsPanel v-if="ch" v-model:show="revShow" :world-id="wid" :ch="ch" :current="getMd()" :dek-of="dekOf" :can-write="world.canWrite && !readonly" @restore="onRestore" />
  </div>
</template>

<style>
.ProseMirror { outline: none; }
.ed-grid { display: grid; grid-template-columns: minmax(0, 1fr) clamp(320px, 28vw, 440px); gap: 16px; align-items: start; }
.ed-side { position: sticky; top: 0; max-height: calc(100vh - 120px); overflow: auto; padding: 14px; }
@media (max-width: 1199px) { .ed-grid { grid-template-columns: minmax(0, 1fr); } }
.ed-bar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 10px; }
.ed-pick { display: flex; align-items: center; gap: 8px; min-width: 0; }
.ed-pick .btn { flex: none; white-space: nowrap; }
.ed-foot { display: flex; align-items: center; justify-content: flex-end; gap: 8px; flex-wrap: wrap; margin-top: 12px; }
.ed-status { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; min-width: 0; }
.ed-actions { display: flex; align-items: center; gap: 8px; margin-left: auto; }
.editor { min-height: calc(100vh - 230px); padding: 20px 28px; border: 1px solid var(--line); border-radius: 8px; background: var(--panel); color: var(--text); font-size: var(--ng-editor-font-size, 15px); line-height: 1.9; box-sizing: border-box; }
.editor p { margin: 0 0 1em; }
.editor p.is-editor-empty:first-child::before { content: attr(data-placeholder); color: var(--muted); float: left; height: 0; pointer-events: none; }
.editor .mention { background: var(--brand2); color: var(--brand); border-radius: 4px; padding: 0 3px; cursor: pointer; }
.editor-view p { margin: 0 0 1em; line-height: 1.9; font-size: var(--ng-editor-font-size, 15px); }
.editor[contenteditable='false'] { background: var(--panel2); }
@media (max-width: 1199px) {
  .editor { min-height: calc(100dvh - 260px); }
}
@media (max-width: 767px) {
  /* 手机：正文全宽、字号行距适合阅读；动态视口高度，软键盘弹出时不被遮挡 */
  .ed-pick { flex: 1 1 100%; }
  .ed-sel { flex: 1 1 0; min-width: 0; }
  .ed-actions { flex: 1 1 100%; margin-left: 0; overflow-x: auto; flex-wrap: nowrap; padding-bottom: 4px; scrollbar-width: none; -webkit-overflow-scrolling: touch; }
  .ed-actions::-webkit-scrollbar { display: none; }
  .ed-actions > *, .ed-actions .row { flex: none; flex-wrap: nowrap; white-space: nowrap; }
  .ed-actions .btn { white-space: nowrap; }
  .editor { margin: 0 -12px; border-left: 0; border-right: 0; border-radius: 0; padding: 16px 16px 40dvh; min-height: calc(100dvh - 220px); font-size: max(17px, var(--ng-editor-font-size, 15px)); line-height: 1.95; letter-spacing: .02em; text-align: justify; }
  .editor p { margin-bottom: 1.1em; }
  .ProseMirror { scroll-margin-bottom: 40dvh; }
}
</style>
