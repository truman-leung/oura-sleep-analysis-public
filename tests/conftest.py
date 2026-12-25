import importlib
import os
from pathlib import Path

import pytest

# Tests run against the fictional example subject, never the real local config.
os.environ["SUBJECT_CONFIG"] = str(Path(__file__).resolve().parent.parent / "subject.example.json")


@pytest.fixture(autouse=True)
def isolated_root(tmp_path, monkeypatch):
    """Point every module at a throwaway project root."""
    monkeypatch.setenv("OURA_MCP_ROOT", str(tmp_path))
    monkeypatch.setenv("AGENT_BOARD_DIR", str(tmp_path / "agent_board"))  # never write the real board
    import oura_mcp.config as config
    importlib.reload(config)
    for name in ("oura_mcp.cache", "oura_mcp.auth", "oura_mcp.client", "oura_mcp.server"):
        mod = __import__("sys").modules.get(name)
        if mod is not None:
            importlib.reload(mod)
    return tmp_path
