# astrbot_plugin_self_evolution_bridge

AstrBot v4.30+ 极薄伴生管理插件，兼容 `cortico-world-self-evolution >= 2.6.0`（支持多硬链接 `WORKSPACE_HARDLINK_DENIED` 拦截与 `bwrap`/`wsl-bwrap` 内置 `rlimit` 硬限额），将零依赖 MCP stdio Server 安全接入 AstrBot，并提供**仅限管理员**的沙箱探测与支线审批（Apply Gate）命令。

## 安全边界（公共版默认）
- **零重复造轮子**：所有文件隔离、版本乐观锁、`.env` 防护与 OS 沙箱均委托给 Node.js 24+ 零依赖的 `cortico-wse`。
- **安全起步**：默认 `preset=safe-rw`（`workspace-write` 仅读写改 3 工具），可选 `sandbox-subagent`（`--subagent --sandbox-only`）；绝不向模型暴露 `lane apply`。
- **强隔离目录**：`workspace_root` 与 `wse_data_dir` 强制分离，禁止重叠嵌套。
- **纯管理员审批**：所有 `/wse` 命令同时受 `@filter.permission_type(ADMIN)` 与运行时 `event.is_admin()` 双重拦截，审批合入强制校验 64 位 SHA-256 `bundleHash`。

## 管理员命令
- `/wse status`：检查 Node >= 24、沙箱引擎探测（支持 `CORTICO_WSE_BWRAP_PATH`）与当前 MCP 连接状态
- `/wse register [safe-rw|sandbox-subagent]`：生成并通过 AstrBot `validate_mcp_stdio_config` 校验的安全配置并热启用
- `/wse lanes`：列出沙箱支线及 `bundleHash`
- `/wse inspect <laneId>`：查看变更文件、沙箱 `rlimit` 状态、证据与人工审批命令
- `/wse approve <laneId> <bundleHash>`：带哈希显式审批合入
- `/wse discard <laneId>`：清理废弃支线

## 运行测试
```bash
python -m unittest discover -s tests -v
```
