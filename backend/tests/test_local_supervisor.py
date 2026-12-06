"""Integration tests for scripts/local_supervisor.py (Issue #13)."""

from __future__ import annotations

import http.client
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from local_supervisor import (  # noqa: E402
    LocalSupervisor,
    LoopbackBindError,
    ServiceSpec,
    ServiceStartupError,
    SupervisorError,
    build_default_stack_specs,
    default_data_dir,
    validate_loopback_host,
)

SUPERVISOR_SCRIPT = SCRIPTS_DIR / "local_supervisor.py"


def _free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        address = sock.getsockname()
        return int(address[1])


def _assert_pid_dead(pid: int) -> None:
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def _http_service_command(
    port: int, *, pid_file: Path | None = None, payload: str = '{"status":"ok"}'
) -> list[str]:
    pid_write = (
        f"from pathlib import Path; Path({str(pid_file)!r}).write_text(str(os.getpid()))\n"
        if pid_file is not None
        else ""
    )
    code = (
        "import http.server, os, signal, sys\n"
        f"{pid_write}"
        "class H(http.server.BaseHTTPRequestHandler):\n"
        "    def do_GET(self):\n"
        "        body = " + repr(payload.encode("utf-8")) + "\n"
        "        if self.path == '/health':\n"
        "            self.send_response(200)\n"
        "            self.send_header('Content-Type', 'application/json')\n"
        "            self.send_header('Content-Length', str(len(body)))\n"
        "            self.end_headers()\n"
        "            self.wfile.write(body)\n"
        "        else:\n"
        "            self.send_response(404)\n"
        "            self.end_headers()\n"
        "    def log_message(self, fmt, *args):\n"
        "        sys.stdout.write((fmt % args) + '\\n')\n"
        "        sys.stdout.flush()\n"
        f"srv = http.server.ThreadingHTTPServer(('127.0.0.1', {port}), H)\n"
        "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\n"
        "srv.serve_forever()\n"
    )
    return [sys.executable, "-c", code]


def _tcp_service_command(port: int, *, ignore_sigterm: bool = False) -> list[str]:
    sig_line = (
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        if ignore_sigterm
        else "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\n"
    )
    code = (
        "import signal, socket, sys, time\n"
        f"{sig_line}"
        "s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
        "s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)\n"
        f"s.bind(('127.0.0.1', {port}))\n"
        "s.listen(8)\n"
        "s.settimeout(0.2)\n"
        "print('tcp ready', flush=True)\n"
        "while True:\n"
        "    try:\n"
        "        conn, _ = s.accept()\n"
        "        conn.sendall(b'pong\\n')\n"
        "        conn.close()\n"
        "    except TimeoutError:\n"
        "        pass\n"
    )
    return [sys.executable, "-c", code]


def test_real_start_status_metrics_and_stop_lifecycle(tmp_path: Path) -> None:
    """Start 2 real loopback services, verify HTTP/TCP + metrics, then stop cleanly."""
    data_dir = tmp_path / "clean-account-data"
    http_port = _free_loopback_port()
    tcp_port = _free_loopback_port()

    specs = [
        ServiceSpec(
            name="api-mock",
            command=_http_service_command(http_port),
            host="127.0.0.1",
            port=http_port,
            readiness_kind="http",
            readiness_path="/health",
            startup_timeout_s=10.0,
        ),
        ServiceSpec(
            name="store-mock",
            command=_tcp_service_command(tcp_port),
            host="127.0.0.1",
            port=tcp_port,
            readiness_kind="tcp",
            startup_timeout_s=10.0,
        ),
    ]
    supervisor = LocalSupervisor(specs=specs, data_dir=data_dir)
    started_pids: list[int] = []

    try:
        result = supervisor.start_all()
        started_pids = [svc.pid for svc in result.services]
        assert len(started_pids) == 2

        # Verify real HTTP endpoint responds on 127.0.0.1
        conn = http.client.HTTPConnection("127.0.0.1", http_port, timeout=2.0)
        try:
            conn.request("GET", "/health")
            resp = conn.getresponse()
            body = json.loads(resp.read().decode("utf-8"))
            assert resp.status == 200
            assert body == {"status": "ok"}
        finally:
            conn.close()

        # Verify real TCP service responds on 127.0.0.1
        with socket.create_connection(("127.0.0.1", tcp_port), timeout=2.0) as sock:
            assert sock.recv(16) == b"pong\n"

        # Verify live status
        status = supervisor.status()
        assert status.running is True
        assert len(status.services) == 2
        assert all(svc.alive and svc.ready for svc in status.services)

        # Verify install-metrics.json records startup time and disk usage
        metrics_path = data_dir / "install-metrics.json"
        assert metrics_path.exists()
        metrics: dict[str, Any] = json.loads(metrics_path.read_text(encoding="utf-8"))
        assert metrics["total_startup_ms"] > 0
        assert metrics["per_service_startup_ms"]["api-mock"] > 0
        assert metrics["per_service_startup_ms"]["store-mock"] > 0
        assert metrics["disk_bytes"] > 0
        assert metrics["file_count"] >= 1
        assert metrics["disk_free_bytes"] > 0
        assert metrics["recorded_at"]
        assert metrics["platform"]

        # Stop all services and verify zero survivors
        receipt = supervisor.stop_all(grace_timeout_s=3.0)
        assert set(receipt.stopped) == {"api-mock", "store-mock"}
        assert receipt.force_killed == []
        assert receipt.remaining_alive == []
        assert receipt.state_removed is True
        assert not (data_dir / "supervisor-state.json").exists()
        for pid in started_pids:
            _assert_pid_dead(pid)

        # Idempotent second stop
        second_receipt = supervisor.stop_all()
        assert second_receipt.stopped == []
        assert second_receipt.remaining_alive == []
        assert second_receipt.state_removed is False
    finally:
        supervisor.stop_all(grace_timeout_s=1.0)


