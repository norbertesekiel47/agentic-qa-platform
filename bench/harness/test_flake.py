"""Tests for flake.py: the command that measures flake and replay time on a clean app
(#375).

Docker, git and, but for one test, the replays are faked. `RealReplayTests` replays a
loopback page in Chromium.

Run: uv run pytest bench/harness/test_flake.py
"""

import subprocess
import sys
import unittest
from collections.abc import Mapping
from pathlib import Path

import flake
from flake import CLIENTS, ClientBuiltError
from langchain_anthropic import ChatAnthropic

# What a class with no `__init__` of its own has.
INHERITED = "inherited"


def inits() -> Mapping[str, object]:
    """The `__init__` that each watched class itself has."""
    return {each.__name__: vars(each).get("__init__", INHERITED) for each in CLIENTS}


class WatchTests(unittest.TestCase):
    def test_every_way_to_build_a_client_is_refused_and_counted(self) -> None:
        with flake.no_client() as watch:
            for number, client in enumerate(CLIENTS, 1):
                with self.subTest(client.__name__):
                    self.assertRaises(ClientBuiltError, client)
                    self.assertEqual(watch.built, number)
            settings = {"model": "claude-sonnet-5-5", "api_key": "fake-key"}
            self.assertRaises(ClientBuiltError, ChatAnthropic.model_validate, settings)
            self.assertEqual(watch.built, 6)

    def test_each_class_is_as_it_was_however_the_watch_ends(self) -> None:
        before = inits()
        self.assertEqual(before["ChatAnthropic"], INHERITED)
        for error in (None, RuntimeError(), KeyboardInterrupt(), SystemExit()):
            with self.subTest(type(error).__name__):
                try:
                    with flake.no_client():
                        self.assertNotEqual(inits(), before)
                        if error is not None:
                            raise error
                except (RuntimeError, KeyboardInterrupt, SystemExit) as raised:
                    self.assertIs(raised, error)
                self.assertEqual(inits(), before)

    def test_importing_the_command_changes_no_class(self) -> None:
        code = (
            "import sys\n"
            f"sys.path.insert(0, {str(Path(__file__).parent)!r})\n"
            "import anthropic\n"
            "from aqa_runner.anthropic_client import AnthropicClient\n"
            "from aqa_runner.model_router import ModelRouter\n"
            "from langchain_anthropic import ChatAnthropic\n"
            "found = [ModelRouter, AnthropicClient, ChatAnthropic]\n"
            "found += [anthropic.Anthropic, anthropic.AsyncAnthropic]\n"
            "before = [dict(vars(each)).get('__init__') for each in found]\n"
            "import flake\n"
            "assert list(flake.CLIENTS) == found\n"
            "after = [dict(vars(each)).get('__init__') for each in found]\n"
            "print(all(a is b for a, b in zip(before, after, strict=True)))\n"
        )
        shown = subprocess.check_output([sys.executable, "-c", code], text=True)
        self.assertEqual(shown, "True\n")


if __name__ == "__main__":
    unittest.main()
