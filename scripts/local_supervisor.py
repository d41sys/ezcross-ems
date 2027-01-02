#!/usr/bin/env python3
"""Loopback-only local service supervisor for ezcross-ems (Issue #13).

Starts and stops the local ezcross-ems service stack from a single command on a
clean user account, enforces loopback-only network binding (system architecture
section 5.4), and records startup latency and disk footprint metrics.

Pure Python 3.12 standard library only.
"""

from __future__ import annotations

import argparse
import http.client
import json
import math
import os
import platform
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast

ALLOWED_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})
ReadinessKind = Literal["tcp", "http", "process"]

DEFAULT_PORTS: dict[str, int] = {
    "postgres": 5432,
    "redis": 6379,
    "backend": 8000,
    "frontend": 3000,
    "agent": 8787,
}

STATE_FILENAME = "supervisor-state.json"
METRICS_FILENAME = "install-metrics.json"
LOGS_DIRNAME = "logs"
MIN_RECOMMENDED_FREE_BYTES = 512 * 1024 * 1024  # 512 MiB
_SERVICE_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}")

_SINGLE_BIND_FLAGS: frozenset[str] = frozenset(
    {"--host", "-H", "-h", "-b", "--listen", "--bind-addr", "--listen-addr"}
)
_MULTI_BIND_FLAGS: frozenset[str] = frozenset({"--bind"})
_ALL_BIND_FLAGS: frozenset[str] = _SINGLE_BIND_FLAGS | _MULTI_BIND_FLAGS
_ATTACHED_SHORT_BIND_PREFIXES: tuple[str, ...] = ("-h", "-b", "-H")
_BIND_ENV_KEYS: frozenset[str] = frozenset(
    {
        "HOST",
        "BIND_HOST",
        "LISTEN_HOST",
        "HOSTNAME",
        "BIND",
        "LISTEN",
        "BIND_ADDR",
        "LISTEN_ADDR",
        "UVICORN_HOST",
        "EZC_HOSTNAME",
    }
)


class SupervisorError(RuntimeError):
    """Base error raised by the local supervisor."""


class LoopbackBindError(SupervisorError, ValueError):
    """Raised when a service attempts to bind a non-loopback address."""


class ServiceStartupError(SupervisorError):
    """Raised when a service exits early or fails readiness checks."""


def _validate_service_name(name: str) -> str:
    """Validate that *name* is a safe single-segment service identifier."""
    if (
        not isinstance(name, str)
        or not _SERVICE_NAME_RE.fullmatch(name)
        or ".." in name
    ):
        raise ValueError(
            f"Invalid ServiceSpec.name {name!r}; must match "
            r"[A-Za-z0-9][A-Za-z0-9_.\-]{0,63} and must not contain '..'"
        )
    return name


def _validate_startup_timeout(value: float, name: str) -> float:
    """Validate that a service startup timeout is a finite number > 0."""
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value <= 0
    ):
        raise ValueError(
            f"ServiceSpec({name!r}).startup_timeout_s must be a finite number > 0, "
            f"got {value!r}"
        )
    return float(value)


def _validate_grace_timeout(value: float) -> float:
    """Validate that a shutdown grace timeout is a finite number >= 0."""
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < 0
    ):
        raise ValueError(f"grace_timeout_s must be a finite number >= 0, got {value!r}")
    return float(value)


def validate_loopback_host(host: str) -> str:
    """Validate that *host* is strictly a loopback address.

    Accepted values: ``127.0.0.1``, ``localhost``, ``::1``.
    Rejects ``0.0.0.0``, ``::``, ``*``, empty strings, and non-loopback IPs or
    hostnames.
    """
    if not isinstance(host, str):
        raise LoopbackBindError(f"Host must be a string, got {type(host).__name__}")
    normalized = host.strip().lower()
    if normalized.startswith("[") and normalized.endswith("]"):
        normalized = normalized[1:-1]
    if normalized not in ALLOWED_LOOPBACK_HOSTS:
        raise LoopbackBindError(
            f"Refusing non-loopback bind host {host!r}; "
            f"allowed loopback hosts are {sorted(ALLOWED_LOOPBACK_HOSTS)}"
        )
    return normalized


def _extract_host_from_bind_value(value: str) -> str:
    """Extract the host part from a bind token such as ``host:port`` or ``[::1]:8000``."""
    stripped = value.strip()
    if stripped.startswith("["):
        closing = stripped.find("]")
        if closing != -1:
            return stripped[1:closing]
    if stripped.count(":") == 1:
        host_part, port_part = stripped.rsplit(":", 1)
        if port_part.isdigit():
            return host_part
    return stripped


def _validate_bind_value_list(raw_value: str) -> None:
    """Validate one or more whitespace/comma-separated bind host tokens."""
    tokens = [tok for chunk in raw_value.split(",") for tok in chunk.split() if tok]
    if not tokens:
        validate_loopback_host(raw_value)
        return
    for tok in tokens:
        validate_loopback_host(_extract_host_from_bind_value(tok))


