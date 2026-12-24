"""An explore run's outcome and its documents (ADR-0024's and ADR-0026's
#53 P12 amendments).

`present` projects a run's results into `explore.json`, whose `egress`
member is the top-level `egress.json`; the CLI's line reads from that
document. It is not every way a run's results leave the process: tool
errors and turn records are `aqa_runner.reasons`', `confirmation/egress.json`
is replay's, evidence is `aqa_runner.evidence`'s, and what a failed
confirmation tells the next attempt is `feedback`'s (#56). It copies an
allow-list, field by field, never a result object or a reflection of one
(`dataclasses.asdict`, `vars`, `model_dump`), so a field a result gains
later stays in memory until this list names it.

The run's record decides what is withheld: its scan, its session's, binds
every test secret the spec references, filled or not, and when it binds
any, no host, port or cause leaves, only counts, the predicate replay and
`aqa_runner.reasons` share. Every reason copied is scanned again with that
scan, since a `Redacted` mark doesn't say which run's scan made it, and so
is every reason assembled here. A copied reason otherwise keeps what replay
gave it: in a run that binds nothing, a Playwright message's first line
(`redaction.error_text`).

`final_outcome` picks the outcome when several causes hold at once. Spec and
secret errors (5, 12) and a run record that can't be created (15) stop
before the egress proxy opens, so they never reach here.

Neither touches a browser, model, graph, file or clock: a record is read
for its ID, path, scan and the intents it holds unresolved in memory."""

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Final, Literal

from aqa_core.compiled import (
    CompiledScript,
    ModelVerify,
    Navigate,
    PixelDiff,
    Press,
    Reload,
    Step,
)
from aqa_core.spec import Spec

from aqa_runner.egress import InfrastructureEvent
from aqa_runner.egress_proxy import EgressBlocks, PhaseTraffic
from aqa_runner.evaluation import UNFAILED, AssertionResult
from aqa_runner.executor import RunResult, StepResult
from aqa_runner.redaction import Redacted, Redactor
from aqa_runner.run_record import PendingIntent, RunRecord, phase_parts

# How an explore run that opened its egress proxy ends, with its exit code
# (API.md §7). The order is the precedence, `final_outcome` taking the first
# that holds: a block, which the user must answer before anything else the
# run says means much; side effects whose outcome is unknown, which nothing
# may repeat (AGENTS.md §6); the infrastructure errors; a provider that gave
# no response; giving up; and compiling, only when nothing else holds.
type Outcome = Literal[
    "egress_blocked",
    "non_resumable",
    "no_sandbox",
    "reset_unsafe",
    "unreachable",
    "record_error",
    "no_response",
    "gave_up",
    "compiled",
]
EXIT_CODES: Final[Mapping[Outcome, int]] = {
    "egress_blocked": 6,
    "non_resumable": 4,
    "no_sandbox": 10,
    "reset_unsafe": 14,
    "unreachable": 13,
    "record_error": 15,
    "no_response": 11,
    "gave_up": 3,
    "compiled": 0,
}

# The causes the explore graph stops on itself. The others follow from what
# the run left: its egress blocks, unresolved intents, uncertain traffic and
# infrastructure events.
type Stoppage = Literal[
    "no_sandbox", "reset_unsafe", "record_error", "no_response", "gave_up"
]

# Whether a run published its compiled script, confirmed or not.
type Published = Literal["confirmed", "unconfirmed"]

# The reason a run gives when its confirmation, with no reset hook before
# it, saw a possible side effect that the attempt didn't (ADR-0025's #54
# amendment): it may have changed the app as it repeated the path.
REPEATED: Final = (
    "warning: the confirmation passed, but with no reset hook before it, it saw "
    "a possible side effect that the attempt didn't: repeating the path, or "
    "loading its start URL, may have changed the app (AGENTS.md §6). Declare a "
    "reset hook, and explore it again"
)

