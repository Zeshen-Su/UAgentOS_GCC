from __future__ import annotations

import json
import subprocess


def run_text(command: list[str], timeout: int = 20) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        message = stderr.strip() or f"timeout after {timeout}s"
        return 124, stdout.strip(), message
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def run_json(command: list[str], timeout: int = 20):
    code, stdout, stderr = run_text(command, timeout=timeout)
    if code != 0 or not stdout:
        return None, stderr or stdout
    try:
        return json.loads(stdout), ""
    except Exception as exc:
        return None, f"{exc}: {stdout[:1000]}"