def _validate_command_and_env_loopback(
    command: Sequence[str], env: Mapping[str, str]
) -> None:
    """Reject non-loopback bind flags in *command* or bind vars in *env*."""
    idx = 0
    cmd_list = list(command)
    while idx < len(cmd_list):
        token = cmd_list[idx]

        # Multi-value bind flags such as `redis-server --bind 127.0.0.1 ::1`
        if token in _MULTI_BIND_FLAGS:
            idx += 1
            while idx < len(cmd_list) and not cmd_list[idx].startswith("-"):
                _validate_bind_value_list(cmd_list[idx])
                idx += 1
            continue

        # Single-value bind flags such as `--host 127.0.0.1`, `-h 127.0.0.1`, `-b 127.0.0.1:8000`
        if token in _SINGLE_BIND_FLAGS:
            if idx + 1 < len(cmd_list) and not cmd_list[idx + 1].startswith("-"):
                _validate_bind_value_list(cmd_list[idx + 1])
                idx += 2
                continue
            idx += 1
            continue

        # `--flag=value` forms
        matched_equals = False
        for flag in _ALL_BIND_FLAGS:
            prefix = f"{flag}="
            if token.startswith(prefix):
                _validate_bind_value_list(token[len(prefix) :])
                matched_equals = True
                break
        if matched_equals:
            idx += 1
            continue

        # Attached short flags such as `-h0.0.0.0`, `-b0.0.0.0:8000`, `-H0.0.0.0`
        if not token.startswith("--") and len(token) > 2:
            for short_prefix in _ATTACHED_SHORT_BIND_PREFIXES:
                if token.startswith(short_prefix):
                    _validate_bind_value_list(token[len(short_prefix) :].lstrip("="))
                    break

        idx += 1

    for key, val in env.items():
        if key.upper() in _BIND_ENV_KEYS and val.strip():
            _validate_bind_value_list(val)


def default_data_dir(env: Mapping[str, str] | None = None) -> Path:
    """Return the clean-account default data directory for ezcross-ems."""
    source_env: Mapping[str, str] = os.environ if env is None else env
    xdg = source_env.get("XDG_DATA_HOME", "").strip()
    if xdg:
        return Path(xdg) / "ezcross-ems"
    home = source_env.get("HOME", "").strip()
    base_home = Path(home) if home else Path.home()
    return base_home / ".local" / "share" / "ezcross-ems"


@dataclass
class ServiceSpec:
    """Declarative specification for a locally supervised service."""

    name: str
    command: list[str]
    host: str = "127.0.0.1"
    port: int = 0
    readiness_kind: ReadinessKind = "tcp"
    readiness_path: str = "/health"
    env: dict[str, str] = field(default_factory=dict)
    cwd: str | None = None
    startup_timeout_s: float = 30.0

    def __post_init__(self) -> None:
        _validate_service_name(self.name)
        if not self.command or not all(
            isinstance(part, str) and part != "" for part in self.command
        ):
            raise ValueError(
                f"ServiceSpec({self.name!r}).command must be a non-empty list of strings"
            )
        self.host = validate_loopback_host(self.host)
        _validate_command_and_env_loopback(self.command, self.env)
        if self.readiness_kind not in ("tcp", "http", "process"):
            raise ValueError(
                f"Invalid readiness_kind {self.readiness_kind!r} for {self.name!r}"
            )
        if self.readiness_kind in ("tcp", "http"):
            if not (1 <= self.port <= 65535):
                raise ValueError(
                    f"ServiceSpec({self.name!r}).port must be 1..65535 for "
                    f"readiness_kind={self.readiness_kind!r}, got {self.port}"
                )
        elif not (0 <= self.port <= 65535):
            raise ValueError(
                f"ServiceSpec({self.name!r}).port must be 0..65535, got {self.port}"
            )
        self.startup_timeout_s = _validate_startup_timeout(
            self.startup_timeout_s, self.name
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ServiceSpec:
        raw_cmd = data.get("command")
        if not isinstance(raw_cmd, list) or not all(
            isinstance(item, str) for item in raw_cmd
        ):
            raise ValueError("ServiceSpec.command must be a list of strings")
        raw_env = data.get("env", {})
        if not isinstance(raw_env, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in raw_env.items()
        ):
            raise ValueError("ServiceSpec.env must be a dict[str, str]")
        readiness_kind = cast(ReadinessKind, str(data.get("readiness_kind", "tcp")))
        raw_cwd = data.get("cwd")
        cwd = str(raw_cwd) if raw_cwd is not None else None
        raw_timeout = data.get("startup_timeout_s", 30.0)
        startup_timeout_s = (
            raw_timeout if isinstance(raw_timeout, bool) else float(raw_timeout)
        )
        return cls(
            name=str(data["name"]),
            command=list(raw_cmd),
            host=str(data.get("host", "127.0.0.1")),
            port=int(data.get("port", 0)),
            readiness_kind=readiness_kind,
            readiness_path=str(data.get("readiness_path", "/health")),
            env=dict(raw_env),
            cwd=cwd,
            startup_timeout_s=startup_timeout_s,
        )


@dataclass
class TrackedService:
    """Runtime metadata for a running supervised service."""

    name: str
    pid: int
    pgid: int
    host: str
    port: int
    readiness_kind: ReadinessKind
    readiness_path: str
    command: list[str]
    log_path: str
    started_at: str
    startup_ms: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> TrackedService:
        raw_cmd = data.get("command", [])
        cmd = [str(item) for item in raw_cmd] if isinstance(raw_cmd, list) else []
        return cls(
            name=str(data["name"]),
            pid=int(data["pid"]),
            pgid=int(data["pgid"]),
            host=str(data["host"]),
            port=int(data["port"]),
            readiness_kind=cast(ReadinessKind, str(data.get("readiness_kind", "tcp"))),
            readiness_path=str(data.get("readiness_path", "/health")),
            command=cmd,
            log_path=str(data.get("log_path", "")),
            started_at=str(data.get("started_at", "")),
            startup_ms=float(data.get("startup_ms", 0.0)),
        )


@dataclass
class InstallMetrics:
    """Recorded startup timing and disk footprint for a supervisor run."""

    per_service_startup_ms: dict[str, float]
    total_startup_ms: float
    disk_bytes: int
    disk_mb: float
    file_count: int
    disk_free_bytes: int
    recorded_at: str
    platform: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class StartResult:
    """Structured receipt returned by ``LocalSupervisor.start_all()``."""

    services: list[TrackedService]
    metrics: InstallMetrics
    state_path: str
    metrics_path: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "services": [svc.to_dict() for svc in self.services],
            "metrics": self.metrics.to_dict(),
            "state_path": self.state_path,
            "metrics_path": self.metrics_path,
        }