# The warning a script with a `model_verify` check carries each time explore
# publishes or keeps it (`model_judged`): text on a page can talk the verifier
# into a pass that no confirmation can catch (ADR-0024's #370 amendment; #401).
_MODEL_JUDGED: Final = (
    "warning: only the model judges these checks, so look at each of them "
    "yourself: {named}. A confirmation replay calls no model and checks only that "
    "each one's target can be found, and text on the page can sway the model (#401)"
)
# The warning each time explore publishes a script with a `pixel_diff` check
# (`first_baselines`): nothing has judged the picture the check now asks for,
# and it goes into the repository's history (ADR-0024's #369 amendment).
_FIRST_BASELINES: Final = (
    "warning: look at each of these first baselines yourself before you commit "
    "it: {named}. Check that it shows what the expectation says, since the "
    "confirmation compared it with nothing, and that it shows nothing sensitive, "
    "such as personal data, a token or a test secret's value: explore looks only "
    "for this run's test secrets, and can miss one. Earlier baselines stay in the "
    "folder until you delete them"
)


@dataclass(frozen=True)
class Stop:
    """A cause the explore graph stopped on, and why: fixed text, or a
    `reasons.reason`, scanned with the run's redactor either way."""

    outcome: Stoppage
    reason: Redacted


@dataclass(frozen=True)
class Phase:
    """How one phase of the run ended: its part of the run's record, which
    holds the phase's unresolved intents (`RunRecord.unresolved`), what
    ending its listener found uncertain (`EgressProxy.end_phase`), and how
    many policy events its browser session recorded, None for a
    confirmation whose replay raised, which reports none."""

    record: RunRecord
    traffic: PhaseTraffic
    policy_events: int | None


@dataclass(frozen=True)
class Confirmation(Phase):
    """The confirmation's phase, and its replay's result when replay
    returned one."""

    result: RunResult | None


@dataclass(frozen=True)
class ExploreEnd:
    """What an explore run knows once its last phase has ended: its record,
    whose ID it has and whose scan, its session's, decides what is withheld;
    each phase, in its part of that record; the egress blocks and the gate's
    infrastructure events as the last phase's end left them, which supersede
    what replay read; each planned check by ID with its last evaluation in
    the attempt, None while never bound; every cause the graph stopped on;
    whether it published a compiled script, confirmed or not; whether it
    warns that its confirmation may have changed the app (`REPEATED`); the
    warning of the checks only the model judges in the script it published
    (`model_judged`), None without one; each phase before the last
    attempt's, in run order (#56), so `attempt` and `confirmation` are the
    last attempt's; and the warning of the first baselines it published
    (`first_baselines`), None without one.

    A phase whose record isn't this record's part of its name, made from
    this record, so holding the intents this record's run left unresolved
    there, and scanning with its redactor, is refused (`ValueError`), and
    so is a confirmation's result of another run. Whether this record is the
    run's own, scanning with the redactor its session opens with, is its
    maker's to check: no session is here."""

    record: RunRecord
    attempt: Phase
    confirmation: Confirmation | None
    blocks: EgressBlocks
    infrastructure_events: tuple[InfrastructureEvent, ...]
    checks: Mapping[str, AssertionResult | None]
    stops: tuple[Stop, ...]
    published: Published | None
    earlier: tuple[Phase, ...] = ()
    repeated: bool = False
    judged: str | None = None
    pictured: str | None = None

    def __post_init__(self) -> None:
        for part, phase in _phases(self):
            if (
                phase.record.path != self.record.path / part
                or phase.record.run_id != self.record.run_id
                or phase.record.redactor is not self.record.redactor
                or not self.record.shares_journals(phase.record)
            ):
                raise ValueError(
                    f"{part} isn't a part made from this run's record, scanning "
                    "with its redactor"
                )
        for part, replayed in _replays(self):
            if replayed.run_id != self.record.run_id:
                raise ValueError(f"the {part}'s result is another run's")


