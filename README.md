# astrbot_plugin_self_evolution_bridge

面向 AstrBot `>= 4.30.0` 的极薄伴生管理插件，兼容 `cortico-world-self-evolution >= 2.6.0`（支持多硬链接 `WORKSPACE_HARDLINK_DENIED` 拦截与 `bwrap` / `wsl-bwrap` 内置 `rlimit` 限额）。插件本身不重复实现文件读写与沙箱逻辑，而是把零依赖的 `cortico-wse` MCP stdio Server 安全注册进 AstrBot，并提供**仅限管理员**的沙箱探测与支线审批（Apply Gate）命令。

## 安全边界（公共版默认）

- **零重复造轮子**：文件隔离、版本乐观锁、`.env` 防护、多硬链接拦截与 OS 沙箱均委托给 Node.js 24+ 零第三方依赖的 `cortico-wse`。
- **默认最安全起步**：默认 `preset=safe-rw`（`--profile public --mode workspace-write`，仅开放读写改 3 工具），按需切换 `sandbox-subagent`（追加 `--subagent --sandbox-only`）；默认不开启 `workspace_run`，**绝不向模型暴露 `lane apply`**。
- **强隔离目录**：`workspace_root` 与 `wse_data_dir` 强制分离，禁止相同或互相嵌套。
- **纯管理员审批门**：所有 `/wse` 命令同时受 `@filter.permission_type(ADMIN)` 与运行时 `event.is_admin()` 双重拦截；合入沙箱补丁必须显式传入 64 位 SHA-256 `bundleHash`，由宿主重新计算校验防 TOCTOU。

## 环境要求与安装配置

### 1. 前置要求

- **AstrBot**：`>= 4.30.0`
- **Node.js**：`>= 24`（在运行 AstrBot 的宿主机执行 `node -v` 确认）
- **可选强沙箱引擎**（仅使用 `sandbox-subagent` 时需要）：
  - Linux：rootless Podman、Docker 或可用 `bwrap`（bubblewrap）
  - Windows：WSL2 + `bwrap`、Podman 或 Docker（原生 Windows AppContainer 留待后续版本）

### 2. 安装插件

1. 将本插件目录放入 AstrBot 的 `data/plugins/astrbot_plugin_self_evolution_bridge/`（从发布归档包解压或从仓库拉取）。
2. 重启 AstrBot 或在管理后台重载插件。
3. 确认插件已加载（日志出现 `[wse-bridge] ready`）。

### 3. 插件配置项（AstrBot WebUI）

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| `server_name` | `self_evolution_sandbox` | 注册到 AstrBot `mcp_server.json` 的服务名（2~40 位字母、数字、`_`、`-`） |
| `preset` | `safe-rw` | 安全档位：`safe-rw` 或 `sandbox-subagent` |
| `workspace_name` | `default` | 相对工作区名，默认自动隔离为 `<plugin_data>/workspaces/<name>` 与 `<plugin_data>/wse-data/<name>` |
| `workspace_root_override` | `""` | 可选：显式指定绝对工作区目录 |
| `data_dir_override` | `""` | 可选：显式指定绝对数据与 `lanes` 目录（禁止与工作区重叠或嵌套） |
| `node_command` | `node` | Node.js 24+ 可执行文件名或路径（须满足 AstrBot stdio 命令白名单） |
| `wse_cli_path` | `""` | 可选：本机 `cortico-wse.mjs` 绝对路径；留空时通过 `npx -y cortico-world-self-evolution` 拉起 |
| `sandbox_engine` | `auto` | 沙箱引擎：`auto` / `podman` / `docker` / `bwrap` / `wsl-bwrap`（公共版不自动退回弱隔离） |
| `bwrap_path` | `""` | 可选：Linux AppArmor 宿主获准的 `bwrap` 绝对路径（自动注入为 `CORTICO_WSE_BWRAP_PATH`） |
| `max_wait_ms` | `25000` | MCP 工具同步等待上限（`1000`~`60000` ms，默认低于 AstrBot `read_timeout_seconds`） |

### 4. 完成注册

