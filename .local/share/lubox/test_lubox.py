"""Offline regression tests. No container engine, network or host services needed."""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import tarfile
import tempfile
from pathlib import Path
import shlex
import socket
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

script = Path(__file__).resolve().parents[2] / "bin" / "lubox"
loader = importlib.machinery.SourceFileLoader("lubox", str(script))
lubox = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
sys.modules[loader.name] = lubox
loader.exec_module(lubox)


class LuboxTests(unittest.TestCase):
    def setUp(self):
        self.engine = Mock(spec=lubox.Engine)
        self.engine.name = "podman"
        self.engine.argv.side_effect = lambda argv: ["podman", *argv]
        self.box = lubox.ContainerManager(self.engine, lubox.HostIdentity.load(), Mock())
        self.enterContext(contextlib.redirect_stderr(io.StringIO()))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def agent_socket(self, path):
        agent = self.enterContext(socket.socket(socket.AF_UNIX))
        agent.bind(str(path))
        agent.listen()
        return str(path)

    def default_fixture(self):
        state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.box.paths = lubox.LuboxPaths(state, state, state, state)
        self.enterContext(patch.object(lubox.LuboxPaths, "load", return_value=self.box.paths))
        self.enterContext(patch.object(lubox.Engine, "select", return_value=self.engine))
        self.enterContext(patch.object(lubox, "inside_lubox_container", return_value=False))
        self.enterContext(patch.object(lubox, "is_macos", return_value=False))
        self.engine.list_lubox_names.side_effect = lambda: list(self.containers)
        self.engine.inspect_containers.side_effect = lambda names: {n: self.containers[n] for n in names}
        self.containers = {}
        return self.enterContext(patch.object(lubox.ContainerManager, "enter", return_value=0))

    def add_box(self, name, created, cname=None):
        self.containers[cname or lubox.container_name(name)] = {
            "Created": created, "State": {"Status": "exited"},
            "Config": {"Labels": {"dev.lubox": "1", "dev.lubox.name": name}},
        }

    def test_optional_default_is_silent_only_when_empty(self):
        enter = self.default_fixture()
        self.assertEqual(lubox.main(["enter-default", "--try"]), 0)
        self.assertEqual(sys.stdout.getvalue() + sys.stderr.getvalue(), "")
        self.assertNotEqual(lubox.main(["enter-default"]), 0)
        self.assertIn("lubox create", sys.stderr.getvalue())
        enter.assert_not_called()
        self.engine.list_lubox_names.side_effect = lubox.CommandError(["podman", "ps"], 1, "engine unavailable")
        self.assertNotEqual(lubox.main(["enter-default", "--try"]), 0)
        self.assertIn("engine unavailable", sys.stderr.getvalue())

    def test_default_survives_rebuild_then_promotes_oldest_remaining(self):
        enter = self.default_fixture()
        self.add_box("alpha", "2026-03-01T10:00:00Z")
        self.add_box("zulu", "2026-01-01T10:00:00+01:00")
        self.add_box("beta", "2026-02-01T10:00:00Z")
        self.add_box("backup", "2025-01-01T10:00:00Z", lubox.container_name("backup") + "-before-reconfigure-1")
        self.add_box("other", "2024-01-01T10:00:00Z", "lubox-another-account-other")
        self.assertEqual(lubox.main(["enter-default"]), 0)
        enter.assert_called_once_with("zulu", [], fast=True)
        self.add_box("zulu", "2026-04-01T10:00:00Z")
        self.assertEqual(self.box.default_name(), "zulu")
        del self.containers[lubox.container_name("zulu")]
        enter.return_value = 17
        self.assertEqual(lubox.main(["enter-default", "--try"]), 17)
        enter.assert_called_with("beta", [], fast=True)
        self.containers.clear()
        self.assertIsNone(self.box.default_name())

    def test_terminal_falls_back_only_before_enter(self):
        enter = self.default_fixture()
        self.assertNotEqual(lubox.main(["enter-default", "--terminal"]), 0)
        self.add_box("work", "2026-03-01T10:00:00Z")
        for status in (0, 17):
            enter.return_value = status
            self.assertEqual(lubox.main(["enter-default", "--terminal"]), 0)
            enter.assert_called_with("work", [], fast=False)
            self.assertEqual(lubox.main(["enter-default", "--try"]), status)

    @unittest.skipUnless(sys.platform == "linux" and Path("/usr/bin/jq").is_file(), "Linux Podman shortcut")
    def test_terminal_reuses_only_monitored_container(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        bindir = root / ".local/bin"
        bindir.mkdir(parents=True)
        podman = bindir / "podman"
        podman.write_text("""#!/bin/sh
echo "$@" >> "$HOME/calls"
if [ "$1" = inspect ]; then echo "$RUNNING"; exit 0; fi
exit "$STATUS"
""")
        # Record the full CLI fallback without ever invoking the host engine.
        python = bindir / "python3"
        python.write_text('#!/bin/sh\necho fallback >> "$HOME/calls"\n')
        cli = bindir / "lubox"
        cli.write_text(script.read_text().replace("/usr/bin/podman", str(podman)))
        for path in (podman, python, cli):
            path.chmod(0o755)
        box = root / "lubox/work"
        (box / "run").mkdir(parents=True)
        (root / "lubox/.default-podman").write_text("work\n")
        pid = box / "hostexec.pid"
        pid.write_text(f"{os.getpid()}\n")
        cid = "b" * 64
        cfg = {"enabled": True, "box_name": "work", "container_name": "lubox-me-work", "container_id": cid}
        (box / "run/hostexec.json").write_text(json.dumps(cfg))
        master, slave = os.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)

        def launch(status=0, running="true", sock=""):
            calls = root / "calls"
            calls.write_text("")
            env = dict(HOME=str(root), USER="me", XDG_RUNTIME_DIR=str(root), XDG_STATE_HOME=str(root),
                       PATH="/usr/bin:/bin", STATUS=str(status), RUNNING=running, SSH_AUTH_SOCK=sock)
            subprocess.run([cli, "enter-default", "--terminal"], cwd=box, env=env,
                           stdin=slave, stdout=slave, check=True, timeout=3)
            return calls.read_text().splitlines()

        for status in (0, 17, 127):
            call, = launch(status)
            self.assertIn(f"exec -it -w {box} ", call)
            self.assertIn(cid, call)
        self.assertNotIn("fallback", launch(125))
        self.assertEqual(launch(125, "false")[-1], "fallback")
        agent = self.agent_socket(root / "ssh-agent.socket")
        call, = launch(sock=agent)
        self.assertIn("__with-ssh-agent", call)
        self.assertNotIn(agent, call)
        pid.unlink()
        self.assertEqual(launch(), ["fallback"])

    def test_all_sessions_ignore_host_agent_and_legacy_labels(self):
        self.enterContext(patch.object(lubox, "is_linux", return_value=True))
        self.enterContext(patch.dict(os.environ, SSH_AUTH_SOCK="/run/user/1000/host-agent"))
        labels = {"dev.lubox.host_exec": "true", "dev.lubox.ssh_agent": "true"}
        info = {"Config": {"Labels": labels}}
        self.box.start = self.box.enter_info = Mock(return_value=info)
        self.box.ensure_enter_ready = Mock()
        self.box.container_cwd = Mock(return_value="/tmp")
        self.box.read_container_shell = Mock(return_value="/bin/sh")
        self.box.load_hostexec_config_if_present = Mock(return_value={"enabled": True})
        run = self.enterContext(patch.object(subprocess, "call", return_value=0))
        for mode in ("enter", "fast", "exec", "code-server"):
            with self.subTest(mode=mode):
                if mode == "code-server":
                    self.box.start_code_server_foreground(
                        "dev", "box", "code-server", 8080, ".", "none", "", "localhost", info)
                    argv = self.engine.popen.call_args.args[0]
                else:
                    if mode == "exec":
                        self.box.exec("dev", ["true"])
                    else:
                        self.box.enter("dev", [], fast=mode == "fast")
                    argv = run.call_args.args[0]
                if mode in ("enter", "fast"):
                    self.assertIn("__with-ssh-agent", argv)
                self.assertEqual([x for x in argv if x.startswith("SSH_AUTH_SOCK=")],
                                 [f"SSH_AUTH_SOCK={lubox.container_ssh_auth_sock()}"])
        self.engine.inspect_container.assert_not_called()

    def test_create_and_start_use_box_agent_with_or_without_bridge(self):
        self.enterContext(patch.object(lubox, "current_gpg_info", return_value=(None, {})))
        self.box.sync_container_lubox = self.box.ensure_runtime_mount_files = Mock()
        self.box.ensure_hostexec_server = Mock()
        for linux in (True, False):
            for host_exec in (False, True):
                with self.subTest(linux=linux, host_exec=host_exec), patch.object(lubox, "is_linux", return_value=linux):
                    plan = self.box.socket_forward_plan(host_exec)
                    self.assertFalse(plan.groups)
                    labels = self.box.create_labels("dev", "image", host_exec, plan)
                    self.assertNotIn("dev.lubox.ssh_agent", labels)
                    env = dict(self.box.create_env("dev", "box", "/bin/sh", host_exec, plan))
                    self.assertEqual(env["SSH_AUTH_SOCK"], lubox.container_ssh_auth_sock())
                    self.assertNotIn("LUBOX_SSH_AGENT_PROXY", env)
                    self.engine.inspect_container.return_value = {"Config": {"Labels": labels}}
                    self.engine.run.reset_mock()
                    self.box.start("dev")
                    self.assertIn("__with-ssh-agent", self.engine.run.call_args.args[0])

    @unittest.skipUnless(sys.platform == "linux", "container shell helper")
    def test_agent_start_serialized_and_stale_socket_recovered(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        private = root / "private"
        private.mkdir(mode=0o700)
        agent = private / "agent.sock"
        with socket.socket(socket.AF_UNIX) as stale:
            stale.bind(str(agent))
        # Substitute a waiting local socket for the daemon, never touch a real agent.
        ready = root / "ready"
        self.agent_socket(ready)
        fake = root / "ssh-agent"
        fake.write_text(f'#!/bin/sh\necho launch >> {root}/calls\nmv {ready} "$3"\n')
        fake.chmod(0o755)
        cli = root / "lubox"
        cli.write_text(script.read_text().replace("/tmp/lubox-ssh-{uid}", str(private))
                       .replace("/usr/bin/ssh-agent", str(fake)))
        env = dict(os.environ, SSH_AUTH_SOCK="/host", SSH_AGENT_PID="42", LUBOX_CONTAINER_NAME="test")
        cmd = ["/bin/sh", cli, "__with-ssh-agent", "/bin/sh", "-c",
               'test -z "$SSH_AGENT_PID" && test -S "$SSH_AUTH_SOCK" && echo "$SSH_AUTH_SOCK"']
        procs = [subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                 for _ in range(5)]
        for proc in procs:
            output, error = proc.communicate(timeout=10)
            self.assertEqual(proc.returncode, 0, error)
            self.assertEqual(output.strip(), str(agent))
        self.assertEqual((root / "calls").read_text(), "launch\n")
        agent.unlink()
        agent.symlink_to(self.agent_socket(root / "host"))
        cp = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=5)
        self.assertNotEqual(cp.returncode, 0)
        self.assertTrue(agent.is_symlink())
        self.assertEqual((root / "calls").read_text(), "launch\n")

    def test_first_successful_create_sets_default(self):
        self.default_fixture()
        self.engine.container_exists.return_value = False
        self.box.socket_forward_plan = Mock()
        self.box.prepare_hostexec_files = self.box.create_args = self.box.image_shell_path = Mock()
        with patch.object(lubox.ImageBuilder, "build", return_value="image"):
            for name in ("work", "aaa"):
                self.engine.run_progress.side_effect = lambda *args: self.add_box(name, "2026-01-01T00:00:00Z")
                self.box.create(name, "fedora", True, False)
        self.assertEqual(self.box.default_name(), "work")
        self.engine.name = "docker"
        self.assertEqual(self.box.default_name(), "aaa")
        self.engine.name = "podman"
        self.assertEqual(self.box.default_name(), "work")

    def terminal_progress(self, columns=78, rows=20):
        self.enterContext(patch.object(sys.stderr, "isatty", return_value=True))
        self.enterContext(patch.dict(os.environ, TERM="xterm-256color", NO_COLOR="1"))
        self.enterContext(patch.object(lubox.shutil, "get_terminal_size", return_value=(columns, rows)))
        return lubox.Progress("podman / work", 2)

    def test_build_progress_shows_recent_logs_and_collapses_on_success(self):
        progress = self.terminal_progress()
        progress.begin("check engine")
        progress.begin("build image")
        progress.detail("STEP 1/5: FROM fedora")
        progress.detail("STEP 2/5: RUN dnf install")
        for i in range(6):
            progress.detail(f"\033[31mpackage {i}\033[0m")
        progress.draw(force=True)
        frame = sys.stderr.getvalue().split("\033[J")[-2]
        self.assertIn("[+] Building", frame)
        self.assertIn("(1/2)", frame)
        self.assertIn("podman / work", frame)
        self.assertIn(" => [1/2] check engine", frame)
        self.assertIn(" => => [2/5] RUN dnf install", frame)
        self.assertNotIn("FROM", frame)
        self.assertNotIn("\033[31m", frame)
        self.assertEqual(frame.count(" => => # package"), 4)
        self.assertIn("package 5", frame)
        progress.finish()
        final = sys.stderr.getvalue().split("\033[J")[-2]
        self.assertIn("(2/2) FINISHED", final)
        self.assertNotIn("package", final)
        self.assertTrue(sys.stderr.getvalue().endswith("\n"))
        self.assertEqual(sys.stdout.getvalue(), "")

    def test_buildkit_failure_in_short_terminal(self):
        progress = self.terminal_progress(26, 5)
        progress.begin("check engine")
        progress.begin("build image")
        progress.detail("#7 [2/8] RUN " + "x" * 60)
        progress.detail("#7 Error " + "界" * 40)
        progress.fail()
        frame = sys.stderr.getvalue().split("\033[J")[-2]
        self.assertIn("ERROR", frame)
        self.assertIn("[2/8] RUN", frame)
        self.assertIn(" => => # Error", frame)
        rows = frame.split("\r\n")
        self.assertEqual(len(rows), 4)
        for row in rows:
            text = lubox.Progress.ESCAPE.sub("", row)
            self.assertLessEqual(len(text) + text.count("界"), 25)

    def test_plain_build_progress_preserves_command_output(self):
        progress = lubox.Progress("podman / work", 1)
        progress.begin("build image")
        engine = lubox.Engine("podman", sys.executable)
        cp = engine.run_progress(["-c", r"""
import os
os.write(1, b"STEP 1/2: FROM fedora\r\nverbose\n/usr/bin/bash")
os.write(2, b"#4 [2/2] RUN echo \xc3\xa4")
"""], progress)
        progress.finish()
        self.assertIn("\r\nverbose\n/usr/bin/bash", cp.stdout)
        self.assertEqual(cp.stderr, "#4 [2/2] RUN echo ä")
        output = sys.stderr.getvalue()
        self.assertIn("[1/2] FROM fedora", output)
        self.assertIn("[2/2] RUN echo ä", output)
        self.assertNotIn("verbose", output)
        self.assertNotIn("\033", output)

    def test_bad_image_does_not_remove_existing_box(self):
        self.engine.container_exists.return_value = True
        self.box.stop_server = Mock()
        self.box.prepare_hostexec_files = Mock()
        with patch.object(lubox.ImageBuilder, "build", return_value="new") as build:
            self.box.image_shell_path = Mock(side_effect=lubox.LuboxError("bad shell"))
            for failure in (lubox.LuboxError("build failed"), None):
                build.side_effect = failure
                with self.assertRaises(lubox.LuboxError):
                    self.box.create("dev", "fedora", False, True)
                self.box.stop_server.assert_not_called()
                self.box.prepare_hostexec_files.assert_not_called()
                self.engine.run_progress.assert_not_called()

    def test_stdin_and_argument_boundaries(self):
        self.box.start = self.box.enter_info = Mock(return_value={})
        self.box.ensure_enter_ready = Mock()
        self.box.load_hostexec_config_if_present = Mock(return_value={"enabled": True})
        self.box.read_container_shell = Mock(return_value="/bin/sh")
        self.box.exec_env_args = self.box.linux_session_env = self.box.lubox_exec_env = Mock(return_value=[])
        self.box.container_cwd = Mock(return_value="/tmp")
        cmd = ["printf", "%s", "a b", "it's", "$HOME"]
        for tty in (False, True):
            with patch.object(sys, "stdin", isatty=lambda: tty), patch.object(sys.stdout, "isatty", return_value=tty), \
                 patch.object(lubox, "is_linux", return_value=True), patch.object(subprocess, "call", return_value=7) as run:
                for mode in ("exec", "enter", "fast"):
                    with self.subTest(tty=tty, mode=mode):
                        result = self.box.exec("dev", cmd) if mode == "exec" else self.box.enter("dev", cmd, fast=mode == "fast")
                        self.assertEqual(result, 7)
                        argv = run.call_args.args[0]
                        self.assertEqual(argv[:3], ["podman", "exec", "-it" if tty else "-i"])
                        self.assertEqual(argv[-len(cmd):] if mode == "exec" else shlex.split(argv[-1]), cmd)

    def test_disabling_bridge_preserves_socket_metadata(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "hostexec.json"
            endpoint = {"enabled": True, "port": 5555, "token_path": "test"}
            cfg = dict(endpoint, container_id="id", ssh_agent=endpoint,
                       gpg_agent=dict(endpoint, sockets={"agent-socket": {"socket_path": "test.sock"}}))
            path.write_text(json.dumps(cfg))
            self.box.write_disabled_config_preserving_sockets("dev", Path(td))
            saved = json.loads(path.read_text())
            self.assertEqual(saved["container_id"], "")
            self.assertEqual(saved["gpg_agent"]["sockets"], cfg["gpg_agent"]["sockets"])
            for item in (saved, saved["ssh_agent"], saved["gpg_agent"]):
                self.assertEqual((item["enabled"], item["port"], item["token_path"]), (False, 0, ""))

    def test_invalid_ports_rejected_before_start(self):
        parser = lubox.build_parser()
        for option in ("--port", "--container-port"):
            for value in ("0", "-1", "65536"):
                with self.subTest(option=option, value=value), self.assertRaises(SystemExit):
                    parser.parse_args(["code-server", "dev", option, value])

    def server(self, *options):
        args = lubox.build_parser().parse_args(["code-server", "dev", "--no-open", *options])
        self.box.start = Mock(return_value={})
        self.box.ensure_code_server_installed = Mock(return_value="code-server")
        self.box.code_server_target = Mock(return_value="/tmp")
        self.box.start_code_server_foreground = Mock()
        self.box.start_code_server_proxy_foreground = Mock()
        self.box.wait_code_server_ready = Mock()
        self.box.stop_code_server_process = Mock()
        self.box.terminate_process = Mock()
        self.box.local_port_available_on = Mock(return_value=True)
        self.box.start_code_server_foreground.return_value.wait.return_value = 0
        return args

    def test_host_network_checks_actual_listener(self):
        args = self.server("--port", "8000", "--container-port", "9000")
        with patch.object(lubox, "is_macos", return_value=False), patch.object(lubox, "is_linux", return_value=True):
            self.box.local_port_available_on.side_effect = lambda host, port: port != 9000
            with self.assertRaisesRegex(lubox.LuboxError, "9000"):
                self.box.code_server("dev", args)
            self.box.start_code_server_foreground.assert_not_called()

    def test_macos_proxy_can_remap(self):
        args = self.server("--port", "8000", "--container-port", "9000")
        with patch.object(lubox, "is_macos", return_value=True):
            self.assertEqual(self.box.code_server("dev", args), 0)
        self.box.local_port_available_on.assert_called_once_with("127.0.0.1", 8000)
        self.assertEqual(self.box.start_code_server_proxy_foreground.call_args.args[-2:], (8000, 9000))
        self.assertIn("http://127.0.0.1:8000/", sys.stdout.getvalue())

    def test_interrupted_server_start_is_cleaned_up(self):
        args = self.server("--port", "8080")
        self.box.wait_code_server_ready.side_effect = KeyboardInterrupt
        with patch.object(lubox, "is_macos", return_value=False), patch.object(lubox, "is_linux", return_value=True):
            self.assertEqual(self.box.code_server("dev", args), 130)
        self.assertIn(self.box.start_code_server_foreground.return_value,
                      [call.args[0] for call in self.box.terminate_process.call_args_list])

    def test_shutdown_matches_only_exact_server_port(self):
        self.box.container_port_open = Mock(return_value=False)
        self.box.stop_code_server_process("dev", 808)
        pattern = self.engine.run.call_args.args[0][-1]
        for host in ("127.0.0.1", "0.0.0.0"):
            cmd = f"node /opt/code-server --bind-addr {host}:808"
            self.assertRegex(cmd + " --auth none", pattern)
            self.assertNotRegex(cmd + "0 --auth none", pattern)

    def test_agent_check_preserves_protocol(self):
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, LUBOX_CONTAINER_NAME="dev"):
            cfg = Path(td) / "bridge.json"
            token = Path(td) / "test.token"
            token.write_bytes(b"x" * 32)
            os.environ["LUBOX_HOSTEXEC_CONFIG"] = str(cfg)
            cfg.write_text(json.dumps({
                "box_name": "dev", "container_name": "lubox-test-dev", "container_id": "id",
                "host": "localhost", "token_path": str(token),
                "gpg_agent": {"enabled": True, "port": 5555, "sockets": {"agent-socket": {}}},
            }))
            args = ["__gpg-agent-proxy-client", "--check", "--pid-file", str(Path(td) / "no.pid")]
            with patch.object(lubox.socket, "create_connection"), patch.object(lubox, "send_control") as send, \
                 patch.object(lubox, "recv_control", side_effect=[{"type": "challenge", "nonce": "dGVzdA=="}, {"type": "ok"}]):
                self.assertEqual(lubox.main(args), 0)
                hello, request = [call.args[1] for call in send.call_args_list]
                self.assertEqual(hello["type"], "hello")
                self.assertEqual(request["type"], "gpg-agent")
                self.assertEqual(request.get("socket"), "agent-socket")
                self.assertEqual(request["container_id"], "id")
                self.assertTrue(request["hmac"])
    def test_missing_sync_source_is_not_cached(self):
        with tempfile.TemporaryDirectory() as td, patch.object(lubox, "__file__", str(Path(td) / "missing")):
            self.box.paths.state_dir.return_value = Path(td)
            self.engine.run.side_effect = lambda argv, **_: subprocess.run(
                ["/bin/sh", "-c", argv[-1]], env={"PATH": td}, capture_output=True)
            self.box.sync_container_lubox("test", "dev")
            self.assertFalse((Path(td) / "container-lubox-sync.stamp").exists())

    def test_stopped_box_without_host_exec_falls_back_to_start(self):
        self.box.load_hostexec_config_if_present = Mock(return_value={"enabled": False})
        self.box.paths.token_file.return_value.exists.return_value = False
        self.engine.is_running.return_value = False
        with patch.object(lubox, "is_linux", return_value=True), patch.object(subprocess, "call") as call:
            self.assertIsNone(self.box.enter_fast_linux("test", ["echo", "once"]))
            call.assert_not_called()

    def test_fish_commands_follow_public_parser(self):
        parser = lubox.build_parser()
        names = parser.parse_args(["__fish-complete", "commands"]).commands
        self.assertEqual(set(names), lubox.FORWARDABLE_LUBOX_COMMANDS | {"host-exec"})
        self.assertNotIn("__", parser.format_help())

    def test_engine_links_preserve_arguments_and_compose_environment(self):
        argv = ["compose", "--file", "with spaces.yaml", "up"]
        env = dict(LUBOX_CONTAINER_NAME="work", LUBOX_HOST_EXEC="1",
                   HTTP_PORT="8010", SHIBBOLETH_SP_HOSTNAME="demo", UNRELATED="private")
        for program in ("podman", "docker"):
            link = script.parent / f"lubox-{program}" / program
            self.assertTrue(link.samefile(script))
            with patch.dict(os.environ, env, clear=True), patch.object(sys, "argv", [str(link), *argv]), \
                    patch.object(lubox, "HostExecClient") as client:
                client.return_value.run.return_value = 17
                self.assertEqual(lubox.main(), 17)
                extra = ["env", "HTTP_PORT=8010", "SHIBBOLETH_SP_HOSTNAME=demo"] if program == "docker" else []
                client.assert_called_once_with([*extra, program, *argv])
                os.environ["LUBOX_HOST_EXEC"] = "0"
                self.assertEqual(lubox.main(), 126)
                client.assert_called_once()

    def test_podman_migration_rejects_running_or_unreplayable_sources(self):
        self.engine.inspect_container.return_value = {
            "Id": "source", "Name": "lubox-me-work", "State": {"Status": "running", "Running": True},
            "Config": {"Labels": {"dev.lubox": "1", "dev.lubox.name": "work"}},
        }
        with self.assertRaisesRegex(lubox.LuboxError, "stop this container"):
            self.box.reconfigure("work")
        self.engine.inspect_container.return_value["State"] = {"Status": "exited"}
        with self.assertRaisesRegex(lubox.LuboxError, "create record"):
            self.box.reconfigure("work")
        self.engine.run.assert_not_called()

    def test_reinstall_replaces_same_version_only_after_download(self):
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, HOME=td):
            target = Path(td) / ".local/share/lubox/code-server/v1/bin/code-server"
            target.parent.mkdir(parents=True)
            target.write_bytes(b"old")
            target.chmod(0o755)
            archive = io.BytesIO()
            with tarfile.open(fileobj=archive, mode="w:gz") as tar:
                member = tarfile.TarInfo("package/bin/code-server")
                member.mode, member.size = 0o755, 3
                tar.addfile(member, io.BytesIO(b"new"))
            release = json.dumps({"tag_name": "v1", "assets": [{
                "name": "code-server-linux-arm64.tar.gz", "browser_download_url": "https://example.invalid/fixture"
            }]}).encode()
            self.engine.run.return_value = subprocess.CompletedProcess([], 0, str(target))
            self.box.ensure_code_server_installed("dev", reinstall=True)
            call = self.engine.run.call_args
            argv = call.args[0][4:]
            with patch.object(sys, "argv", argv), patch("platform.machine", return_value="aarch64"):
                with patch("urllib.request.urlopen", side_effect=[io.BytesIO(release), OSError("offline")]):
                    with self.assertRaises(OSError):
                        exec(call.kwargs["input_data"], {})
                self.assertEqual(target.read_bytes(), b"old")
                with patch("urllib.request.urlopen", side_effect=[io.BytesIO(release), io.BytesIO(archive.getvalue())]):
                    exec(call.kwargs["input_data"], {})
                self.assertEqual(target.read_bytes(), b"new")
                self.assertEqual((target.parents[2] / "current").resolve(), target.parents[1])

    def test_timeout_has_no_traceback(self):
        self.enterContext(patch.object(lubox, "inside_lubox_container", return_value=False))
        with patch.object(lubox, "dispatch", side_effect=subprocess.TimeoutExpired(["podman", "inspect"], 5)):
            self.assertNotEqual(lubox.main(["list"]), 0)
        self.assertIn("timed out", sys.stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