def test_cli_up_status_stop_in_clean_account_env(tmp_path: Path) -> None:
    """Exercise the one-command CLI `up` -> `status` -> `stop` across processes."""
    clean_home = tmp_path / "clean_home"
    clean_xdg = tmp_path / "clean_xdg"
    clean_home.mkdir()
    clean_xdg.mkdir()

    http_port = _free_loopback_port()
    tcp_port = _free_loopback_port()
    config_path = tmp_path / "stack.json"
    config_payload = {
        "services": [
            ServiceSpec(
                name="cli-http",
                command=_http_service_command(http_port),
                host="127.0.0.1",
                port=http_port,
                readiness_kind="http",
                readiness_path="/health",
                startup_timeout_s=10.0,
            ).to_dict(),
            ServiceSpec(
                name="cli-tcp",
                command=_tcp_service_command(tcp_port),
                host="127.0.0.1",
                port=tcp_port,
                readiness_kind="tcp",
                startup_timeout_s=10.0,
            ).to_dict(),
        ]
    }
    config_path.write_text(json.dumps(config_payload), encoding="utf-8")

    env = os.environ.copy()
    env["HOME"] = str(clean_home)
    env["XDG_DATA_HOME"] = str(clean_xdg)
    expected_data_dir = clean_xdg / "ezcross-ems"

    try:
        up_proc = subprocess.run(
            [
                sys.executable,
                str(SUPERVISOR_SCRIPT),
                "up",
                "--config",
                str(config_path),
                "--json",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=20,
        )
        assert up_proc.returncode == 0, up_proc.stderr
        up_data = json.loads(up_proc.stdout)
        pids = [int(svc["pid"]) for svc in up_data["services"]]
        assert len(pids) == 2
        assert (expected_data_dir / "install-metrics.json").exists()
        assert up_data["metrics"]["total_startup_ms"] > 0
        assert up_data["metrics"]["disk_bytes"] > 0

        status_proc = subprocess.run(
            [sys.executable, str(SUPERVISOR_SCRIPT), "status", "--json"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        assert status_proc.returncode == 0, status_proc.stderr
        status_data = json.loads(status_proc.stdout)
        assert status_data["running"] is True
        assert all(s["alive"] and s["ready"] for s in status_data["services"])

        stop_proc = subprocess.run(
            [sys.executable, str(SUPERVISOR_SCRIPT), "stop", "--json"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
        assert stop_proc.returncode == 0, stop_proc.stderr
        stop_data = json.loads(stop_proc.stdout)
        assert stop_data["remaining_alive"] == []
        assert stop_data["state_removed"] is True
        for pid in pids:
            _assert_pid_dead(pid)
    finally:
        subprocess.run(
            [
                sys.executable,
                str(SUPERVISOR_SCRIPT),
                "stop",
                "--grace-timeout",
                "1",
            ],
            env=env,
            capture_output=True,
            check=False,
            timeout=10,
        )


def test_cli_foreground_sigterm_stops_all_children(tmp_path: Path) -> None:
    """Running `up --foreground` stops every child service cleanly on SIGTERM."""
    data_dir = tmp_path / "fg-data"
    http_port = _free_loopback_port()
    config_path = tmp_path / "fg-stack.json"
    config_path.write_text(
        json.dumps(
            [
                ServiceSpec(
                    name="fg-http",
                    command=_http_service_command(http_port),
                    host="127.0.0.1",
                    port=http_port,
                    readiness_kind="http",
                    readiness_path="/health",
                    startup_timeout_s=10.0,
                ).to_dict()
            ]
        ),
        encoding="utf-8",
    )

    proc = subprocess.Popen(
        [
            sys.executable,
            str(SUPERVISOR_SCRIPT),
            "up",
            "--foreground",
            "--data-dir",
            str(data_dir),
            "--config",
            str(config_path),
            "--json",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    child_pid: int | None = None
    try:
        state_file = data_dir / "supervisor-state.json"
        metrics_file = data_dir / "install-metrics.json"
        deadline = time.monotonic() + 10.0
        while (
            not state_file.exists() or not metrics_file.exists()
        ) and time.monotonic() < deadline:
            assert proc.poll() is None
            time.sleep(0.05)
        assert state_file.exists()
        assert metrics_file.exists()
        # Allow main() to reach the foreground wait loop after writing metrics.
        time.sleep(0.1)
        state = json.loads(state_file.read_text(encoding="utf-8"))
        child_pid = int(state["services"][0]["pid"])

        proc.send_signal(signal.SIGTERM)
        out, err = proc.communicate(timeout=10)
        assert proc.returncode == 0, f"stdout={out!r} stderr={err!r}"
        assert not state_file.exists()
        _assert_pid_dead(child_pid)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        if child_pid is not None:
            try:
                os.kill(child_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_stubborn_process_sigkill_escalation(tmp_path: Path) -> None:
    """A child that ignores SIGTERM is escalated to SIGKILL with zero survivors."""
    data_dir = tmp_path / "stubborn-data"
    tcp_port = _free_loopback_port()
    spec = ServiceSpec(
        name="stubborn-tcp",
        command=_tcp_service_command(tcp_port, ignore_sigterm=True),
        host="127.0.0.1",
        port=tcp_port,
        readiness_kind="tcp",
        startup_timeout_s=10.0,
    )
    supervisor = LocalSupervisor(specs=[spec], data_dir=data_dir)
    try:
        result = supervisor.start_all()
        pid = result.services[0].pid
        receipt = supervisor.stop_all(grace_timeout_s=0.3)
        assert receipt.force_killed == ["stubborn-tcp"]
        assert receipt.remaining_alive == []
        assert receipt.state_removed is True
        _assert_pid_dead(pid)
    finally:
        supervisor.stop_all(grace_timeout_s=0.2)


def test_startup_rollback_stops_healthy_service_on_early_exit(tmp_path: Path) -> None:
    """If service #2 exits early during startup, service #1 is rolled back cleanly."""
    data_dir = tmp_path / "rollback-exit"
    healthy_port = _free_loopback_port()
    failing_port = _free_loopback_port()
    pid_file = tmp_path / "healthy.pid"

    specs = [
        ServiceSpec(
            name="healthy-first",
            command=_http_service_command(healthy_port, pid_file=pid_file),
            host="127.0.0.1",
            port=healthy_port,
            readiness_kind="http",
            readiness_path="/health",
            startup_timeout_s=10.0,
        ),
        ServiceSpec(
            name="broken-second",
            command=[sys.executable, "-c", "import sys; print('boom'); sys.exit(42)"],
            host="127.0.0.1",
            port=failing_port,
            readiness_kind="tcp",
            startup_timeout_s=5.0,
        ),
    ]
    supervisor = LocalSupervisor(specs=specs, data_dir=data_dir)

    with pytest.raises(ServiceStartupError, match="broken-second"):
        supervisor.start_all()

    assert pid_file.exists()
    healthy_pid = int(pid_file.read_text(encoding="utf-8").strip())
    _assert_pid_dead(healthy_pid)
    assert not (data_dir / "supervisor-state.json").exists()


def test_startup_rollback_stops_healthy_service_on_timeout(tmp_path: Path) -> None:
    """If service #2 times out on readiness, both services are stopped cleanly."""
    data_dir = tmp_path / "rollback-timeout"
    healthy_port = _free_loopback_port()
    unready_port = _free_loopback_port()
    healthy_pid_file = tmp_path / "healthy_timeout.pid"
    unready_pid_file = tmp_path / "unready_timeout.pid"

    unready_cmd = [
        sys.executable,
        "-c",
        (
            "import os, time; from pathlib import Path; "
            f"Path({str(unready_pid_file)!r}).write_text(str(os.getpid())); "
            "time.sleep(30)"
        ),
    ]

    specs = [
        ServiceSpec(
            name="healthy-first",
            command=_http_service_command(healthy_port, pid_file=healthy_pid_file),
            host="127.0.0.1",
            port=healthy_port,
            readiness_kind="http",
            readiness_path="/health",
            startup_timeout_s=10.0,
        ),
        ServiceSpec(
            name="hung-second",
            command=unready_cmd,
            host="127.0.0.1",
            port=unready_port,
            readiness_kind="tcp",
            startup_timeout_s=0.4,
        ),
    ]
    supervisor = LocalSupervisor(specs=specs, data_dir=data_dir)

    with pytest.raises(ServiceStartupError, match="hung-second"):
        supervisor.start_all()

    healthy_pid = int(healthy_pid_file.read_text(encoding="utf-8").strip())
    unready_pid = int(unready_pid_file.read_text(encoding="utf-8").strip())
    _assert_pid_dead(healthy_pid)
    _assert_pid_dead(unready_pid)
    assert not (data_dir / "supervisor-state.json").exists()


@pytest.mark.parametrize(
    "bad_host",
    ["0.0.0.0", "::", "*", "192.168.1.50", "10.0.0.1", "example.com", ""],
)
def test_security_rejects_non_loopback_hosts(bad_host: str, tmp_path: Path) -> None:
    """Non-loopback hosts are strictly rejected before any process can spawn."""
    marker = tmp_path / "must-not-exist.txt"
    cmd = [
        sys.executable,
        "-c",
        f"from pathlib import Path; Path({str(marker)!r}).write_text('ran')",
    ]

    with pytest.raises(LoopbackBindError):
        validate_loopback_host(bad_host)

    with pytest.raises(LoopbackBindError):
        ServiceSpec(
            name="bad-svc",
            command=cmd,
            host=bad_host,
            port=8000,
            readiness_kind="tcp",
        )

    # Even if a ServiceSpec is mutated after construction, start_all() fails closed
    # before spawning any earlier valid service in the stack.
    valid_spec = ServiceSpec(
        name="first-svc",
        command=cmd,
        host="127.0.0.1",
        port=_free_loopback_port(),
        readiness_kind="process",
    )
    mutated_spec = ServiceSpec(
        name="second-svc",
        command=cmd,
        host="127.0.0.1",
        port=_free_loopback_port(),
        readiness_kind="tcp",
    )
    mutated_spec.host = bad_host

    supervisor = LocalSupervisor(
        specs=[valid_spec, mutated_spec], data_dir=tmp_path / "sec-data"
    )
    with pytest.raises(LoopbackBindError):
        supervisor.start_all()

    assert not marker.exists()


def test_security_rejects_non_loopback_command_flags_and_env() -> None:
    """Command bind flags and bind env vars (case-insensitive) must be loopback-only."""
    bad_commands = [
        ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"],
        ["postgres", "-D", "/tmp/pg", "-h", "0.0.0.0", "-p", "5432"],
        ["postgres", "-D", "/tmp/pg", "-h0.0.0.0", "-p", "5432"],
        ["gunicorn", "-b0.0.0.0:8000", "app.main:app"],
        ["next", "start", "-H0.0.0.0", "-p", "3000"],
        ["redis-server", "--bind", "127.0.0.1", "0.0.0.0", "--port", "6379"],
    ]
    for bad_cmd in bad_commands:
        with pytest.raises(LoopbackBindError):
            ServiceSpec(
                name="bad-flag",
                command=bad_cmd,
                host="127.0.0.1",
                port=8000,
                readiness_kind="tcp",
            )

    # Multi-token loopback bind list is accepted.
    good_redis = ServiceSpec(
        name="good-redis",
        command=["redis-server", "--bind", "127.0.0.1", "::1", "--port", "6379"],
        host="127.0.0.1",
        port=6379,
        readiness_kind="tcp",
    )
    assert good_redis.host == "127.0.0.1"

    bad_envs = [
        {"HOST": "0.0.0.0"},
        {"host": "0.0.0.0"},
        {"BIND": "0.0.0.0:8000"},
        {"EZC_HOSTNAME": "0.0.0.0"},
        {"UVICORN_HOST": "192.168.1.10"},
        {"LISTEN_ADDR": "*:8000"},
    ]
    for bad_env in bad_envs:
        with pytest.raises(LoopbackBindError):
            ServiceSpec(
                name="bad-env",
                command=["bun", "run", "start"],
                host="127.0.0.1",
                port=8787,
                readiness_kind="http",
                env=bad_env,
            )


def test_parent_ambient_bind_env_vars_do_not_leak_to_children(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ambient non-loopback bind env vars in parent shell are scrubbed before spawn."""
    monkeypatch.setenv("HOST", "0.0.0.0")
    monkeypatch.setenv("host", "0.0.0.0")
    monkeypatch.setenv("BIND", "0.0.0.0:9000")
    monkeypatch.setenv("EZC_HOSTNAME", "0.0.0.0")
    monkeypatch.setenv("UVICORN_HOST", "0.0.0.0")

    env_dump = tmp_path / "child-env.json"
    port = _free_loopback_port()
    code = (
        "import json, os, signal, socket, sys\n"
        "from pathlib import Path\n"
        "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\n"
        f"Path({str(env_dump)!r}).write_text(json.dumps(dict(os.environ)))\n"
        "s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
        "s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)\n"
        f"s.bind(('127.0.0.1', {port}))\n"
        "s.listen(4)\n"
        "s.settimeout(0.2)\n"
        "while True:\n"
        "    try:\n"
        "        c, _ = s.accept()\n"
        "        c.close()\n"
        "    except TimeoutError:\n"
        "        pass\n"
    )
    spec = ServiceSpec(
        name="env-check",
        command=[sys.executable, "-c", code],
        host="127.0.0.1",
        port=port,
        readiness_kind="tcp",
        env={"EZC_HOSTNAME": "127.0.0.1"},
        startup_timeout_s=10.0,
    )
    supervisor = LocalSupervisor(specs=[spec], data_dir=tmp_path / "env-scrub-data")
    try:
        supervisor.start_all()
        captured: dict[str, str] = json.loads(env_dump.read_text(encoding="utf-8"))
        assert "HOST" not in captured
        assert "host" not in captured
        assert "BIND" not in captured
        assert "UVICORN_HOST" not in captured
        assert captured.get("EZC_HOSTNAME") == "127.0.0.1"
    finally:
        supervisor.stop_all(grace_timeout_s=1.0)


def test_grandchild_ignoring_sigterm_is_force_killed_when_leader_exits(
    tmp_path: Path,
) -> None:
    """When leader exits on SIGTERM but grandchild ignores SIGTERM, PGID gets SIGKILL."""
    data_dir = tmp_path / "grandchild-data"
    tcp_port = _free_loopback_port()
    grandchild_pid_file = tmp_path / "grandchild.pid"

    grandchild_code = (
        "import os, signal, time\n"
        "from pathlib import Path\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        f"Path({str(grandchild_pid_file)!r}).write_text(str(os.getpid()))\n"
        "while True:\n"
        "    time.sleep(0.5)\n"
    )
    leader_code = (
        "import signal, socket, subprocess, sys, time\n"
        f"gc = subprocess.Popen([sys.executable, '-c', {grandchild_code!r}])\n"
        "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\n"
        "s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
        "s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)\n"
        f"s.bind(('127.0.0.1', {tcp_port}))\n"
        "s.listen(4)\n"
        "s.settimeout(0.2)\n"
        "while True:\n"
        "    try:\n"
        "        c, _ = s.accept()\n"
        "        c.close()\n"
        "    except TimeoutError:\n"
        "        pass\n"
    )
    spec = ServiceSpec(
        name="leader-with-stubborn-gc",
        command=[sys.executable, "-c", leader_code],
        host="127.0.0.1",
        port=tcp_port,
        readiness_kind="tcp",
        startup_timeout_s=10.0,
    )
    supervisor = LocalSupervisor(specs=[spec], data_dir=data_dir)
    grandchild_pid: int | None = None
    try:
        result = supervisor.start_all()
        leader_pid = result.services[0].pid

        deadline = time.monotonic() + 5.0
        while not grandchild_pid_file.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert grandchild_pid_file.exists()
        grandchild_pid = int(grandchild_pid_file.read_text(encoding="utf-8").strip())

        receipt = supervisor.stop_all(grace_timeout_s=0.3)
        assert receipt.force_killed == ["leader-with-stubborn-gc"]
        assert receipt.remaining_alive == []
        assert receipt.state_removed is True
        _assert_pid_dead(leader_pid)
        _assert_pid_dead(grandchild_pid)
    finally:
        supervisor.stop_all(grace_timeout_s=0.2)
        if grandchild_pid is not None:
            try:
                os.kill(grandchild_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_stop_all_safely_handles_recycled_or_foreign_pids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """State files with PID 1, self PGID, or PermissionError PIDs never crash stop_all."""
    data_dir = tmp_path / "recycled-state"
    data_dir.mkdir(parents=True)
    state_file = data_dir / "supervisor-state.json"
    state_file.write_text(
        json.dumps(
            {
                "version": 1,
                "data_dir": str(data_dir),
                "started_at": "2026-01-01T00:00:00+00:00",
                "services": [
                    {
                        "name": "init-pid",
                        "pid": 1,
                        "pgid": 1,
                        "host": "127.0.0.1",
                        "port": 8000,
                        "readiness_kind": "tcp",
                        "readiness_path": "/health",
                        "command": ["fake"],
                        "log_path": "",
                        "started_at": "",
                        "startup_ms": 1.0,
                    },
                    {
                        "name": "self-pgid",
                        "pid": os.getpid(),
                        "pgid": os.getpgrp(),
                        "host": "127.0.0.1",
                        "port": 8001,
                        "readiness_kind": "tcp",
                        "readiness_path": "/health",
                        "command": ["fake"],
                        "log_path": "",
                        "started_at": "",
                        "startup_ms": 1.0,
                    },
                    {
                        "name": "foreign-perm-denied",
                        "pid": 999999,
                        "pgid": 999999,
                        "host": "127.0.0.1",
                        "port": 8002,
                        "readiness_kind": "tcp",
                        "readiness_path": "/health",
                        "command": ["fake"],
                        "log_path": "",
                        "started_at": "",
                        "startup_ms": 1.0,
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    real_getpgid = os.getpgid
    real_killpg = os.killpg

    def fake_getpgid(pid: int) -> int:
        if pid == 999999:
            raise PermissionError("Operation not permitted")
        return real_getpgid(pid)

    def fake_killpg(pgid: int, sig: int) -> None:
        if pgid == 999999:
            raise PermissionError("Operation not permitted")
        real_killpg(pgid, sig)

    monkeypatch.setattr(os, "getpgid", fake_getpgid)
    monkeypatch.setattr(os, "killpg", fake_killpg)

    supervisor = LocalSupervisor(specs=[], data_dir=data_dir)
    receipt = supervisor.stop_all(grace_timeout_s=0.2)
    assert receipt.remaining_alive == []
    assert receipt.state_removed is True
    assert set(receipt.already_exited) == {
        "init-pid",
        "self-pgid",
        "foreign-perm-denied",
    }


def test_second_start_all_refuses_to_overwrite_or_delete_active_stack(
    tmp_path: Path,
) -> None:
    """Calling start_all() while a stack is already active raises without corrupting state."""
    data_dir = tmp_path / "active-stack"
    port1 = _free_loopback_port()
    port2 = _free_loopback_port()

    first = LocalSupervisor(
        specs=[
            ServiceSpec(
                name="primary-http",
                command=_http_service_command(port1),
                host="127.0.0.1",
                port=port1,
                readiness_kind="http",
                readiness_path="/health",
                startup_timeout_s=10.0,
            )
        ],
        data_dir=data_dir,
    )
    second = LocalSupervisor(
        specs=[
            ServiceSpec(
                name="conflicting-tcp",
                command=_tcp_service_command(port2),
                host="127.0.0.1",
                port=port2,
                readiness_kind="tcp",
                startup_timeout_s=10.0,
            )
        ],
        data_dir=data_dir,
    )

    try:
        res1 = first.start_all()
        original_state = (data_dir / "supervisor-state.json").read_text(
            encoding="utf-8"
        )
        pid1 = res1.services[0].pid

        with pytest.raises(SupervisorError, match="already has active services"):
            second.start_all()

        # Original state file is untouched and original service is still running
        assert (data_dir / "supervisor-state.json").exists()
        assert (data_dir / "supervisor-state.json").read_text(
            encoding="utf-8"
        ) == original_state
        status = first.status()
        assert status.running is True
        assert status.services[0].pid == pid1

        receipt = first.stop_all(grace_timeout_s=3.0)
        assert receipt.remaining_alive == []
        _assert_pid_dead(pid1)
    finally:
        first.stop_all(grace_timeout_s=1.0)


@pytest.mark.parametrize("good_host", ["127.0.0.1", "localhost", "::1"])
def test_security_accepts_loopback_hosts(good_host: str) -> None:
    """Loopback addresses 127.0.0.1, localhost, and ::1 are accepted."""
    normalized = validate_loopback_host(good_host)
    assert normalized == good_host
    spec = ServiceSpec(
        name="good-svc",
        command=[sys.executable, "-c", "pass"],
        host=good_host,
        port=8000,
        readiness_kind="tcp",
    )
    assert spec.host == good_host


def test_default_data_dir_and_default_stack_builder(tmp_path: Path) -> None:
    """Default stack builder binds every ezcross-ems service strictly to 127.0.0.1."""
    assert default_data_dir({"XDG_DATA_HOME": "/tmp/custom-xdg"}) == Path(
        "/tmp/custom-xdg/ezcross-ems"
    )
    assert default_data_dir({"HOME": "/tmp/clean-user"}) == Path(
        "/tmp/clean-user/.local/share/ezcross-ems"
    )

    specs = build_default_stack_specs(
        repo_root=REPO_ROOT,
        data_dir=tmp_path / "ez-data",
        include_postgres=True,
        include_redis=True,
    )
    names = [spec.name for spec in specs]
    assert names == [
        "postgres",
        "redis",
        "backend",
        "celery-worker",
        "frontend",
        "agent",
    ]
    for spec in specs:
        assert spec.host == "127.0.0.1"
        assert validate_loopback_host(spec.host) == "127.0.0.1"

    by_name = {spec.name: spec for spec in specs}
    assert by_name["backend"].port == 8000
    assert by_name["backend"].readiness_kind == "http"
    assert by_name["backend"].readiness_path == "/health"
    assert by_name["frontend"].port == 3000
    assert by_name["celery-worker"].readiness_kind == "process"
    assert by_name["celery-worker"].command[2:6] == [
        "celery",
        "-A",
        "app.tasks.celery_app",
        "worker",
    ]
    assert by_name["agent"].port == 8787
    assert by_name["agent"].cwd == str(
        (REPO_ROOT / "harness" / "packages" / "ezc-server").resolve()
    )
    assert by_name["agent"].env["EZC_HOSTNAME"] == "127.0.0.1"
    assert by_name["agent"].env["EZC_PORT"] == "8787"
    assert by_name["agent"].env["EZC_BACKEND_URL"] == "http://127.0.0.1:8000"
    assert by_name["agent"].env["EZC_SESSION_DIR"] == str(
        (tmp_path / "ez-data").resolve() / "agent-sessions"
    )


def test_doctor_reports_structured_preflight_json(tmp_path: Path) -> None:
    """Doctor returns structured clean-computer preflight JSON via API and CLI."""
    data_dir = tmp_path / "doctor-data"
    supervisor = LocalSupervisor(specs=[], data_dir=data_dir)
    report = supervisor.doctor()

    assert isinstance(report["ok"], bool)
    assert report["python"]["ok"] is True
    assert report["data_dir"]["writable"] is True
    assert report["disk"]["free_bytes"] > 0
    for binary in ("python3", "node", "pnpm", "bun", "postgres", "redis-server"):
        assert binary in report["binaries"]
        assert isinstance(report["binaries"][binary]["found"], bool)
    for svc_name in ("postgres", "redis", "backend", "frontend", "agent"):
        assert report["ports"][svc_name]["host"] == "127.0.0.1"
        assert isinstance(report["ports"][svc_name]["available"], bool)

    cli_proc = subprocess.run(
        [
            sys.executable,
            str(SUPERVISOR_SCRIPT),
            "doctor",
            "--data-dir",
            str(data_dir),
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert cli_proc.returncode == 0, cli_proc.stderr
    cli_report = json.loads(cli_proc.stdout)
    assert cli_report["python"]["ok"] is True
    assert cli_report["data_dir"]["path"] == str(data_dir.resolve())
