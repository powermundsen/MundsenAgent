from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path


def _load_scanner():
    path = Path(__file__).resolve().parents[1] / "installer" / "privacy-scan.py"
    spec = importlib.util.spec_from_file_location("mundsen_agent_privacy_scan", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("privacy scanner could not be loaded")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestPrivacyScan(unittest.TestCase):
    def test_synthetic_token_does_not_hide_other_finding_on_same_line(self) -> None:
        scanner = _load_scanner()
        findings = scanner._scan_payload(
            b"123456789:abcdefghijklmnopqrstuvwxyzABCDE PRIVATE_PERSON",
            display_path="fixture.txt",
            repository_path="fixture.txt",
            patterns={
                "Telegram bot token": scanner.PATTERNS["Telegram bot token"],
                "private deny text": re.compile(b"PRIVATE_PERSON"),
            },
        )

        self.assertEqual(findings, ["fixture.txt: private deny text"])

    def _scan_one_commit(self, email: str, message: str) -> tuple[int, str]:
        scanner = _load_scanner()
        with tempfile.TemporaryDirectory() as temp:
            subprocess.run(["git", "init", "-q", temp], check=True)
            identity = ["-c", "user.name=Test", "-c", f"user.email={email}"]
            subprocess.run(
                ["git", "-C", temp, *identity, "-c", "commit.gpgsign=false",
                 "commit", "-q", "--allow-empty", "-m", message],
                check=True,
            )
            previous = os.getcwd()
            os.chdir(temp)
            errors = io.StringIO()
            try:
                with contextlib.redirect_stderr(errors), contextlib.redirect_stdout(
                    io.StringIO()
                ):
                    code = scanner.main(["--commits", "HEAD"])
            finally:
                os.chdir(previous)
        return code, errors.getvalue()

    def test_private_author_address_is_found_but_not_printed(self) -> None:
        code, errors = self._scan_one_commit("person@mail.invalid", "Change")

        self.assertEqual(code, 1)
        self.assertIn("private email address", errors)
        self.assertNotIn("person@mail.invalid", errors)

    def test_private_address_in_the_message_is_found(self) -> None:
        code, _ = self._scan_one_commit(
            "1+user@users.noreply.github.com",
            "Change\n\nCo-authored-by: P <person@mail.invalid>",
        )

        self.assertEqual(code, 1)

    def test_noreply_addresses_pass(self) -> None:
        code, errors = self._scan_one_commit(
            "1+user@users.noreply.github.com", "Change"
        )

        self.assertEqual((code, errors), (0, ""))


if __name__ == "__main__":
    unittest.main()
