from __future__ import annotations

import subprocess
import io
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from android_acp_bridge import devtunnel
from android_acp_bridge.devtunnel import (
    _TunnelOutput,
    DevTunnelAuthError,
    DevTunnelConflictError,
    create_or_reuse_tunnel,
    default_tunnel_id,
    ensure_devtunnel_login,
    ensure_devtunnel_cli,
    ensure_tunnel_port,
    find_visible_tunnel_id,
    issue_connect_token,
    parse_connect_token,
    parse_host_url,
    parse_list_tunnel_ids,
    parse_tunnel_id,
    setup_devtunnel,
    start_devtunnel_host,
    to_websocket_endpoint,
)


class DevTunnelTests(unittest.TestCase):
    def launch_host_scripts(self, *scripts: str):
        popen = subprocess.Popen
        scripts = iter(scripts)

        def launch(command, **kwargs):
            self.assertEqual(command, ["devtunnel", "host", "agentlink.jpe1"])
            return popen([sys.executable, "-u", "-c", next(scripts)], **kwargs)

        return patch.object(devtunnel.subprocess, "Popen", side_effect=launch)

    def test_cli_relay_reconnect_does_not_replace_healthy_host(self):
        script = (
            "print('https://agentlink-4317.jpe1.devtunnels.ms')\n"
            "print('Connection to host tunnel relay closed. Reconnecting.')\n"
            "print('Connection to host tunnel relay restored.')\n"
            "import time; time.sleep(30)"
        )
        restored = threading.Event()
        with (
            self.launch_host_scripts(script) as launch,
            patch.object(devtunnel, "print", create=True,
                         side_effect=lambda line, **_kwargs: "relay restored" in line and restored.set()),
        ):
            host = start_devtunnel_host(cli_path="devtunnel", tunnel_id="agentlink.jpe1", local_port=4317,
                                       connect_token="private", startup_timeout_seconds=5)
            try:
                self.assertTrue(restored.wait(5))
                self.assertTrue(host._supervisor.is_alive())
            finally:
                host.stop()
            self.assertEqual(launch.call_count, 1)

    def test_fatal_reconnect_error_restarts_only_host_at_same_endpoint(self):
        ready = "print('https://agentlink-4317.jpe1.devtunnels.ms', flush=True)\n"
        fail = (
            "print('Connection to host tunnel relay closed. Reconnecting.')\n"
            "import time; time.sleep(0.5)\n"
            "print('devtunnel: Error connecting host tunnel session: Not authorizedUnauthorized. "
            "Refreshing tunnel access token failed')\n"
            "time.sleep(30)"
        )
        restored = threading.Event()

        def report(line, **_kwargs):
            if "restarted at the same endpoint" in line:
                restored.set()

        with (
            self.launch_host_scripts(ready + fail, ready + "import time; time.sleep(30)") as launch,
            patch.object(devtunnel, "HOST_RETRY_DELAYS", (0,)),
            patch.object(devtunnel, "print", side_effect=report, create=True),
        ):
            host = start_devtunnel_host(cli_path="devtunnel", tunnel_id="agentlink.jpe1", local_port=4317,
                                       connect_token="existing-connect-token", startup_timeout_seconds=5)
            try:
                self.assertTrue(restored.wait(5))
                self.assertEqual(launch.call_count, 2)
                self.assertEqual(host.config.connect_token, "existing-connect-token")
            finally:
                host.stop()
            self.assertEqual(launch.call_count, 2)

    def test_unauthorized_replacement_stops_retrying_and_prints_login_command(self):
        ready = "print('https://agentlink-4317.jpe1.devtunnels.ms')\n"
        lines = []
        with (
            self.launch_host_scripts(
                ready + "import time; time.sleep(0.5)",
                "print('devtunnel: Error connecting host tunnel session: Not authorized')",
            ) as launch,
            patch.object(devtunnel, "HOST_RETRY_DELAYS", (0, 0, 0)),
            patch.object(devtunnel, "print", side_effect=lambda line, **_kwargs: lines.append(line), create=True),
        ):
            host = start_devtunnel_host(cli_path="devtunnel", tunnel_id="agentlink.jpe1", local_port=4317,
                                       connect_token="private", startup_timeout_seconds=5)
            try:
                host._supervisor.join(timeout=5)
                self.assertFalse(host._supervisor.is_alive())
                self.assertEqual(launch.call_count, 2)
                self.assertTrue(any('user login -d' in line for line in lines))
            finally:
                host.stop()

    def test_window_waits_are_counted_across_channels_without_hiding_other_errors(self):
        lines = []
        now = [0.0]
        output = _TunnelOutput(lines.append, lambda: now[0])
        first = ("ClientSSH: SshChannel(Type: forwarded-tcpip, Id: 0, RemoteId: 0) "
                 "send window is full. Waiting for window adjustment before sending.")
        output.line(first + "\n")
        for _ in range(1000):
            output.line(first.replace("Id: 0", "Id: 2"))
        output.line("ERROR: tunnel disconnected\n")
        self.assertEqual(lines, [first, "ERROR: tunnel disconnected"])
        now[0] = 30
        output.line(first)
        self.assertIn("1001 additional", lines[-1])
        output.line(first)
        output.flush()
        self.assertIn("1 additional", lines[-1])
        self.assertEqual(len(lines), 4)

    def test_parse_host_url_prefers_requested_port(self) -> None:
        output = "Hosting port 4317 at https://abc123-4317.usw2.devtunnels.ms/"

        self.assertEqual(parse_host_url(output, 4317), "https://abc123-4317.usw2.devtunnels.ms")

    def test_parse_host_url_falls_back_to_any_devtunnel_url(self) -> None:
        output = "Available at https://abc123.usw2.devtunnels.ms/"

        self.assertEqual(parse_host_url(output, 4317), "https://abc123.usw2.devtunnels.ms")

    def test_parse_tunnel_id_from_show_output(self) -> None:
        output = "Tunnel service cluster    : jpe1\nTunnel ID             : agentlink.jpe1\nPorts                 : 0"

        self.assertEqual(parse_tunnel_id(output), "agentlink.jpe1")

    def test_parse_list_tunnel_ids(self) -> None:
        output = """
Found 2 tunnels.

Tunnel ID                           Host Connections     Labels                    Ports                Expiration                Description
agentlink.jpe1                      0                                              1                    29.4 days
agentlink-cpc-peixi-3hwbj.jpe1      0                                              0                    30 days
        """

        self.assertEqual(parse_list_tunnel_ids(output), ["agentlink.jpe1", "agentlink-cpc-peixi-3hwbj.jpe1"])

    def test_to_websocket_endpoint_converts_https(self) -> None:
        self.assertEqual(to_websocket_endpoint("https://abc123-4317.usw2.devtunnels.ms/"), "wss://abc123-4317.usw2.devtunnels.ms")

    def test_to_websocket_endpoint_rejects_non_https(self) -> None:
        with self.assertRaises(ValueError):
            to_websocket_endpoint("http://abc123-4317.usw2.devtunnels.ms")

    def test_parse_connect_token_extracts_jwt(self) -> None:
        token = "aaa.bbb.ccc"

        self.assertEqual(parse_connect_token(f"Tunnel access token:\n{token}\n"), token)

    def test_parse_connect_token_uses_last_non_empty_line(self) -> None:
        self.assertEqual(parse_connect_token("token:\nopaque-token\n"), "opaque-token")

    def test_create_or_reuse_tunnel_skips_existing_tunnel(self) -> None:
        commands: list[list[str]] = []

        def runner(args: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
            commands.append(args)
            return subprocess.CompletedProcess(args, 0, "Tunnel ID             : agentlink.jpe1", "")

        tunnel_id = create_or_reuse_tunnel("devtunnel", "agentlink", runner)

        self.assertEqual(tunnel_id, "agentlink.jpe1")
        self.assertEqual(commands, [["devtunnel", "show", "agentlink"]])

    def test_create_or_reuse_tunnel_creates_missing_tunnel(self) -> None:
        commands: list[list[str]] = []

        def runner(args: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
            commands.append(args)
            if args[1] == "show":
                stdout = "Tunnel ID             : agentlink.jpe1" if len(commands) > 2 else ""
                return subprocess.CompletedProcess(args, 1 if len(commands) == 1 else 0, stdout, "")
            return subprocess.CompletedProcess(args, 0, "", "")

        tunnel_id = create_or_reuse_tunnel("devtunnel", "agentlink", runner)

        self.assertEqual(tunnel_id, "agentlink.jpe1")
        self.assertEqual(commands, [["devtunnel", "show", "agentlink"], ["devtunnel", "list"], ["devtunnel", "create", "agentlink"], ["devtunnel", "show", "agentlink"]])

    def test_create_or_reuse_tunnel_uses_visible_cluster_id_from_list(self) -> None:
        commands: list[list[str]] = []

        def runner(args: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
            commands.append(args)
            if args[1] == "show":
                return subprocess.CompletedProcess(args, 1, "", "Tunnel not found")
            if args[1] == "list":
                return subprocess.CompletedProcess(args, 0, "agentlink-cpc-peixi-3hwbj.jpe1      0      0      30 days", "")
            raise AssertionError(f"unexpected command: {args}")

        tunnel_id = create_or_reuse_tunnel("devtunnel", "agentlink-cpc-peixi-3hwbj", runner)

        self.assertEqual(tunnel_id, "agentlink-cpc-peixi-3hwbj.jpe1")
        self.assertEqual(commands, [["devtunnel", "show", "agentlink-cpc-peixi-3hwbj"], ["devtunnel", "list"]])

    def test_create_or_reuse_tunnel_does_not_trust_zero_exit_without_tunnel_id(self) -> None:
        commands: list[list[str]] = []

        def runner(args: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
            commands.append(args)
            if args[1] == "show":
                return subprocess.CompletedProcess(args, 0, "Tunnel not found in jpe1: agentlink-cpc-peixi-3hwbj", "")
            if args[1] == "list":
                return subprocess.CompletedProcess(args, 0, "agentlink-cpc-peixi-3hwbj.jpe1      0      0      30 days", "")
            raise AssertionError(f"unexpected command: {args}")

        tunnel_id = create_or_reuse_tunnel("devtunnel", "agentlink-cpc-peixi-3hwbj", runner)

        self.assertEqual(tunnel_id, "agentlink-cpc-peixi-3hwbj.jpe1")

    def test_setup_devtunnel_uses_resolved_cluster_tunnel_id(self) -> None:
        commands: list[list[str]] = []

        def runner(args: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
            commands.append(args)
            if args[1:] == ["user", "show"]:
                return subprocess.CompletedProcess(args, 0, "User: test", "")
            if args[1:] == ["show", "agentlink"]:
                return subprocess.CompletedProcess(args, 0, "Tunnel ID             : agentlink.jpe1", "")
            if args[1:4] == ["port", "create", "agentlink.jpe1"]:
                return subprocess.CompletedProcess(args, 0, "", "")
            if "--add-labels" in args:
                return subprocess.CompletedProcess(args, 0, "", "")
            if args[1:] == ["token", "agentlink.jpe1", "--scopes", "connect"]:
                return subprocess.CompletedProcess(args, 0, "aaa.bbb.ccc", "")
            raise AssertionError(f"unexpected command: {args}")

        import android_acp_bridge.devtunnel as devtunnel

        original_start_host = devtunnel.start_devtunnel_host
        try:
            devtunnel.start_devtunnel_host = lambda **kwargs: type(  # type: ignore[assignment]
                "FakeHost",
                (),
                {
                    "config": type(
                        "FakeConfig",
                        (),
                        {
                            "connect_token": kwargs["connect_token"],
                            "websocket_endpoint": "wss://agentlink-4317.jpe1.devtunnels.ms",
                        },
                    )(),
                    "process": None,
                    "output_thread": None,
                    "stop": lambda self: None,
                },
            )()
            setup_devtunnel(bridge_root=Path("."), tunnel_id="agentlink", local_port=4317, cli_path="devtunnel", runner=runner)
        finally:
            devtunnel.start_devtunnel_host = original_start_host  # type: ignore[assignment]

        self.assertIn(["devtunnel", "port", "create", "agentlink.jpe1", "-p", "4317", "--protocol", "http"], commands)
        self.assertIn(["devtunnel", "token", "agentlink.jpe1", "--scopes", "connect"], commands)
        self.assertIn(["devtunnel", "update", "agentlink.jpe1", "--add-labels", "agentlink"], commands)
        self.assertIn(["devtunnel", "port", "update", "agentlink.jpe1", "-p", "4317", "--add-labels", "agentlink"], commands)

    def test_create_or_reuse_tunnel_reports_anonymous_create_denial(self) -> None:
        def runner(args: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
            if args[1] == "show":
                return subprocess.CompletedProcess(args, 1, "", "")
            return subprocess.CompletedProcess(args, 3, "", "Unauthorized tunnel creation access: Anonymous does not have 'create' access scope.")

        with self.assertRaises(DevTunnelAuthError) as error:
            create_or_reuse_tunnel("devtunnel", "agentlink", runner)
        self.assertIn('& "devtunnel" user login -d', str(error.exception))

    def test_expired_login_at_show_does_not_attempt_tunnel_creation(self) -> None:
        commands: list[list[str]] = []
        cli = r"C:\Tools with spaces\devtunnel.exe"

        def runner(args: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
            commands.append(args)
            return subprocess.CompletedProcess(args, 3, "", "Login token expired.")

        with self.assertRaises(DevTunnelAuthError) as error:
            create_or_reuse_tunnel(cli, "agentlink", runner)
        self.assertEqual(commands, [[cli, "show", "agentlink"]])
        self.assertIn(f'& "{cli}" user login -d', str(error.exception))

    def test_expired_login_at_create_is_an_auth_error(self) -> None:
        def runner(args: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
            if args[1] == "show":
                return subprocess.CompletedProcess(args, 1, "", "Tunnel not found")
            if args[1] == "list":
                return subprocess.CompletedProcess(args, 0, "", "")
            return subprocess.CompletedProcess(args, 3, "", "Login token expired.")

        with self.assertRaises(DevTunnelAuthError):
            create_or_reuse_tunnel("devtunnel", "agentlink", runner)

    def test_expired_login_is_not_swallowed_in_other_setup_commands(self) -> None:
        def runner(args: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(args, 3, "Login token expired. private-output", "")

        for operation in (
            lambda: find_visible_tunnel_id("devtunnel", "agentlink", runner),
            lambda: ensure_tunnel_port("devtunnel", "agentlink", 4317, runner),
            lambda: issue_connect_token("devtunnel", "agentlink", runner),
        ):
            with self.subTest(operation=operation), self.assertRaises(DevTunnelAuthError) as error:
                operation()
            self.assertNotIn("private-output", str(error.exception))

    def test_expired_user_show_requires_interactive_login_even_on_zero_exit(self) -> None:
        def runner(args: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(args, 0, "Login token expired.", "")

        with patch("android_acp_bridge.devtunnel.subprocess.run") as login:
            login.return_value = subprocess.CompletedProcess([], 0)
            ensure_devtunnel_login("devtunnel", runner)
            login.assert_called_once_with(["devtunnel", "user", "login", "-d"], check=False)

    def test_auth_failure_exits_start_cleanly_without_traceback(self) -> None:
        from android_acp_bridge.main import main

        with (
            patch("android_acp_bridge.main.setup_devtunnel", side_effect=DevTunnelAuthError("Sign in again.")),
            patch("sys.stderr", new_callable=io.StringIO) as stderr,
        ):
            self.assertEqual(main(["start"]), 1)
        self.assertEqual(stderr.getvalue(), "Sign in again.\n")

    def test_create_or_reuse_tunnel_reports_id_conflict(self) -> None:
        def runner(args: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
            if args[1] == "show":
                return subprocess.CompletedProcess(args, 1, "", "")
            return subprocess.CompletedProcess(args, 1, "", "Conflict with existing entity. Retry tunnel operation.")

        with self.assertRaises(DevTunnelConflictError):
            create_or_reuse_tunnel("devtunnel", "agentlink", runner)

    def test_default_tunnel_id_is_agentlink_prefixed(self) -> None:
        with patch("android_acp_bridge.devtunnel.socket.gethostname", return_value="PC.ONE"):
            first = default_tunnel_id()
            self.assertRegex(first, r"^agentlink-pc-one-[a-f0-9]{8}$")
            self.assertEqual(first, default_tunnel_id())
        with patch("android_acp_bridge.devtunnel.socket.gethostname", return_value="PC.TWO"):
            self.assertNotEqual(first, default_tunnel_id())

    def test_explicit_login_selects_same_provider_as_phone(self) -> None:
        for provider, flag in (("github", "--github"), ("microsoft", "--entra")):
            with self.subTest(provider=provider), patch("android_acp_bridge.devtunnel.subprocess.run") as login:
                login.return_value = subprocess.CompletedProcess([], 0)
                ensure_devtunnel_login("devtunnel", lambda args, timeout: subprocess.CompletedProcess(args, 0, "User", ""), provider)
                login.assert_called_once_with(["devtunnel", "user", "login", "-d", flag], check=False)

    def test_ensure_devtunnel_login_treats_anonymous_show_as_logged_out(self) -> None:
        commands: list[list[str]] = []

        def runner(args: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
            commands.append(args)
            return subprocess.CompletedProcess(args, 0, "Anonymous", "")

        original_run = subprocess.run
        try:
            subprocess.run = lambda args, check=False: subprocess.CompletedProcess(args, 0)  # type: ignore[assignment]
            ensure_devtunnel_login("devtunnel", runner)
        finally:
            subprocess.run = original_run  # type: ignore[assignment]

        self.assertEqual(commands, [["devtunnel", "user", "show"]])

    def test_ensure_tunnel_port_ignores_existing_port(self) -> None:
        def runner(args: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(args, 1, "", "port already exists")

        ensure_tunnel_port("devtunnel", "agentlink", 4317, runner)

    def test_issue_connect_token_runs_connect_scope_command(self) -> None:
        commands: list[list[str]] = []

        def runner(args: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
            commands.append(args)
            return subprocess.CompletedProcess(args, 0, "aaa.bbb.ccc", "")

        self.assertEqual(issue_connect_token("devtunnel", "agentlink", runner), "aaa.bbb.ccc")
        self.assertEqual(commands, [["devtunnel", "token", "agentlink", "--scopes", "connect"]])

    def test_ensure_devtunnel_cli_uses_local_tool(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir, patch.dict(devtunnel.os.environ, {"LOCALAPPDATA": ""}):
            bridge_root = Path(temp_dir)
            local_cli = bridge_root / ".tools" / ("devtunnel.exe" if sys.platform == "win32" else "devtunnel")
            local_cli.parent.mkdir()
            local_cli.write_text("", encoding="utf-8")

            self.assertEqual(ensure_devtunnel_cli(bridge_root, command_exists=lambda _command: None), str(local_cli.resolve()))

    def test_ensure_devtunnel_cli_uses_repo_root_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir, patch.dict(devtunnel.os.environ, {"LOCALAPPDATA": ""}):
            repo_root = Path(temp_dir)
            bridge_root = repo_root / "bridge"
            bridge_root.mkdir()
            repo_cli = repo_root / ("devtunnel.exe" if sys.platform == "win32" else "devtunnel")
            repo_cli.write_text("", encoding="utf-8")

            self.assertEqual(ensure_devtunnel_cli(bridge_root, command_exists=lambda _command: None), str(repo_cli.resolve()))

    def test_ensure_devtunnel_cli_prefers_installed_tool_over_repo_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir, patch.dict(devtunnel.os.environ, {"LOCALAPPDATA": ""}):
            repo_root = Path(temp_dir)
            bridge_root = repo_root / "bridge"
            bridge_root.mkdir()
            repo_cli = repo_root / ("devtunnel.exe" if sys.platform == "win32" else "devtunnel")
            repo_cli.write_text("", encoding="utf-8")

            path_cli = repo_root / "bin" / repo_cli.name
            self.assertEqual(ensure_devtunnel_cli(bridge_root, command_exists=lambda _command: str(path_cli)),
                             str(path_cli))
            installed = repo_root / "AgentLink" / "Tools" / "devtunnel.exe"
            installed.parent.mkdir(parents=True)
            installed.touch()
            with patch.object(devtunnel.sys, "platform", "win32"), patch.dict(devtunnel.os.environ, {"LOCALAPPDATA": temp_dir}):
                self.assertEqual(ensure_devtunnel_cli(bridge_root, command_exists=lambda _command: str(path_cli)),
                                 str(installed.resolve()))


if __name__ == "__main__":
    unittest.main()
