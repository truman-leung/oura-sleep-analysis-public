"""`oura-mcp` command: auth | status | serve (default)."""
from __future__ import annotations

import json
import sys


def main(argv: list[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    cmd = args[0] if args else "serve"
    if cmd == "auth":
        from .auth import run_login_flow
        run_login_flow()
    elif cmd == "status":
        from .auth import status
        print(json.dumps(status(), indent=2))
    elif cmd == "serve":
        from .server import mcp
        mcp.run()
    else:
        raise SystemExit("usage: oura-mcp [auth|status|serve]")


if __name__ == "__main__":
    main()
