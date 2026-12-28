"""Run directly with AstrBot installed and the pinned npm CLI in this checkout.

Uses an isolated AstrBot root and the real MCP manager. No bot account or
remote provider is needed. Run from the plugin root with
`python tests/verify_astrbot.py` after installing astrbot==4.30.5 and
`npm install --ignore-scripts --no-save --no-package-lock cortico-world-super-agent@3.0.0`.
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace


class AdminEvent:
    text = ""

    def is_admin(self) -> bool:
        return True

    def set_result(self, result) -> None:
        self.text = result.get_plain_text()


async def verify(root: Path) -> None:
    # Import only after ASTRBOT_ROOT is set. AstrBot resolves paths at import.
    from astrbot.api import AstrBotConfig
    from astrbot.core.provider.func_tool_manager import FunctionToolManager
    from test_bridge import SelfEvolutionBridgePlugin

    data = root / "data"
    data.mkdir(exist_ok=True)
    schema_file = Path(__file__).resolve().parents[1] / "_conf_schema.json"
    config = AstrBotConfig(
        str(data / "bridge.json"), schema=json.loads(schema_file.read_text(encoding="utf-8"))
    )
    manager = FunctionToolManager()
    assert Path(manager.mcp_config_path).resolve().is_relative_to(root)
    context = SimpleNamespace(get_llm_tool_manager=lambda: manager)
    plugin = SelfEvolutionBridgePlugin(context, config)
    name = plugin.bridge_config.server_name
    assert plugin.data_dir.resolve().is_relative_to(root)
    assert not plugin.bridge_config.wse_cli_path
    event = AdminEvent()
    try:
        await plugin.initialize()
        await plugin.wse_register(event)
        assert name in manager.mcp_server_runtime_view, event.text
        server = manager.load_mcp_config()["mcpServers"][name]
        assert server["command"] == "npx"
        assert server["args"][:2] == ["-y", "cortico-world-super-agent@3.0.0"]
        client = manager.mcp_server_runtime_view[name].client
        assert sorted(tool.name for tool in client.tools) == [
            "workspace_edit", "workspace_read", "workspace_write"
        ]
        await plugin.wse_status(event)
        assert "cortico-world-super-agent@3.0.0" in event.text, event.text
        assert "3 工具" in event.text, event.text
    finally:
        try:
            if name in manager.mcp_server_runtime_view:
                await manager.disable_mcp_server(name, timeout=15)
        finally:
            await plugin.terminate()
    assert name not in manager.mcp_server_runtime_view
    print("AstrBot MCP registration, tool discovery, status and shutdown passed")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="astrbot-bridge-") as temp:
        sandbox = Path(temp).resolve()
        os.environ["ASTRBOT_ROOT"] = str(sandbox)
        os.environ["npm_config_offline"] = "true"
        os.environ.pop("CORTICO_WSE_CLI", None)
        os.environ.pop("CORTICO_WSE_BWRAP_PATH", None)
        asyncio.run(verify(sandbox))
