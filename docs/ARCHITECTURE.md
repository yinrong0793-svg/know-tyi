# KnowTyi 架构说明

KnowTyi 将「知识资产存储」「任务租约队列」「本地多进程池」与「外部 Agent 子会话消费」解耦，核心服务无需 Docker 或外部数据库即可在单机运行。

## 1. 整体架构图

```mermaid
flowchart LR
    UI["Web 管理界面 (零 CDN)"] -->|REST + SSE| API["FastAPI 服务"]
    Clip["浏览器书签 / 快照"] -->|POST /items/note| API
    API --> DB["SQLite WAL + FTS5 + 稀疏向量"]
    API --> Bus["EventBus (SSE)"]
    API --> Pool["本地多进程池 (ProcessPoolExecutor)"]
    Pool -->|解析/抓取/本地问答| DB
    Bus -->|task.created| Bridge["Antigravity Bridge / Sidecar"]
    Bridge -->|并发派生子会话| Work["know-tyi-work 子会话"]
    Work -->|POST /complete 或 /needs-human| API
    MCP["stdio MCP Server"] -->|REST API| API
    Dev["know-dev 开发会话"] -. "Hook 识别并立即放行 {}" .-> Hook[".agents/hooks.json"]
```

## 2. 检索与溯源机制

1. **切片保留原貌**：每个文档（PDF 按页、PPTX 按幻灯片、XLSX 按工作表、MD 按章节）均保留 `locator`、`char_start`、`char_end` 与逐字原文 `content`。
2. **中英文混合检索**：
   - `cjk_tokenize()` 对连续中文输出单字与二元词（bigram），对英文/数字保留小写词元，写入 SQLite FTS5。
   - `build_local_vector()` 构建 L2 归一化稀疏 TF 向量，无需下载数百 MB 模型即可计算余弦相似度。
   - 使用 **RRF（Reciprocal Rank Fusion, `k=60`）** 融合 BM25 与向量排名，并叠加精确子串加权。
3. **点击溯源**：问答结果内联 `[1]`、`[2]` 角标绑定 `chunk_id` 与逐字摘录，点击即可在右侧抽屉查看原件。

## 3. 任务租约与多进程安全

- 所有任务领取均在 SQLite `BEGIN IMMEDIATE` 事务内原子更新，确保多个子进程、多个 Antigravity 子会话或外部 Webhook worker 不会重复领取同一任务。
- 子进程只执行无状态的纯函数解析与 HTTP 抓取（`workers/tasks_exec.py`），统一由父进程写回 SQLite，从根源消除 Windows 多进程锁竞争。
- 租约到期由 `reap_expired_leases()` 自动回收重试；需人工登录或核查的任务进入 `needs_human` 状态并置顶展示。
