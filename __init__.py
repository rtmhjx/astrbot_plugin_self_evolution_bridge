"""AstrBot thin bridge plugin for cortico-world-self-evolution (public profile)."""

__version__ = "0.1.0"

from .bridge import (
    BridgeConfig,
    BridgeError,
    SelfEvolutionBridge,
    build_mcp_server_config,
    parse_node_major,
    validate_bundle_hash,
    validate_lane_id,
    validate_server_name,
)

__all__ = [
    "BridgeConfig",
    "BridgeError",
    "SelfEvolutionBridge",
    "__version__",
    "build_mcp_server_config",
    "parse_node_major",
    "validate_bundle_hash",
    "validate_lane_id",
    "validate_server_name",
]
