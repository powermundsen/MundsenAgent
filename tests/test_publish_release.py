from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "installer" / "publish-release.sh"

# Stands in for GitHub as the Actions token sees it: the repository setting is
# off limits (403), the release itself is readable.
FAKE_GH = """#!/bin/bash
printf '%s\\n' "$*" >> "$FAKE_DIR/calls"
case "$*" in
  api*immutable-releases*)
    echo 'gh: Resource not accessible by integration (HTTP 403)' >&2; exit 1 ;;
  api*releases/tags/*)
    count="$(cat "$FAKE_DIR/reads" 2>/dev/null || echo 0)"
    echo $((count + 1)) > "$FAKE_DIR/reads"
    if [ "$FAKE_IMMUTABLE" = error ]; then exit 1; fi
    if [ "$count" -lt "${FAKE_DELAY:-0}" ]; then echo false; else echo "$FAKE_IMMUTABLE"; fi ;;
  "release create"*) exit "${FAKE_CREATE_EXIT:-0}" ;;
esac
"""


class TestPublishRelease(unittest.TestCase):
    def publish(self, immutable: str, tag: str = "v1.2.3", **extra: str):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        gh = root / "gh"
        gh.write_text(FAKE_GH, encoding="utf-8")
        gh.chmod(0o755)
        dist = root / "dist"
        dist.mkdir()
        (dist / "SHA256SUMS").write_text("x\n", encoding="utf-8")
        result = subprocess.run(
            ["bash", str(SCRIPT), tag, str(dist)],
            env={
                **os.environ,
                "PATH": f"{root}{os.pathsep}{os.environ['PATH']}",
                "GITHUB_REPOSITORY": "example/project",
                "RELEASE_CHECK_DELAY": "0",
                "FAKE_DIR": str(root),
                "FAKE_IMMUTABLE": immutable,
                **extra,
            },
            capture_output=True,
            text=True,
            timeout=30,
        )
        calls = (root / "calls").read_text(encoding="utf-8").splitlines()
        return result, calls

    def test_immutable_release_is_published_and_stays_public(self) -> None:
        result, calls = self.publish("true")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(calls[0].startswith("release create v1.2.3 "))
        self.assertIn("--draft", calls[0])
        self.assertIn("SHA256SUMS", calls[0])
        self.assertNotIn("--prerelease", calls[0])
        self.assertIn("release edit v1.2.3 --draft=false", calls)
        self.assertNotIn("release edit v1.2.3 --draft=true", calls)

    def test_mutable_release_is_withdrawn_and_fails(self) -> None:
        result, calls = self.publish("false")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(calls[-1], "release edit v1.2.3 --draft=true")

    def test_unreadable_status_fails_closed(self) -> None:
        result, calls = self.publish("error")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(calls[-1], "release edit v1.2.3 --draft=true")

    def test_late_immutable_status_is_accepted(self) -> None:
        result, calls = self.publish("true", FAKE_DELAY="2")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("release edit v1.2.3 --draft=true", calls)

    def test_failed_upload_is_never_published(self) -> None:
        result, calls = self.publish("true", FAKE_CREATE_EXIT="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(calls), 1)

    def test_prerelease_tag_is_marked(self) -> None:
        result, calls = self.publish("true", tag="v1.2.3-rc1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--prerelease", calls[0])


if __name__ == "__main__":
    unittest.main()
