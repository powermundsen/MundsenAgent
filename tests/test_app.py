from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from mundsen_agent import cli
from mundsen_agent.app import build_bridge
from mundsen_agent.config import parse_env_file
from mundsen_agent.instance import InstanceSettings
from mundsen_agent.onboarding import OnboardingState, OnboardingStore
from mundsen_agent.paths import MundsenAgentPaths
from mundsen_agent.router.models import AgentResponse
from mundsen_agent.setup import configure_telegram, create_instance, set_runtime_value


class FakeTelegram:
    def __init__(self) -> None:
        self.messages: list[str] = []

    def send_typing(self, chat_id: int) -> None:
        pass

    def send_message(self, chat_id: int, html_text: str) -> int:
        self.messages.append(html_text)
        return len(self.messages)


class TestWiredRuntime(unittest.TestCase):
    """The real runtime with synthetic notes and no provider or network."""

    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.root = Path(self.tempdir.name) / "Agent"
        self.paths = MundsenAgentPaths.from_root(self.root)
        self.prompts: list[str] = []
        # Settings from the developer's own shell must never reach a test.
        environment = mock.patch.dict(
            os.environ,
            {"HOME": self.tempdir.name, "PATH": os.environ.get("PATH", "")},
            clear=True,
        )
        environment.start()
        self.addCleanup(environment.stop)

    def start(self, *, onboarded: bool = True, **settings: str):
        create_instance(
            self.paths,
            InstanceSettings(1, "Local", "en", "UTC", "natural", "general", "claude"),
            choices={"MUNDSEN_UPDATE_CHECK": "0", **settings},
        )
        configure_telegram(
            self.paths,
            token="123456789:abcdefghijklmnopqrstuvwxyzABCDE",
            chat_id=1001,
        )
        OnboardingStore(self.paths.onboarding_state_file).save(
            OnboardingState(completed=onboarded, opening_sent=True)
        )
        self.write("memory/2026-01-05.md", "- The bicycle workshop opens at ten\n")
        bridge = build_bridge(self.paths)
        bridge.client = self.telegram = FakeTelegram()

        def call(message: str, **_: object) -> AgentResponse:
            self.prompts.append(message)
            return AgentResponse(text="ok", agent="claude", success=True)

        bridge.router.inner.adapters["claude"].call = call
        return bridge

    def write(self, relative: str, text: str, mode: int = 0o600) -> None:
        path = self.paths.instance_dir / relative
        path.write_text(text, encoding="utf-8")
        os.chmod(path, mode)

    def ask(self, bridge, text: str) -> str:
        bridge.process_update({"message": {"chat": {"id": 1001}, "text": text}})
        self.assertTrue(bridge.process_one_job())
        return self.telegram.messages[-1]

    def at(self, hour: int):
        clock = mock.patch("mundsen_agent.app.datetime")
        patched = clock.start()
        self.addCleanup(clock.stop)
        patched.now.side_effect = lambda zone: datetime(2026, 7, 28, hour, tzinfo=zone)

    def test_old_note_reaches_the_agent_only_when_search_is_on(self) -> None:
        self.ask(self.start(), "When does the bicycle workshop open?")
        self.assertNotIn("opens at ten", self.prompts[-1])
        self.assertIn("Optional features on: none", self.prompts[-1])

        cli.main(["--home", str(self.root), "features", "enable", "memory-search"])
        self.ask(self.start(), "When does the bicycle workshop open?")
        self.assertIn("[2026-01-05.md, 2026-01-05]", self.prompts[-1])
        self.assertIn("opens at ten", self.prompts[-1])

    def test_the_first_conversation_does_not_search(self) -> None:
        bridge = self.start(onboarded=False, MUNDSEN_FEATURES="memory-search")
        self.ask(bridge, "When does the bicycle workshop open?")

        self.assertNotIn("opens at ten", self.prompts[-1])

    def test_reminder_waits_for_morning_and_can_be_finished(self) -> None:
        bridge = self.start(MUNDSEN_REMINDER_FOLLOWUPS="1")
        self.write("reminders.md", "2026-01-01 | 0 | Call the plumber\n")
        self.at(3)
        bridge._send_scheduled_notifications()
        self.assertEqual(self.telegram.messages, [])

        self.at(9)
        bridge._send_scheduled_notifications()
        self.assertIn("Call the plumber", self.telegram.messages[-1])
        self.assertIn("Done: Call the plumber", self.ask(bridge, "/done"))
        self.assertEqual(self.prompts, [])

    def test_unsafe_reminders_do_not_silence_other_sources(self) -> None:
        connector = Path(self.tempdir.name) / "connector"
        payload = json.dumps([{"key": "smart-home:urgent:1", "text": "Water leak"}])
        connector.write_text(f"#!/bin/sh\necho '{payload}'\n", encoding="utf-8")
        os.chmod(connector, 0o700)
        bridge = self.start(
            MUNDSEN_MODULES="smart-home",
            MUNDSEN_SMART_HOME_COMMAND=str(connector),
            MUNDSEN_SMART_HOME_NOTIFICATIONS="1",
        )
        self.write("reminders.md", "2026-01-01 | 0 | Hidden\n", mode=0o644)
        self.at(3)
        bridge._send_scheduled_notifications()

        self.assertEqual(self.telegram.messages, ["Water leak"])

    def run_cli(self, *arguments: str) -> tuple[int, str]:
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            code = cli.main(["--home", str(self.root), *arguments])
        return code, output.getvalue()

    def test_feature_command_never_saves_an_invalid_choice(self) -> None:
        self.start()
        code, output = self.run_cli("features", "enable", "local-transcription")
        self.assertEqual(code, 1)
        self.assertIn("requires", output)
        self.assertEqual(self.run_cli("features", "enable", "nonsense")[0], 1)
        self.assertEqual(
            parse_env_file(self.paths.runtime_config_file)["MUNDSEN_FEATURES"], ""
        )

    def test_a_feature_that_stopped_working_can_be_disabled(self) -> None:
        self.start()
        set_runtime_value(self.paths, "MUNDSEN_FEATURES", "local-transcription")

        self.assertEqual(
            self.run_cli("features", "disable", "local-transcription")[0], 0
        )

    def test_memory_command_searches_locally(self) -> None:
        self.start()

        self.assertIn(
            "opens at ten", self.run_cli("memory", "search", "bicycle")[1]
        )


if __name__ == "__main__":
    unittest.main()
