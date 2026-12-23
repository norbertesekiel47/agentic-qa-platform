"""The page's own text at the moment of its live picture (#369, SECURITY §5),
which `take_screenshot` scans when it is asked to: OCR misreads some values,
and a first baseline is a picture a person commits.

The picture and the text are of one moment because the page is held between
them (`held_still`), and the text is what a DevTools DOM snapshot holds of the
page and its every frame (`page_text`)."""

import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from itertools import batched
from typing import Annotated, NotRequired, TypedDict

from playwright.async_api import CDPSession
from pydantic import Field, TypeAdapter

# The attributes Chromium draws text from, where no text node holds it: an
# image's that didn't load, an option's or its group's, and an empty field's.
DRAWN_ATTRIBUTES = frozenset({"alt", "label", "placeholder"})

# The elements whose text nodes are source. A style sheet's `content`, and a
# script a style shows, are in the layout's text once the page draws them.
SOURCE = frozenset({"SCRIPT", "STYLE"})

# A place in a snapshot's strings, or NONE.
NONE = -1
type _Text = Annotated[int, Field(ge=NONE)]


# https://chromedevtools.github.io/devtools-protocol/tot/DOMSnapshot/#type-DocumentSnapshot
class _Values(TypedDict):
    value: list[_Text]


class _Nodes(TypedDict):
    """Each node's name, text, parent and attributes (name and value by
    turns), and the values of the fields. A textarea's is its textValue."""

    nodeName: list[_Text]
    nodeValue: list[_Text]
    parentIndex: list[int]
    attributes: list[list[_Text]]
    inputValue: NotRequired[_Values]
    textValue: NotRequired[_Values]


class _Layout(TypedDict):
    text: list[_Text]


class _Document(TypedDict):
    nodes: _Nodes
    layout: _Layout


class _Snapshot(TypedDict):
    strings: list[str]
    documents: list[_Document]


_SNAPSHOT = TypeAdapter(_Snapshot)


@asynccontextmanager
async def held_still(devtools: CDPSession, within: float) -> AsyncIterator[None]:
    """Hold the page while the block runs: stopped at a `debugger` statement
    of ours, it runs no script, timer, callback or parser, in any frame of its
    process, and still answers `devtools` and draws. It goes on from there
    afterwards, however the block ends, with nothing it had due lost.

    Letting it go may take `within` seconds more: a page that is busy for good
    never answers, and is left with the message that lets it go."""
    held = asyncio.Event()
    # https://chromedevtools.github.io/devtools-protocol/tot/Debugger/#event-paused
    devtools.once("Debugger.paused", lambda _: held.set())

    async def hold() -> None:
        await devtools.send("Debugger.enable")
        # Answered once the page goes on. In a page let go of meanwhile, the
        # statement does nothing.
        await devtools.send("Runtime.evaluate", {"expression": "debugger"})

    holding = asyncio.create_task(hold())
    try:
        await held.wait()
        yield
    finally:
        try:
            async with asyncio.timeout(within):
                await devtools.send("Debugger.disable")
                await holding
        finally:
            holding.cancel()


def page_text(reply: object, frames: int) -> str | None:
    """The text `reply`, a DOM snapshot, holds of a page of `frames` frames,
    its own document's with them, a line for each piece. None when that isn't
    all of it: a frame's document is missing, as one's in a process of its own
    is, or the reply is in a shape this doesn't read."""
    try:
        snapshot = _SNAPSHOT.validate_python(reply)
        strings = snapshot["strings"]
        texts = [
            strings[text]
            for document in snapshot["documents"]
            for text in _texts(document, strings)
            if text != NONE
        ]
    except IndexError, ValueError:
        # An index past what it indexes, or lists out of step. The error,
        # which can quote the page, is dropped.
        return None
    return "\n".join(texts) if len(snapshot["documents"]) == frames else None


def _texts(document: _Document, strings: list[str]) -> Iterator[int]:
    """The places in `strings` of what `document` draws as text, or can: the
    text its layout draws, CSS's `content` with it, in order, so a value that
    elements split is whole once the spaces are out; its fields' values;
    every text node, hidden or not, but a script's or a style sheet's; and the
    attributes in `DRAWN_ATTRIBUTES`."""
    nodes = document["nodes"]
    yield from document["layout"]["text"]
    for values in (nodes.get("inputValue"), nodes.get("textValue")):
        if values is not None:
            yield from values["value"]
    names = [strings[name].upper() for name in nodes["nodeName"]]
    for name, text, parent, attributes in zip(
        names,
        nodes["nodeValue"],
        nodes["parentIndex"],
        nodes["attributes"],
        strict=True,
    ):
        if name == "#TEXT" and names[parent] not in SOURCE:
            yield text
        for key, value in batched(attributes, 2, strict=True):
            if strings[key] in DRAWN_ATTRIBUTES:
                yield value
