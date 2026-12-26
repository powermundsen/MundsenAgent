from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from mundsen_agent.context import (
    MAX_CONTEXT_CHARS,
    build_instance_context,
    unusable_context_files,
)
from mundsen_agent.paths import MundsenAgentPaths


class TestInstanceContext(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.paths = MundsenAgentPaths.from_root(Path(self.tempdir.name) / "Mundsen Agent")
        (self.paths.instance_dir / "memory").mkdir(parents=True)

    def test_loads_profile_threads_reminders_and_today(self) -> None:
        (self.paths.instance_dir / "MEMORY.md").write_text(
            "Long memory", encoding="utf-8"
        )
        (self.paths.instance_dir / "memory" / "user_profile.md").write_text(
            "Likes short replies", encoding="utf-8"
        )
        (self.paths.instance_dir / "memory" / "open-threads.md").write_text(
            "Follow up project", encoding="utf-8"
        )
        (self.paths.instance_dir / "reminders.md").write_text(
            "2026-07-30 | 2 | Pack bag", encoding="utf-8"
        )
        (self.paths.instance_dir / "memory" / "2026-07-28.md").write_text(
            "Worked on setup", encoding="utf-8"
        )
        for path in self.paths.instance_dir.rglob("*.md"):
            os.chmod(path, 0o600)

        context = build_instance_context(
            self.paths,
            timezone="Europe/Oslo",
            now=lambda: datetime(2026, 7, 28, 10, tzinfo=ZoneInfo("Europe/Oslo")),
        )

        self.assertIn("Likes short replies", context)
        self.assertIn("Follow up project", context)
        self.assertIn("Pack bag", context)
        self.assertIn("Worked on setup", context)
        self.assertIn("Local date: 2026-07-28", context)

    def _write(self, relative: str, text: str, mode: int = 0o600) -> Path:
        path = self.paths.instance_dir / relative
        path.write_text(text, encoding="utf-8")
        os.chmod(path, mode)
        return path

    def test_symlinked_context_is_left_out_without_leaking(self) -> None:
        target = Path(self.tempdir.name) / "outside"
        target.write_text("outside secret", encoding="utf-8")
        os.chmod(target, 0o600)
        (self.paths.instance_dir / "MEMORY.md").symlink_to(target)
        self._write("reminders.md", "2026-07-30 | 2 | Pack bag")

        context = build_instance_context(self.paths, timezone="UTC")

        self.assertNotIn("outside secret", context)
        self.assertIn("Long-term memory", context)
        self.assertIn("Pack bag", context)

    def test_symlinked_memory_directory_is_left_out(self) -> None:
        outside = Path(self.tempdir.name) / "elsewhere"
        outside.mkdir()
        (outside / "user_profile.md").write_text("outside secret", encoding="utf-8")
        os.chmod(outside / "user_profile.md", 0o600)
        (self.paths.instance_dir / "memory").rmdir()
        (self.paths.instance_dir / "memory").symlink_to(outside)

        self.assertNotIn(
            "outside secret", build_instance_context(self.paths, timezone="UTC")
        )

    def test_empty_instance_has_no_context(self) -> None:
        self.assertEqual(
            build_instance_context(self.paths, timezone="UTC"),
            "",
        )

    def test_world_readable_file_does_not_stop_the_reply(self) -> None:
        self._write("memory/user_profile.md", "exposed detail", mode=0o644)
        self._write("memory/open-threads.md", "Follow up project")

        context = build_instance_context(self.paths, timezone="UTC")

        self.assertNotIn("exposed detail", context)
        self.assertIn("Follow up project", context)
        self.assertIn("Files left out", context)
        self.assertEqual(
            unusable_context_files(self.paths, timezone="UTC"),
            ["context file is not private: user_profile.md"],
        )

    def test_damaged_text_is_left_out(self) -> None:
        path = self._write("MEMORY.md", "")
        path.write_bytes(b"\xff\xfe broken")
        self._write("memory/open-threads.md", "Follow up project")

        self.assertIn(
            "Follow up project", build_instance_context(self.paths, timezone="UTC")
        )

    def test_long_memory_does_not_push_out_threads_and_reminders(self) -> None:
        self._write("MEMORY.md", "m" * 100_000)
        self._write("memory/user_profile.md", "p" * 40_000)
        self._write("memory/open-threads.md", "Follow up project")
        self._write("reminders.md", "2026-07-30 | 2 | Pack bag")

        context = build_instance_context(self.paths, timezone="UTC")

        self.assertIn("Follow up project", context)
        self.assertIn("Pack bag", context)
        self.assertLess(len(context), MAX_CONTEXT_CHARS + 1024)

    def test_a_long_work_log_keeps_the_newest_lines(self) -> None:
        lines = "\n".join(f"entry {number}" for number in range(12_000))
        self._write("memory/2026-07-28.md", lines[-120_000:])
        self._write("MEMORY.md", "m" * 60_000)

        context = build_instance_context(
            self.paths,
            timezone="UTC",
            now=lambda: datetime(2026, 7, 28, 10, tzinfo=ZoneInfo("UTC")),
        )

        self.assertIn("entry 11999", context)


if __name__ == "__main__":
    unittest.main()
