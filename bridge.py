"""Core CLI/MCP bridge helpers for cortico-world-self-evolution (public profile)."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

NODE_MIN_MAJOR = 24
PRESET_SAFE_RW = "safe-rw"
PRESET_SANDBOX_SUBAGENT = "sandbox-subagent"
VALID_PRESETS = frozenset({PRESET_SAFE_RW, PRESET_SANDBOX_SUBAGENT})
VALID_ENGINES = frozenset({"auto", "podman", "docker", "bwrap", "wsl-bwrap"})
_SERVER_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,39}$")
_WORKSPACE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,47}$")
_LANE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{5,63}$")
_BUNDLE_HASH_RE = re.compile(r"^[a-fA-F0-9]{64}$")
_CTRL_OR_SPACE_RE = re.compile(r"[\x00-\x1f\x7f\s]")
_DEFAULT_NPX_PACKAGE = "cortico-world-self-evolution"

ExecFn = Callable[[list[str], dict[str, str], float], Awaitable[tuple[int, str, str]]]


class BridgeError(ValueError):
    """Safe, user-facing validation or CLI bridge failure."""


def validate_server_name(name: str) -> str:
    val = str(name or "").strip()
    if not _SERVER_NAME_RE.fullmatch(val):
        raise BridgeError("server_name 必须为 2~40 位字母、数字、下划线或连字符。")
    return val


def validate_lane_id(lane_id: str) -> str:
    val = str(lane_id or "").strip()
    if not _LANE_ID_RE.fullmatch(val):
        raise BridgeError("laneId 格式无效（须为 6~64 位字母、数字、下划线或连字符，且不能以 - 开头）。")
    return val


def validate_bundle_hash(bundle_hash: str) -> str:
    val = str(bundle_hash or "").strip().lower()
    if not _BUNDLE_HASH_RE.fullmatch(val):
        raise BridgeError("bundleHash 必须为 64 位 SHA-256 十六进制字符串。")
    return val


def parse_node_major(version_text: str) -> int | None:
    match = re.search(r"v?(\d+)\.\d+\.\d+", str(version_text or ""))
    return int(match.group(1)) if match else None


def resolve_isolated_paths(
    plugin_data_dir: Path,
    workspace_name: str,
    workspace_root_override: str = "",
    data_dir_override: str = "",
) -> tuple[Path, Path]:
    base = plugin_data_dir.resolve()
    name = str(workspace_name or "default").strip()
    if not _WORKSPACE_NAME_RE.fullmatch(name) or name in {".", ".."}:
        name = "default"
    ws_root = (
        Path(workspace_root_override).expanduser().resolve()
        if str(workspace_root_override or "").strip()
        else (base / "workspaces" / name).resolve()
    )
    data_dir = (
        Path(data_dir_override).expanduser().resolve()
        if str(data_dir_override or "").strip()
        else (base / "wse-data" / name).resolve()
    )
    if ws_root == data_dir or ws_root.is_relative_to(data_dir) or data_dir.is_relative_to(ws_root):
        raise BridgeError("工作区目录与 wse 数据目录必须完全分离，禁止重叠或互相嵌套。")
    return ws_root, data_dir


@dataclass(frozen=True)
class BridgeConfig:
    server_name: str
    preset: str
    workspace_root: Path
    wse_data_dir: Path
    node_command: str = "node"
    wse_cli_path: str = ""
    sandbox_engine: str = "auto"
    bwrap_path: str = ""
    max_wait_ms: int = 25000

    @classmethod
    def from_mapping(cls, raw: dict[str, Any], plugin_data_dir: Path) -> BridgeConfig:
        server_name = validate_server_name(raw.get("server_name", "self_evolution_sandbox"))
        preset = str(raw.get("preset", PRESET_SAFE_RW) or PRESET_SAFE_RW).strip()
        preset = preset if preset in VALID_PRESETS else PRESET_SAFE_RW
        engine = str(raw.get("sandbox_engine", "auto") or "auto").strip()
        engine = engine if engine in VALID_ENGINES else "auto"
        ws_root, wse_data_dir = resolve_isolated_paths(
            plugin_data_dir,
            str(raw.get("workspace_name", "default") or "default"),
            str(raw.get("workspace_root_override", "") or ""),
            str(raw.get("data_dir_override", "") or ""),
        )
        node_cmd = str(raw.get("node_command", "node") or "node").strip()
        if not node_cmd or re.search(r"[\x00\r\n]", node_cmd) or node_cmd.startswith("-"):
            raise BridgeError("node_command 不能包含换行或以 - 开头。")
        cli_path = str(raw.get("wse_cli_path", "") or os.environ.get("CORTICO_WSE_CLI", "")).strip()
        if cli_path and (re.search(r"[\x00\r\n]", cli_path) or cli_path.startswith("-")):
            raise BridgeError("wse_cli_path 不能包含换行或以 - 开头。")
        bwrap_path = str(raw.get("bwrap_path", "") or os.environ.get("CORTICO_WSE_BWRAP_PATH", "")).strip()
        if bwrap_path and (_CTRL_OR_SPACE_RE.search(bwrap_path) or not Path(bwrap_path).is_absolute()):
            raise BridgeError("bwrap_path 必须为无空白、无控制字符的绝对路径。")
        raw_wait = raw.get("max_wait_ms", 25000)
        if isinstance(raw_wait, bool):
            max_wait = 25000
        else:
            try:
                max_wait = max(1000, min(int(raw_wait), 60000))
            except (TypeError, ValueError):
                max_wait = 25000
        return cls(server_name, preset, ws_root, wse_data_dir, node_cmd, cli_path, engine, bwrap_path, max_wait)

    def cli_argv(self, subargs: list[str]) -> list[str]:
        if self.wse_cli_path:
            return [self.node_command, self.wse_cli_path, *subargs]
        return [shutil.which("npx") or "npx", "-y", _DEFAULT_NPX_PACKAGE, *subargs]

    def cli_env(self) -> dict[str, str]:
        env = {**os.environ, "CORTICO_WSE_PROFILE": "public"}
        if self.bwrap_path:
            env["CORTICO_WSE_BWRAP_PATH"] = self.bwrap_path
        return env


def build_mcp_server_config(
    cfg: BridgeConfig,
    *, preset: str | None = None,
    validator: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Generate a public-safe AstrBot mcp_server.json stdio entry."""
    chosen = preset or cfg.preset
    if chosen not in VALID_PRESETS:
        raise BridgeError(f"不支持的预设档位: {chosen}（仅支持 safe-rw / sandbox-subagent）。")
    mcp_args = [
        "mcp", "--root", str(cfg.workspace_root), "--data-dir", str(cfg.wse_data_dir),
        "--profile", "public", "--mode", "workspace-write", "--max-wait-ms", str(cfg.max_wait_ms),
    ]
    if chosen == PRESET_SANDBOX_SUBAGENT:
        mcp_args.extend(["--subagent", "--sandbox-only", "--sandbox-engine", cfg.sandbox_engine])
    command = cfg.node_command if cfg.wse_cli_path else "npx"
    args = [cfg.wse_cli_path, *mcp_args] if cfg.wse_cli_path else ["-y", _DEFAULT_NPX_PACKAGE, *mcp_args]
    env: dict[str, str] = {"CORTICO_WSE_PROFILE": "public"}
    if cfg.bwrap_path:
        env["CORTICO_WSE_BWRAP_PATH"] = cfg.bwrap_path
    entry: dict[str, Any] = {"active": True, "command": command, "args": args, "env": env}
    if validator is None:
        try:
            from astrbot.core.agent.mcp_client import validate_mcp_stdio_config
            validator = validate_mcp_stdio_config
        except ImportError:
            validator = None
    if validator is not None:
        try:
            validator(entry)
        except Exception as exc:
            raise BridgeError(f"AstrBot MCP stdio 配置校验未通过: {exc}") from exc
    return entry