def final_outcome(end: ExploreEnd) -> Outcome:
    """The outcome `end` exits with: of every cause that holds, the first
    in `EXIT_CODES`. An unresolved intent never lets the run compile; one
    with `side_effect: true` makes it non-resumable, and a read-only one is
    terminal but resumable, so its cause decides. A run that published
    nothing gives up unless something more decisive holds."""
    holding: set[Outcome] = {stop.outcome for stop in end.stops}
    unresolved = [intent for _, intent in _unresolved(end)]
    if end.blocks.blocked:
        holding.add("egress_blocked")
    if unresolved:
        side_effect = any(intent.side_effect for intent in unresolved)
        holding.add("non_resumable" if side_effect else "gave_up")
    if any(_uncertain(phase.traffic) for _, phase in _phases(end)):
        holding.add("reset_unsafe")
    if end.infrastructure_events:
        holding.add("unreachable")
    holding.add("gave_up" if end.published is None else "compiled")
    return next(outcome for outcome in EXIT_CODES if outcome in holding)


def present(end: ExploreEnd) -> dict[str, object]:
    """`end` as `explore.json` holds it, JSON-ready: the allow-list
    ADR-0026's #53 P12 amendment names. Its `egress` is `egress.json` as
    replay writes it (DATA_MODEL §7), None without a block. Every non-
    resumable intent is listed whatever the outcome."""
    outcome = final_outcome(end)
    redactor = end.record.redactor
    withheld = not redactor.empty
    events = end.infrastructure_events
    replayed = end.confirmation.result if end.confirmation else None
    return {
        "run_id": end.record.run_id,
        "outcome": outcome,
        "exit_code": EXIT_CODES[outcome],
        "withheld": withheld,
        "published": end.published,
        "reasons": list(_reasons(end)),
        "non_resumable": [
            {"part": part, "seq": intent.seq}
            for part, intent in _unresolved(end)
            if intent.side_effect
        ],
        "phases": [
            {
                "part": part,
                "plain_uncertain": phase.traffic.plain_uncertain,
                "tunnel_uncertain": phase.traffic.tunnel_uncertain,
                "policy_events": phase.policy_events,
            }
            for part, phase in _phases(end)
        ],
        "egress": _egress(end.blocks, withheld=withheld),
        "infrastructure_events": {
            "count": len(events),
            "events": None
            if withheld
            else [
                {"host": event.host, "port": event.port, "cause": event.cause}
                for event in events
            ],
        },
        "confirmation": None if replayed is None else _replayed(replayed, redactor),
    }


def _phases(end: ExploreEnd) -> list[tuple[str, Phase]]:
    """Each phase of the run in order, with the part its place names: the
    n-th attempt's `attempt-<n>`, and the confirmation after it its own."""
    last = () if end.confirmation is None else (end.confirmation,)
    named: list[tuple[str, Phase]] = []
    attempt = 0
    for phase in (*end.earlier, end.attempt, *last):
        if isinstance(phase, Confirmation):
            named.append((phase_parts(attempt)[1], phase))
        else:
            attempt += 1
            named.append((phase_parts(attempt)[0], phase))
    return named


def _replays(end: ExploreEnd) -> Iterator[tuple[str, RunResult]]:
    """Each confirmation's replay result in run order, by part: none for a
    confirmation whose replay raised."""
    for part, phase in _phases(end):
        if isinstance(phase, Confirmation) and phase.result is not None:
            yield part, phase.result


def _unresolved(end: ExploreEnd) -> list[tuple[str, PendingIntent]]:
    return [
        (part, intent)
        for part, phase in _phases(end)
        for intent in phase.record.unresolved()
    ]


def _uncertain(traffic: PhaseTraffic) -> bool:
    return bool(traffic.plain_uncertain or traffic.tunnel_uncertain)


def _egress(blocks: EgressBlocks, *, withheld: bool) -> dict[str, object] | None:
    if not blocks.blocked:
        return None
    if withheld:
        return {
            "error_code": "egress_blocked",
            "refused_count": len(blocks.refused),
            "overflowed": blocks.overflowed,
            "hosts_and_ports_withheld": True,
        }
    return {
        "error_code": "egress_blocked",
        "refused": [{"host": host.host, "port": host.port} for host in blocks.refused],
        "overflowed": blocks.overflowed,
        "hosts_and_ports_withheld": False,
    }


