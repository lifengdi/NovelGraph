// @ 提及：Tiptap Mention 扩展 + 一个不依赖 tippy 的原生 DOM 下拉；候选从 GET /worlds/{w}/entities?q= 搜。
// Markdown 序列化为 `@名字`（和演示页、后端的纯文本约定一致），加载时再把已知名字换回提及节点。
import Mention from '@tiptap/extension-mention'
import type { Editor } from '@tiptap/vue-3'
import { api } from '@/api/client'

export interface EntHit {
  id: string
  name: string
  type: string
}

export function makeMention(worldId: () => string) {
  return Mention.extend({
    addStorage() {
      return {
        markdown: {
          serialize(state: { write: (s: string) => void }, node: { attrs: { label?: string; id: string } }) {
            state.write('@' + (node.attrs.label ?? node.attrs.id))
          },
          parse: {},
        },
      }
    },
  }).configure({
    HTMLAttributes: { class: 'mention' },
    renderText: ({ node }) => '@' + (node.attrs.label ?? node.attrs.id),
    suggestion: {
      char: '@',
      allowSpaces: false,
      items: async ({ query }: { query: string }) => {
        const q = query.trim()
        try {
          return await api.get<EntHit[]>(`/worlds/${worldId()}/entities`, { query: { q: q || undefined, limit: 8, fields: 'brief' }, quiet: true })
        } catch {
          return []
        }
      },
      render: () => {
        let el: HTMLDivElement | null = null
        let items: EntHit[] = []
        let idx = 0
        let command: ((p: { id: string; label: string }) => void) | null = null
        const draw = () => {
          if (!el) return
          el.replaceChildren(
            ...items.map((h, i) => {
              const d = document.createElement('div')
              d.className = 'sug' + (i === idx ? ' on' : '')
              d.style.cssText = 'margin:2px;padding:4px 8px;cursor:pointer;' + (i === idx ? 'background:var(--brand2)' : '')
              d.textContent = h.name + '  '
              const t = document.createElement('span')
              t.className = 'muted small'
              t.textContent = h.type
              d.appendChild(t)
              d.onmousedown = (e) => {
                e.preventDefault()
                command?.({ id: h.id, label: h.name })
              }
              return d
            }),
          )
          if (!items.length) el.textContent = '没有匹配的设定'
        }
        const place = (rect: (() => DOMRect | null) | null | undefined) => {
          const r = rect?.()
          if (!r || !el) return
          el.style.left = Math.min(r.left, window.innerWidth - 260) + 'px'
          el.style.top = r.bottom + 4 + 'px'
        }
        return {
          onStart: (p: { items: EntHit[]; command: typeof command; clientRect?: (() => DOMRect | null) | null }) => {
            el = document.createElement('div')
            el.className = 'card'
            el.style.cssText = 'position:fixed;z-index:3000;width:240px;padding:4px;max-height:260px;overflow:auto;box-shadow:var(--shadow)'
            document.body.appendChild(el)
            items = p.items
            command = p.command
            idx = 0
            draw()
            place(p.clientRect)
          },
          onUpdate: (p: { items: EntHit[]; command: typeof command; clientRect?: (() => DOMRect | null) | null }) => {
            items = p.items
            command = p.command
            idx = Math.min(idx, Math.max(0, items.length - 1))
            draw()
            place(p.clientRect)
          },
          onKeyDown: ({ event }: { event: KeyboardEvent }) => {
            if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
              idx = (idx + (event.key === 'ArrowDown' ? 1 : items.length - 1)) % Math.max(items.length, 1)
              draw()
              return true
            }
            if (event.key === 'Enter' || event.key === 'Tab') {
              const h = items[idx]
              if (h) command?.({ id: h.id, label: h.name })
              return !!h
            }
            return false
          },
          onExit: () => {
            el?.remove()
            el = null
          },
        }
      },
    },
  })
}

/** 把文本节点里的 @已知名字 换成提及节点（最长名字优先）。加载正文后调用一次。 */
export function linkMentions(editor: Editor, names: Map<string, string>): void {
  const keys = [...names.keys()].sort((a, b) => b.length - a.length)
  if (!keys.length) return
  const re = new RegExp('@(' + keys.map((k) => k.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|') + ')', 'g')
  const { state } = editor
  const hits: { from: number; to: number; id: string; label: string }[] = []
  state.doc.descendants((node, pos) => {
    if (!node.isText || !node.text) return
    for (const m of node.text.matchAll(re)) hits.push({ from: pos + m.index!, to: pos + m.index! + m[0].length, id: names.get(m[1])!, label: m[1] })
  })
  if (!hits.length) return
  const tr = state.tr
  const type = state.schema.nodes.mention
  for (const h of hits.reverse()) tr.replaceWith(h.from, h.to, type.create({ id: h.id, label: h.label }))
  tr.setMeta('addToHistory', false)
  editor.view.dispatch(tr)
}
