"""Measure how often an app's specs flake, and how long a replay takes, on the clean
app (#375; TESTING.md §5, ADR-0015)."""

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from typing import Final, NoReturn
from unittest.mock import patch

import anthropic
from aqa_runner.anthropic_client import AnthropicClient
from aqa_runner.model_router import ModelRouter
from langchain_anthropic import ChatAnthropic

# Every class that a model client of ours is built through.
CLIENTS: Final[tuple[type, ...]] = (
    ModelRouter,
    AnthropicClient,
    ChatAnthropic,
    anthropic.Anthropic,
    anthropic.AsyncAnthropic,
)


class ClientBuiltError(Exception):
    """A model client was asked for where none may be built."""


@dataclass
class Watch:
    """How many model clients anything in this process has asked for."""

    built: int = 0


@contextmanager
def no_client() -> Iterator[Watch]:
    """Refuse and count every model client, so that none exists and nothing can be
    spent. It can't see another process, or a provider called without CLIENTS."""
    watch = Watch()

    def refuse(*_: object, **__: object) -> NoReturn:
        watch.built += 1
        raise ClientBuiltError

    with ExitStack() as patches:
        for client in CLIENTS:
            # ChatAnthropic inherits its `__init__`. mock takes ours off again, where
            # writing the inherited one back would leave a copy behind.
            patches.enter_context(patch.object(client, "__init__", refuse))
        yield watch
