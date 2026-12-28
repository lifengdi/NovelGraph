"""export_full：本地解密正文，合成 Markdown 文件夹 / docx / EPUB 写到导出目录（8.2）。"""
from __future__ import annotations

import io
import re
import time
import zipfile
from pathlib import Path

from .. import crypto
from .common import TaskCtx, TaskError


def safe_name(s: str, default: str = "untitled") -> str:
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", s or "").strip(" .")
    return s[:80] or default


async def export_full(ctx: TaskCtx) -> None:
    p = ctx.payload
    fmt = (p.get("format") or "markdown").lower()
    if fmt not in ("markdown", "docx", "epub"):
        raise TaskError(f"unsupported format {fmt}")
    book = p.get("book_id")
    world_name = ctx.worlds.get(ctx.world_id, {}).get("name", "world")
    chapters = sorted(await ctx.api.chapters(ctx.world_id, book), key=lambda c: (c.get("book_id") or "", c["no"]))
    texts: list[tuple[dict, str]] = []
    for c in chapters:
        full, text = await ctx.chapter_text(c["id"])
        texts.append(({**c, **full}, text))
    title = safe_name(p.get("title") or world_name)
    out_root = Path(ctx.cfg.export_dir).expanduser()
    out_root.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    if fmt == "markdown":
        pack = await ctx.api.export_pack(ctx.world_id, book)
        dest = out_root / f"{title}-{stamp}"
        dest.mkdir()
        with zipfile.ZipFile(io.BytesIO(pack)) as z:
            root = dest.resolve()
            for m in z.infolist():
                target = (dest / m.filename).resolve()
                if root not in target.parents and target != root:
                    raise TaskError("unsafe path in export pack")
            z.extractall(dest)
        (dest / "chapters").mkdir(exist_ok=True)
        for c, t in texts:
            (dest / "chapters" / f"{c['no']:04d}-{safe_name(c.get('title'))}.md").write_text(f"# {c.get('title') or ''}\n\n{t}\n", "utf-8")
    elif fmt == "docx":
        from docx import Document
        d = Document()
        d.add_heading(title, 0)
        for c, t in texts:
            d.add_heading(f"第{c['no']}章 {c.get('title') or ''}".strip(), 1)
            for _, _, para in crypto.split_paragraphs(t):
                d.add_paragraph(para)
        d.save(out_root / f"{title}-{stamp}.docx")
    else:
        from ebooklib import epub
        from html import escape
        b = epub.EpubBook()
        b.set_identifier(f"novelgraph-{ctx.world_id}-{book or 'all'}")
        b.set_title(title)
        b.set_language("zh")
        items = []
        for c, t in texts:
            it = epub.EpubHtml(title=c.get("title") or f"第{c['no']}章", file_name=f"ch{c['no']:04d}.xhtml", lang="zh")
            body = "".join(f"<p>{escape(x)}</p>" for _, _, x in crypto.split_paragraphs(t))
            it.content = f"<h1>{escape(c.get('title') or '')}</h1>{body}"
            b.add_item(it)
            items.append(it)
        b.toc = items
        b.add_item(epub.EpubNcx())
        b.add_item(epub.EpubNav())
        b.spine = ["nav", *items]
        epub.write_epub(str(out_root / f"{title}-{stamp}.epub"), b)
