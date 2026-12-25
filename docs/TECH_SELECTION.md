# KnowTyi 技术选型报告

> **核心结论**：现有开源知识库中没有一个能在**零 Docker、轻量 SQLite**的前提下，同时提供「多模态 + 受限链接三层采集 + 可溯源问答 + 外部 Agent 多子会话/多进程任务队列消费 + `know-dev` 会话 Hook 强隔离」。因此，本仓库采用**自建轻量独立开源核心（KnowTyi）**方案。

## 1. 候选开源项目横向对比

| 项目 | 技术栈与依赖 | 强项 | 未直接采用的硬短板 |
| --- | --- | --- | --- |
| **RAGFlow** | Docker + ES/Infinity + MySQL + Redis + MinIO | 复杂 PDF 版面解析强 | 本机 16GB 内存下过重；无外部 Agent 子会话队列消费协议 |
| **Open Notebook** | Next.js + FastAPI + SurrealDB (MIT) | 类似 NotebookLM，多模型与播客生成 | 强绑 SurrealDB 与 Node；无 Hook/子会话任务分发 |
| **SurfSense** | Next.js + FastAPI + Postgres/pgvector + Redis + Celery | 私有研究助手，连接器多 | 重度依赖多容器编排，二次改造为轻量任务队列成本高 |
| **Open WebUI** | Svelte + FastAPI + SQLite | 聊天界面成熟、多用户 RBAC | 定位为对话前端，不具备受限链接人工升级与 Agent 队列 |
| **Onyx** | Postgres + Vespa + Redis + Celery | 企业级连接器与权限 | 架构极重，面向团队内网搜索而非 Agent 消费中枢 |
| **WeKnora** | Go + Web + 容器栈 | ReAct Agent + 自维护 Wiki | 无 Antigravity 会话/Hook 隔离消费机制 |
| **MaxKB** | Docker + Postgres/pgvector | 可视化工作流与 MCP | 偏低代码编排平台，非轻量可嵌入知识队列 |
| **AnythingLLM** | Node.js + SQLite + LanceDB | 本地桌面上⼿简单 | 外部多进程与并发子会话消费能力弱 |
| **Khoj / Karakeep** | FastAPI 或 TS + DB/Meilisearch | 个人笔记或书签自动打标 | 缺少统一的多模态解析 + 溯源问答 + 任务租约模型 |
| **KnowTyi（本方案）** | **Python 3.12 + FastAPI + SQLite WAL + 零 Node UI** | **零 Docker 秒启动、中文混合检索、原子租约队列、Antigravity 并发子会话与 `know-dev` 强隔离** | 初始版本不包含本地大模型推理与重型版面 OCR（通过 Agent 任务或外部 API 补齐） |

## 2. 针对架构需求的 4 点直接评估

1. **不要只靠 Hook 轮询消费**：Antigravity 的 `hooks.json` 仅在会话活跃时同步触发，空闲会话不会自动唤醒。因此 KnowTyi 采用 **Bridge/Sidecar（SSE + 轮询常驻）为主、`hooks.json`（唤醒续接）为辅** 的双通道架构。
2. **避免单一工作会话串行阻塞**：单个 `know-tyi-work` 会话一次只能处理一轮任务。KnowTyi 的 `AntigravityBridge` 将 `know-tyi-work` 作为协调入口，按 `max_concurrent_sessions` 自动派生并发子会话（`know-tyi-work [<type>:<id>]`），同时本地 `ProcessPoolExecutor` 提供真实多进程解析。
3. **需登录链接不能靠硬抓**：设计了三层采集策略——① 公开直抓 + 登录墙检测（遇 401/403/SSO 重定向立即拦截并标为 `needs_human`，绝不把登录页当正文入库）；② 改派 Agent 浏览器采集（严禁绕过验证码）；③ 浏览器一键剪藏书签（Bookmarklet）与粘贴快照导入。
4. **必须强隔离开发会话 `know-dev`**：工作区 `.agents/hooks.json` 会同时作用在同项目的所有会话上。`hooks.py` 通过 `data/runtime/antigravity_sessions.json` 注册表严格校验 `conversationId`；对 `know-dev` 或任意未登记会话在 <30ms 内直接返回 `{}`。
