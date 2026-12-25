<div align="center">

<img src="docs/assets/hero-banner.svg" alt="KnowTyi Hero Banner" width="100%" />

<br />

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](pyproject.toml)
[![Zero Docker](https://img.shields.io/badge/Docker-Optional%20(Zero%20Required)-22C55E.svg)](#30-秒快速开始)
[![MCP Tools](https://img.shields.io/badge/MCP-22%20Full--Permission%20Tools-6366F1.svg)](docs/AGENT_API.md)
[![Tests](https://img.shields.io/badge/Tests-21%20passing-10B981.svg)](#开发与测试)
[![CI](https://github.com/yinrong0793-svg/know-tyi/actions/workflows/ci.yml/badge.svg)](https://github.com/yinrong0793-svg/know-tyi/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/yinrong0793-svg/know-tyi?color=2563EB)](https://github.com/yinrong0793-svg/know-tyi/releases)

[English](README.md) | **简体中文** | [TODO / 竞品差距清单](TODO.md) | [Agent API](docs/AGENT_API.md)

</div>

---

## KnowTyi 是什么？

**KnowTyi 是一个零 Docker、`< 80 MB` 内存、Agent 原生的开源多模态知识库，内置不阻塞问答与检索的双通道多进程批量导入、可点击逐字溯源问答，以及面向任意 AI 智能体的全权限 REST / MCP / `/llms.txt` 接口。**

主流开源 RAG 平台大多捆绑 Postgres、Elasticsearch、Redis、MinIO、Celery 等重型容器栈（动辄占用 8–16 GB 内存），且只围绕「直调 LLM API」设计。KnowTyi 仅靠 **Python 3.11 + SQLite WAL + FTS5** 即可秒级启动，**交互问答进程池**与**批量导入进程池**物理隔离，并允许 **Antigravity、Claude Code、Codex、MCP 客户端** 并发消费任务队列。

---

## 为什么开发者会 Star KnowTyi

- **零 Docker、`< 80 MB` 内存**：两条命令即可本地启动，无需 Postgres、Redis、SurrealDB 或 Node.js 构建；同时提供可选 `docker-compose.yml`。
- **超大知识库非阻塞批量导入**：独立双通道 `ProcessPoolExecutor`（`local-interactive-*` 与 `local-bulk-*`）物理隔离，支持**零拷贝引用模式**（不复制 GB 级原件）、SHA-256 自动去重、分片让出事件循环，支持随时 **暂停 / 继续 / 取消**，导入万级文件时检索与问答依然流畅。
- **全权限 Agent API（自带智能体，免额外 API 账单）**：原生提供 `/llms.txt`、`/api/v1/agent/manifest`、OpenAPI 3.1 (`/docs`)、原子任务租约队列，以及 **22 个全权限 MCP 工具**，并内置 **Antigravity 并发子会话调度与 `know-dev` 开发会话 Hook 强隔离**。
- **需登录链接三层采集**：自动识别 401/403、SSO 重定向与密码表单，绝不把登录页当正文入库；遇阻自动置顶为 `needs_human`，支持改派 Agent 浏览器采集、一键书签剪藏（Bookmarklet）或粘贴快照导入。
- **中英文混合检索 + 逐字原件溯源**：两阶段 SQLite FTS5（中文单字+二元词元）与本地稀疏向量余弦融合 RRF（`k=60`）；点击答案内 `[1]` 角标即可在右侧抽屉打开逐字原文与精准定位（`page:3`、`slide:2`、`sheet:Sales`、`section:1`）。

---

## 界面预览

| 溯源问答与原件抽屉 | 非阻塞多进程批量导入 |
| :---: | :---: |
| <img src="docs/assets/screenshot-qa-provenance.png" alt="溯源问答与原件抽屉" width="100%" /> | <img src="docs/assets/screenshot-bulk-import.png" alt="批量导入与实时进度" width="100%" /> |
| **多模态知识库与混合检索** | **待人工置顶与 Agent 任务队列** |
| <img src="docs/assets/screenshot-library-media.png" alt="知识库混合检索与图片详情抽屉" width="100%" /> | <img src="docs/assets/screenshot-tasks-agent.png" alt="任务队列与待人工确认卡片" width="100%" /> |

---

## 与主流竞品的坦诚对比

我们把当前优势与欠缺全部摆在台面上，所有短板均已登记到 [TODO.md](TODO.md) 持续补全：

| 维度 | **KnowTyi** | RAGFlow | Open Notebook | SurfSense | Open WebUI | Khoj |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **零 Docker 秒启动** | **是 (`uv`)** | 否（重型容器） | 部分（SurrealDB） | 否（PG+Redis） | 是 | 部分 |
| **双通道非阻塞批量导入** | **是（双进程池）** | 仅队列 | 否 | Celery | 否 | 定时同步 |
| **全权限 Agent API + `/llms.txt` + MCP** | **是（22 工具）** | 部分 API | REST | 部分 | Tools/MCP | 部分 |
| **Antigravity 并发子会话 + 开发会话隔离** | **是（原生）** | 否 | 否 | 否 | 否 | 否 |
| **受限链接三层采集与登录墙拦截** | **是** | 否 | 否 | 连接器 | 基础 URL | 基础 |
| **免模型下载中英文混合检索** | **是（内置）** | 是（ES/Infinity） | 需 Embedding | 需 Embedding | 需 Embedding | 需 Embedding |
| **稠密语义向量与 Reranker** | [TODO-02](TODO.md) | 是 | 是 | 是 | 是 | 是 |
| **本地版面 OCR 与 Whisper 音视频转写** | [TODO-04](TODO.md)（Agent 委派） | 是（DeepDoc） | 是 | 是（Docling） | Whisper | 基础 |
| **多用户 RBAC / OIDC** | [TODO-10](TODO.md)（可选 Token） | 是 | 基础 | 是 | 是 | 基础 |
| **Chrome/Edge MV3 剪藏扩展** | [TODO-06](TODO.md)（已有书签） | 否 | 否 | 是 | 否 | 是 |

---

## 30 秒快速开始

### 方式一：本地零 Docker（推荐）

```bash
git clone https://github.com/yinrong0793-svg/know-tyi.git
cd know-tyi
uv sync --extra dev
uv run know-tyi serve --host 127.0.0.1 --port 8765 --local-workers 2 --bulk-workers 3
```

浏览器打开 **`http://127.0.0.1:8765`**。

### 方式二：Docker Compose

```bash
docker compose up -d --build
```

### 接入 Antigravity（并发子会话 + 开发会话强隔离）

```bash
uv run know-tyi antigravity setup-sessions
uv run know-tyi bridge --api-url http://127.0.0.1:8765 --max-sessions 3
```

### 接入任意 MCP 客户端（22 个全权限工具）

详见 [docs/AGENT_API.md](docs/AGENT_API.md)（含 `/llms.txt`、`X-API-Key` / `Bearer` 鉴权、批量导入与全库导出示例）。

---

## 文档导航

- [docs/AGENT_API.md](docs/AGENT_API.md) — 全权限 REST API、`/llms.txt` 与 22 个 MCP 工具
- [docs/TECH_SELECTION.md](docs/TECH_SELECTION.md) — 与 10 款开源项目的横向选型报告
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — 双通道队列、SQLite WAL 租约与混合检索架构
- [docs/ANTIGRAVITY_INTEGRATION.md](docs/ANTIGRAVITY_INTEGRATION.md) — Hooks、Sidecar 与会话隔离说明
- [TODO.md](TODO.md) — 竞品差距清单与 P0/P1/P2 开发路线图

## 开发与测试

```bash
uv run ruff check src tests
uv run pytest -v
```

欢迎直接认领 [TODO.md](TODO.md) 中的任意条目提交 PR！

## 开源许可

[MIT License](LICENSE)
