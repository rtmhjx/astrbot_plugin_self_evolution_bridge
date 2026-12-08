"""AstrBot thin admin plugin for cortico-world-self-evolution MCP & Sandbox Lanes."""

from __future__ import annotations

import asyncio
import copy
from pathlib import Path

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, MessageEventResult, filter
from astrbot.api.star import Context, Star, StarTools

from .bridge import BridgeConfig, BridgeError, SelfEvolutionBridge, build_mcp_server_config

PLUGIN_NAME = "astrbot_plugin_self_evolution_bridge"


def _is_admin(event: AstrMessageEvent) -> bool:
    check = getattr(event, "is_admin", None)
    try:
        return bool(check()) if callable(check) else False
    except Exception:
        return False


def _reply(event: AstrMessageEvent, text: str) -> None:
    event.set_result(MessageEventResult().message(text).use_t2i(False))


class SelfEvolutionBridgePlugin(Star):
    """Lifecycle glue and admin-only Apply Gate commands for cortico-wse."""

    def __init__(self, context: Context, config: AstrBotConfig) -> None:
        super().__init__(context)
        self.context = context
        self.config = config
        self._init_task: asyncio.Task | None = None
        try:
            self.data_dir = Path(StarTools.get_data_dir(PLUGIN_NAME))
        except Exception:
            self.data_dir = Path(__file__).parent / "data"
        self.bridge_config = BridgeConfig.from_mapping(dict(config), self.data_dir)
        self.bridge = SelfEvolutionBridge(self.bridge_config)
        self.bridge.ensure_dirs()

    async def initialize(self) -> None:
        self._init_task = asyncio.create_task(self._startup_probe())

    async def terminate(self) -> None:
        if self._init_task and not self._init_task.done():
            self._init_task.cancel()
            try:
                await self._init_task
            except asyncio.CancelledError:
                pass

    async def _startup_probe(self) -> None:
        try:
            node_info = await self.bridge.check_node()
            if not node_info["ok"]:
                logger.warning("[wse-bridge] Node.js >= 24 required, detected: %s", node_info["version"])
                return
            probe = await self.bridge.probe_sandbox()
            rec = probe.get("recommended", {})
            logger.info(
                "[wse-bridge] ready | node=%s strongSandbox=%s recommended=%s(%s)",
                node_info["version"], probe.get("strongAvailable"), rec.get("engine"), rec.get("tier"),
            )
        except Exception as exc:
            logger.warning("[wse-bridge] startup probe skipped/failed: %s", exc)

    def _mcp_runtime_summary(self) -> str:
        try:
            mgr = self.context.get_llm_tool_manager()
            doc = mgr.load_mcp_config()
            servers = doc.get("mcpServers", {}) if isinstance(doc, dict) else {}
            name = self.bridge_config.server_name
            if name not in servers:
                return f"{name}: 未注册（可执行 /wse register）"
            runtime = mgr.mcp_server_runtime_view.get(name)
            if runtime is None:
                return f"{name}: {'已配置/未连接' if servers[name].get('active', True) else '已禁用'}"
            tools = [t.name for t in runtime.client.tools]
            return f"{name}: 运行中（{len(tools)} 工具: {', '.join(tools)}）"
        except Exception as exc:
            return f"查询失败: {exc}"

    def _require_admin(self, event: AstrMessageEvent) -> bool:
        if _is_admin(event):
            return True
        _reply(event, "[拒绝] /wse 管理与审批指令仅限 AstrBot 管理员执行。")
        return False

    @filter.command_group("wse")
    def wse_group(self) -> None:
        """Self-Evolution 安全工作区与沙箱支线管理（仅管理员）"""

    @filter.permission_type(filter.PermissionType.ADMIN)
    @wse_group.command("status")
    async def wse_status(self, event: AstrMessageEvent) -> None:
        """查看 Node、沙箱引擎探测与 MCP 挂载状态"""
        if not self._require_admin(event):
            return
        try:
            node_info = await self.bridge.check_node()
            probe = await self.bridge.probe_sandbox()
            rec = probe.get("recommended", {})
            bwrap = probe.get("engines", {}).get("bwrap", {})
            bwrap_exe = f" ({bwrap.get('executable')})" if bwrap.get("executable") else ""
            _reply(event, "\n".join([
                f"Node.js: {node_info['version']} ({'OK' if node_info['ok'] else '需 >=24'})",
                f"CLI: {self.bridge_config.wse_cli_path or 'npx cortico-world-self-evolution'}",
                f"工作区: {self.bridge_config.workspace_root}",
                f"数据目录: {self.bridge_config.wse_data_dir}",
                f"强沙箱可用: {'YES' if probe.get('strongAvailable') else 'NO'}",
                f"推荐引擎: {rec.get('engine')} [Tier {rec.get('tier')}, isolation={rec.get('isolation')}]",
                f"bwrap 状态: {'AVAILABLE' if bwrap.get('available') else 'UNAVAILABLE'}{bwrap_exe}",
                f"MCP 挂载: {self._mcp_runtime_summary()}",
            ]))
        except BridgeError as exc:
            _reply(event, f"[失败] {exc}")

    @filter.permission_type(filter.PermissionType.ADMIN)
    @wse_group.command("register")
    async def wse_register(self, event: AstrMessageEvent, preset: str = "") -> None:
        """生成并通过校验后注册 MCP stdio 服务（safe-rw | sandbox-subagent）"""
        if not self._require_admin(event):
            return
        try:
            self.bridge.ensure_dirs()
            chosen = preset.strip() or self.bridge_config.preset
            entry = build_mcp_server_config(self.bridge_config, preset=chosen)
            mgr = self.context.get_llm_tool_manager()
            doc = copy.deepcopy(mgr.load_mcp_config())
            doc = doc if isinstance(doc, dict) else {"mcpServers": {}}
            name = self.bridge_config.server_name
            doc.setdefault("mcpServers", {})[name] = entry
            if not mgr.save_mcp_config(doc):
                raise BridgeError("写入 mcp_server.json 失败。")
            if name in mgr.mcp_server_runtime_view:
                await mgr.disable_mcp_server(name, timeout=10)
            await mgr.enable_mcp_server(name, entry, timeout=30)
            _reply(event, f"[成功] 已注册并启动 MCP 服务 {name}（preset={chosen}，profile=public）。\n当前状态: {self._mcp_runtime_summary()}")
        except Exception as exc:
            _reply(event, f"[失败] 注册 MCP 失败: {exc}")

    @filter.permission_type(filter.PermissionType.ADMIN)
    @wse_group.command("lanes")
    async def wse_lanes(self, event: AstrMessageEvent) -> None:
        """列出待审批沙箱支线"""
        if not self._require_admin(event):
            return
        try:
            lanes = await self.bridge.list_lanes()
            if not lanes:
                _reply(event, "当前没有沙箱支线。")
                return
            lines = [f"沙箱支线列表（共 {len(lanes)} 条）:"] + [
                f"- {l.get('laneId')} | state={l.get('state')} | engine={l.get('engine')}({l.get('tier')}/{l.get('isolation')}) | files={l.get('changedFileCount', 0)} | hash={l.get('bundleHash') or '-'}"
                for l in lanes
            ]
            _reply(event, "\n".join(lines))
        except BridgeError as exc:
            _reply(event, f"[失败] {exc}")

    @filter.permission_type(filter.PermissionType.ADMIN)
    @wse_group.command("inspect")
    async def wse_inspect(self, event: AstrMessageEvent, lane_id: str = "") -> None:
        """查看沙箱支线变更文件与人工审批哈希"""
        if not self._require_admin(event):
            return
        if not lane_id.strip():
            _reply(event, "用法: /wse inspect <laneId>")
            return
        try:
            st = await self.bridge.inspect_lane(lane_id)
            files = st.get("files") or []
            hv = st.get("hostVerified") if isinstance(st.get("hostVerified"), dict) else {}
            rlimit_applied = st.get("rlimitApplied") if "rlimitApplied" in st else hv.get("rlimitApplied")
            rlimit_method = st.get("rlimitMethod") or hv.get("rlimitMethod")
            lines = [
                f"Lane: {st.get('laneId')} | state={st.get('state')}",
                f"Engine: {st.get('engine')} (Tier {st.get('tier')}, isolation={st.get('isolation')}, network={st.get('network')})",
            ]
            if rlimit_applied is not None or rlimit_method:
                lines.append(f"Rlimit: applied={bool(rlimit_applied)} method={rlimit_method or 'unknown'}")
            lines.extend([
                f"BundleHash: {st.get('bundleHash') or '(none)'} (valid={st.get('bundleValid')})",
                f"变更文件 ({len(files)}):",
                *[f"  {item.get('status')} {item.get('path')}" for item in files[:25]],
            ])
            if len(files) > 25:
                lines.append(f"  ... 其余 {len(files) - 25} 项省略")
            if st.get("bundleHash"):
                lines.append(f"审批合入命令: /wse approve {st.get('laneId')} {st.get('bundleHash')}")
            _reply(event, "\n".join(lines))
        except BridgeError as exc:
            _reply(event, f"[失败] {exc}")

    @filter.permission_type(filter.PermissionType.ADMIN)
    @wse_group.command("approve")
    async def wse_approve(self, event: AstrMessageEvent, lane_id: str = "", bundle_hash: str = "") -> None:
        """管理员带 bundleHash 显式审批合入沙箱支线"""
        if not self._require_admin(event):
            return
        if not lane_id.strip() or not bundle_hash.strip():
            _reply(event, "用法: /wse approve <laneId> <bundleHash>")
            return
        try:
            res = await self.bridge.approve_lane(lane_id, bundle_hash)
            _reply(event, f"[已合入] lane={res.get('laneId')} method={res.get('method')} files={len(res.get('filesChanged') or [])} hash={res.get('bundleHash')}")
        except BridgeError as exc:
            _reply(event, f"[失败] 审批合入被拒绝: {exc}")

    @filter.permission_type(filter.PermissionType.ADMIN)
    @wse_group.command("discard")
    async def wse_discard(self, event: AstrMessageEvent, lane_id: str = "") -> None:
        """清理废弃沙箱支线"""
        if not self._require_admin(event):
            return
        if not lane_id.strip():
            _reply(event, "用法: /wse discard <laneId>")
            return
        try:
            res = await self.bridge.discard_lane(lane_id)
            _reply(event, f"[已清理] lane={res.get('laneId')}")
        except BridgeError as exc:
            _reply(event, f"[失败] {exc}")
