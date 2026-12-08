"""Unit and CLI smoke tests for astrbot_plugin_self_evolution_bridge."""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from astrbot.core.agent.mcp_client import validate_mcp_stdio_config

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

        npx_cfg = BridgeConfig.from_mapping({"wse_cli_path": ""}, self.tmp)
        npx_entry = build_mcp_server_config(npx_cfg)
        validate_mcp_stdio_config(npx_entry)
        self.assertEqual(npx_entry["command"], "npx")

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

    async def test_real_cli_smoke_if_available(self) -> None:
        cli = os.environ.get("TEST_WSE_CLI_PATH", "").strip()
        if not cli or not Path(cli).is_file():
            self.skipTest("TEST_WSE_CLI_PATH not provided")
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
