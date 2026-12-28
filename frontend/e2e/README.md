# 全站验收脚本（puppeteer-core）

`final.mjs` 走一遍完整流程：管理员建用户 A → A 设置加密口令 → 建加密世界、建书、建设定和关系 → 写章节并保存 → 世界各页 / 个人设置 / 系统管理各页 → 大纲加密提示、暗色模式、编辑器偏好 → A 邀请只读用户 B → B 注册并设置加密口令 → A 核对安全码并授权正文 → B 读到正文，并检查 B 看不到写入入口。

每一步截图，并收集该页的控制台 error（含 naive-ui 的 `modal: default slot is empty`、页面未捕获异常、beforeunload 对话框）和失败的 `/api/` 请求（状态码 ≥ 400，`EXPECTED` 里列的除外）。最后输出汇总表。

## 运行

依赖不进 frontend 的 package.json，沿用 `/tmp/e2e/node_modules`（里面装了 puppeteer-core）。没有的话：

```
mkdir -p /tmp/e2e && cd /tmp/e2e && npm init -y && npm i puppeteer-core
```

1. 起后端和前端（端口按自己的来）：

```
cd backend && .venv/bin/uvicorn app.main:app --port 8050
cd backend && .venv/bin/uvicorn gateway.main:app --port 8051
cd frontend && NG_API=8050 NG_GW=8051 NG_PORT=5184 pnpm dev
```

2. 跑脚本（用 `localhost`，不要用 `127.0.0.1`）：

```
cd frontend
E2E_BASE=http://localhost:5184 node e2e/final.mjs
```

退出码 0 表示每一步都通过，且没有控制台 error 和意外的失败请求。

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `E2E_BASE` | `http://localhost:5184` | 前端地址 |
| `E2E_OUT` | `$KIROCREW_SCRATCH/e2e-final` | 截图和 `summary.md` 的输出目录 |
| `E2E_MODULES` | `/tmp/e2e` | 装有 puppeteer-core 的目录 |
| `CHROME` | macOS 的 Google Chrome | 浏览器可执行文件 |
| `E2E_ADMIN` / `E2E_ADMIN_PW` / `E2E_ADMIN_ENC` | 开发库管理员 | 管理员用户名、登录密码、加密口令 |

每次运行都会在库里新建两个用户（`e2ea…`、`e2eb…`）和一个世界（`e2e世界…`），不会清理。

`lib.mjs` 放启动浏览器、登录解锁和页面内调接口的公共函数。