def _replayed(result: RunResult, redactor: Redactor) -> dict[str, object]:
    """The confirmation's outcome, and each step's, assertion's and
    invariant's, in outcome words, each reason scanned again: never a
    settle window, a policy event, an infrastructure event, an egress block
    or what an invariant saw."""
    return {
        "outcome": result.outcome,
        "error_code": result.error_code,
        "steps": [
            {
                "seq": step.seq,
                "outcome": step.outcome,
                "locator_index": step.locator_index,
                "settled": step.settled,
                "misses": list(step.misses),
                "reason": _rescanned(step.error, redactor),
            }
            for step in result.steps
        ],
        "assertions": [
            {
                "id": assertion.id,
                "outcome": assertion.outcome,
                "misses": list(assertion.misses),
                "stopped_at": assertion.stopped_at,
                "reason": _rescanned(assertion.error, redactor),
            }
            for assertion in result.assertions
        ],
        "invariants": [
            {
                "name": invariant.name,
                "outcome": invariant.outcome,
                "total": invariant.total,
            }
            for invariant in result.invariants
        ],
    }


def _rescanned(reason: str | None, redactor: Redactor) -> Redacted | None:
    return None if reason is None else redactor.redact(reason)


def _reasons(end: ExploreEnd) -> Iterator[Redacted]:
    """Why the run ended as it did, in the executor's outcome words:
    each stop's reason, scanned again; each planned check that never passed
    in the last attempt; and each step, assertion and invariant of each
    confirmation that didn't, under its part, but for a `model_verify` check
    the confirmation confirmed by its binding, `bound` (#370), and a
    `pixel_diff` check whose crop was taken, `captured` (#369), which are no
    pass and no failure either. Each assembly is scanned
    whole, so a value spanning a join is found, as `redaction.error_text`
    scans its own. `REPEATED` follows the stops when it holds, then the
    warnings of what only the model judges and of the first baselines."""
    scan = end.record.redactor.redact
    yield from (scan(stop.reason) for stop in end.stops)
    if end.repeated:
        yield scan(REPEATED)
    if end.judged is not None:
        yield scan(end.judged)
    if end.pictured is not None:
        yield scan(end.pictured)
    for check, result in end.checks.items():
        if result is None:
            yield scan(f"{check}: never bound")
        elif result.outcome not in UNFAILED:
            yield scan(f"{check}: {assertion_words(result)}")
    for part, replayed in _replays(end):
        yield from map(scan, _confirmation_words(replayed, part))


def _confirmation_words(replayed: RunResult, part: str) -> Iterator[str]:
    for step in replayed.steps:
        if step.outcome != "completed":
            yield f"{part} step {step.seq}: {_step_words(step)}"
    for assertion in replayed.assertions:
        if assertion.outcome not in UNFAILED:
            yield f"{part} {assertion.id}: {assertion_words(assertion)}"
    for invariant in replayed.invariants:
        if invariant.outcome == "violated":
            yield f"{part} invariant {invariant.name}: violated"


def model_judged(script: CompiledScript, spec: Spec) -> str | None:
    """The warning of `script`'s checks that only the model judges, each
    `model_verify` by its ID, its target's meaning and the expectation of
    `spec` it covers, unscanned; None when it has none. It holds of a script
    explore publishes or keeps, confirmed or not (ADR-0024's #370
    amendment)."""
    expect = spec.frontmatter.expect
    named = [
        f'{check.id}, on "{script.targets[check.target].semantic}" for '
        f'expect[{check.expect_index}], "{expect[check.expect_index].text}"'
        for check in script.assertions
        if isinstance(check, ModelVerify)
    ]
    return _MODEL_JUDGED.format(named="; ".join(named)) if named else None


def first_baselines(script: CompiledScript, spec: Spec) -> str | None:
    """The warning of the first baselines `script` was published with, each by
    its path below the spec root, its check and the expectation of `spec` the
    check covers, unscanned; None when it has no `pixel_diff` (ADR-0024's
    #369 amendment). A script explore keeps, up to date, doesn't repeat it."""
    expect = spec.frontmatter.expect
    named = [
        f".compiled/baselines/{check.baseline}, {check.id}'s for "
        f'expect[{check.expect_index}], "{expect[check.expect_index].text}"'
        for check in script.assertions
        if isinstance(check, PixelDiff)
    ]
    return _FIRST_BASELINES.format(named="; ".join(named)) if named else None