@dataclass
class StopReceipt:
    """Structured receipt returned by ``LocalSupervisor.stop_all()``."""

    stopped: list[str]
    force_killed: list[str]
    already_exited: list[str]
    remaining_alive: list[str]
    state_removed: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ServiceStatus:
    """Live status snapshot of one tracked service."""

    name: str
    pid: int
    pgid: int
    host: str
    port: int
    alive: bool
    ready: bool
    log_path: str
    started_at: str
    startup_ms: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SupervisorStatus:
    """Overall supervisor status including tracked services and last metrics."""

    running: bool
    data_dir: str
    state_path: str
    services: list[ServiceStatus]
    metrics: dict[str, Any] | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "data_dir": self.data_dir,
            "state_path": self.state_path,
            "services": [svc.to_dict() for svc in self.services],
            "metrics": self.metrics,
        }


def build_default_stack_specs(
    repo_root: Path | str,
    data_dir: Path | str,
    ports: Mapping[str, int] | None = None,
    *,
    include_postgres: bool | None = None,
    include_redis: bool | None = None,
    python_bin: str | None = None,
) -> list[ServiceSpec]:
    """Build loopback-only service definitions for a local ezcross-ems stack.

    All services bind strictly to ``127.0.0.1``. Bundled Postgres and Redis
    services are included when explicitly enabled or when bundled binaries exist
    under ``<data_dir>/runtime``.
    """
    repo_path = Path(repo_root).resolve()
    data_path = Path(data_dir).resolve()
    resolved_ports = dict(DEFAULT_PORTS)
    if ports:
        for key, value in ports.items():
            resolved_ports[key] = int(value)

    pg_port = resolved_ports["postgres"]
    redis_port = resolved_ports["redis"]
    backend_port = resolved_ports["backend"]
    frontend_port = resolved_ports["frontend"]
    agent_port = resolved_ports["agent"]

    bundled_pg = data_path / "runtime" / "postgres" / "bin" / "postgres"
    bundled_redis = data_path / "runtime" / "redis" / "bin" / "redis-server"
    use_postgres = bundled_pg.exists() if include_postgres is None else include_postgres
    use_redis = bundled_redis.exists() if include_redis is None else include_redis

    venv_python = repo_path / "backend" / ".venv" / "bin" / "python"
    resolved_python = (
        python_bin
        if python_bin is not None
        else (str(venv_python) if venv_python.exists() else sys.executable)
    )

    database_url = (
        f"postgresql+asyncpg://digires:digires_dev@127.0.0.1:{pg_port}/digires"
    )
    redis_url = f"redis://127.0.0.1:{redis_port}/0"
    shared_env = {
        "EZCROSS_DATA_DIR": str(data_path),
        "DATABASE_URL": database_url,
        "REDIS_URL": redis_url,
    }

    specs: list[ServiceSpec] = []

    if use_postgres:
        pg_bin = str(bundled_pg) if bundled_pg.exists() else "postgres"
        pg_data = data_path / "postgres" / "data"
        pg_run = data_path / "postgres" / "run"
        specs.append(
            ServiceSpec(
                name="postgres",
                command=[
                    pg_bin,
                    "-D",
                    str(pg_data),
                    "-h",
                    "127.0.0.1",
                    "-p",
                    str(pg_port),
                    "-k",
                    str(pg_run),
                ],
                host="127.0.0.1",
                port=pg_port,
                readiness_kind="tcp",
                env={"PGDATA": str(pg_data), "EZCROSS_DATA_DIR": str(data_path)},
                cwd=str(data_path),
                startup_timeout_s=30.0,
            )
        )

    if use_redis:
        redis_bin = str(bundled_redis) if bundled_redis.exists() else "redis-server"
        redis_dir = data_path / "redis"
        specs.append(
            ServiceSpec(
                name="redis",
                command=[
                    redis_bin,
                    "--bind",
                    "127.0.0.1",
                    "--port",
                    str(redis_port),
                    "--dir",
                    str(redis_dir),
                    "--appendonly",
                    "yes",
                ],
                host="127.0.0.1",
                port=redis_port,
                readiness_kind="tcp",
                env={"EZCROSS_DATA_DIR": str(data_path)},
                cwd=str(data_path),
                startup_timeout_s=20.0,
            )
        )

    specs.append(
        ServiceSpec(
            name="backend",
            command=[
                resolved_python,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(backend_port),
                "--http",
                "h11",
            ],
            host="127.0.0.1",
            port=backend_port,
            readiness_kind="http",
            readiness_path="/health",
            env=dict(shared_env),
            cwd=str(repo_path / "backend"),
            startup_timeout_s=45.0,
        )
    )

    specs.append(
        ServiceSpec(
            name="celery-worker",
            command=[
                resolved_python,
                "-m",
                "celery",
                "-A",
                "app.tasks.celery_app",
                "worker",
                "--loglevel=info",
                # This one worker also starts the saved schedules when they are due.
                "--beat",
                f"--schedule={data_path / 'celerybeat-schedule'}",
            ],
            host="127.0.0.1",
            port=0,
            readiness_kind="process",
            env=dict(shared_env),
            cwd=str(repo_path / "backend"),
            startup_timeout_s=30.0,
        )
    )

    specs.append(
        ServiceSpec(
            name="frontend",
            command=[
                "pnpm",
                "exec",
                "next",
                "start",
                "-H",
                "127.0.0.1",
                "-p",
                str(frontend_port),
            ],
            host="127.0.0.1",
            port=frontend_port,
            readiness_kind="http",
            readiness_path="/",
            env={
                "EZCROSS_DATA_DIR": str(data_path),
                "HOSTNAME": "127.0.0.1",
                "PORT": str(frontend_port),
                "NEXT_PUBLIC_API_URL": f"http://127.0.0.1:{backend_port}",
            },
            cwd=str(repo_path / "frontend"),
            startup_timeout_s=60.0,
        )
    )

    specs.append(
        ServiceSpec(
            name="agent",
            command=["bun", "run", "start"],
            host="127.0.0.1",
            port=agent_port,
            readiness_kind="http",
            readiness_path="/health",
            env={
                "EZCROSS_DATA_DIR": str(data_path),
                "EZC_HOSTNAME": "127.0.0.1",
                "EZC_PORT": str(agent_port),
                "EZC_BACKEND_URL": f"http://127.0.0.1:{backend_port}",
                "EZC_SESSION_DIR": str(data_path / "agent-sessions"),
            },
            cwd=str(repo_path / "harness" / "packages" / "ezc-server"),
            startup_timeout_s=30.0,
        )
    )

    return specs


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.tmp.{os.getpid()}.{time.monotonic_ns()}")
    encoded = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    try:
        with open(tmp_path, "wb") as fh:
            fh.write(encoded)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def measure_disk_usage(data_dir: Path) -> tuple[int, int, int]:
    """Return ``(disk_bytes, file_count, disk_free_bytes)`` for *data_dir*."""
    data_dir.mkdir(parents=True, exist_ok=True)
    total_bytes = 0
    file_count = 0
    for root, _dirs, files in os.walk(data_dir, followlinks=False):
        root_path = Path(root)
        for filename in files:
            file_path = root_path / filename
            try:
                stat_res = file_path.lstat()
            except OSError:
                continue
            total_bytes += stat_res.st_size
            file_count += 1
    free_bytes = shutil.disk_usage(data_dir).free
    return total_bytes, file_count, free_bytes