配置完成后，以 AstrBot 管理员身份发送：

```text
/wse status
/wse register
```

如需直接启用沙箱子代理档位，可指定参数：`/wse register sandbox-subagent`。

## `preset` 两档安全对比

| 对比维度 | `safe-rw`（默认） | `sandbox-subagent` |
| --- | --- | --- |
| **核心 MCP 参数** | `--profile public --mode workspace-write` | 额外追加 `--subagent --sandbox-only --sandbox-engine <engine>` |
| **暴露给模型的工具** | `workspace_read`、`workspace_write`、`workspace_edit`（3 个） | 上述 3 个 + `workspace_subagent`、`workspace_job`（5 个） |
| **`workspace_run`（宿主直跑命令）** | 关闭 | 关闭 |
| **`lane apply`（补丁合入）** | 绝不暴露给模型 | 绝不暴露给模型（仅管理员 `/wse approve`） |
| **多硬链接与 `.env` 防护** | 开启（`WORKSPACE_HARDLINK_DENIED` / `WORKSPACE_DEPLOYMENT_PATH`） | 开启，且 `ApplyGate` 合入前二次拦截 |
| **适用场景** | 仅允许模型在独立目录读写改文件 | 允许模型在无网 OS 沙箱支线中跑脚本/测试并产出补丁待审 |

## Linux AppArmor userns 与 `CORTICO_WSE_BWRAP_PATH`

Ubuntu 23.10 / 24.04 等发行版默认开启 `kernel.apparmor_restrict_unprivileged_userns=1`，直接调用 `/usr/bin/bwrap` 会被内核拦截，`/wse status` 会诚实显示 `bwrap 状态: UNAVAILABLE`。

若宿主机已通过 AppArmor profile 为指定路径的 `bwrap` 放行 userns，无需修改插件或 `cortico-wse` 代码：

1. 在插件配置中将 `bwrap_path` 设为该获准的绝对路径（例如 `/usr/local/libexec/approved-bwrap`），或在运行 AstrBot 的环境中设置 `CORTICO_WSE_BWRAP_PATH`。
2. 插件会自动把该变量注入给 `cortico-wse sandbox probe` 与 MCP stdio 子进程。
3. 安全约定：`bwrap_path` 必须是无空白、无控制字符的绝对路径；无效路径会在 `cortico-wse` 侧 fail-closed 报错，**不会**静默回退到 `PATH` 中的 `bwrap`。
4. 启动 `bwrap` / `wsl-bwrap` 支线时，`cortico-wse` 会自动套用内置 `rlimit` 硬限额（优先 `prlimit`，无则回退静态 POSIX `ulimit`），并在 `/wse inspect` 中展示实测结果。

## 管理员命令速查与示例输出

| 命令 | 用途 |
| --- | --- |
| `/wse status` | 检查 Node >= 24、强沙箱引擎探测结果与当前 MCP 运行态工具清单 |
| `/wse register [safe-rw\|sandbox-subagent]` | 生成并通过 AstrBot `validate_mcp_stdio_config` 校验的配置，写入 `mcp_server.json` 并热启 |
| `/wse lanes` | 列出当前 `wse_data_dir` 中的沙箱支线及 `bundleHash` |
| `/wse inspect <laneId>` | 查看变更文件清单、沙箱引擎与 `rlimit` 生效状态、哈希校验与审批命令 |
| `/wse approve <laneId> <bundleHash>` | 校验 64 位 SHA-256 `bundleHash` 后安全合入工作区 |
| `/wse discard <laneId>` | 清理废弃或已完成合入的沙箱支线 |

### 脱敏示例输出

**1. `/wse status`**

```text
Node.js: v24.19.0 (OK)
CLI: npx cortico-world-self-evolution
工作区: /srv/astrbot/data/plugin_data/astrbot_plugin_self_evolution_bridge/workspaces/default
数据目录: /srv/astrbot/data/plugin_data/astrbot_plugin_self_evolution_bridge/wse-data/default
强沙箱可用: YES
推荐引擎: bwrap [Tier B-Linux, isolation=namespace]
bwrap 状态: AVAILABLE (/usr/local/libexec/approved-bwrap)
MCP 挂载: self_evolution_sandbox: 运行中（5 工具: workspace_read, workspace_write, workspace_edit, workspace_job, workspace_subagent）
```

