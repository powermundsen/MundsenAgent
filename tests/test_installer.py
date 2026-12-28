from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from mundsen_agent import __version__


class TestInstaller(unittest.TestCase):
    def test_source_installer_creates_single_directory_runtime(self) -> None:
        repo = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "Assistant Root"
            environment = dict(os.environ)
            environment.update(
                {
                    "MUNDSEN_SKIP_PROVIDER_INSTALL": "1",
                    "MUNDSEN_TEST_PYTHON": sys.executable,
                }
            )
            result = subprocess.run(
                [
                    "bash",
                    str(repo / "installer" / "install.sh"),
                    str(root),
                    "--no-setup",
                ],
                env=environment,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=30,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((root / "current").resolve().name, __version__)
            self.assertEqual(
                (root / ".mundsen-agent-root").read_text(encoding="utf-8"),
                "mundsen-agent-runtime-root\n",
            )
            self.assertEqual((root / ".mundsen-agent-root").stat().st_mode & 0o777, 0o600)
            version = subprocess.run(
                [str(root / "bin" / "mundsen-agent"), "version"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=10,
                check=False,
            )
            self.assertEqual(version.returncode, 0, version.stderr)
            self.assertIn(f"active={__version__}", version.stdout)
            for child in root.iterdir():
                self.assertTrue(child == root / "current" or child.is_relative_to(root))

            repeated = subprocess.run(
                [
                    "bash",
                    str(repo / "installer" / "install.sh"),
                    str(root),
                    "--no-setup",
                ],
                env=environment,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(repeated.returncode, 0, repeated.stderr)

            protected_release = root / "releases" / __version__ / "README.md"
            protected_release.write_text("tampered\n", encoding="utf-8")
            tampered = subprocess.run(
                [
                    "bash",
                    str(repo / "installer" / "install.sh"),
                    str(root),
                    "--no-setup",
                ],
                env=environment,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertNotEqual(tampered.returncode, 0)

    def test_installer_rejects_rebuilt_payload_for_installed_version(self) -> None:
        repo = Path(__file__).resolve().parents[1]
        payload_members = (
            "src",
            "pyproject.toml",
            "README.md",
            "BUILD.md",
            "CHANGELOG.md",
            "CONTRIBUTING.md",
            "LICENSE",
            "PRIVACY.md",
            "SECURITY.md",
            "docs",
        )
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "source"
            source.mkdir()
            for member in payload_members:
                origin = repo / member
                target = source / member
                if origin.is_dir():
                    shutil.copytree(
                        origin,
                        target,
                        ignore=shutil.ignore_patterns(
                            "__pycache__",
                            "*.pyc",
                            "*.egg-info",
                        ),
                    )
                else:
                    shutil.copy2(origin, target)

            root = Path(temp) / "runtime"
            environment = dict(os.environ)
            environment.update(
                {
                    "MUNDSEN_SKIP_PROVIDER_INSTALL": "1",
                    "MUNDSEN_TEST_PYTHON": sys.executable,
                    "MUNDSEN_SOURCE_DIR": str(source),
                }
            )
            command = [
                "bash",
                str(repo / "installer" / "install.sh"),
                str(root),
                "--no-setup",
            ]
            first = subprocess.run(
                command,
                env=environment,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(first.returncode, 0, first.stderr)
            installed = root / "releases" / __version__ / "README.md"
            original = installed.read_text(encoding="utf-8")

            # Same version number, different content: the old build must not
            # be left silently in place.
            (source / "README.md").write_text(
                original + "\nrebuilt without a version bump\n",
                encoding="utf-8",
            )
            rebuilt = subprocess.run(
                command,
                env=environment,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertNotEqual(rebuilt.returncode, 0)
            self.assertIn("does not match this payload", rebuilt.stderr)
            self.assertEqual(installed.read_text(encoding="utf-8"), original)

            # An unchanged payload still reinstalls cleanly.
            (source / "README.md").write_text(original, encoding="utf-8")
            unchanged = subprocess.run(
                command,
                env=environment,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(unchanged.returncode, 0, unchanged.stderr)

    def test_installer_rejects_git_worktree_as_runtime_root(self) -> None:
        repo = Path(__file__).resolve().parents[1]
        environment = dict(os.environ)
        environment.update(
            {
                "MUNDSEN_SKIP_PROVIDER_INSTALL": "1",
                "MUNDSEN_TEST_PYTHON": sys.executable,
            }
        )

        result = subprocess.run(
            [
                "bash",
                str(repo / "installer" / "install.sh"),
                str(repo),
                "--no-setup",
            ],
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=30,
            check=False,
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Git worktree", result.stderr)
        self.assertFalse((repo / ".mundsen-agent-root").exists())

    def test_installer_rejects_unmarked_nonempty_directory(self) -> None:
        repo = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "Documents"
            root.mkdir()
            original = root / "keep.txt"
            original.write_text("keep\n", encoding="utf-8")
            environment = dict(os.environ)
            environment.update(
                {
                    "MUNDSEN_SKIP_PROVIDER_INSTALL": "1",
                    "MUNDSEN_TEST_PYTHON": sys.executable,
                }
            )

            result = subprocess.run(
                [
                    "bash",
                    str(repo / "installer" / "install.sh"),
                    str(root),
                    "--no-setup",
                ],
                env=environment,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=30,
                check=False,
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("must be empty", result.stderr)
            self.assertEqual(original.read_text(encoding="utf-8"), "keep\n")
            self.assertFalse((root / ".mundsen-agent-root").exists())

    def test_installer_rejects_forged_root_marker(self) -> None:
        repo = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "Mundsen Agent"
            root.mkdir()
            (root / ".mundsen-agent-root").write_text(
                "not-mundsen\n",
                encoding="utf-8",
            )
            (root / "keep.txt").write_text("keep\n", encoding="utf-8")
            environment = dict(os.environ)
            environment.update(
                {
                    "MUNDSEN_SKIP_PROVIDER_INSTALL": "1",
                    "MUNDSEN_TEST_PYTHON": sys.executable,
                }
            )

            result = subprocess.run(
                [
                    "bash",
                    str(repo / "installer" / "install.sh"),
                    str(root),
                    "--no-setup",
                ],
                env=environment,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=30,
                check=False,
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("marker is invalid", result.stderr)

    def test_runtime_and_personal_paths_are_gitignored(self) -> None:
        repo = Path(__file__).resolve().parents[1]
        for relative in (
            "instance/MEMORY.md",
            "instance/memory/user_profile.md",
            "config/runtime.env",
            "config/secrets.env",
            "providers/home/.claude/.credentials.json",
            "providers/codex/auth.json",
            "current",
            "releases/0.3.0/src/mundsen_agent/app.py",
        ):
            result = subprocess.run(
                ["git", "check-ignore", "--no-index", relative],
                cwd=repo,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                timeout=10,
                check=False,
            )
            self.assertEqual(result.returncode, 0, relative)

    def test_installer_rejects_unsafe_current_path(self) -> None:
        repo = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "Mundsen Agent"
            root.mkdir()
            (root / ".mundsen-agent-root").write_text(
                "mundsen-agent-runtime-root\n", encoding="utf-8"
            )
            (root / "current").mkdir()
            environment = dict(os.environ)
            environment.update(
                {
                    "MUNDSEN_SOURCE_DIR": str(repo),
                    "MUNDSEN_SKIP_PROVIDER_INSTALL": "1",
                    "MUNDSEN_TEST_PYTHON": sys.executable,
                }
            )

            result = subprocess.run(
                [
                    "bash",
                    str(repo / "installer" / "install.sh"),
                    str(root),
                    "--no-setup",
                ],
                env=environment,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=30,
                check=False,
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("must be a symlink", result.stderr)

    def _install(self, root: Path, **extra: str) -> subprocess.CompletedProcess[str]:
        repo = Path(__file__).resolve().parents[1]
        return subprocess.run(
            ["bash", str(repo / "installer" / "install.sh"), str(root), "--no-setup"],
            env={**os.environ, "MUNDSEN_TEST_PYTHON": sys.executable, **extra},
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=30,
            check=False,
        )

    def test_interrupted_installation_can_be_run_again(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "runtime"
            skip = {"MUNDSEN_SKIP_PROVIDER_INSTALL": "1"}
            self.assertEqual(self._install(root, **skip).returncode, 0)
            # As it looks when the computer stops halfway through the copy.
            (root / "current").unlink()
            release = root / "releases" / __version__
            (release / ".mundsen-agent-release.json").unlink()
            (release / "README.md").unlink()
            (root / "cache" / "install.left-behind").mkdir()

            again = self._install(root, **skip)

            self.assertEqual(again.returncode, 0, again.stderr)
            self.assertTrue((root / "current" / "README.md").is_file())
            self.assertEqual(list((root / "cache").glob("install.*")), [])

    def test_another_active_version_is_left_ready_for_upgrade(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "runtime"
            skip = {"MUNDSEN_SKIP_PROVIDER_INSTALL": "1"}
            self.assertEqual(self._install(root, **skip).returncode, 0)
            (root / "releases" / __version__).rename(root / "releases" / "0.2.9")
            (root / "current").unlink()
            (root / "current").symlink_to(root / "releases" / "0.2.9")

            result = self._install(root, **skip)

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("docs/upgrading.md", result.stderr)
            # A half-installed copy here would block the real upgrade.
            self.assertFalse((root / "releases" / __version__).exists())

    def test_update_from_source_moves_an_older_installation_and_back(self) -> None:
        repo = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp).resolve()
            root = home / "runtime"
            old = home / "old"
            shutil.copytree(
                repo, old, ignore=shutil.ignore_patterns(".git", "__pycache__", "dist")
            )
            for name in ("installer/install.sh", "src/mundsen_agent/__init__.py"):
                path = old / name
                path.write_text(
                    path.read_text(encoding="utf-8").replace(__version__, "0.2.9"),
                    encoding="utf-8",
                )
            # One bundled skill disappears in the new version.
            shutil.copytree(
                old / "src/mundsen_agent/bundled_skills/writing",
                old / "src/mundsen_agent/bundled_skills/retired",
            )
            environment = {
                key: value
                for key, value in os.environ.items()
                if not key.startswith(("TELEGRAM_", "MUNDSEN_"))
            }
            environment.update(
                HOME=str(home),
                MUNDSEN_SKIP_PROVIDER_INSTALL="1",
                MUNDSEN_TEST_PYTHON=sys.executable,
            )

            def run(*command: str) -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    command, env=environment, stdin=subprocess.DEVNULL,
                    capture_output=True, text=True, timeout=60, check=False,
                )

            agent = str(root / "bin" / "mundsen-agent")
            first = run("bash", str(old / "installer/install.sh"), str(root), "--no-setup")
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertEqual(run(agent, "init-instance").returncode, 0)
            secrets = root / "config" / "secrets.env"
            secrets.write_text(
                "TELEGRAM_BOT_TOKEN=123456789:abcdefghijklmnopqrstuvwxyzABCDE\n"
                "TELEGRAM_CHAT_ID=1001\n",
                encoding="utf-8",
            )
            secrets.chmod(0o600)
            claude = root / "providers/home/.local/bin/claude"
            claude.parent.mkdir(parents=True, exist_ok=True)
            claude.write_text(
                "#!/bin/sh\necho '{\"loggedIn\":true,\"authMethod\":\"claude.ai\","
                "\"subscriptionType\":\"pro\"}'\n",
                encoding="utf-8",
            )
            claude.chmod(0o700)
            profile = root / "instance/memory/user_profile.md"
            profile.write_text("likes tea\n", encoding="utf-8")
            update = ("bash", str(repo / "installer/update.sh"), str(root))

            unanswered = run(*update)
            self.assertNotEqual(unanswered.returncode, 0)
            self.assertIn("--yes", unanswered.stderr)
            self.assertEqual((root / "current").resolve().name, "0.2.9")

            updated = run(*update, "--yes")
            self.assertEqual(updated.returncode, 0, updated.stderr)
            self.assertEqual((root / "current").resolve().name, __version__)
            self.assertEqual(profile.read_text(encoding="utf-8"), "likes tea\n")
            health = run(agent, "health", "--no-service")
            self.assertEqual(health.returncode, 0, health.stdout)
            self.assertIn("already active", run(*update).stdout)

            back = run(agent, "rollback", "--yes")
            self.assertEqual(back.returncode, 0, back.stderr)
            self.assertEqual((root / "current").resolve().name, "0.2.9")
            self.assertEqual(run(agent, "health", "--no-service").returncode, 0)

            # A left-over copy from another build does not block the next try.
            metadata = root / "releases" / __version__ / ".mundsen-agent-release.json"
            record = json.loads(metadata.read_text(encoding="utf-8"))
            record["archive_sha256"] = "another-build"
            metadata.write_text(json.dumps(record), encoding="utf-8")
            again = run(*update, "--yes")
            self.assertEqual(again.returncode, 0, again.stderr)
            self.assertEqual((root / "current").resolve().name, __version__)

    def test_one_provider_is_enough(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fake_bin = Path(temp) / "bin"
            fake_bin.mkdir()
            curl = fake_bin / "curl"
            path = f"{fake_bin}{os.pathsep}{os.environ['PATH']}"
            curl.write_text("#!/bin/sh\nexit 56\n", encoding="utf-8")
            curl.chmod(0o700)
            offline = self._install(Path(temp) / "offline", PATH=path)
            self.assertNotEqual(offline.returncode, 0)
            self.assertIn("neither Claude Code nor Codex", offline.stderr)

            curl.write_text(
                "#!/bin/sh\ncase \"$*\" in *claude.ai*) echo 'mkdir -p "
                "\"$HOME/.local/bin\"; printf x > \"$HOME/.local/bin/claude\"; "
                "chmod 700 \"$HOME/.local/bin/claude\"' ;; *) exit 56 ;; esac\n",
                encoding="utf-8",
            )
            result = self._install(Path(temp) / "one", PATH=path)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("is installed in", result.stdout)
            self.assertIn("Codex CLI could not be installed", result.stderr)

    def test_provider_installers_receive_an_empty_allowlisted_environment(
        self,
    ) -> None:
        repo = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            root = work / "Mundsen Agent"
            fake_bin = work / "fake-bin"
            fake_bin.mkdir()
            live_claude = fake_bin / "claude"
            live_codex = fake_bin / "codex"
            live_claude.write_text("live claude must survive\n", encoding="utf-8")
            live_codex.write_text("live codex must survive\n", encoding="utf-8")
            live_claude.chmod(0o700)
            live_codex.chmod(0o700)
            claude_report = work / "claude.env"
            codex_report = work / "codex.env"
            fake_curl = fake_bin / "curl"
            fake_curl.write_text(
                "\n".join(
                    (
                        f"#!{sys.executable}",
                        "import shlex",
                        "import sys",
                        f"claude_report = {str(claude_report)!r}",
                        f"codex_report = {str(codex_report)!r}",
                        "url = sys.argv[-1]",
                        "if 'claude.ai' in url:",
                        "    print('/usr/bin/env > ' + shlex.quote(claude_report))",
                        "    print('/bin/mkdir -p \"$HOME/.local/bin\"')",
                        "    print('/usr/bin/touch \"$HOME/.local/bin/claude\"')",
                        "    print('/bin/chmod 700 \"$HOME/.local/bin/claude\"')",
                        "elif 'chatgpt.com' in url:",
                        "    print('/usr/bin/env > ' + shlex.quote(codex_report))",
                        "    print('/bin/mkdir -p \"$CODEX_INSTALL_DIR\"')",
                        "    print('/usr/bin/touch \"$CODEX_INSTALL_DIR/codex\"')",
                        "    print('/bin/chmod 700 \"$CODEX_INSTALL_DIR/codex\"')",
                        "else:",
                        "    raise SystemExit('unexpected URL')",
                        "",
                    )
                ),
                encoding="utf-8",
            )
            fake_curl.chmod(0o700)
            environment = dict(os.environ)
            environment.update(
                {
                    "PATH": f"{fake_bin}{os.pathsep}{environment['PATH']}",
                    "MUNDSEN_TEST_PYTHON": sys.executable,
                    "NVM_DIR": "/live/npm",
                    "ANTHROPIC_API_KEY": "must-not-leak",
                    "OPENAI_API_KEY": "must-not-leak",
                }
            )

            result = subprocess.run(
                [
                    "bash",
                    str(repo / "installer" / "install.sh"),
                    str(root),
                    "--no-setup",
                ],
                env=environment,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=30,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(
                (
                    root
                    / "providers"
                    / "home"
                    / ".local"
                    / "bin"
                    / "claude"
                ).is_file()
            )
            self.assertTrue((root / "providers" / "bin" / "codex").is_file())
            self.assertEqual(
                live_claude.read_text(encoding="utf-8"),
                "live claude must survive\n",
            )
            self.assertEqual(
                live_codex.read_text(encoding="utf-8"),
                "live codex must survive\n",
            )
            expected_home = str(root.resolve() / "providers" / "home")
            reports = {}
            for name, report in (
                ("claude", claude_report),
                ("codex", codex_report),
            ):
                values = dict(
                    line.split("=", 1)
                    for line in report.read_text(encoding="utf-8").splitlines()
                    if "=" in line
                )
                reports[name] = values
                self.assertEqual(values["HOME"], expected_home)
                self.assertEqual(
                    values["PATH"],
                    "/usr/bin:/bin:/usr/sbin:/sbin",
                )
                self.assertNotIn("NVM_DIR", values)
                self.assertNotIn("ANTHROPIC_API_KEY", values)
                self.assertNotIn("OPENAI_API_KEY", values)
            self.assertEqual(
                reports["codex"]["CODEX_HOME"],
                str(root.resolve() / "providers" / "codex"),
            )
            self.assertEqual(
                reports["codex"]["CODEX_INSTALL_DIR"],
                str(root.resolve() / "providers" / "bin"),
            )


if __name__ == "__main__":
    unittest.main()