def _probe_tcp(host: str, port: int, timeout_s: float) -> bool:
    try:
        with socket.create_connection((host, port), timeout=max(0.05, timeout_s)):
            return True
    except OSError:
        return False


def _probe_http(host: str, port: int, path: str, timeout_s: float) -> bool:
    conn: http.client.HTTPConnection | None = None
    try:
        conn = http.client.HTTPConnection(host, port, timeout=max(0.05, timeout_s))
        normalized_path = path if path.startswith("/") else f"/{path}"
        conn.request("GET", normalized_path)
        resp = conn.getresponse()
        resp.read()
        return 200 <= resp.status < 400
    except (OSError, http.client.HTTPException):
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass


def _probe_once(
    host: str, port: int, readiness_kind: ReadinessKind, readiness_path: str
) -> bool:
    if readiness_kind == "tcp":
        return _probe_tcp(host, port, timeout_s=0.5)
    if readiness_kind == "http":
        return _probe_http(host, port, readiness_path, timeout_s=0.5)
    return True


def _pid_matches_pgid(pid: int, pgid: int) -> tuple[bool, bool]:
    """Return ``(alive_and_matches_pgid, permission_denied)`` for *pid*."""
    if pid <= 1 or pid == os.getpid():
        return False, False
    try:
        waited_pid, _status = os.waitpid(pid, os.WNOHANG)
        if waited_pid == pid:
            return False, False
    except ChildProcessError:
        pass
    except OSError:
        pass

    try:
        actual_pgid = os.getpgid(pid)
    except ProcessLookupError:
        return False, False
    except PermissionError:
        return False, True

    if pgid > 0 and actual_pgid != pgid:
        return False, False

    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False, False
    except PermissionError:
        return False, True
    return True, False


def _pgid_status(pgid: int) -> tuple[bool, bool]:
    """Return ``(group_alive_and_signallable, permission_denied)`` for *pgid*."""
    if pgid <= 1 or pgid == os.getpgrp():
        return False, False
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False, False
    except PermissionError:
        return False, True
    return True, False


def _is_service_group_alive(pid: int, pgid: int, *, assume_owned: bool = False) -> bool:
    """Return True if the tracked leader PID or any member of its PGID is alive.

    When *assume_owned* is False (initial scan of a state file), ``PermissionError``
    is treated as a foreign/recycled PID and returns False so we never signal it.
    When *assume_owned* is True (post-signal wait loop for a group we already
    signaled), transient ``PermissionError`` from ``killpg(pgid, 0)`` (e.g. XNU
    ``P_WEXIT`` while init reaps a just-killed member) is treated as still exiting
    until ``ProcessLookupError`` confirms the entire group is gone.
    """
    pid_alive, pid_perm = _pid_matches_pgid(pid, pgid)
    if pid_perm and not assume_owned:
        return False
    pgid_alive, pgid_perm = _pgid_status(pgid)
    if pgid_perm:
        return assume_owned
    return pid_alive or pgid_alive


def _signal_service_group(pid: int, pgid: int, sig: int) -> None:
    """Send *sig* safely to process group *pgid* (never self, PID 1, or foreign PIDs)."""
    if (
        pid <= 1
        or pid == os.getpid()
        or (pgid > 0 and (pgid == 1 or pgid == os.getpgrp()))
    ):
        return

    pid_alive, pid_perm = _pid_matches_pgid(pid, pgid)
    if pid_perm:
        return

    if pgid > 0:
        try:
            os.killpg(pgid, sig)
            return
        except ProcessLookupError:
            pass
        except PermissionError:
            return

    if pid_alive:
        try:
            os.kill(pid, sig)
        except (ProcessLookupError, PermissionError):
            pass


