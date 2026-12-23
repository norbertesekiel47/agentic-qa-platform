"""A run's verifier (ADR-0024's #256 and #370 amendments): each `model_verify`
check whose target resolved comes here (`evaluation.Verify`), in a verified
replay in assertion order (`Verifying`), and in an explore attempt at each
evaluation of a bound check, `assert_check`'s and each `finish`'s
(`explore._verifier`).

Unless the run was interrupted, an earlier call got no response or the run's
spend is gone, the verifier looks at the page once: an accessibility
snapshot, in which it finds the ref of the very element the target resolved
to, then the check's evidence in the folder its run gives the look
(`Verifier.place`): a verified replay's `verified/assertion-<index>/`, an
explore attempt's `verified/<check id>-<k>/` in its part, the snapshot and
the page's masked screenshot among it (`evidence`). Only when both the ref
and the screenshot are there does it send the verifier role the
expectation's text, the two references and that screenshot
(`verifier.verify_request`), never the snapshot, and read what the reply
decides (`verifier.judged`). Each priced response is on disk in `costs.jsonl`
before anything else runs (`Spending`), its mode the run's kind: `verified`,
out of `verified_model_usd`, or `explore`, out of `model_usd`. A call that got
no response, or whose cost line isn't on disk, is a stop of the whole run,
and no later call is made."""

import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Final, Literal

from aqa_core.compiled import CompiledScript, ModelVerify
from aqa_core.spec import Spec
from langchain_core.messages import BaseMessage
from playwright.async_api import ElementHandle

from aqa_runner.anthropic_client import ProviderError
from aqa_runner.binding import same_element
from aqa_runner.browser_session import BrowserSession, RefError
from aqa_runner.evaluation import Verified, bounded, looked
from aqa_runner.evidence import Asked, Shot, capture_evidence
from aqa_runner.model_router import ModelCallError, ModelRouter
from aqa_runner.model_turns import (
    UNRECORDED,
    UNSENT,
    Spending,
    UnsentRequestError,
    no_response,
    unspelled,
)
from aqa_runner.redaction import Redacted, Redactor
from aqa_runner.replay_result import Stop
from aqa_runner.run_record import RunRecord, UnrecordedCostError
from aqa_runner.verifier import VerifierVerdict, judged, verify_request

# Why the verifier wasn't called, in fixed words.
INTERRUPTED: Final = "the run was interrupted, so the verifier wasn't called"
SILENCED: Final = (
    "an earlier verifier call got no response, so the verifier wasn't called"
)
INCOMPLETE: Final = (
    "an earlier verifier call's cost line isn't on disk, so the verifier wasn't called"
)
SPENT: Final = "the verified budget ran out, so the verifier wasn't called"
# Explore's, whose calls spend the run's own budget, `model_usd` (#370).
EXPLORE_SPENT: Final = "the run's spend budget ran out, so the verifier wasn't called"
NO_REF: Final = (
    "the target's element has no ref in the page's snapshot, so the verifier "
    "wasn't called"
)
WITHHELD: Final = "the screenshot was withheld, so the verifier wasn't called"

# What a check's evidence saves of the page: its screenshot after the look,
# the one sent, and no "before".
_AFTER: Final = Asked(after=True, sent=True)

# An element's ref in a session's snapshot: page text that imitates one reads
# `(ref=` (`snapshot_refs.as_text`).
_REF: Final = re.compile(r"\[ref=(e[0-9]+)\]")

# The stops of the whole run a verifier's call can hit.
type VerifierStop = Literal["no_response", "record_error"]


