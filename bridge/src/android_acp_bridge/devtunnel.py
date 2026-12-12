from __future__ import annotations

import re
import hashlib
import os
import socket
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol, TextIO


DEV_TUNNEL_DOWNLOAD_URL_WINDOWS_X64 = "https://aka.ms/TunnelsCliDownload/win-x64"
DEFAULT_TUNNEL_ID = "agentlink"
HOST_RETRY_DELAYS = (1, 3, 10)
HOST_STABLE_SECONDS = 60
WINDOW_WAIT_PATTERN = re.compile(
    r"ClientSSH: SshChannel\(Type: forwarded-tcpip, Id: (\d+), RemoteId: (\d+)\) "
    r"send window is full\. Waiting for window adjustment before sending\."
)


class _TunnelOutput:
    def __init__(self, write: Callable[[str], None], clock: Callable[[], float] = time.monotonic) -> None:
        self.write = write
        self.clock = clock
        self.last_report: float | None = None
        self.repeated = 0
        self.latest_channel = ""

    def line(self, line: str) -> None:
        text = line.rstrip("\r\n")
        match = WINDOW_WAIT_PATTERN.fullmatch(text.strip())
        if match is None:
            self.write(text)
            return
        self.latest_channel = f"{match[1]}/{match[2]}"
        now = self.clock()
        if self.last_report is None:
            self.write(text)
            self.last_report = now
            return
        self.repeated += 1
        if now - self.last_report >= 30:
            self.flush()
            self.last_report = now

    def flush(self) -> None:
        if self.repeated:
            self.write(f"Dev Tunnel SSH flow control: {self.repeated} additional send-window waits; "
                       f"latest channel/local-remote={self.latest_channel}. "
                       "This is a transport channel, not an AgentLink chat ID.")
            self.repeated = 0


@dataclass(frozen=True)
class DevTunnelConfig:
    cli_path: str
    tunnel_id: str
    local_port: int
    connect_token: str
    https_url: str
    websocket_endpoint: str


@dataclass
class DevTunnelHost:
    config: DevTunnelConfig
    _stopping: threading.Event
    _supervisor: threading.Thread

    def stop(self) -> None:
        self._stopping.set()
        self._supervisor.join()


@dataclass
class _HostProcess:
    process: subprocess.Popen[str]
    output_thread: threading.Thread
    changed: threading.Event
    https_url: str | None = None
    failed: bool = False
    unauthorized: bool = False

    def stop(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=10)
        if self.output_thread.is_alive():
            self.output_thread.join(timeout=2)


