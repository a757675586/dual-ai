"""Zero-overhead Antigravity lifecycle hook runner bundled with Dual AI Swarm plugin."""
from __future__ import annotations

import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True

_REPO_SRC = Path(__file__).resolve().parents[3] / "src"
if _REPO_SRC.is_dir() and str(_REPO_SRC) not in sys.path:
    sys.path.insert(0, str(_REPO_SRC))


def _main() -> None:
    try:
        from dual_ai.hooks import run_hook_cli

        raise SystemExit(run_hook_cli(host="antigravity"))
    except SystemExit:
        raise
    except Exception:
        # Strict fail-open protojson response so broken env never blocks normal Antigravity chats
        sys.stdout.write(json.dumps({}) + "\n")
        sys.stdout.flush()
        raise SystemExit(0)


if __name__ == "__main__":
    _main()