def _read_log_tail(log_path: Path, max_bytes: int = 1024) -> str:
    try:
        data = log_path.read_bytes()
    except OSError:
        return ""
    if len(data) > max_bytes:
        data = data[-max_bytes:]
    return data.decode("utf-8", errors="replace").strip()


def _is_port_available(host: str, port: int) -> bool:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
            return True
        except OSError:
            return False


class LocalSupervisor:
    """One-command supervisor for local loopback-only services."""

    def __init__(
        self,
        specs: Sequence[ServiceSpec],
        data_dir: Path | str | None = None,
    ) -> None:
        self.specs: list[ServiceSpec] = list(specs)
        self.data_dir: Path = (
            Path(data_dir).resolve()
            if data_dir is not None
            else default_data_dir().resolve()
        )
        self._procs: dict[str, subprocess.Popen[bytes]] = {}

    @property
    def state_path(self) -> Path:
        return self.data_dir / STATE_FILENAME

    @property
    def metrics_path(self) -> Path:
        return self.data_dir / METRICS_FILENAME

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / LOGS_DIRNAME

    def _validate_all_specs(self) -> None:
        seen_names: set[str] = set()
        for spec in self.specs:
            _validate_service_name(spec.name)
            if spec.name in seen_names:
                raise SupervisorError(f"Duplicate service name: {spec.name!r}")
            seen_names.add(spec.name)
            validate_loopback_host(spec.host)
            _validate_command_and_env_loopback(spec.command, spec.env)
            _validate_startup_timeout(spec.startup_timeout_s, spec.name)

    def _reap_local_proc(self, name: str) -> None:
        proc = self._procs.get(name)
        if proc is not None:
            proc.poll()

    def _wait_for_readiness(
        self,
        spec: ServiceSpec,
        proc: subprocess.Popen[bytes],
        log_path: Path,
    ) -> None:
        deadline = time.monotonic() + spec.startup_timeout_s
        if spec.readiness_kind == "process":
            settle_deadline = time.monotonic() + min(0.2, spec.startup_timeout_s)
            while time.monotonic() < settle_deadline:
                exit_code = proc.poll()
                if exit_code is not None:
                    tail = _read_log_tail(log_path)
                    raise ServiceStartupError(
                        f"Service {spec.name!r} exited early with code {exit_code}"
                        + (f": {tail}" if tail else "")
                    )
                time.sleep(0.02)
            return

        while True:
            exit_code = proc.poll()
            if exit_code is not None:
                tail = _read_log_tail(log_path)
                raise ServiceStartupError(
                    f"Service {spec.name!r} exited early with code {exit_code}"
                    + (f": {tail}" if tail else "")
                )

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                tail = _read_log_tail(log_path)
                raise ServiceStartupError(
                    f"Service {spec.name!r} failed {spec.readiness_kind} readiness "
                    f"on {spec.host}:{spec.port} within {spec.startup_timeout_s:.1f}s"
                    + (f": {tail}" if tail else "")
                )

            probe_timeout = min(0.5, remaining)
            ready = (
                _probe_tcp(spec.host, spec.port, probe_timeout)
                if spec.readiness_kind == "tcp"
                else _probe_http(
                    spec.host, spec.port, spec.readiness_path, probe_timeout
                )
            )
            if ready:
                return
            time.sleep(min(0.05, max(0.01, deadline - time.monotonic())))

    def _terminate_tracked(
        self,
        tracked: Sequence[TrackedService],
        grace_timeout_s: float,
    ) -> tuple[list[str], list[str], list[str], list[str]]:
        grace_timeout_s = _validate_grace_timeout(grace_timeout_s)
        stopped: list[str] = []
        force_killed: list[str] = []
        already_exited: list[str] = []
        pending: list[TrackedService] = []

        for svc in reversed(tracked):
            self._reap_local_proc(svc.name)
            if not _is_service_group_alive(svc.pid, svc.pgid):
                already_exited.append(svc.name)
                self._procs.pop(svc.name, None)
                continue
            _signal_service_group(svc.pid, svc.pgid, signal.SIGTERM)
            pending.append(svc)

        deadline = time.monotonic() + grace_timeout_s
        while pending and time.monotonic() < deadline:
            still_alive: list[TrackedService] = []
            for svc in pending:
                self._reap_local_proc(svc.name)
                if _is_service_group_alive(svc.pid, svc.pgid, assume_owned=True):
                    still_alive.append(svc)
                else:
                    stopped.append(svc.name)
                    self._procs.pop(svc.name, None)
            pending = still_alive
            if pending:
                time.sleep(min(0.05, max(0.01, deadline - time.monotonic())))

        if pending:
            for svc in pending:
                _signal_service_group(svc.pid, svc.pgid, signal.SIGKILL)
            kill_deadline = time.monotonic() + 2.0
            while pending and time.monotonic() < kill_deadline:
                still_alive = []
                for svc in pending:
                    proc = self._procs.get(svc.name)
                    if proc is not None:
                        try:
                            proc.wait(timeout=0.05)
                        except subprocess.TimeoutExpired:
                            pass
                    if _is_service_group_alive(svc.pid, svc.pgid, assume_owned=True):
                        still_alive.append(svc)
                    else:
                        force_killed.append(svc.name)
                        self._procs.pop(svc.name, None)
                pending = still_alive
                if pending:
                    time.sleep(0.02)

        remaining_alive = [svc.name for svc in pending]
        return stopped, force_killed, already_exited, remaining_alive

    def _load_tracked_from_state(self) -> list[TrackedService]:
        if not self.state_path.exists():
            return []
        raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        if not isinstance(raw, Mapping):
            return []
        raw_services = raw.get("services", [])
        if not isinstance(raw_services, list):
            return []
        return [
            TrackedService.from_dict(item)
            for item in raw_services
            if isinstance(item, Mapping)
        ]

    def _load_metrics(self) -> dict[str, Any] | None:
        if not self.metrics_path.exists():
            return None
        raw = json.loads(self.metrics_path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else None

    def start_all(self) -> StartResult:
        """Validate loopback binding, start all services, and persist state + metrics.

        If any service fails to start or become ready, every already-started
        service is terminated before raising so no orphan processes leak.
        """
        self._validate_all_specs()
        existing = self._load_tracked_from_state()
        active_existing = [
            svc.name for svc in existing if _is_service_group_alive(svc.pid, svc.pgid)
        ]
        if active_existing:
            raise SupervisorError(
                f"Supervisor already has active services in {self.state_path}: "
                f"{', '.join(active_existing)}; stop them before starting again"
            )

        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)

        total_t0 = time.monotonic()
        started: list[TrackedService] = []
        per_service_ms: dict[str, float] = {}
        wrote_state = False

        try:
            logs_root = self.logs_dir.resolve()
            for spec in self.specs:
                svc_t0 = time.monotonic()
                log_path = (self.logs_dir / f"{spec.name}.log").resolve()
                if not log_path.is_relative_to(logs_root) or log_path == logs_root:
                    raise SupervisorError(
                        f"Refusing log path outside logs directory for {spec.name!r}: {log_path}"
                    )
                # Scrub ambient bind env vars from parent shell so non-loopback
                # values like HOST=0.0.0.0 can never leak into supervised services.
                child_env = {
                    k: v
                    for k, v in os.environ.items()
                    if k.upper() not in _BIND_ENV_KEYS
                }
                child_env.update(spec.env)

                with open(log_path, "wb") as log_fh:
                    try:
                        proc = subprocess.Popen(
                            spec.command,
                            cwd=spec.cwd,
                            env=child_env,
                            stdin=subprocess.DEVNULL,
                            stdout=log_fh,
                            stderr=subprocess.STDOUT,
                            start_new_session=True,
                        )
                    except OSError as exc:
                        raise ServiceStartupError(
                            f"Failed to spawn service {spec.name!r}: {exc}"
                        ) from exc

                try:
                    pgid = os.getpgid(proc.pid)
                except OSError:
                    pgid = proc.pid

                self._procs[spec.name] = proc
                tracked = TrackedService(
                    name=spec.name,
                    pid=proc.pid,
                    pgid=pgid,
                    host=spec.host,
                    port=spec.port,
                    readiness_kind=spec.readiness_kind,
                    readiness_path=spec.readiness_path,
                    command=list(spec.command),
                    log_path=str(log_path),
                    started_at=_utc_now_iso(),
                    startup_ms=0.0,
                )
                started.append(tracked)

                self._wait_for_readiness(spec, proc, log_path)
                elapsed_ms = round((time.monotonic() - svc_t0) * 1000.0, 3)
                tracked.startup_ms = elapsed_ms
                per_service_ms[spec.name] = elapsed_ms

            total_startup_ms = round((time.monotonic() - total_t0) * 1000.0, 3)

            state_payload: dict[str, Any] = {
                "version": 1,
                "data_dir": str(self.data_dir),
                "started_at": _utc_now_iso(),
                "services": [svc.to_dict() for svc in started],
            }
            _atomic_write_json(self.state_path, state_payload)
            wrote_state = True
        except BaseException:
            if started:
                self._terminate_tracked(started, grace_timeout_s=2.0)
            if wrote_state and self.state_path.exists():
                try:
                    self.state_path.unlink()
                except OSError:
                    pass
            raise

        disk_bytes, file_count, disk_free_bytes = measure_disk_usage(self.data_dir)
        metrics = InstallMetrics(
            per_service_startup_ms=per_service_ms,
            total_startup_ms=total_startup_ms,
            disk_bytes=disk_bytes,
            disk_mb=round(disk_bytes / (1024 * 1024), 4),
            file_count=file_count,
            disk_free_bytes=disk_free_bytes,
            recorded_at=_utc_now_iso(),
            platform=platform.platform(),
        )
        _atomic_write_json(self.metrics_path, metrics.to_dict())

        return StartResult(
            services=started,
            metrics=metrics,
            state_path=str(self.state_path),
            metrics_path=str(self.metrics_path),
        )

    def stop_all(self, grace_timeout_s: float = 5.0) -> StopReceipt:
        """Stop all tracked services cleanly (SIGTERM -> grace -> SIGKILL).

        Safe and idempotent across repeated invocations or separate CLI calls.
        """
        grace_timeout_s = _validate_grace_timeout(grace_timeout_s)
        tracked = self._load_tracked_from_state()
        tracked_names = {svc.name for svc in tracked}
        for name, proc in list(self._procs.items()):
            if name in tracked_names:
                continue
            try:
                pgid = os.getpgid(proc.pid)
            except OSError:
                pgid = proc.pid
            tracked.append(
                TrackedService(
                    name=name,
                    pid=proc.pid,
                    pgid=pgid,
                    host="127.0.0.1",
                    port=0,
                    readiness_kind="process",
                    readiness_path="",
                    command=[],
                    log_path=str(self.logs_dir / f"{name}.log"),
                    started_at="",
                    startup_ms=0.0,
                )
            )
            tracked_names.add(name)

        if not tracked:
            state_removed = False
            if self.state_path.exists():
                self.state_path.unlink()
                state_removed = True
            return StopReceipt(
                stopped=[],
                force_killed=[],
                already_exited=[],
                remaining_alive=[],
                state_removed=state_removed,
            )

        stopped, force_killed, already_exited, remaining_alive = (
            self._terminate_tracked(tracked, grace_timeout_s=grace_timeout_s)
        )

        state_removed = False
        if not remaining_alive and self.state_path.exists():
            self.state_path.unlink()
            state_removed = True

        return StopReceipt(
            stopped=stopped,
            force_killed=force_killed,
            already_exited=already_exited,
            remaining_alive=remaining_alive,
            state_removed=state_removed,
        )

    def status(self) -> SupervisorStatus:
        """Return live liveness/readiness of tracked services and latest metrics."""
        tracked = self._load_tracked_from_state()
        statuses: list[ServiceStatus] = []
        for svc in tracked:
            self._reap_local_proc(svc.name)
            alive = _is_service_group_alive(svc.pid, svc.pgid)
            ready = (
                _probe_once(svc.host, svc.port, svc.readiness_kind, svc.readiness_path)
                if alive
                else False
            )
            statuses.append(
                ServiceStatus(
                    name=svc.name,
                    pid=svc.pid,
                    pgid=svc.pgid,
                    host=svc.host,
                    port=svc.port,
                    alive=alive,
                    ready=ready,
                    log_path=svc.log_path,
                    started_at=svc.started_at,
                    startup_ms=svc.startup_ms,
                )
            )

        running = bool(statuses) and all(item.alive for item in statuses)
        return SupervisorStatus(
            running=running,
            data_dir=str(self.data_dir),
            state_path=str(self.state_path),
            services=statuses,
            metrics=self._load_metrics(),
        )

    def doctor(self, ports: Mapping[str, int] | None = None) -> dict[str, Any]:
        """Run clean-computer preflight checks and return a structured report."""
        check_ports = dict(DEFAULT_PORTS)
        if ports:
            for key, val in ports.items():
                check_ports[key] = int(val)

        data_dir_writable = False
        data_dir_error: str | None = None
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            probe_file = self.data_dir / f".doctor-write-{os.getpid()}"
            probe_file.write_text("ok", encoding="utf-8")
            probe_file.unlink()
            data_dir_writable = True
        except OSError as exc:
            data_dir_error = str(exc)

        disk_free_bytes = shutil.disk_usage(
            self.data_dir if self.data_dir.exists() else Path.home()
        ).free
        disk_ok = disk_free_bytes >= MIN_RECOMMENDED_FREE_BYTES

        binary_names = (
            "python3",
            "node",
            "pnpm",
            "bun",
            "postgres",
            "initdb",
            "redis-server",
            "uv",
        )
        binaries: dict[str, dict[str, Any]] = {}
        for name in binary_names:
            found_path = shutil.which(name)
            binaries[name] = {"found": found_path is not None, "path": found_path}

        port_checks: dict[str, dict[str, Any]] = {}
        for name, port in check_ports.items():
            port_checks[name] = {
                "host": "127.0.0.1",
                "port": port,
                "available": _is_port_available("127.0.0.1", port),
            }

        py_ok = sys.version_info >= (3, 12)
        return {
            "ok": py_ok and data_dir_writable and disk_ok,
            "checked_at": _utc_now_iso(),
            "platform": platform.platform(),
            "python": {
                "executable": sys.executable,
                "version": platform.python_version(),
                "ok": py_ok,
            },
            "data_dir": {
                "path": str(self.data_dir),
                "exists": self.data_dir.exists(),
                "writable": data_dir_writable,
                "error": data_dir_error,
            },
            "disk": {
                "free_bytes": disk_free_bytes,
                "free_mb": round(disk_free_bytes / (1024 * 1024), 2),
                "min_recommended_bytes": MIN_RECOMMENDED_FREE_BYTES,
                "ok": disk_ok,
            },
            "binaries": binaries,
            "ports": port_checks,
        }


