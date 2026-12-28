"""Unit and CLI smoke tests for astrbot_plugin_self_evolution_bridge."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

_PLUGIN_ROOT = Path(__file__).resolve().parent.parent

try:
    from astrbot.core.agent.mcp_client import validate_mcp_stdio_config
except ModuleNotFoundError as exc:  # Standalone CI / host without AstrBot installed
    if exc.name != "astrbot":
        raise

    def _stub_validate_mcp_stdio_config(config: dict) -> None:
        cmd = config.get("command")
        if not isinstance(cmd, str) or not cmd.strip():
            raise ValueError("MCP stdio server requires a non-empty command.")
        if Path(cmd).name not in {"node", "npx", "uvx", "python", "python3"}:
            raise ValueError(f"MCP stdio command `{cmd}` is not allowed.")
        args = config.get("args", [])
        if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
            raise ValueError("MCP stdio args must be a list of strings.")
        env = config.get("env")
        if env is not None and (
            not isinstance(env, dict)
            or not all(isinstance(k, str) and isinstance(v, str) for k, v in env.items())
        ):
            raise ValueError("MCP stdio env keys and values must be strings.")

    validate_mcp_stdio_config = _stub_validate_mcp_stdio_config

    _astrbot_mod = types.ModuleType("astrbot")
    _api_mod = types.ModuleType("astrbot.api")
    _event_mod = types.ModuleType("astrbot.api.event")
    _star_mod = types.ModuleType("astrbot.api.star")
    _core_mod = types.ModuleType("astrbot.core")
    _agent_mod = types.ModuleType("astrbot.core.agent")
    _mcp_mod = types.ModuleType("astrbot.core.agent.mcp_client")

    class _StubLogger:
        def info(self, *args, **kwargs): pass
        def warning(self, *args, **kwargs): pass
        def error(self, *args, **kwargs): pass

    class _StubMessageEventResult:
        def __init__(self) -> None:
            self._text = ""
        def message(self, text: str):
            self._text = text
            return self
        def use_t2i(self, _flag: bool):
            return self
        def get_plain_text(self) -> str:
            return self._text

    class _StubFilter:
        class PermissionType:
            ADMIN = "admin"
        @staticmethod
        def permission_type(_perm):
            return lambda fn: fn
        @staticmethod
        def command_group(_name):
            def deco(fn):
                fn.command = lambda _sub: (lambda inner: inner)
                return fn
            return deco

    class _StubStar:
        def __init__(self, context) -> None:
            self.context = context

    class _StubStarTools:
        @staticmethod
        def get_data_dir(name: str) -> str:
            return str(Path(tempfile.gettempdir()) / name)

    _api_mod.AstrBotConfig = dict
    _api_mod.logger = _StubLogger()
    _event_mod.AstrMessageEvent = object
    _event_mod.MessageEventResult = _StubMessageEventResult
    _event_mod.filter = _StubFilter
    _star_mod.Context = object
    _star_mod.Star = _StubStar
    _star_mod.StarTools = _StubStarTools
    _mcp_mod.validate_mcp_stdio_config = validate_mcp_stdio_config

    for _name, _mod in [
        ("astrbot", _astrbot_mod),
        ("astrbot.api", _api_mod),
        ("astrbot.api.event", _event_mod),
        ("astrbot.api.star", _star_mod),
        ("astrbot.core", _core_mod),
        ("astrbot.core.agent", _agent_mod),
        ("astrbot.core.agent.mcp_client", _mcp_mod),
    ]:
        sys.modules.setdefault(_name, _mod)

try:
    from astrbot_plugin_self_evolution_bridge.bridge import (
        PRESET_SAFE_RW,
        PRESET_SANDBOX_SUBAGENT,
        BridgeConfig,
        BridgeError,
        SelfEvolutionBridge,
        build_mcp_server_config,
        parse_node_major,
        validate_bundle_hash,
        validate_lane_id,
    )
    from astrbot_plugin_self_evolution_bridge.main import SelfEvolutionBridgePlugin
except ImportError:
    _pkg_spec = importlib.util.spec_from_file_location(
        "astrbot_plugin_self_evolution_bridge",
        _PLUGIN_ROOT / "__init__.py",
        submodule_search_locations=[str(_PLUGIN_ROOT)],
    )
    assert _pkg_spec and _pkg_spec.loader
    _pkg_mod = importlib.util.module_from_spec(_pkg_spec)
    sys.modules["astrbot_plugin_self_evolution_bridge"] = _pkg_mod
    _pkg_spec.loader.exec_module(_pkg_mod)
    from astrbot_plugin_self_evolution_bridge.bridge import (
        PRESET_SAFE_RW,
        PRESET_SANDBOX_SUBAGENT,
        BridgeConfig,
        BridgeError,
        SelfEvolutionBridge,
        build_mcp_server_config,
        parse_node_major,
        validate_bundle_hash,
        validate_lane_id,
    )
    from astrbot_plugin_self_evolution_bridge.main import SelfEvolutionBridgePlugin


class FakeEvent:
    def __init__(self, *, admin: bool) -> None:
        self._admin = admin
        self.result = None

    def is_admin(self) -> bool:
        return self._admin

    def set_result(self, res) -> None:
        self.result = res

    @property
    def text(self) -> str:
        return "" if self.result is None else self.result.get_plain_text()


class FakeToolManager:
    def __init__(self) -> None:
        self.doc: dict = {"mcpServers": {}}
        self.mcp_server_runtime_view: dict = {}
        self.enabled: list[tuple[str, dict]] = []
        self.disabled: list[str] = []

    def load_mcp_config(self) -> dict:
        return self.doc

    def save_mcp_config(self, doc: dict) -> bool:
        self.doc = doc
        return True

    async def enable_mcp_server(self, name: str, config: dict, timeout: float = 30) -> None:
        self.enabled.append((name, config))
        self.mcp_server_runtime_view[name] = SimpleNamespace(
            client=SimpleNamespace(tools=[SimpleNamespace(name="workspace_read")])
        )

    async def disable_mcp_server(self, name: str, timeout: float = 10) -> None:
        self.disabled.append(name)
        self.mcp_server_runtime_view.pop(name, None)


class FakeContext:
    def __init__(self, mgr: FakeToolManager) -> None:
        self._mgr = mgr

    def get_llm_tool_manager(self) -> FakeToolManager:
        return self._mgr


class BridgeUnitTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="wse-plugin-test-"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_parse_node_major(self) -> None:
        self.assertEqual(parse_node_major("v24.19.0"), 24)
        self.assertEqual(parse_node_major("25.1.0"), 25)
        self.assertIsNone(parse_node_major("invalid"))

    def test_config_presets_pass_astrbot_stdio_validator(self) -> None:
        cfg = BridgeConfig.from_mapping(
            {
                "server_name": "self_evolution_sandbox",
                "preset": PRESET_SAFE_RW,
                "workspace_name": "proj_alpha",
                "wse_cli_path": "/opt/cortico-wse/bin/cortico-wse.mjs",
                "bwrap_path": "/usr/local/libexec/custom-bwrap",
                "max_wait_ms": 20000,
            },
            self.tmp,
        )
        safe_entry = build_mcp_server_config(cfg, preset=PRESET_SAFE_RW)
        validate_mcp_stdio_config(safe_entry)
        self.assertEqual(safe_entry["command"], "node")
        self.assertIn("--profile", safe_entry["args"])
        self.assertIn("public", safe_entry["args"])
        self.assertNotIn("--execute", safe_entry["args"])
        self.assertNotIn("--subagent", safe_entry["args"])
        self.assertEqual(safe_entry["env"]["CORTICO_WSE_BWRAP_PATH"], "/usr/local/libexec/custom-bwrap")

        sub_entry = build_mcp_server_config(cfg, preset=PRESET_SANDBOX_SUBAGENT)
        validate_mcp_stdio_config(sub_entry)
        self.assertIn("--subagent", sub_entry["args"])
        self.assertIn("--sandbox-only", sub_entry["args"])
        self.assertNotIn("--execute", sub_entry["args"])

        with patch.dict(os.environ, {"CORTICO_WSE_CLI": ""}):
            npx_cfg = BridgeConfig.from_mapping({"wse_cli_path": ""}, self.tmp)
        npx_entry = build_mcp_server_config(npx_cfg)
        validate_mcp_stdio_config(npx_entry)
        self.assertEqual(npx_entry["command"], "npx")
        package = "cortico-world-super-agent@3.0.0"
        self.assertEqual(npx_entry["args"][:3], ["-y", package, "mcp"])
        self.assertEqual(npx_cfg.cli_argv(["sandbox", "probe"])[1:], ["-y", package, "sandbox", "probe"])

    def test_local_cli_takes_precedence_over_environment_and_npx(self) -> None:
        with patch.dict(os.environ, {"CORTICO_WSE_CLI": "/opt/from-env.mjs"}):
            for override in ("", "/opt/explicit.mjs"):
                cfg = BridgeConfig.from_mapping({"wse_cli_path": override}, self.tmp)
                entry = build_mcp_server_config(cfg)
                expected = override or "/opt/from-env.mjs"
                self.assertEqual(entry["command"], "node")
                self.assertEqual(entry["args"][:2], [expected, "mcp"])
                self.assertEqual(cfg.cli_argv(["sandbox"]), ["node", expected, "sandbox"])

    def test_rejects_overlapping_paths_and_injection_inputs(self) -> None:
        with self.assertRaises(BridgeError):
            BridgeConfig.from_mapping(
                {
                    "workspace_root_override": str(self.tmp / "same"),
                    "data_dir_override": str(self.tmp / "same" / "nested"),
                },
                self.tmp,
            )
        with self.assertRaises(BridgeError):
            BridgeConfig.from_mapping({"bwrap_path": "/usr/bin/bwrap --evil"}, self.tmp)

        for bad_lane in ["", "../etc", "-flag", "lane;rm -rf /", "ab", "lane\nid"]:
            with self.assertRaises(BridgeError):
                validate_lane_id(bad_lane)
        for bad_hash in ["", "deadbeef", "g" * 64, "a" * 63, "a" * 64 + " --force"]:
            with self.assertRaises(BridgeError):
                validate_bundle_hash(bad_hash)

    async def test_subprocess_bridge_mock_and_admin_guard(self) -> None:
        calls: list[list[str]] = []

        async def fake_exec(argv: list[str], env: dict[str, str], timeout: float):
            calls.append(argv)
            if argv[1:] == ["-v"]:
                return 0, "v24.19.0\n", ""
            if "probe" in argv:
                return (
                    0,
                    '{"strongAvailable":true,"recommended":{"engine":"bwrap","tier":"B-Linux","isolation":"namespace"},"engines":{"bwrap":{"available":true,"executable":"/usr/bin/bwrap"}}}',
                    "",
                )
            if "list" in argv:
                return (
                    0,
                    '[{"laneId":"lane_abc123","state":"completed","engine":"bwrap","tier":"B-Linux","isolation":"namespace","changedFileCount":1,"bundleHash":"' + "a" * 64 + '"}]',
                    "",
                )
            if "inspect" in argv:
                return (
                    0,
                    '{"laneId":"lane_abc123","state":"completed","engine":"bwrap","tier":"B-Linux","isolation":"namespace","network":"none","rlimitApplied":true,"rlimitMethod":"prlimit","bundleHash":"' + "a" * 64 + '","bundleValid":true,"files":[{"status":"M","path":"demo.txt"}]}',
                    "",
                )
            if "apply" in argv:
                return (
                    0,
                    '{"laneId":"lane_abc123","method":"git-apply","bundleHash":"' + "a" * 64 + '","filesChanged":["demo.txt"]}',
                    "",
                )
            if "discard" in argv:
                return 0, '{"laneId":"lane_abc123","discarded":true}', ""
            return 1, "", "unexpected"

        mgr = FakeToolManager()
        ctx = FakeContext(mgr)
        plugin = SelfEvolutionBridgePlugin(
            ctx,
            {
                "server_name": "self_evolution_sandbox",
                "wse_cli_path": "/opt/wse/bin/cortico-wse.mjs",
                "workspace_root_override": str(self.tmp / "ws"),
                "data_dir_override": str(self.tmp / "data"),
            },
        )
        plugin.bridge = SelfEvolutionBridge(plugin.bridge_config, exec_fn=fake_exec)

        non_admin = FakeEvent(admin=False)
        for coro in [
            plugin.wse_status(non_admin),
            plugin.wse_lanes(non_admin),
            plugin.wse_inspect(non_admin, "lane_abc123"),
            plugin.wse_approve(non_admin, "lane_abc123", "a" * 64),
            plugin.wse_discard(non_admin, "lane_abc123"),
            plugin.wse_register(non_admin, "safe-rw"),
        ]:
            non_admin.result = None
            await coro
            self.assertIn("仅限 AstrBot 管理员", non_admin.text)
        self.assertEqual(calls, [])

        admin = FakeEvent(admin=True)
        await plugin.wse_status(admin)
        self.assertIn("强沙箱可用: YES", admin.text)

        await plugin.wse_register(admin, "sandbox-subagent")
        self.assertIn("已注册并启动", admin.text)
        self.assertEqual(mgr.enabled[0][0], "self_evolution_sandbox")

        await plugin.wse_lanes(admin)
        self.assertIn("lane_abc123", admin.text)

        await plugin.wse_inspect(admin, "lane_abc123")
        self.assertIn("Rlimit: applied=True method=prlimit", admin.text)
        self.assertIn("demo.txt", admin.text)
        self.assertIn("/wse approve lane_abc123", admin.text)

        await plugin.wse_approve(admin, "lane_abc123", "A" * 64)
        self.assertIn("[已合入]", admin.text)
        apply_argv = [c for c in calls if "apply" in c][0]
        self.assertIn("--approve-hash", apply_argv)
        self.assertIn("a" * 64, apply_argv)
        self.assertIn(str((self.tmp / "ws").resolve()), apply_argv)

        await plugin.wse_discard(admin, "lane_abc123")
        self.assertIn("[已清理]", admin.text)

    async def test_inspect_and_lanes_resilience_against_malformed_json(self) -> None:
        scenarios = [
            ("non_dict_inspect", "[]"),
            ("non_bool_and_malicious_fields", (
                '{"laneId":"lane_abc123","state":"completed\\nFAKE_LINE","engine":"bwrap","tier":"B-Linux",'
                '"isolation":"namespace","network":"none","rlimitApplied":"false",'
                '"rlimitMethod":"' + ("x" * 200) + '\\nBundleHash: evil","bundleHash":"not-a-sha256",'
                '"bundleValid":"yes","files":"not-a-list"}'
            )),
            ("files_with_non_dict_and_missing_rlimit", (
                '{"laneId":"lane_abc123","state":"completed","engine":"bwrap","tier":"B-Linux",'
                '"isolation":"namespace","network":"none","bundleHash":"' + "b" * 64 + '",'
                '"bundleValid":true,"files":[null,"bad",{"status":"M","path":"ok.txt\\n/wse approve evil"}]}'
            )),
        ]
        mgr = FakeToolManager()
        ctx = FakeContext(mgr)
        plugin = SelfEvolutionBridgePlugin(
            ctx,
            {
                "server_name": "self_evolution_sandbox",
                "wse_cli_path": "/opt/wse/bin/cortico-wse.mjs",
                "workspace_root_override": str(self.tmp / "ws"),
                "data_dir_override": str(self.tmp / "data"),
            },
        )
        admin = FakeEvent(admin=True)

        # Scenario 1: non-dict JSON -> safe BridgeError reply
        async def exec_non_dict(argv, env, timeout):
            return 0, "[]", ""

        plugin.bridge = SelfEvolutionBridge(plugin.bridge_config, exec_fn=exec_non_dict)
        await plugin.wse_inspect(admin, "lane_abc123")
        self.assertIn("[失败]", admin.text)

        # Scenario 2: rlimitApplied="false" must NEVER coerce to True, newlines stripped, overly long field truncated, invalid hash suppresses /wse approve
        async def exec_malformed_fields(argv, env, timeout):
            return 0, scenarios[1][1], ""

        plugin.bridge = SelfEvolutionBridge(plugin.bridge_config, exec_fn=exec_malformed_fields)
        admin.result = None
        await plugin.wse_inspect(admin, "lane_abc123")
        self.assertIn("Rlimit: applied=invalid", admin.text)
        self.assertNotIn("applied=True", admin.text)
        self.assertIn("state=completed FAKE_LINE", admin.text)
        self.assertNotIn("completed\nFAKE_LINE", admin.text)
        self.assertNotIn("BundleHash: evil", admin.text)
        self.assertNotIn("审批合入命令:", admin.text)
        self.assertIn("...", admin.text)

        # Scenario 3: files=[null, "bad", {...}] + missing rlimit + newline inside path
        async def exec_bad_files(argv, env, timeout):
            return 0, scenarios[2][1], ""

        plugin.bridge = SelfEvolutionBridge(plugin.bridge_config, exec_fn=exec_bad_files)
        admin.result = None
        await plugin.wse_inspect(admin, "lane_abc123")
        self.assertIn("变更文件 (1):", admin.text)
        self.assertIn("M ok.txt /wse approve evil", admin.text)
        self.assertNotIn("Rlimit:", admin.text)
        self.assertIn(f"审批合入命令: /wse approve lane_abc123 {'b' * 64}", admin.text)

        # Scenario 4: bool max_wait_ms falls back cleanly; CLI option-like paths rejected
        cfg_bool_wait = BridgeConfig.from_mapping({"max_wait_ms": True}, self.tmp)
        self.assertEqual(cfg_bool_wait.max_wait_ms, 25000)
        for bad_cfg in [
            {"node_command": "-e"},
            {"node_command": "node\n--evil"},
            {"wse_cli_path": "--inspect"},
            {"wse_cli_path": "/tmp/a\nb.mjs"},
        ]:
            with self.assertRaises(BridgeError):
                BridgeConfig.from_mapping(bad_cfg, self.tmp)

    def test_metadata_schema_and_gitignore_consistency(self) -> None:
        metadata = (_PLUGIN_ROOT / "metadata.yaml").read_text(encoding="utf-8")
        self.assertIn("name: astrbot_plugin_self_evolution_bridge", metadata)
        self.assertIn("display_name: 超级智能体？(Super Agent?) 安全工作区桥接", metadata)
        self.assertIn("version: 0.1.1", metadata)
        self.assertIn('astrbot_version: ">=4.30.0"', metadata)
        # AstrBot keeps the original help text on the registered handler. The
        # command group decorator itself returns a RegisteringCommandable.
        group = SelfEvolutionBridgePlugin.wse_group
        if hasattr(group, "parent_group"):
            from astrbot.core.star.star_handler import star_handlers_registry

            handlers = star_handlers_registry.get_handlers_by_module_name(SelfEvolutionBridgePlugin.__module__)
            matches = [handler for handler in handlers if handler.handler_name == "wse_group"]
            self.assertEqual(len(matches), 1)
            self.assertIn(group.parent_group, matches[0].event_filters)
            help_text = matches[0].desc
        else:
            help_text = group.__doc__ or ""
        self.assertIn("超级智能体？(Super Agent?)", help_text)

        schema = json.loads((_PLUGIN_ROOT / "_conf_schema.json").read_text(encoding="utf-8"))
        expected_keys = {
            "server_name",
            "preset",
            "workspace_name",
            "workspace_root_override",
            "data_dir_override",
            "node_command",
            "wse_cli_path",
            "sandbox_engine",
            "bwrap_path",
            "max_wait_ms",
        }
        self.assertEqual(set(schema.keys()), expected_keys)
        self.assertEqual(schema["preset"]["default"], PRESET_SAFE_RW)
        self.assertEqual(schema["preset"]["options"], [PRESET_SAFE_RW, PRESET_SANDBOX_SUBAGENT])
        self.assertEqual(schema["sandbox_engine"]["default"], "auto")
        self.assertEqual(schema["max_wait_ms"]["default"], 25000)
        cfg_defaults = BridgeConfig.from_mapping(
            {k: v["default"] for k, v in schema.items()},
            self.tmp,
        )
        self.assertEqual(cfg_defaults.preset, PRESET_SAFE_RW)
        self.assertEqual(cfg_defaults.max_wait_ms, 25000)

        gitignore = (_PLUGIN_ROOT / ".gitignore").read_text(encoding="utf-8")
        for pattern in ("__pycache__/", "*.pyc", "data/", ".pytest_cache/"):
            self.assertIn(pattern, gitignore)

    @unittest.skipUnless(os.environ.get("TEST_WSE_NPX") == "1", "set TEST_WSE_NPX=1 to exercise npx")
    async def test_default_npx_probe_and_mcp_tools(self) -> None:
        with patch.dict(os.environ, {"CORTICO_WSE_CLI": ""}):
            cfg = BridgeConfig.from_mapping({}, self.tmp)
        bridge = SelfEvolutionBridge(cfg)
        bridge.ensure_dirs()
        self.assertIn("engines", await bridge.probe_sandbox())
        self.assertEqual(await bridge.list_lanes(), [])
        entry = build_mcp_server_config(cfg)
        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-03-26", "capabilities": {},
                "clientInfo": {"name": "bridge-test", "version": "1.0.0"},
            }},
            {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        ]
        result = await asyncio.to_thread(
            subprocess.run, [shutil.which(entry["command"]) or entry["command"], *entry["args"]],
            cwd=_PLUGIN_ROOT, env={**os.environ, **entry["env"]}, timeout=30,
            input="".join(json.dumps(req) + "\n" for req in requests),
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        replies = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
        by_id = {msg["id"]: msg["result"] for msg in replies if "id" in msg}
        self.assertEqual(by_id[1]["serverInfo"]["name"], "cortico-world-super-agent")
        tools = {tool["name"] for tool in by_id[2]["tools"]}
        self.assertIn("workspace_read", tools)
        self.assertNotIn("workspace_run", tools)

    async def test_register_replaces_stale_npx_entry_only(self) -> None:
        mgr = FakeToolManager()
        current = "self_evolution_sandbox"
        other = {"command": "node", "args": ["another.mjs"]}
        mgr.doc = {"mcpServers": {
            current: {"command": "npx", "args": ["-y", "cortico-world-self-evolution", "mcp"]},
            "other": other,
        }}
        mgr.mcp_server_runtime_view[current] = SimpleNamespace()
        with patch.dict(os.environ, {"CORTICO_WSE_CLI": ""}):
            plugin = SelfEvolutionBridgePlugin(FakeContext(mgr), {
                "workspace_root_override": str(self.tmp / "ws"),
                "data_dir_override": str(self.tmp / "data"),
            })
        admin = FakeEvent(admin=True)
        await plugin.wse_register(admin, "safe-rw")
        saved = mgr.doc["mcpServers"]
        self.assertEqual(saved["other"], other)
        self.assertEqual(saved[current]["args"][:3], ["-y", "cortico-world-super-agent@3.0.0", "mcp"])
        self.assertEqual(mgr.disabled, [current])
        self.assertEqual(mgr.enabled, [(current, saved[current])])

    async def test_real_cli_smoke_if_available(self) -> None:
        cli = os.environ.get("TEST_WSE_CLI_PATH", "").strip()
        if not cli:
            self.skipTest("TEST_WSE_CLI_PATH not provided")
        self.assertTrue(Path(cli).is_file(), f"Missing CLI: {cli}")
        cfg = BridgeConfig.from_mapping(
            {
                "wse_cli_path": cli,
                "workspace_root_override": str(self.tmp / "ws"),
                "data_dir_override": str(self.tmp / "data"),
            },
            self.tmp,
        )
        bridge = SelfEvolutionBridge(cfg)
        node_info = await bridge.check_node()
        self.assertTrue(node_info["ok"], f"Node >=24 required: {node_info}")
        probe = await bridge.probe_sandbox()
        self.assertIn("engines", probe)
        lanes = await bridge.list_lanes()
        self.assertEqual(lanes, [])


if __name__ == "__main__":
    unittest.main()