class CommandRunner(Protocol):
    def __call__(self, args: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
        ...


class CommandExists(Protocol):
    def __call__(self, command: str) -> str | None:
        ...


class DevTunnelAuthError(RuntimeError):
    pass


class DevTunnelConflictError(RuntimeError):
    pass


def _has_auth_error(result: subprocess.CompletedProcess[str]) -> bool:
    return _contains_auth_error(result.stdout + "\n" + result.stderr)


def _contains_auth_error(output: str) -> bool:
    output = output.lower()
    return any(marker in output for marker in (
        "token expired", "token has expired", "unauthorized", "not authorized", "anonymous",
        "not permitted", "not authenticated", "authentication required", "not logged in",
    ))


def _login_guidance(cli_path: str) -> str:
    command = '& "' + cli_path.replace("`", "``").replace("$", "`$").replace('"', '`"') + '" user login -d'
    return (
        "Dev Tunnel login expired or access was rejected. "
        f"Run `{command}` in PowerShell to sign in again with an account that can access the tunnel, "
        "then retry bridge startup. Add `--github` for a GitHub account, or `--entra` for Microsoft; "
        "use the same provider and account as the phone."
    )


def _raise_for_auth_error(cli_path: str, result: subprocess.CompletedProcess[str]) -> None:
    if result.returncode != 0 and _has_auth_error(result):
        raise DevTunnelAuthError(_login_guidance(cli_path))


def default_runner(args: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def default_tunnel_id() -> str:
    host = socket.gethostname().lower()
    name = re.sub(r"[^a-z0-9-]", "-", host).strip("-")[:32] or "computer"
    suffix = hashlib.sha256(host.encode()).hexdigest()[:8]
    return f"{DEFAULT_TUNNEL_ID}-{name}-{suffix}"


def ensure_devtunnel_cli(
    bridge_root: Path,
    runner: CommandRunner = default_runner,
    command_exists: CommandExists = shutil.which,
) -> str:
    if sys.platform == "win32" and (local_app_data := os.getenv("LOCALAPPDATA")):
        installed_cli = Path(local_app_data) / "AgentLink" / "Tools" / "devtunnel.exe"
        if installed_cli.is_file():
            return str(installed_cli.resolve())

    existing = command_exists("devtunnel")
    if existing:
        existing_path = Path(existing)
        if existing_path.is_absolute():
            return str(existing_path)
        cwd_cli = Path.cwd() / existing_path
        if cwd_cli.exists():
            return str(cwd_cli.resolve())
        return existing

    repo_cli = bridge_root.parent / ("devtunnel.exe" if sys.platform == "win32" else "devtunnel")
    if repo_cli.is_file():
        return str(repo_cli.resolve())

    local_cli = bridge_root / ".tools" / ("devtunnel.exe" if sys.platform == "win32" else "devtunnel")
    if local_cli.exists():
        return str(local_cli.resolve())

    if sys.platform != "win32":
        raise RuntimeError("Install the devtunnel CLI first: https://learn.microsoft.com/azure/developer/dev-tunnels/get-started")

    local_cli.parent.mkdir(parents=True, exist_ok=True)
    print(f"Downloading devtunnel CLI to {local_cli}...", flush=True)
    urllib.request.urlretrieve(DEV_TUNNEL_DOWNLOAD_URL_WINDOWS_X64, local_cli)
    return str(local_cli)


def ensure_devtunnel_login(
    cli_path: str, runner: CommandRunner = default_runner, login_provider: str | None = None,
) -> None:
    if login_provider not in (None, "github", "microsoft"):
        raise ValueError("Unsupported Dev Tunnel login provider.")
    show = runner([cli_path, "user", "show"], 30)
    if login_provider is None and show.returncode == 0 and not _has_auth_error(show):
        return

    print("Dev Tunnel login required. Starting device-code login...", flush=True)
    args = [cli_path, "user", "login", "-d"]
    if login_provider is not None:
        args.append("--github" if login_provider == "github" else "--entra")
    login = subprocess.run(args, check=False)
    if login.returncode != 0:
        raise DevTunnelAuthError("devtunnel user login failed. " + _login_guidance(cli_path))


def create_or_reuse_tunnel(cli_path: str, tunnel_id: str, runner: CommandRunner = default_runner) -> str:
    show = runner([cli_path, "show", tunnel_id], 30)
    _raise_for_auth_error(cli_path, show)
    shown_id = parse_tunnel_id(show.stdout)
    if show.returncode == 0 and shown_id is not None:
        return shown_id

    visible_id = find_visible_tunnel_id(cli_path, tunnel_id, runner)
    if visible_id is not None:
        return visible_id

    create = runner([cli_path, "create", tunnel_id], 60)
    _raise_for_auth_error(cli_path, create)
    if create.returncode != 0:
        output = (create.stdout + "\n" + create.stderr).lower()
        if "conflict with existing entity" in output or "already exists" in output:
            visible_id = find_visible_tunnel_id(cli_path, tunnel_id, runner)
            if visible_id is not None:
                return visible_id
            raise DevTunnelConflictError(
                f"Dev Tunnel ID `{tunnel_id}` is already taken but is not visible to this account. "
                "Retry with a unique ID, for example "
                "`android-acp-bridge start --transport devtunnel --devtunnel-id agentlink-myname-devbox`."
            )
        raise RuntimeError(_command_error("devtunnel create", create))
    created_id = parse_tunnel_id(create.stdout)
    if created_id is not None:
        return created_id

    show_created = runner([cli_path, "show", tunnel_id], 30)
    _raise_for_auth_error(cli_path, show_created)
    if show_created.returncode != 0:
        raise RuntimeError(_command_error("devtunnel show", show_created))
    return parse_tunnel_id(show_created.stdout) or tunnel_id


def find_visible_tunnel_id(cli_path: str, tunnel_id: str, runner: CommandRunner = default_runner) -> str | None:
    tunnels = runner([cli_path, "list"], 30)
    _raise_for_auth_error(cli_path, tunnels)
    if tunnels.returncode != 0:
        return None
    for visible_id in parse_list_tunnel_ids(tunnels.stdout):
        if visible_id == tunnel_id or visible_id.startswith(f"{tunnel_id}."):
            return visible_id
    return None


def ensure_tunnel_port(cli_path: str, tunnel_id: str, port: int, runner: CommandRunner = default_runner) -> None:
    create_port = runner([cli_path, "port", "create", tunnel_id, "-p", str(port), "--protocol", "http"], 60)
    _raise_for_auth_error(cli_path, create_port)
    if create_port.returncode == 0:
        return

    output = (create_port.stdout + "\n" + create_port.stderr).lower()
    if "already" in output or "exists" in output or "conflict" in output:
        return
    raise RuntimeError(_command_error("devtunnel port create", create_port))


def issue_connect_token(cli_path: str, tunnel_id: str, runner: CommandRunner = default_runner) -> str:
    token = runner([cli_path, "token", tunnel_id, "--scopes", "connect"], 30)
    _raise_for_auth_error(cli_path, token)
    if token.returncode != 0:
        raise RuntimeError(_command_error("devtunnel token", token))
    return parse_connect_token(token.stdout)


def _launch_host(cli_path: str, tunnel_id: str, local_port: int) -> _HostProcess:
    process = subprocess.Popen(
        [cli_path, "host", tunnel_id],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    def drain_output(stream: TextIO) -> None:
        output = _TunnelOutput(lambda text: print(text, flush=True))
        try:
            with stream:
                for line in stream:
                    output.line(line)
                    if line.strip().lower().startswith("devtunnel: error connecting host tunnel session:"):
                        host.unauthorized |= _contains_auth_error(line)
                        host.failed = True
                        host.changed.set()
                    elif host.https_url is None:
                        parsed = parse_host_url(line, local_port)
                        if parsed is not None:
                            host.https_url = parsed
                            host.changed.set()
        finally:
            output.flush()
            host.failed = True
            host.changed.set()

    assert process.stdout is not None
    output_thread = threading.Thread(target=drain_output, args=(process.stdout,), daemon=True)
    host = _HostProcess(process, output_thread, threading.Event())
    output_thread.start()
    return host


def _wait_for_host(host: _HostProcess, cli_path: str, stopping: threading.Event, timeout: float) -> str:
    deadline = time.monotonic() + timeout
    while not stopping.is_set():
        if host.failed:
            if host.unauthorized:
                raise DevTunnelAuthError(_login_guidance(cli_path))
            raise RuntimeError("Dev Tunnel host disconnected before it became ready.")
        if host.https_url is not None:
            return host.https_url
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        host.changed.wait(min(0.25, remaining))
    raise RuntimeError("Dev Tunnel host did not become ready.")


def _supervise_host(
    host: _HostProcess, config: DevTunnelConfig, stopping: threading.Event, timeout: float,
) -> None:
    attempts = 0
    ready_since = time.monotonic()
    try:
        while not stopping.is_set():
            if not host.failed and host.process.poll() is None:
                stopping.wait(0.25)
                continue
            host.stop()
            if stopping.is_set():
                return
            if time.monotonic() - ready_since >= HOST_STABLE_SECONDS:
                attempts = 0
            while attempts < len(HOST_RETRY_DELAYS):
                delay = HOST_RETRY_DELAYS[attempts]
                attempts += 1
                print(f"Dev Tunnel host disconnected; restarting in {delay}s. Bridge stays running.", flush=True)
                if stopping.wait(delay):
                    return
                try:
                    host = _launch_host(config.cli_path, config.tunnel_id, config.local_port)
                    if _wait_for_host(host, config.cli_path, stopping, timeout) != config.https_url:
                        host.stop()
                        print("Dev Tunnel endpoint changed. Restart the Bridge to use the new endpoint.", flush=True)
                        return
                except DevTunnelAuthError as exc:
                    print(str(exc), flush=True)
                    return
                except (OSError, RuntimeError):
                    host.stop()
                    if stopping.is_set():
                        return
                    continue
                ready_since = time.monotonic()
                print("Dev Tunnel host restarted at the same endpoint.", flush=True)
                break
            else:
                print("Dev Tunnel recovery exhausted. Bridge stays running; check the tunnel CLI and restart the Bridge.",
                      flush=True)
                return
    finally:
        host.stop()


def start_devtunnel_host(
    *,
    cli_path: str,
    tunnel_id: str,
    local_port: int,
    connect_token: str,
    startup_timeout_seconds: int = 60,
) -> DevTunnelHost:
    stopping = threading.Event()
    host = _launch_host(cli_path, tunnel_id, local_port)
    try:
        https_url = _wait_for_host(host, cli_path, stopping, startup_timeout_seconds)
    except BaseException:
        host.stop()
        raise

    config = DevTunnelConfig(
        cli_path=cli_path,
        tunnel_id=tunnel_id,
        local_port=local_port,
        connect_token=connect_token,
        https_url=https_url,
        websocket_endpoint=to_websocket_endpoint(https_url),
    )
    supervisor = threading.Thread(
        target=_supervise_host, args=(host, config, stopping, startup_timeout_seconds),
        name="devtunnel-supervisor", daemon=True,
    )
    supervisor.start()
    return DevTunnelHost(config, stopping, supervisor)


def setup_devtunnel(
    *,
    bridge_root: Path,
    tunnel_id: str,
    local_port: int,
    cli_path: str | None = None,
    runner: CommandRunner = default_runner,
    login_provider: str | None = None,
) -> DevTunnelHost:
    resolved_cli = cli_path or ensure_devtunnel_cli(bridge_root, runner)
    ensure_devtunnel_login(resolved_cli, runner, login_provider)
    resolved_tunnel_id = create_or_reuse_tunnel(resolved_cli, tunnel_id, runner)
    ensure_tunnel_port(resolved_cli, resolved_tunnel_id, local_port, runner)
    for args in (
        [resolved_cli, "update", resolved_tunnel_id, "--add-labels", "agentlink"],
        [resolved_cli, "port", "update", resolved_tunnel_id, "-p", str(local_port), "--add-labels", "agentlink"],
    ):
        labelled = runner(args, 60)
        _raise_for_auth_error(resolved_cli, labelled)
        if labelled.returncode != 0:
            raise RuntimeError(_command_error("devtunnel discovery labels", labelled))
    connect_token = issue_connect_token(resolved_cli, resolved_tunnel_id, runner)
    print("Starting private Dev Tunnel host...", flush=True)
    return start_devtunnel_host(
        cli_path=resolved_cli,
        tunnel_id=resolved_tunnel_id,
        local_port=local_port,
        connect_token=connect_token,
    )


def parse_host_url(output: str, port: int) -> str | None:
    pattern = re.compile(r"https://[^\s]+-" + re.escape(str(port)) + r"\.[^\s/]+\.devtunnels\.ms/?")
    match = pattern.search(output)
    if match:
        return match.group(0).rstrip("/")
    fallback = re.search(r"https://[^\s]+\.devtunnels\.ms/?", output)
    return fallback.group(0).rstrip("/") if fallback else None


def parse_tunnel_id(output: str) -> str | None:
    for line in output.splitlines():
        match = re.match(r"\s*Tunnel ID\s*:\s*(\S+)", line)
        if match:
            return match.group(1)
    return None


def parse_list_tunnel_ids(output: str) -> list[str]:
    ids: list[str] = []
    for line in output.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("Found ") or stripped.startswith("Tunnel ID") or set(stripped) == {"-"}:
            continue
        first_column = stripped.split(maxsplit=1)[0]
        if "." in first_column:
            ids.append(first_column)
    return ids


def to_websocket_endpoint(https_url: str) -> str:
    url = https_url.strip().rstrip("/")
    if not url.startswith("https://"):
        raise ValueError("Dev Tunnel URL must start with https://.")
    return "wss://" + url.removeprefix("https://")


def parse_connect_token(output: str) -> str:
    jwt_match = re.search(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", output)
    if jwt_match:
        return jwt_match.group(0)

    lines = [line.strip() for line in output.splitlines() if line.strip()]
    if not lines:
        raise RuntimeError("devtunnel token did not print a connect token.")
    return lines[-1]


def _command_error(command_name: str, completed: subprocess.CompletedProcess[str]) -> str:
    output = (completed.stderr or completed.stdout or "").strip()
    return f"{command_name} failed with exit code {completed.returncode}: {output}"