def assertion_words(result: AssertionResult) -> str:
    """`result` in outcome words, as the navigator and the run's reasons read
    it: a `model_verify` check the verifier decided nothing of gives only its
    fixed reason, never what the verifier said (ADR-0024's #370
    amendment), and a `pixel_diff` check whose crop was taken says that this
    is all it needs, for an attempt compares it with nothing (#369)."""
    if result.outcome == "captured":
        return "captured: its picture can be taken, which is all this check needs before finish"
    if result.outcome == "binding_unresolved":
        return f"binding_unresolved ({', '.join(result.misses)})"
    if result.outcome == "not_evaluated" and result.error is not None:
        return f"not_evaluated: {result.error}"
    if result.outcome == "not_evaluated" and result.verified is not None:
        return f"not_evaluated: {result.verified.reason}"
    if result.outcome == "not_evaluated":
        return f"not_evaluated: step {result.stopped_at} stopped the run"
    return result.outcome


# How much of a failed confirmation's page the next attempt reads, in
# characters: five of the six pilot pages' snapshots fit whole, the longest
# 2,628 without refs (#56 plan-v2's snapshot sizes).
_EVIDENCE: Final = 4000
# A snapshot's own refs, which name no element of another session's.
_REF = re.compile(r" ?\[ref=(?:f[0-9]+)?e[0-9]+\]")


def feedback(
    script: CompiledScript, replayed: RunResult, redactor: Redactor
) -> Redacted:
    """What the attempts after a failed confirmation read of it, as their
    `<confirmation>` block (#56): each step replayed, by its number, with
    what it did and how it ended, then each assertion that didn't pass, but
    for a `bound` (#370) or `captured` one (#369), and each invariant
    violated, in the executor's
    outcome words; then the page
    its evidence names (`RunResult.evidence`), its snapshot without its
    refs, scanned, then cut to `_EVIDENCE` characters, so no cut leaves part
    of a value. All of it is scanned again here, and the block's own scan,
    escape and scan follow (`navigator.navigator_request`)."""
    steps = {step.seq: step for step in script.steps}
    lines = [
        f"step {ran.seq}, {_did(steps.get(ran.seq), script)}: {_step_words(ran)}"
        for ran in replayed.steps
    ]
    lines.extend(
        f"{assertion.id}: {assertion_words(assertion)}"
        for assertion in replayed.assertions
        if assertion.outcome not in UNFAILED
    )
    lines.extend(
        f"invariant {invariant.name}: violated"
        for invariant in replayed.invariants
        if invariant.outcome == "violated"
    )
    evidence = replayed.evidence
    seq = replayed.steps[-1].seq if evidence is None else evidence.seq
    if evidence is None or evidence.snapshot is None:
        lines.append(f"no snapshot of the page after step {seq} was kept")
    else:
        page = redactor.redact(_REF.sub("", evidence.snapshot))
        lines.append(f"the page after step {seq}, without its refs:")
        lines.append(page[:_EVIDENCE])
        if len(page) > _EVIDENCE:
            lines.append(f"(cut at {_EVIDENCE} characters)")
    return redactor.redact("\n".join(lines))


def _did(step: Step | None, script: CompiledScript) -> str:
    """What `step` does, by its target's meaning, never a value it types."""
    match step:
        case None:
            return "the start URL"
        case Navigate(url=url):
            return f"navigate {url}"
        case Press(key=key):
            return f"press {key}"
        case Reload():
            return "reload"
        case _:
            return f"{step.action} {script.targets[step.target].semantic}"


def _step_words(step: StepResult) -> str:
    if step.outcome == "drifted":
        return f"drifted ({', '.join(step.misses)})"
    return step.outcome if step.error is None else f"{step.outcome}: {step.error}"
