# NovelGraph 前端

pnpm + Vite + Vue 3 + TypeScript(strict) + Pinia + Vue Router + Naive UI。

- `pnpm install`、`pnpm dev`（5173，代理 /api → 8000；问答 SSE 与 /worker → 8001）
- `pnpm build`（含 vue-tsc）、`pnpm vitest run`
- `pnpm gen:api`：后端运行时从 /api/openapi.json 生成 `src/api/schema.d.ts`
- 页面清单与对应演示页见 `src/views/README.md`；加密格式见 `docs/dev/crypto.md`，实现在 `src/crypto/`
