#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import signal
import subprocess
import time
from datetime import datetime
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def sh(command: list[str], cwd: Path | None = None, timeout: float = 15.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=str(cwd or PROJECT_ROOT),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=timeout,
        check=False,
    )


def ps_matches(needle: str) -> list[int]:
    result = sh(["ps", "-eo", "pid,args"])
    pids: list[int] = []
    current = os.getpid()
    for line in result.stdout.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        first, _, args = stripped.partition(" ")
        try:
            pid = int(first)
        except ValueError:
            continue
        if pid != current and needle in args and "link_watchdog.py" not in args:
            pids.append(pid)
    return pids


def restart_endpoint(config: str, log_path: Path) -> None:
    for pid in ps_matches("apps/fabric_bridge/endpoint_ingress.py"):
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    time.sleep(1)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    command = (
        f"cd {PROJECT_ROOT} && "
        f"setsid -f python3 -u apps/fabric_bridge/endpoint_ingress.py --config {config} "
        f"> {log_path} 2>&1 < /dev/null"
    )
    sh(["bash", "-lc", command], timeout=5)


def restart_windows_relay(listen_host: str, listen_port: int, target_host: str, target_port: int) -> None:
    windows_python = os.getenv("UAGENTOS_WINDOWS_PYTHON", "python.exe")
    relay_script = os.getenv("UAGENTOS_WINDOWS_RELAY", "uagentos_tcp_relay.py")
    ps = (
        "$items = Get-CimInstance Win32_Process | "
        "Where-Object { $_.CommandLine -like '*uagentos_tcp_relay.py*' -and $_.ProcessId -ne $PID }; "
        "$items | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }; "
        f"Start-Process -WindowStyle Hidden -FilePath '{windows_python}' "
        f"-ArgumentList '{relay_script} --listen-host {listen_host} "
        f"--listen-port {listen_port} --target-host {target_host} --target-port {target_port}'"
    )
    sh(["powershell.exe", "-NoProfile", "-Command", ps], timeout=15)


def listen_host_available(listen_host: str) -> bool:
    if listen_host in {"0.0.0.0", "127.0.0.1", "localhost"}:
        return True
    ps = f"if (Get-NetIPAddress -IPAddress '{listen_host}' -ErrorAction SilentlyContinue) {{ exit 0 }} else {{ exit 2 }}"
    return sh(["powershell.exe", "-NoProfile", "-Command", ps], timeout=8).returncode == 0


def link_age_seconds(path: Path) -> float:
    if not path.exists():
        return 1_000_000.0
    last_message: datetime | None = None
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-200:]
    except OSError:
        return 1_000_000.0
    for line in reversed(lines):
        if "message type=" not in line:
            continue
        if not line.startswith("[") or "]" not in line:
            continue
        stamp = line[1:line.index("]")]
        try:
            last_message = datetime.fromisoformat(stamp)
            break
        except ValueError:
            continue
    if last_message is None:
        return 1_000_000.0
    return max(0.0, time.time() - last_message.timestamp())


def main() -> int:
    parser = argparse.ArgumentParser(description="Keep the Camera provider -> Windows relay -> UAgentOS link fresh.")
    parser.add_argument("--endpoint-config", default="config/device_fabric/camera_tcp_endpoint.example.yaml")
    parser.add_argument("--endpoint-log", default="data/device_fabric/logs/camera_endpoint_ingress.log")
    parser.add_argument("--stale-seconds", type=float, default=75.0)
    parser.add_argument("--check-seconds", type=float, default=20.0)
    parser.add_argument("--listen-host", default="127.0.0.1")
    parser.add_argument("--listen-port", type=int, default=3334)
    parser.add_argument("--target-host", default="127.0.0.1")
    parser.add_argument("--target-port", type=int, default=3333)
    parser.add_argument("--restart-relay-after", type=int, default=2)
    parser.add_argument("--pause-when-listen-host-missing", action=argparse.BooleanOptionalAction, default=True)
    args = parser.parse_args()

    log_path = PROJECT_ROOT / args.endpoint_log
    stale_count = 0
    print(
        f"link watchdog active: log={log_path} stale>{args.stale_seconds}s "
        f"relay={args.listen_host}:{args.listen_port}->{args.target_host}:{args.target_port}",
        flush=True,
    )
    while True:
        if args.pause_when_listen_host_missing and not listen_host_available(args.listen_host):
            print(f"[watchdog] listen host {args.listen_host} is not on this PC; waiting for network to return", flush=True)
            time.sleep(args.check_seconds)
            stale_count = 0
            continue
        age = link_age_seconds(log_path)
        if age > args.stale_seconds:
            stale_count += 1
            print(f"[watchdog] stale link age={age:.1f}s count={stale_count}; restarting endpoint", flush=True)
            restart_endpoint(args.endpoint_config, log_path)
            if stale_count >= args.restart_relay_after:
                print("[watchdog] endpoint restart did not recover; restarting Windows relay", flush=True)
                restart_windows_relay(args.listen_host, args.listen_port, args.target_host, args.target_port)
                stale_count = 0
        else:
            if stale_count:
                print(f"[watchdog] link recovered age={age:.1f}s", flush=True)
            stale_count = 0
        time.sleep(args.check_seconds)


if __name__ == "__main__":
    raise SystemExit(main())
