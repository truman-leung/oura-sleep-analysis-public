"""Paths and private-file I/O for the Oura MCP server."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

ROOT = Path(os.environ.get("OURA_MCP_ROOT") or Path(__file__).resolve().parent.parent)
SECRETS_DIR = ROOT / ".oura"
CACHE_DIR = ROOT / ".oura_cache"
USER_AGENT = "oura-mcp-local/0.1"


def _ensure_secrets_dir() -> None:
    SECRETS_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(SECRETS_DIR, 0o700)


def load_json(name: str) -> dict | None:
    path = SECRETS_DIR / name
    if not path.exists():
        return None
    return json.loads(path.read_text())


def save_json(name: str, data: dict) -> None:
    """Atomically write a private (0600) JSON file into SECRETS_DIR."""
    _ensure_secrets_dir()
    fd, tmp = tempfile.mkstemp(dir=SECRETS_DIR, prefix=f".{name}.", suffix=".tmp")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as fh:
            json.dump(data, fh, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, SECRETS_DIR / name)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
