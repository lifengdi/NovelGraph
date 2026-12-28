"""本地正文向量库：SQLite；有 sqlite-vec 时用 vec_distance_cosine 查询，装不上则退化为 numpy 余弦扫描。
库里只有向量、章节 ID、偏移，不含正文。"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import numpy as np

SCHEMA = """
CREATE TABLE IF NOT EXISTS chunk (
  id INTEGER PRIMARY KEY,
  world_id TEXT NOT NULL, book_id TEXT, chapter_id TEXT NOT NULL, no INTEGER NOT NULL,
  off INTEGER NOT NULL, len INTEGER NOT NULL, body_hash TEXT NOT NULL, embedding BLOB NOT NULL);
CREATE INDEX IF NOT EXISTS chunk_chapter ON chunk (world_id, chapter_id);
"""


class VectorDB:
    def __init__(self, path: Path | str, use_vec: bool = True):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path))
        self.db.executescript(SCHEMA)
        self.backend = "numpy"
        if use_vec:
            try:
                import sqlite_vec
                self.db.enable_load_extension(True)
                sqlite_vec.load(self.db)
                self.db.enable_load_extension(False)
                self.backend = "sqlite-vec"
            except Exception:  # shortcut: 扩展装不上就用 numpy 全表扫描；单世界 < 10 万块时够用，更大时换回 sqlite-vec
                self.backend = "numpy"

    def chapter_hash(self, world_id: str, chapter_id: str) -> str | None:
        r = self.db.execute("SELECT body_hash FROM chunk WHERE world_id=? AND chapter_id=? LIMIT 1", (world_id, chapter_id)).fetchone()
        return r[0] if r else None

    def replace_chapter(self, world_id: str, book_id: str | None, chapter_id: str, no: int, body_hash: str,
                        chunks: list[tuple[int, int, list[float]]]) -> None:
        with self.db:
            self.db.execute("DELETE FROM chunk WHERE world_id=? AND chapter_id=?", (world_id, chapter_id))
            self.db.executemany(
                "INSERT INTO chunk (world_id, book_id, chapter_id, no, off, len, body_hash, embedding) VALUES (?,?,?,?,?,?,?,?)",
                [(world_id, book_id, chapter_id, no, o, n, body_hash, np.asarray(v, dtype=np.float32).tobytes())
                 for o, n, v in chunks])

    def delete_world(self, world_id: str) -> None:
        with self.db:
            self.db.execute("DELETE FROM chunk WHERE world_id=?", (world_id,))

    def search(self, world_id: str, vec: list[float], k: int = 10, max_chapter: int | None = None,
               book_id: str | None = None) -> list[dict]:
        where, args = "world_id=?", [world_id]
        if max_chapter is not None:
            where += " AND no<=?"
            args.append(max_chapter)
        if book_id:
            where += " AND book_id=?"
            args.append(book_id)
        q = np.asarray(vec, dtype=np.float32)
        if self.backend == "sqlite-vec":
            rows = self.db.execute(
                f"SELECT chapter_id, no, off, len, 1 - vec_distance_cosine(embedding, ?) FROM chunk WHERE {where} ORDER BY 5 DESC LIMIT ?",
                [q.tobytes(), *args, k]).fetchall()
        else:
            rs = self.db.execute(f"SELECT chapter_id, no, off, len, embedding FROM chunk WHERE {where}", args).fetchall()
            if not rs:
                return []
            m = np.frombuffer(b"".join(r[4] for r in rs), dtype=np.float32).reshape(len(rs), -1)
            sims = (m @ q) / (np.linalg.norm(m, axis=1) * np.linalg.norm(q) + 1e-12)
            order = np.argsort(-sims)[:k]
            rows = [(*rs[i][:4], float(sims[i])) for i in order]
        return [{"chapter_id": r[0], "no": r[1], "offset": r[2], "length": r[3], "score": float(r[4])} for r in rows]