def load_specs_from_config(config_path: Path | str) -> list[ServiceSpec]:
    """Load and validate a list of ``ServiceSpec`` entries from a JSON file."""
    path = Path(config_path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw_services = raw.get("services") if isinstance(raw, Mapping) else raw
    if not isinstance(raw_services, list):
        raise TypeError(
            f"Config file {path} must contain a JSON list or an object with 'services'"
        )
    return [ServiceSpec.from_dict(item) for item in raw_services]


def _build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--data-dir",
        default=argparse.SUPPRESS,
        help="State, logs, and metrics directory (default: $XDG_DATA_HOME/ezcross-ems)",
    )
    common.add_argument(
        "--config",
        default=argparse.SUPPRESS,
        help="Path to JSON file defining service specs",
    )
    common.add_argument(
        "--repo-root",
        default=argparse.SUPPRESS,
        help="Repository root for default stack specs",
    )
    common.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Emit machine-readable JSON output",
    )

    parser = argparse.ArgumentParser(
        prog="local_supervisor.py",
        description="Loopback-only local service supervisor for ezcross-ems.",
        parents=[common],
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    up_parser = subparsers.add_parser(
        "up", parents=[common], help="Start all configured services"
    )
    up_parser.add_argument(
        "--foreground",
        action="store_true",
        help="Stay attached and stop all services on SIGINT/SIGTERM",
    )
    up_parser.add_argument(
        "--grace-timeout",
        type=float,
        default=5.0,
        help="Graceful shutdown timeout in seconds (with --foreground)",
    )

    stop_parser = subparsers.add_parser(
        "stop", parents=[common], help="Stop all supervised services"
    )
    stop_parser.add_argument(
        "--grace-timeout",
        type=float,
        default=5.0,
        help="Seconds to wait after SIGTERM before escalating to SIGKILL",
    )

    subparsers.add_parser(
        "status", parents=[common], help="Show liveness and latest recorded metrics"
    )
    subparsers.add_parser(
        "doctor", parents=[common], help="Run clean-computer preflight checks"
    )
    return parser


def _format_human(command: str, payload: Mapping[str, Any]) -> str:
    if command == "up" and "services" in payload and "metrics" in payload:
        services = payload["services"]
        metrics = payload["metrics"]
        lines = [
            (
                f"Started {len(services)} services in {metrics['total_startup_ms']:.1f} ms "
                f"(disk: {metrics['disk_bytes']} bytes / {metrics['disk_mb']} MB):"
            )
        ]
        for svc in services:
            lines.append(
                f"  - {svc['name']} (pid={svc['pid']}, {svc['host']}:{svc['port']}, "
                f"{svc['startup_ms']:.1f} ms)"
            )
        return "\n".join(lines)
    if command == "stop":
        return (
            f"Stopped={len(payload.get('stopped', []))} "
            f"force_killed={len(payload.get('force_killed', []))} "
            f"already_exited={len(payload.get('already_exited', []))} "
            f"remaining_alive={len(payload.get('remaining_alive', []))}"
        )
    if command == "status":
        state = "running" if payload.get("running") else "stopped"
        services = payload.get("services", [])
        lines = [f"Supervisor status: {state} ({len(services)} tracked)"]
        for svc in services:
            lines.append(
                f"  - {svc['name']}: alive={svc['alive']} ready={svc['ready']} "
                f"pid={svc['pid']} ({svc['host']}:{svc['port']})"
            )
        return "\n".join(lines)
    if command == "doctor":
        disk = payload.get("disk", {})
        return (
            f"Doctor ok={payload.get('ok')} "
            f"python={payload.get('python', {}).get('version')} "
            f"free_mb={disk.get('free_mb')}"
        )
    return json.dumps(payload, indent=2, sort_keys=True)


def _emit_output(command: str, payload: Mapping[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, indent=2, sort_keys=True), flush=True)
    else:
        print(_format_human(command, payload), flush=True)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint supporting ``up``, ``stop``, ``status``, and ``doctor``."""
    parser = _build_parser()
    args = parser.parse_args(argv)

    data_dir_arg = cast(str | None, getattr(args, "data_dir", None))
    config_arg = cast(str | None, getattr(args, "config", None))
    repo_root_arg = cast(str | None, getattr(args, "repo_root", None))
    as_json = bool(getattr(args, "json", False))

    data_dir = (
        Path(data_dir_arg).resolve()
        if data_dir_arg is not None
        else default_data_dir().resolve()
    )
    repo_root = (
        Path(repo_root_arg).resolve()
        if repo_root_arg is not None
        else Path(__file__).resolve().parent.parent
    )

    if args.command == "up":
        try:
            _validate_grace_timeout(args.grace_timeout)
            specs = (
                load_specs_from_config(config_arg)
                if config_arg is not None
                else build_default_stack_specs(repo_root=repo_root, data_dir=data_dir)
            )
            supervisor = LocalSupervisor(specs=specs, data_dir=data_dir)
        except (SupervisorError, ValueError, TypeError, OSError) as exc:
            error_payload = {"ok": False, "error": str(exc)}
            if as_json:
                print(json.dumps(error_payload))
            else:
                print(f"error: {exc}", file=sys.stderr)
            return 1

        started_ok = False
        stop_requested = False

        def _handle_signal(_signum: int, _frame: Any) -> None:
            nonlocal stop_requested
            stop_requested = True
            if not started_ok:
                raise KeyboardInterrupt("Interrupted during service startup")

        prev_int = signal.signal(signal.SIGINT, _handle_signal)
        prev_term = signal.signal(signal.SIGTERM, _handle_signal)
        try:
            result = supervisor.start_all()
            started_ok = True
            _emit_output("up", result.to_dict(), as_json=as_json)
            if args.foreground:
                while not stop_requested:
                    time.sleep(0.1)
                receipt = supervisor.stop_all(grace_timeout_s=args.grace_timeout)
                _emit_output("stop", receipt.to_dict(), as_json=as_json)
                return 0 if not receipt.remaining_alive else 1
            return 0
        except (SupervisorError, ValueError, OSError, KeyboardInterrupt) as exc:
            error_payload = {"ok": False, "error": str(exc)}
            if as_json:
                print(json.dumps(error_payload))
            else:
                print(f"error: {exc}", file=sys.stderr)
            return 1
        finally:
            signal.signal(signal.SIGINT, prev_int)
            signal.signal(signal.SIGTERM, prev_term)

    supervisor = LocalSupervisor(specs=[], data_dir=data_dir)

    if args.command == "stop":
        try:
            receipt = supervisor.stop_all(grace_timeout_s=args.grace_timeout)
        except (SupervisorError, ValueError, OSError) as exc:
            error_payload = {"ok": False, "error": str(exc)}
            if as_json:
                print(json.dumps(error_payload))
            else:
                print(f"error: {exc}", file=sys.stderr)
            return 1
        _emit_output("stop", receipt.to_dict(), as_json=as_json)
        return 0 if not receipt.remaining_alive else 1

    if args.command == "status":
        status_report = supervisor.status()
        _emit_output("status", status_report.to_dict(), as_json=as_json)
        return 0

    if args.command == "doctor":
        doctor_report = supervisor.doctor()
        _emit_output("doctor", doctor_report, as_json=as_json)
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