async def _default_exec(argv: list[str], env: dict[str, str], timeout: float) -> tuple[int, str, str]:
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env,
        )
    except FileNotFoundError as exc:
        raise BridgeError(f"未找到可执行文件: {argv[0]}") from exc
    try:
        out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except TimeoutError as exc:
        proc.kill()
        await proc.communicate()
        raise BridgeError(f"命令执行超时（>{timeout:g}s）") from exc
    return int(proc.returncode or 0), out_b.decode("utf-8", errors="replace"), err_b.decode("utf-8", errors="replace")


class SelfEvolutionBridge:
    """Thin async wrapper delegating all probe/lane operations to cortico-wse CLI."""

    def __init__(self, config: BridgeConfig, exec_fn: ExecFn | None = None) -> None:
        self.config = config
        self._exec = exec_fn or _default_exec

    def ensure_dirs(self) -> None:
        self.config.workspace_root.mkdir(parents=True, exist_ok=True)
        self.config.wse_data_dir.mkdir(parents=True, exist_ok=True)

    async def _run_json(self, subargs: list[str], timeout: float = 30.0) -> Any:
        code, stdout, stderr = await self._exec(self.config.cli_argv(subargs), self.config.cli_env(), timeout)
        if code != 0:
            raise BridgeError((stderr or stdout or f"exit code {code}").strip()[:800])
        try:
            return json.loads(stdout)
        except json.JSONDecodeError as exc:
            raise BridgeError(f"cortico-wse 返回了非 JSON 输出: {stdout[:240]}") from exc

    async def check_node(self) -> dict[str, Any]:
        code, stdout, stderr = await self._exec([self.config.node_command, "-v"], self.config.cli_env(), 10.0)
        raw = (stdout or stderr).strip()
        major = parse_node_major(raw)
        return {"ok": code == 0 and major is not None and major >= NODE_MIN_MAJOR, "version": raw or "unknown", "major": major}

    async def probe_sandbox(self) -> dict[str, Any]:
        res = await self._run_json(["sandbox", "probe", "--json"], timeout=20.0)
        if not isinstance(res, dict):
            raise BridgeError("cortico-wse sandbox probe 返回格式无效（非 JSON 对象）。")
        return res

    async def list_lanes(self) -> list[dict[str, Any]]:
        self.ensure_dirs()
        res = await self._run_json(["lane", "list", "--data-dir", str(self.config.wse_data_dir), "--json"])
        if not isinstance(res, list):
            return []
        return [item for item in res if isinstance(item, dict)]

    async def inspect_lane(self, lane_id: str) -> dict[str, Any]:
        res = await self._run_json(["lane", "inspect", validate_lane_id(lane_id), "--data-dir", str(self.config.wse_data_dir), "--json"])
        if not isinstance(res, dict):
            raise BridgeError("cortico-wse lane inspect 返回格式无效（非 JSON 对象）。")
        return res

    async def approve_lane(self, lane_id: str, bundle_hash: str) -> dict[str, Any]:
        self.ensure_dirs()
        res = await self._run_json([
            "lane", "apply", validate_lane_id(lane_id),
            "--approve-hash", validate_bundle_hash(bundle_hash),
            "--target", str(self.config.workspace_root),
            "--data-dir", str(self.config.wse_data_dir), "--json",
        ], timeout=60.0)
        if not isinstance(res, dict):
            raise BridgeError("cortico-wse lane apply 返回格式无效（非 JSON 对象）。")
        return res

    async def discard_lane(self, lane_id: str) -> dict[str, Any]:
        res = await self._run_json(["lane", "discard", validate_lane_id(lane_id), "--data-dir", str(self.config.wse_data_dir), "--json"])
        if not isinstance(res, dict):
            raise BridgeError("cortico-wse lane discard 返回格式无效（非 JSON 对象）。")
        return res