**2. `/wse register sandbox-subagent`**

```text
[成功] 已注册并启动 MCP 服务 self_evolution_sandbox（preset=sandbox-subagent，profile=public）。
当前状态: self_evolution_sandbox: 运行中（5 工具: workspace_read, workspace_write, workspace_edit, workspace_job, workspace_subagent）
```

**3. `/wse lanes`**

```text
沙箱支线列表（共 1 条）:
- lane_a1b2c3d4 | state=completed | engine=bwrap(B-Linux/namespace) | files=1 | hash=223980b036a37d9af6a3ac3dbd7670971a8d0bc6298ffb874b70ad1ecfcaab3d
```

**4. `/wse inspect lane_a1b2c3d4`**

```text
Lane: lane_a1b2c3d4 | state=completed
Engine: bwrap (Tier B-Linux, isolation=namespace, network=none)
Rlimit: applied=True method=prlimit
BundleHash: 223980b036a37d9af6a3ac3dbd7670971a8d0bc6298ffb874b70ad1ecfcaab3d (valid=True)
变更文件 (1):
  A demo_output.txt
审批合入命令: /wse approve lane_a1b2c3d4 223980b036a37d9af6a3ac3dbd7670971a8d0bc6298ffb874b70ad1ecfcaab3d
```

**5. `/wse approve` 与 `/wse discard`**

```text
[已合入] lane=lane_a1b2c3d4 method=pure-js files=1 hash=223980b036a37d9af6a3ac3dbd7670971a8d0bc6298ffb874b70ad1ecfcaab3d
[已清理] lane=lane_a1b2c3d4
```

## 常见问题排障

- **`Node.js: ... (需 >=24)` 或未找到 `node` / `npx`**：宿主机需安装 Node.js 24+ 并确保在 AstrBot 进程的 `PATH` 中，或在插件配置中填写合法的 `node_command`。
- **`AstrBot MCP stdio 配置校验未通过`**：AstrBot 内置 `validate_mcp_stdio_config` 限制允许的 stdio 启动命令（默认包含 `node`、`npx` 等）。若自定义了绝对路径 `node_command`，需按 AstrBot 提示确认白名单策略，或保留默认 `node` 并配置 `wse_cli_path`。
- **`强沙箱可用: NO` / `WORKSPACE_SANDBOX_UNAVAILABLE`**：宿主机未检测到可用 Podman / Docker / `bwrap`。公共版不会静默降级为弱隔离，请先安装容器运行时或解决 Linux AppArmor userns（配置 `bwrap_path`）。
- **`工作区目录与 wse 数据目录必须完全分离`**：`workspace_root_override` 与 `data_dir_override` 不可相同或互相包含，避免模型通过文件工具直接读写 `lanes/` 证据与作业状态。
- **长任务触发 MCP 超时**：保持 `max_wait_ms`（默认 `25000`）小于 AstrBot MCP 客户端的 `read_timeout_seconds`；超时后 `cortico-wse` 会返回运行中 ID 与轮询提示，由模型继续调用 `workspace_job` 查询。
- **审批失败（`WORKSPACE_LANE_HASH_MISMATCH` / `WORKSPACE_HARDLINK_DENIED`）**：前者表示 `bundleHash` 不匹配或产物在审查后被改写，需重新 `/wse inspect` 核对；后者表示目标文件存在多硬链接（`nlink > 1`），`ApplyGate` 为防跨目录写别名已主动拒绝合入。

## 运行测试

```bash
python3 -m unittest discover -s tests -v
```

如需同时运行对本机 `cortico-wse.mjs` 的真实 CLI 冒烟测试，可传入 `TEST_WSE_CLI_PATH`：

```bash
TEST_WSE_CLI_PATH=/path/to/cortico-wse.mjs python3 -m unittest discover -s tests -v
```
