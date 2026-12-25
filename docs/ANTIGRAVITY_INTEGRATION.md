# Antigravity 集成指南

KnowTyi 提供四种互补的 Antigravity 接入方式：**Bridge 并发子会话调度**、**隔离生命周期 Hooks**、**Sidecar 常驻托管**与 **stdio MCP Server**。

## 1. 会话职责与隔离原则

| 会话名称 | 角色 | 是否消费任务队列 |
| --- | --- | --- |
| `know-tyi-work` | 协调会话（由 `setup-sessions` 自动登记） | 是 |
| `know-tyi-work [<type>:<id>]` | Bridge 并发派生的工作子会话 | 是（单任务闭环） |
| `know-dev` | 代码开发会话 | **否（Hook 立即返回 `{}`）** |

运行会话登记命令：

```bash
uv run know-tyi antigravity setup-sessions
```

登记结果写入 `data/runtime/antigravity_sessions.json`（已被 `.gitignore` 忽略，不会污染开源仓库）。

## 2. 启动常驻 Bridge（推荐）

```bash
uv run know-tyi bridge --api-url http://127.0.0.1:8765 --max-sessions 3
```

也可一键安装为 Antigravity App 的 Sidecar：

```bash
uv run know-tyi antigravity install-sidecar
```

## 3. 隔离 Hooks（`.agents/hooks.json`）

- 入口为标准库脚本 `.agents/run_hook.py`，未检测到 `.venv` 或非 `know-tyi-work` 会话时直接输出 `{}`。
- `PreInvocation` 仅在 `invocationNum == 0` 触发并通过 `scratch/.know_tyi_hook_state.json` 去重。
- `Stop` 钩子仅在 `terminationReason == "NO_TOOL_CALL"` 且 `continuationActive` 为 `false` 时续接，并限制单轮最多续接 5 次，防止死循环。

## 4. MCP Server（可选）

参考 `src/know_tyi/integrations/antigravity/mcp_config.example.json`，为任意支持 MCP 的客户端挂载 `know-tyi mcp`，提供 `know_search`、`know_get_item`、`know_ingest_note`、`know_ask`、`know_list_tasks`、`know_claim_task`、`know_complete_task` 七个工具。