@dataclass
class Verifier:
    """One run's verifier, whichever kind of run it is in: its router and
    spend, the spec whose expectations it checks, whether the run is
    interrupted yet, the bound on each look at the page, the cost mode its
    calls are priced under, the run's kind, and why it makes no call once the
    spend is gone, in that run's words. `place` gives the record and folder a
    look at a check is saved in, asked only once nothing stops the look, and
    `stopped` keeps each stop of the whole run its calls hit as the run's;
    once one is hit, no call is made. `verify` is what the run's evaluation
    hands each `model_verify` check."""

    router: ModelRouter
    spending: Spending
    spec: Spec
    interrupted: Callable[[], bool]
    seconds: float
    mode: Literal["verified", "explore"]
    spent: str
    place: Callable[[ModelVerify], tuple[RunRecord, str]]
    stopped: Callable[[VerifierStop, Redacted], None]
    _silenced: str | None = field(default=None, init=False)

    async def verify(
        self, session: BrowserSession, check: ModelVerify, element: ElementHandle
    ) -> Verified:
        """What `check` comes to, its target resolved to `element` (module
        docstring). A record that can't take its evidence raises, as a step's
        evidence does; a look at the page that raises leaves the check not
        evaluated (`evaluation.evaluate`)."""
        if (unasked := self._unasked()) is not None:
            return Verified("inconclusive", unasked)
        record, folder = self.place(check)
        seconds = self.seconds
        snapshot = await bounded(looked(session.snapshot, seconds), seconds)
        ref = await bounded(_ref_of(session, snapshot, element), seconds)
        saved = await capture_evidence(
            record, session, folder, None, snapshot, asked=_AFTER
        )
        shot = saved.after
        verdict = await self._asked(session, check, ref, shot)
        return replace(verdict, folder=folder, shot=shot)

    async def _asked(
        self,
        session: BrowserSession,
        check: ModelVerify,
        ref: str | None,
        shot: Shot | None,
    ) -> Verified:
        """What the verifier decides of `check`, shown the screenshot `shot`
        saved and citing `ref`, or why it wasn't asked: no ref, no screenshot,
        a request that still spells a bound value, or a run interrupted by
        now."""
        if ref is None:
            return Verified("inconclusive", NO_REF)
        if shot is None or shot.image is None or shot.path is None:
            return Verified("inconclusive", WITHHELD)
        expectation = self.spec.frontmatter.expect[check.expect_index].text
        messages = verify_request(
            expectation, shot.path, ref, shot.image, redactor=session.redactor
        )
        try:
            unspelled(session.redactor)(messages)
        except UnsentRequestError:
            return Verified("inconclusive", UNSENT)
        if self.interrupted():
            return Verified("inconclusive", INTERRUPTED)
        cited = frozenset({shot.path, ref})
        return await self._called(messages, cited, session.redactor)

    async def _called(
        self, messages: list[BaseMessage], cited: frozenset[str], redactor: Redactor
    ) -> Verified:
        """What the reply to `messages` decides (`verifier.judged`), or the stop
        of the whole run its call hit: no response, or a cost line not on
        disk."""
        try:
            routed = await self.router.call(
                "verifier",
                self.mode,
                messages,
                schema=VerifierVerdict,
                spend=self.spending.spend(),
            )
        except UnrecordedCostError:
            return self._stopped("record_error", UNRECORDED, INCOMPLETE)
        except (ModelCallError, ProviderError) as error:
            return self._stopped("no_response", no_response(error), SILENCED)
        return judged(routed, cited, redactor)

    def _unasked(self) -> str | None:
        """Why no capture or call is made for the next check, if any."""
        if self.interrupted():
            return INTERRUPTED
        if self._silenced is not None:
            return self._silenced
        if self.spending.left <= 0:
            return self.spent
        return None

    def _stopped(self, outcome: VerifierStop, reason: str, later: str) -> Verified:
        """Stop the run on `outcome`, for `reason`, which is also the check's,
        and give `later` as why no later check calls the verifier."""
        scanned: Redacted = self.spending.record.redactor.redact(reason)
        self.stopped(outcome, scanned)
        self._silenced = later
        return Verified("inconclusive", scanned)


@dataclass
class Verifying:
    """One verified run's verifier (`Verifier`): its router and spend, the
    spec and the script it replays, whether the run is interrupted yet, and
    the bound on each look at the page. Its calls are priced as `verified`,
    out of `verified_model_usd`, and each look at a check is saved in
    `verified/assertion-<index>/` of the spend's record. `verify` is what the
    run's evaluation hands each `model_verify` check. `stops` are the stops of
    the whole run its calls hit, and once one is hit no call is made."""

    router: ModelRouter
    spending: Spending
    spec: Spec
    script: CompiledScript
    interrupted: Callable[[], bool]
    seconds: float
    stops: list[Stop] = field(default_factory=list)
    _verifier: Verifier = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._verifier = Verifier(
            self.router,
            self.spending,
            self.spec,
            self.interrupted,
            self.seconds,
            "verified",
            SPENT,
            self._place,
            self._stopped,
        )

    async def verify(
        self, session: BrowserSession, check: ModelVerify, element: ElementHandle
    ) -> Verified:
        """What `check` comes to, its target resolved to `element`
        (`Verifier.verify`)."""
        return await self._verifier.verify(session, check, element)

    def _place(self, check: ModelVerify) -> tuple[RunRecord, str]:
        # An assertion's id may hold `/`, so its folder is named by its index.
        indexes = {each.id: index for index, each in enumerate(self.script.assertions)}
        return self.spending.record, f"verified/assertion-{indexes[check.id]}"

    def _stopped(self, outcome: VerifierStop, reason: Redacted) -> None:
        self.stops.append(Stop(outcome, reason))


async def _ref_of(
    session: BrowserSession, snapshot: str, element: ElementHandle
) -> str | None:
    """The ref `snapshot`, the session's current one, gives `element` itself,
    by identity, not by a role or name it shares with another; None when it
    gives that element none, as for one Playwright folds into its parent's
    line (LAB_NOTES, 2026-10-02). A ref whose element has left the page names
    nothing."""
    refs: list[str] = _REF.findall(snapshot)
    for ref in dict.fromkeys(refs):
        try:
            found = await session.locate(ref)
        except RefError:
            continue
        try:
            if await same_element(element, found):
                return ref
        finally:
            await found.dispose()
    return None
