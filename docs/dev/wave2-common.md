# 第 2 波前端开发：公共说明（每个前端开发者必读）

仓库：/Users/bjsttlp176/WorkSpace/ClaudeProject/novelgraph/novel-graph（所有命令先 cd 到这里）。

## 必读
- docs/dev/DEVPLAN.md（约定，尤其第 4 节 AI 建议格式、第 8 节前端约定、第 9 节协作规则）、docs/dev/crypto.md、docs/dev/api-worker.md
- frontend/README.md、frontend/src/views/README.md（每个页面对应演示页的哪个函数）
- 已有骨架：frontend/src/api/client.ts（请求、If-Match、409、SSE）、src/api/schema.d.ts（后端全部接口类型，`pnpm gen:api` 重新生成）、src/crypto/*、src/stores/*（session、keyring、world、notifications、ui）、src/components/*、src/styles/*
- 后端接口以代码为准：backend/app/routers/*.py（OpenAPI：frontend/openapi.json）
- 演示页（视觉与交互的标准，要逐项对齐，信息密度和字段不能少于演示页）：/Users/bjsttlp176/WorkSpace/ClaudeProject/novelgraph/demo/ 下 index.html、style.css、app1–11.js、data*.js。浏览器打开 demo/novelgraph-demo.html 可以看效果。
- 方案：/Users/bjsttlp176/WorkSpace/ClaudeProject/novelgraph/docs/02_技术方案.md（v2.5）第 6 节页面清单、6.2 加密、7.7 同步、16.x。

## 运行环境（每人用自己的端口，避免冲突）
- 后端：`cd backend && .venv/bin/uvicorn app.main:app --port <你的 API 端口>`（默认连共享开发库 ng-dev 的 novelgraph 库）；网关：`.venv/bin/uvicorn gateway.main:app --port <你的网关端口>`
- 前端：`cd frontend && NG_API=<API 端口> NG_GW=<网关端口> NG_PORT=<前端端口> pnpm dev`
- 开发库已初始化：管理员 `adminadmin` / `admin-password-1`，加密口令 `correct horse battery staple 7`。用管理员 `POST /api/v1/admin/users` 给自己建测试用户；世界名带上你的模块名前缀，避免和别人混。
- 浏览器验证：browser 工具不能访问本机地址，用 /tmp/e2e 下已装好的 puppeteer-core 驱动本机 Chrome（参考 /tmp/e2e/flow.mjs），截图放 $KIROCREW_SCRATCH/<你的模块>/。
- 后端测试：`cd backend && NG_TEST_DB=<你自己的库名> .venv/bin/python -m pytest tests -q` 必须全部通过。

## 规则
- 只改自己任务里列出的前端文件和后端文件；新组件放 `frontend/src/components/<你的模块>/`；公共文件（client.ts、stores、router、components 根目录、styles）只能追加，不改已有导出的签名。
- 不新增 npm 依赖（需要的话写进报告）。不要运行 git。不要动任何 Docker 容器。
- 后端缺接口或有 bug：只在你被分配的后端文件里改，并补 pytest；不属于你的写进报告。
- 正文和派生文字（摘要、问答回答、说明）在浏览器里加解密，服务端只见密文；AAD 严格按 crypto.md。
- 交付：`pnpm build`、`pnpm vue-tsc --noEmit`、`pnpm vitest run` 通过；每个页面至少一张真实数据截图；报告写清完成的页面、与演示页的差异、后端改动、测试结果、未完成项。
