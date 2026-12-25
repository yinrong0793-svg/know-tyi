"""Stdlib-only launcher for KnowTyi workspace hooks; safe and instant no-op for know-dev."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


def main() -> None:
    event_name = sys.argv[1] if len(sys.argv) > 1 else ""
    raw_input = sys.stdin.read()
    repo_root = Path(__file__).resolve().parent.parent

    # Locate workspace virtualenv python cleanly on both Windows and POSIX.
    candidates = [
        repo_root / ".venv" / "Scripts" / "python.exe",
        repo_root / ".venv" / "bin" / "python",
    ]
    py_exe = next((p for p in candidates if p.exists()), None)
    if py_exe is None:
        sys.stdout.write("{}")
        return

    try:
        proc = subprocess.run(
            [str(py_exe), "-m", "know_tyi.integrations.antigravity.hooks", event_name],
            input=raw_input,
            capture_output=True,
            text=True,
            timeout=10,
            cwd=str(repo_root),
        )
        out = proc.stdout.strip()
        if proc.returncode == 0 and out:
            json.loads(out)  # validate protojson shape before emitting
            sys.stdout.write(out)
        else:
            sys.stdout.write("{}")
    except Exception:
        sys.stdout.write("{}")


if __name__ == "__main__":
    main()
