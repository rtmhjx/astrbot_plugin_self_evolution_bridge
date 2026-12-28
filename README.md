# 超级智能体？(Super Agent?) 安全工作区桥接 (`astrbot_plugin_self_evolution_bridge`)

> **一句话说明**：这是 **「超级智能体？ / Super Agent?」**（[`cortico-world-super-agent`](https://github.com/rtmhjx/cortico-world-super-agent) `3.0.0`）的 **AstrBot `>= 4.30.0` 伴生管理插件**。
>
> 插件本身不重复造轮子，而是帮你把零第三方依赖的 `cortico-wse` MCP stdio Server 安全注册进 AstrBot，并提供**仅限管理员**的 `/wse` 探针、配置热注册与沙箱补丁 SHA-256 审批门。
>
> - **核心底座仓库（npm / Core）**：[`cortico-world-super-agent`](https://github.com/rtmhjx/cortico-world-super-agent)（`v3.0.0`，Node.js `>= 24`，0 第三方依赖）
> - **伴生插件仓库（AstrBot Bridge）**：[`astrbot_plugin_self_evolution_bridge`](https://github.com/rtmhjx/astrbot_plugin_self_evolution_bridge)
> - **兼容性说明**：插件包名 `astrbot_plugin_self_evolution_bridge`、默认 MCP 服务名 `self_evolution_sandbox` 与 `/wse` 指令前缀**保持不变**，可与核心底座无缝对齐。

---

## 目录

- [1. 环境检查（动手前 30 秒确认）](#1-环境检查动手前-30-秒确认)
- [2. 安装插件](#2-安装插件)
- [3. `/wse register` 一键接入](#3-wse-register-一键接入)
- [4. `/wse status` 排障与日常检查](#4-wse-status-排障与日常检查)
- [5. 沙箱支线完整审批示例（`/wse lanes` → `inspect` → `approve` → `discard`）](#5-沙箱支线完整审批示例wse-lanes--inspect--approve--discard)
- [6. 配置项、安全默认说明与常见排障](#6-配置项安全默认说明与常见排障)
- [7. 运行单元测试](#7-运行单元测试)

---

## 1. 环境检查（动手前 30 秒确认）

在运行 AstrBot 的宿主机终端执行以下命令检查前置条件：

1. **AstrBot 版本**：确认 `>= 4.30.0`。
2. **Node.js `>= 24`（必需）**：
   ```sh
   node -v
   # 期望输出例如: v24.19.0（必须 >= 24）
   ```
3. **可选强沙箱引擎**（仅在使用 `sandbox-subagent` 档位时需要；纯读写 `safe-rw` 档位无需容器或 `bwrap`）：
   - **Linux**：推荐 rootless **Podman**、**Docker** 或可用 **`bwrap`**（bubblewrap）。
     - 若是 Ubuntu 23.10 / 24.04 等开启了 `kernel.apparmor_restrict_unprivileged_userns=1` 的宿主，系统 `/usr/bin/bwrap` 可能被拦截；若你已通过 AppArmor profile 为某个路径放行（如 `/usr/local/libexec/approved-bwrap`），后面直接填入插件配置 `bwrap_path` 即可。
   - **Windows**：当前支持 **WSL2 + `bwrap`**（`wsl-bwrap`）、Podman 或 Docker（原生 Windows AppContainer 留待后续版本）。

---

## 2. 安装插件

1. **放入插件目录**：将本插件完整目录放到 AstrBot 的插件目录：
   ```text
   <AstrBot根目录>/data/plugins/astrbot_plugin_self_evolution_bridge/
   ```
   安装修复版时，下载当前分支的源码，解压后将目录名改为 `astrbot_plugin_self_evolution_bridge`。
2. **重启或重载**：重启 AstrBot 或在管理后台重载插件。
3. **核对启动日志**：在 AstrBot 控制台看到类似日志即表示插件加载成功：
   ```text
   [wse-bridge] ready | node=v24.19.0 strongSandbox=True recommended=bwrap(B-Linux)
   ```

---

## 3. `/wse register` 一键接入

升级前注册过 MCP 的用户，请重载插件后重新运行 `/wse register`，保留原来使用的档位。旧配置里保存的启动命令不会自动更新。

默认通过 `npx -y cortico-world-super-agent@3.0.0` 启动。首次下载需要连接 npm。离线部署可将 `wse_cli_path` 或环境变量 `CORTICO_WSE_CLI` 指向该包内 `bin/cortico-wse.mjs` 的绝对路径。配置项优先于环境变量。若提示 `Unknown option: --root` 或 `--json`，请先检查是否仍在使用旧的 `wse.mjs`。

插件加载后，在 AstrBot WebUI 中按需调整配置（绝大多数用户**保持默认**即可直接使用），随后由 **AstrBot 管理员**在任意已挂载机器人会话里发送指令：

### 方式 A：默认最安全起步（纯文件读写改，3 工具）

```text
/wse register
```

等价于 `/wse register safe-rw`。插件会自动生成并通过 AstrBot `validate_mcp_stdio_config` 校验，写入 `mcp_server.json` 并热启 MCP 服务，默认仅暴露：
- `workspace_read`、`workspace_write`、`workspace_edit`（严格限制在独立工作区内，禁读 `.env`，拦截多硬链接）。

### 方式 B：开启无网 OS 沙箱支线（5 工具，仍禁止宿主直跑命令）

```text
/wse register sandbox-subagent
```

额外追加 `--subagent --sandbox-only --sandbox-engine auto`，向模型开放 `workspace_subagent`（强制要求 `sandbox: true`）与 `workspace_job`，让模型能在无网 OS 沙箱里执行命令与测试并生成待审补丁，但**依然关闭 `workspace_run`**，且**绝不暴露 `lane apply`**。

注册成功返回示例：

```text
[成功] 已注册并启动 MCP 服务 self_evolution_sandbox（preset=sandbox-subagent，profile=public）。
当前状态: self_evolution_sandbox: 运行中（5 工具: workspace_read, workspace_write, workspace_edit, workspace_job, workspace_subagent）
```

### 两档安全对比速览

| 对比维度 | `safe-rw`（默认） | `sandbox-subagent` |
| --- | --- | --- |
| **核心 MCP 参数** | `--profile public --mode workspace-write` | 额外追加 `--subagent --sandbox-only --sandbox-engine <engine>` |
| **暴露给模型的工具** | `workspace_read`、`workspace_write`、`workspace_edit`（3 个） | 上述 3 个 + `workspace_job`、`workspace_subagent`（5 个） |
| **`workspace_run`（宿主直跑命令）** | 关闭 | 关闭 |
| **`lane apply`（补丁合入工作区）** | 绝不暴露给模型 | 绝不暴露给模型（仅管理员 `/wse approve`） |
| **多硬链接与 `.env` 防护** | 开启（`WORKSPACE_HARDLINK_DENIED` / `WORKSPACE_DEPLOYMENT_PATH`） | 开启，且宿主 `ApplyGate` 合入前二次拦截 |

---

## 4. `/wse status` 排障与日常检查

遇到环境不确定或刚修改了 `bwrap_path` / `wse_cli_path` 后，管理员发送：

```text
/wse status
```

**正常状态脱敏示例输出**：

```text
Node.js: v24.19.0 (OK)
CLI: npx -y cortico-world-super-agent@3.0.0
工作区: /srv/astrbot/data/plugin_data/astrbot_plugin_self_evolution_bridge/workspaces/default
数据目录: /srv/astrbot/data/plugin_data/astrbot_plugin_self_evolution_bridge/wse-data/default
强沙箱可用: YES
推荐引擎: bwrap [Tier B-Linux, isolation=namespace]
bwrap 状态: AVAILABLE (/usr/local/libexec/approved-bwrap)
MCP 挂载: self_evolution_sandbox: 运行中（5 工具: workspace_read, workspace_write, workspace_edit, workspace_job, workspace_subagent）
```

> **快速排查要点**：
> - 若 `Node.js` 显示 `需 >=24`：升级宿主机 Node.js 24+，或在配置项 `node_command` 指向正确可执行名。
> - 若 `强沙箱可用: NO`：说明未探测到可用 Podman / Docker / `bwrap`；在 Ubuntu 宿主请重点检查下一节 AppArmor `bwrap_path` 设置。
> - 若 `MCP 挂载` 显示 `未注册`：发送一次 `/wse register` 即可。

---

## 5. 沙箱支线完整审批示例（`/wse lanes` → `inspect` → `approve` → `discard`）

当模型在 `sandbox-subagent` 模式下完成一次沙箱任务后，改动**不会**直接写入你的工作区，而是打包为带确定性 `bundleHash` 与分层证据的补丁包。管理员按以下 4 步可照抄操作完成人工验收：

### 第 1 步：列出待审批支线

```text
/wse lanes
```

示例输出：

```text
沙箱支线列表（共 1 条）:
- lane_a1b2c3d4 | state=completed | engine=bwrap(B-Linux/namespace) | files=1 | hash=223980b036a37d9af6a3ac3dbd7670971a8d0bc6298ffb874b70ad1ecfcaab3d
```

### 第 2 步：检查变更文件、`rlimit` 与审批哈希

```text
/wse inspect lane_a1b2c3d4
```

示例输出：

```text
Lane: lane_a1b2c3d4 | state=completed
Engine: bwrap (Tier B-Linux, isolation=namespace, network=none)
Rlimit: applied=True method=prlimit
BundleHash: 223980b036a37d9af6a3ac3dbd7670971a8d0bc6298ffb874b70ad1ecfcaab3d (valid=True)
变更文件 (1):
  A demo_output.txt
审批合入命令: /wse approve lane_a1b2c3d4 223980b036a37d9af6a3ac3dbd7670971a8d0bc6298ffb874b70ad1ecfcaab3d
```

> 留意 `Engine`（确认 `network=none`）、`Rlimit`（`bwrap` / `wsl-bwrap` 自动套用 `prlimit` 或 POSIX `ulimit` 硬限额）与 `BundleHash`（`valid=True`），并复制末尾现成的 `/wse approve ...` 指令。

### 第 3 步：显式传入 64 位 SHA-256 审批合入

```text
/wse approve lane_a1b2c3d4 223980b036a37d9af6a3ac3dbd7670971a8d0bc6298ffb874b70ad1ecfcaab3d
```

示例输出：

```text
[已合入] lane=lane_a1b2c3d4 method=pure-js files=1 hash=223980b036a37d9af6a3ac3dbd7670971a8d0bc6298ffb874b70ad1ecfcaab3d
```

> 合入时宿主 `ApplyGate` 会重新全量计算 `bundleHash`（防 TOCTOU），并拦截 `..` 路径穿越、`.git`、软链接、多硬链接（`WORKSPACE_HARDLINK_DENIED`）与未授权权限位变更。

### 第 4 步：清理已完成或不需要的支线

```text
/wse discard lane_a1b2c3d4
```

示例输出：

```text
[已清理] lane=lane_a1b2c3d4
```

---

## 6. 配置项、安全默认说明与常见排障

### 插件配置项（AstrBot WebUI）

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| `server_name` | `self_evolution_sandbox` | 注册到 AstrBot `mcp_server.json` 的服务名（2~40 位字母、数字、`_`、`-`） |
| `preset` | `safe-rw` | 默认安全档位：`safe-rw` 或 `sandbox-subagent` |
| `workspace_name` | `default` | 相对工作区名，默认自动隔离为 `<plugin_data>/workspaces/<name>` 与 `<plugin_data>/wse-data/<name>` |
| `workspace_root_override` | `""` | 可选：显式指定绝对工作区目录 |
| `data_dir_override` | `""` | 可选：显式指定绝对数据与 `lanes` 目录（禁止与工作区重叠或互相嵌套） |
| `node_command` | `node` | Node.js 24+ 可执行文件名或路径（须符合 AstrBot stdio 命令白名单） |
| `wse_cli_path` | `""` | 可选：本机 `cortico-wse.mjs` 绝对路径；留空时通过 `npx -y cortico-world-super-agent@3.0.0` 拉起 |
| `sandbox_engine` | `auto` | 沙箱引擎：`auto` / `podman` / `docker` / `bwrap` / `wsl-bwrap`（公共版不自动退回弱隔离） |
| `bwrap_path` | `""` | 可选：Linux AppArmor 宿主获准的 `bwrap` 绝对路径（注入为 `CORTICO_WSE_BWRAP_PATH`） |
| `max_wait_ms` | `25000` | MCP 工具同步等待上限（`1000`~`60000` ms，默认低于 AstrBot `read_timeout_seconds`） |

### 安全默认设计清单

- **默认收敛到 `public` Profile + `workspace-write`**：无论如何配置，插件向 `cortico-wse` 固定传入 `--profile public --mode workspace-write`，并从不开启 `--execute`（不给模型 `workspace_run`）。
- **工作区与数据目录强制隔离**：`workspace_root` 与 `wse_data_dir` 禁止相同或互相包含，避免模型通过文件工具直接改写 `lanes/` 证据与补丁清单。
- **纯管理员双重拦截**：全部 `/wse` 命令同时校验 `@filter.permission_type(ADMIN)` 与运行时 `event.is_admin()`，非管理员直接回复拒绝；传入的 `laneId` 与 64 位十六进制 `bundleHash` 也会经过严格白名单正则校验。
- **`bwrap_path` Fail-Closed 注入**：当配置了 `bwrap_path`（或系统已设 `CORTICO_WSE_BWRAP_PATH`），插件会将其注入给 `sandbox probe` 与 MCP 子进程；若路径非法（非绝对路径、含空白/控制字符或指向不存在的可执行文件），`cortico-wse` 侧直接拒绝而不静默回退 `PATH`。

### 常见问题排障

| 现象 / 报错 | 原因与解决方法 |
| --- | --- |
| `Node.js: ... (需 >=24)` 或未找到 `node`/`npx` | 宿主机需安装 Node.js 24+ 并确保位于 AstrBot 进程的 `PATH` 中，或在 `node_command` 中指定合法路径 |
| `AstrBot MCP stdio 配置校验未通过` | AstrBot `validate_mcp_stdio_config` 限制允许的启动命令（默认含 `node`、`npx` 等）；建议保持 `node_command` 为 `node` 并改填 `wse_cli_path` |
| `强沙箱可用: NO` / `WORKSPACE_SANDBOX_UNAVAILABLE` | 宿主未安装 Podman / Docker，或 Ubuntu `apparmor_restrict_unprivileged_userns=1` 拦截了 `/usr/bin/bwrap`；在插件配置 `bwrap_path` 填入获准的 `bwrap` 绝对路径后重启或重新 `/wse register` |
| `工作区目录与 wse 数据目录必须完全分离` | 检查 `workspace_root_override` 与 `data_dir_override` 是否相同或互为父子目录 |
| 长任务触发 MCP 超时 | 确保 `max_wait_ms`（默认 `25000`）小于 AstrBot MCP 客户端的 `read_timeout_seconds`；超时钳制后模型会自动拿到运行中 ID 与 `workspace_job` 轮询提示 |
| `WORKSPACE_LANE_HASH_MISMATCH` / `WORKSPACE_HARDLINK_DENIED` | 前者说明审查后补丁内容变更，需重跑 `/wse inspect` 核对新哈希；后者说明目标文件存在多硬链接（`nlink > 1`），`ApplyGate` 已主动阻断跨目录别名写入 |

---

## 7. 运行单元测试

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
```

如需同时运行对本机 `cortico-wse.mjs` 的真实 CLI 冒烟测试，可传入 `TEST_WSE_CLI_PATH`：

```sh
PYTHONDONTWRITEBYTECODE=1 TEST_WSE_CLI_PATH=/path/to/cortico-wse.mjs python3 -m unittest discover -s tests -v
```

验证默认的 npx 启动路径和显式指定的 CLI 路径时，在插件源码目录执行以下命令。测试会在临时目录内完成探测、MCP 初始化和工具发现。

```sh
npm install --no-save --no-package-lock --ignore-scripts cortico-world-super-agent@3.0.0
TEST_WSE_NPX=1 npm_config_offline=true \
  TEST_WSE_CLI_PATH="$PWD/node_modules/cortico-world-super-agent/bin/cortico-wse.mjs" \
  python3 -m unittest discover -s tests -v
```
