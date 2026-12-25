"""The run viewer `aqa report` writes (UX_SPEC §3.5 and §6; API.md §7; #249, #313,
#395): one HTML document holding the run's header, its step timeline, five tabs of
the selected step's evidence, the Screenshot tab first, the verdict panel, and,
for a verified replay, a section with a card for each check for the verifier.

Every text from the record, the page, the model or the spec is escaped as the
CLI's output is (`common._visible`), then by `html.escape`, line by line where it
spans lines, and is placed only in element content: never in the script, the
style or an attribute. The only attribute values the record decides are the
paths `report_record` validated, a screenshot's `<img src>` among them, and
integers; an image's alt text is fixed words, with a step's seq. Page text and
model text are shown inside elements that say whose words they are, and only
aqa's verdict is drawn as a status: what the verifier said is plain text in the
page's one dashed box. The style and the script are fixed text, each allowed by
its hash, and the page's CSP adds only `img-src 'self'`, for the record's own
screenshots, so the file works offline and a hostile record stays text. On a page
opened from `file:`, `'self'` matches any `file:` URL, so what keeps each image
inside the record is the check `report_record` makes of its path as the page is
written (ADR-0024's #313 amendment)."""

import base64
import hashlib
import html
import json
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Final

from aqa_core.compiled import CompiledScript

from aqa_cli.common import _visible
from aqa_cli.report_record import (
    Check,
    Cited,
    ConsoleEntry,
    Gap,
    Image,
    Log,
    Record,
    Request,
    Said,
    Screenshot,
    Verdict,
    Withheld,
    compiled_action,
    console_log,
    heal_diff,
    network_log,
    repair_script,
    snapshot,
)

# Dark first; the light theme follows the OS (UX_SPEC §1). System fonts only, no
# `url(` or `@import`, no transition or animation (UX_SPEC §7).
STYLE: Final = """
:root {
  color-scheme: dark;
  --bg: #0f1115; --panel: #171b22; --line: #3a414d; --text: #e6e9ef;
  --muted: #a3acba; --link: #8cc4ff; --focus: #8cc4ff;
  --passed: #5bd17e; --violated: #ff8f85; --drift: #c8a6ff;
  --inconclusive: #efc25e; --errored: #dcaaaa;
}
@media (prefers-color-scheme: light) {
  :root {
    color-scheme: light;
    --bg: #ffffff; --panel: #f4f6f8; --line: #b9c1cc; --text: #1c2128;
    --muted: #525b66; --link: #0a58c2; --focus: #0a58c2;
    --passed: #16702f; --violated: #b3261e; --drift: #6b3dc4;
    --inconclusive: #865100; --errored: #874444;
  }
}
* { box-sizing: border-box; }
html {
  background: var(--bg); color: var(--text);
  font: 15px/1.5 system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
}
body { margin: 0 auto; max-width: 90rem; padding: 1rem; overflow-wrap: anywhere; }
code, pre, .badge {
  font-family: ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, "Liberation Mono", monospace;
  font-size: 0.8125rem;
}
pre { margin: 0; white-space: pre-wrap; }
h1 { font-size: 1.375rem; line-height: 1.3; margin: 0.25rem 0 1rem; }
h2 { font-size: 1.0625rem; margin: 1.75rem 0 0.5rem; }
h3 { font-size: 0.9375rem; margin: 1.25rem 0 0.375rem; }
p, ul, ol, dl { margin: 0.375rem 0; }
ul, ol { padding-left: 1.25rem; }
a { color: var(--link); }
:focus { outline: 2px solid var(--focus); outline-offset: 2px; }
[hidden] { display: none !important; }
.eyebrow, .muted, .gap, figcaption, .facts dt { color: var(--muted); }
.eyebrow { margin: 0; font-size: 0.8125rem; }
.gap { font-style: italic; }
.facts {
  display: grid; grid-template-columns: repeat(auto-fill, minmax(14rem, 1fr));
  gap: 0.75rem 1.5rem;
}
.facts div { min-width: 0; }
.facts dt { font-size: 0.8125rem; }
.facts dd { margin: 0.125rem 0 0; }
.chip {
  display: inline-flex; align-items: center; gap: 0.375rem;
  padding: 0 0.625rem; border: 1px solid currentColor; border-radius: 999px;
  font-weight: 600;
}
.badge { display: inline-block; padding: 0 0.375rem; border: 1px solid var(--line); border-radius: 4px; }
.s-passed { color: var(--passed); }
.s-violated { color: var(--violated); }
.s-drift { color: var(--drift); }
.s-inconclusive { color: var(--inconclusive); }
.s-errored { color: var(--errored); }
.notice {
  margin: 1rem 0 0; padding: 0.5rem 0.75rem; background: var(--panel);
  border: 1px solid var(--line); border-left: 4px solid var(--muted); border-radius: 4px;
}
.timeline { display: flex; gap: 0.5rem; overflow-x: auto; padding: 0.25rem; }
.step {
  flex: 0 0 20rem; min-width: 0; display: flex; flex-direction: column; gap: 0.25rem;
  padding: 0.625rem 0.75rem; background: var(--panel); cursor: pointer;
  border: 1px solid var(--line); border-radius: 6px;
}
.step[aria-selected="true"] { border-color: var(--focus); box-shadow: inset 0 0 0 1px var(--focus); }
.step .seq { font-weight: 600; }
.tabs {
  display: flex; flex-wrap: nowrap; overflow-x: auto; gap: 0.25rem; margin-top: 0.5rem;
  border-bottom: 1px solid var(--line);
}
[role="tab"] {
  flex: none; min-height: 2.25rem; padding: 0.375rem 0.875rem; font: inherit; color: var(--text);
  background: transparent; border: 1px solid transparent; border-bottom: 0;
  border-radius: 6px 6px 0 0; cursor: pointer;
}
[role="tab"][aria-selected="true"] { background: var(--panel); border-color: var(--line); font-weight: 600; }
/* Inside the strip's scroll box, so the outline is drawn within the tab. */
[role="tab"]:focus { outline-offset: -2px; }
[role="tabpanel"] {
  padding: 0.75rem; background: var(--panel);
  border: 1px solid var(--line); border-top: 0; border-radius: 0 0 6px 6px;
}
.snapshot, .diff { padding: 0.5rem; background: var(--bg); border: 1px solid var(--line); border-radius: 4px; }
.snapshot { max-height: 28rem; overflow: auto; }
figure { margin: 0.5rem 0; }
figcaption { font-size: 0.8125rem; margin-bottom: 0.25rem; }
figure > img, .frame { display: block; max-width: 100%; border: 1px solid var(--line); border-radius: 4px; }
figure > img { height: auto; }
/* A swipe's two images share one cell, both its width; the second, the step's
   own, is cut away left of the split, where the first shows. The swipe is as wide
   as its images, which stay under 70% of the window's height, so its range stays
   in view; its label and links wrap to that width rather than set it. */
.swipe { width: fit-content; max-width: 100%; }
.swipe label, .swipe .links { contain: inline-size; }
.frame { display: grid; position: relative; overflow: hidden; --split: 50%; }
.frame img { grid-area: 1 / 1; display: block; max-width: 100%; max-height: 70vh; }
.frame img + img { clip-path: inset(0 0 0 var(--split)); }
.frame::after {
  content: ""; position: absolute; top: 0; bottom: 0; left: var(--split);
  width: 2px; margin-left: -1px; background: var(--focus); pointer-events: none;
}
.ends { display: flex; justify-content: space-between; gap: 0.75rem; font-size: 0.8125rem; color: var(--muted); }
.swipe label { display: block; margin-top: 0.5rem; }
.swipe input { display: block; width: 100%; margin: 0.25rem 0 0; }
/* Two links with no text around them: wrapped, they keep 24px apart (WCAG 2.5.8). */
.swipe .links { display: flex; flex-wrap: wrap; row-gap: 0.25rem; }
blockquote { margin: 0; padding: 0.25rem 0.75rem; border-left: 3px solid var(--line); }
.entries { list-style: none; padding: 0; }
.entries > li { padding: 0.375rem 0; border-bottom: 1px solid var(--line); }
.diff .add { color: var(--passed); }
.diff .del { color: var(--violated); }
.diff .head { color: var(--muted); }
.links a { display: inline-block; min-height: 1.5rem; line-height: 1.5rem; margin-right: 0.75rem; }
/* A verified replay's checks for the verifier. The margin keeps a card's outline in
   view once its link is followed. */
.verifier, .check { scroll-margin: 0.5rem; }
.check {
  margin: 0.75rem 0; padding: 0.75rem; background: var(--panel);
  border: 1px solid var(--line); border-radius: 6px;
}
.check h3 { margin: 0; }
.both {
  display: grid; grid-template-columns: minmax(0, 3fr) minmax(0, 2fr);
  gap: 0.75rem 1rem; align-items: start; margin-top: 0.75rem;
}
.both figure { margin: 0; }
/* What a model said: the one dashed box, never a status. It clips what is painted
   inside it, and so does each field, since combining marks stack above their line. */
.said {
  padding: 0.5rem 0.75rem; background: var(--bg);
  border: 1px dashed var(--muted); border-radius: 4px;
}
.said, .said dd { overflow: hidden; }
.said figcaption { color: var(--text); font-size: inherit; font-weight: 600; }
.said dl { margin: 0; }
.said dt { margin-top: 0.375rem; color: var(--muted); font-size: 0.8125rem; }
.said dd { margin: 0; }
@media (max-width: 767.98px) {
  .timeline { flex-direction: column; overflow-x: visible; }
  .step { flex: none; }
  .tabs { gap: 0.125rem; }
  [role="tab"] { padding: 0.375rem 0.5rem; font-size: 0.875rem; }
  .both { grid-template-columns: minmax(0, 1fr); }
}
"""

# The timeline is a listbox, its selection following focus, and the evidence a
# WAI-ARIA tabs widget with automatic activation. A swipe's split follows its
# value, set through the CSSOM, never a `style` attribute, and its
# `aria-valuetext` says how much of each image shows. It reads nothing but the
# page's own roles, the fixed `data-step` integers and each swipe's value.
SCRIPT: Final = """
"use strict";
(() => {
  const steps = [...document.querySelectorAll('[role="option"]')];
  const tabs = [...document.querySelectorAll('[role="tab"]')];
  const select = (index) => {
    steps.forEach((step, at) => {
      step.setAttribute("aria-selected", at === index ? "true" : "false");
      step.tabIndex = at === index ? 0 : -1;
    });
    document.querySelectorAll("[data-step]").forEach((block) => {
      block.hidden = block.dataset.step !== String(index);
    });
  };
  const open = (index) => {
    tabs.forEach((tab, at) => {
      tab.setAttribute("aria-selected", at === index ? "true" : "false");
      tab.tabIndex = at === index ? 0 : -1;
      document.getElementById(tab.getAttribute("aria-controls")).hidden = at !== index;
    });
  };
  const target = (key, index, count, moves) => {
    if (!Object.hasOwn(moves, key)) {
      return null;
    }
    return moves[key](index, count);
  };
  const along = {
    ArrowRight: (i, n) => Math.min(i + 1, n - 1),
    ArrowDown: (i, n) => Math.min(i + 1, n - 1),
    ArrowLeft: (i) => Math.max(i - 1, 0),
    ArrowUp: (i) => Math.max(i - 1, 0),
    Home: () => 0,
    End: (i, n) => n - 1,
  };
  const around = {
    ArrowRight: (i, n) => (i + 1) % n,
    ArrowLeft: (i, n) => (i + n - 1) % n,
    Home: () => 0,
    End: (i, n) => n - 1,
  };
  steps.forEach((step, index) => {
    step.addEventListener("click", () => select(index));
    step.addEventListener("keydown", (event) => {
      const next = target(event.key, index, steps.length, along);
      if (next !== null) {
        event.preventDefault();
        select(next);
        steps[next].focus();
      }
    });
  });
  tabs.forEach((tab, index) => {
    tab.addEventListener("click", () => open(index));
    tab.addEventListener("keydown", (event) => {
      const next = target(event.key, index, tabs.length, around);
      if (next !== null) {
        event.preventDefault();
        open(next);
        tabs[next].focus();
        // focus() leaves a tab that the strip's scroll box half shows as it is.
        tabs[next].scrollIntoView({ block: "nearest", inline: "nearest" });
      }
    });
  });
  document.querySelectorAll(".swipe").forEach((swipe) => {
    const frame = swipe.querySelector(".frame");
    const range = swipe.querySelector('input[type="range"]');
    // The split, and what a screen reader says of it: how much of each shows.
    const split = () => {
      const shown = Number(range.value);
      frame.style.setProperty("--split", `${shown}%`);
      range.setAttribute(
        "aria-valuetext",
        `${shown}% heal's first look, ${100 - shown}% as the step left it`,
      );
    };
    split();
    range.addEventListener("input", split);
  });
})();
"""


def _sha256(text: str) -> str:
    return base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()


CSP: Final = (
    "default-src 'none'; base-uri 'none'; form-action 'none'; img-src 'self'; "
    f"style-src 'sha256-{_sha256(STYLE)}'; script-src 'sha256-{_sha256(SCRIPT)}'"
)

# A status's class, icon and label (UX_SPEC §1): never colour alone.
type Look = tuple[str, str, str]
_OUTCOMES: Final[dict[str, Look]] = {
    "passed": ("passed", "✓", "passed"),
    "drift_consistent": ("drift", "⇄", "heal proposed: UI drift, expectations hold"),
    "expectation_violated": ("violated", "✗", "expectation violated"),
    "inconclusive": ("inconclusive", "?", "inconclusive"),
}
_VERDICT_LOOKS: Final[dict[str, Look]] = {
    "pass": ("passed", "✓", "passed"),
    "drift_consistent": ("drift", "⇄", "UI drift, expectations hold"),
    "expectation_violated": ("violated", "✗", "expectation violated"),
    "inconclusive": ("inconclusive", "?", "inconclusive"),
}
_ERRORED: Final[Look] = ("errored", "⊘", "errored")
_UNKNOWN_VERDICT: Final[Look] = ("errored", "⊘", "verdict couldn't be read")
# What each mode does, in one line (UX_SPEC §3.5's mode badge); `_mode` gives a
# verified replay's, which links to its section.
_MODES: Final = {
    "strict": "replays the committed script with no model call and no heal",
    "run": (
        "replays with every locator; a drift goes to the healer, whose rebinding "
        "is a proposal for you to accept"
    ),
}
_PRIVATE: Final = (
    "<strong>Private.</strong> This report is part of the private run record "
    "under <code>.aqa/runs/</code> and may hold page text: keep it out of "
    "commits, issues and chats."
)
_TABS: Final = (
    ("screenshot", "Screenshot"),
    ("a11y", "Accessibility"),
    ("network", "Network"),
    ("console", "Console"),
    ("reasoning", "Agent reasoning"),
)
# The tab selected as the page opens: most steps, the ones that pass, have no
# screenshot.
_OPENED: Final = "a11y"
# What each side of a step's screenshots shows, as its alt text says it.
_FIRST_LOOK: Final = "the page at the heal's first look"
_LEFT_IT: Final = "the page as the step left it"
_UNCALIBRATED: Final = "model-reported, uncalibrated"


def _e(text: str) -> str:
    """`text` as element content: escaped as the CLI escapes what it prints,
    then for HTML."""
    return html.escape(_visible(text), quote=True)


def _lines(text: str) -> str:
    """`text`, escaped line by line, its line breaks kept."""
    return "\n".join(_e(line) for line in text.split("\n"))


def _chip(look: Look, *more: str) -> str:
    kind, icon, label = look
    said = " ".join((_e(label), *map(_e, more)))
    return (
        f'<span class="chip s-{kind}"><span aria-hidden="true">{icon}</span> '
        f"{said}</span>"
    )


def _gap(words: str) -> str:
    return f'<span class="gap">{_e(words)}</span>'


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _script(record: Record) -> CompiledScript | Gap:
    return record.kept if isinstance(record.kept, Gap) else record.kept.script


@dataclass(frozen=True)
class _Step:
    """One timeline entry: its verdict, its action as JSON, the target it acted
    on and that target's meaning, and the locator used, as JSON; or the state
    each shows instead."""

    verdict: Verdict
    action: str | Gap
    target: str | None
    meaning: str | None
    locator: str | Gap | None


def _ran_with(record: Record, verdict: Verdict) -> CompiledScript | Gap:
    """The script step `verdict` ran with: the one its heal's repair offered,
    or else `run.json`'s."""
    heal = verdict.heal
    if heal is None or heal.repair is None:
        return _script(record)
    if heal.repair_path is None:
        return Gap.BROKEN
    offered = repair_script(record.run, heal.repair_path)
    return _script(record) if offered is None else offered


def _locator(
    script: CompiledScript | Gap, target: str | None, index: int | None
) -> str | Gap | None:
    if target is None or index is None:
        return None
    if isinstance(script, Gap):
        return script
    found = script.targets.get(target)
    if found is None or not 0 <= index < len(found.locators):
        return None
    return json.dumps(
        found.locators[index].model_dump(mode="json", exclude_none=True),
        ensure_ascii=False,
    )


def _step(record: Record, verdict: Verdict) -> _Step:
    seq = verdict.seq if verdict.seq is not None else -1
    script = _script(record)
    intent = record.intents.get(seq)
    compiled = None if isinstance(script, Gap) else compiled_action(script, seq)
    action: str | Gap = Gap.ABSENT
    target = None
    if intent is not None:
        action, target = _json(intent.action), intent.target
    elif compiled is not None:
        given = compiled.get("target")
        action, target = _json(compiled), given if isinstance(given, str) else None
    meaning = None
    if target is not None and not isinstance(script, Gap) and target in script.targets:
        meaning = script.targets[target].semantic
    # With no `run.json`, the locator used is not recorded, as for a record made
    # before #249, whatever a repair's file holds.
    locator = (
        Gap.ABSENT
        if isinstance(script, Gap)
        else _locator(_ran_with(record, verdict), target, verdict.locator_index)
    )
    return _Step(verdict, action, target, meaning, locator)


def _verdict_look(verdict: Verdict) -> Look:
    return _VERDICT_LOOKS.get(verdict.verdict or "", _UNKNOWN_VERDICT)


def _subject(verdict: Verdict) -> str:
    if verdict.kind is None or verdict.name is None:
        return "An entry that couldn't be read"
    return f"{verdict.kind.capitalize()} {verdict.name}"


def _why(verdict: Verdict) -> str:
    """A verdict's reason and misses, as list items' content."""
    parts = []
    if verdict.reason is not None:
        parts.append(f'<span class="reason">{_e(verdict.reason)}</span>')
    if verdict.misses:
        parts.append(
            f'<span class="muted">Misses: {_e(", ".join(verdict.misses))}</span>'
        )
    return " ".join(parts)


def _code_or_gap(value: str | Gap | None, none: str) -> str:
    if isinstance(value, Gap):
        return _gap(value)
    if value is None:
        return _gap(none)
    return f"<code>{_e(value)}</code>"


def _target(step: _Step) -> str:
    """The target `step` acted on, and its meaning, as element content."""
    if step.target is None:
        return _gap("none")
    meaning = "" if step.meaning is None else f", {_e(step.meaning)}"
    return f"<code>{_e(step.target)}</code>{meaning}"


def _entry(index: int, step: _Step, selected: bool) -> str:
    verdict = step.verdict
    target = _target(step)
    why = _why(verdict)
    return (
        f'<div class="step" role="option" id="step-{index}" '
        f'aria-selected="{"true" if selected else "false"}" '
        f'tabindex="{0 if selected else -1}">'
        f'<div class="seq">Step {verdict.seq}</div>'
        f"<div>{_chip(_verdict_look(verdict))}</div>"
        f"<div>Action: {_code_or_gap(step.action, 'not recorded')}</div>"
        f"<div>Target: {target}</div>"
        f"<div>Locator: {_code_or_gap(step.locator, 'none')}</div>"
        f"{f'<div>{why}</div>' if why else ''}"
        "</div>"
    )


def _timeline(steps: Sequence[_Step], chosen: int) -> str:
    if not steps:
        return (
            '<section aria-labelledby="steps-title"><h2 id="steps-title">Steps</h2>'
            f"<p>{_gap('No step has a verdict in this record.')}</p></section>"
        )
    entries = "".join(_entry(i, step, i == chosen) for i, step in enumerate(steps))
    return (
        '<section aria-labelledby="steps-title"><h2 id="steps-title">Steps</h2>'
        '<p class="muted" id="steps-hint">Select a step to see its evidence. '
        "&larr; and &rarr; move between steps.</p>"
        '<div class="timeline" role="listbox" aria-labelledby="steps-title" '
        f'aria-describedby="steps-hint">{entries}</div></section>'
    )


def _snapshot_block(record: Record, verdict: Verdict) -> str:
    found = snapshot(record.run, verdict.evidence_path)
    if found is Gap.ABSENT:
        return f"<p>{_gap('Not recorded for this step.')}</p>"
    if isinstance(found, Gap):
        return f"<p>{_gap(f'The snapshot {found}.')}</p>"
    return (
        "<figure><figcaption>The page's accessibility tree after this step, in "
        "the page's own words</figcaption>"
        '<pre class="snapshot" tabindex="0" role="region" '
        f'aria-label="Accessibility snapshot">{_lines(found)}</pre></figure>'
    )


_WITHHELD_NETWORK: Final = (
    "The URLs and methods were withheld, because the run bound a test secret."
)
_WITHHELD_CONSOLE: Final = (
    "The console text was withheld, because the run bound a test secret."
)


def _kept_of[T](log: Log[T], noun: str) -> str:
    kept = len(log.entries)
    if log.total is None or log.total <= kept:
        return ""
    return f"<p>{_e(f'Showing the first {kept} of {log.total} {noun}: the log keeps no more.')}</p>"


def _status(status: int | None) -> str:
    if status is None:
        return _gap("no response")
    said = f"<code>{status}</code>"
    if 500 <= status <= 599:
        said += (
            ' <strong class="s-violated"><span aria-hidden="true">!</span> '
            "server error (5xx)</strong>"
        )
    return said


def _request(entry: Request | None, withheld: bool) -> str:
    if entry is None:
        return f"<li>{_gap("This entry couldn't be read.")}</li>"
    if withheld:
        return f"<li>Status {_status(entry.status)}</li>"
    method = _code_or_gap(entry.method, "no method")
    url = _code_or_gap(entry.url, "no URL")
    return f"<li>{method} {url} &middot; status {_status(entry.status)}</li>"


def _network_block(record: Record, verdict: Verdict) -> str:
    log = network_log(record.run, verdict.evidence_path)
    if isinstance(log, Gap) and log is not Gap.ABSENT:
        return f"<p>{_gap(f'The network log {log}.')}</p>"
    withheld = f"<p>{_e(_WITHHELD_NETWORK)}</p>" if record.withheld else ""
    if isinstance(log, Gap) or not log.entries:
        return f"{withheld}<p>{_gap('No requests.')}</p>"
    rows = "".join(_request(entry, record.withheld) for entry in log.entries)
    return (
        f"{withheld}{_kept_of(log, 'requests')}"
        "<figure><figcaption>The requests the page made during this step, in "
        f'the page\'s own words</figcaption><ul class="entries">{rows}</ul></figure>'
    )


def _message(entry: ConsoleEntry | None, withheld: bool) -> str:
    if entry is None:
        return f"<li>{_gap("This entry couldn't be read.")}</li>"
    kind = f"<code>{_e(entry.type)}</code>"
    if withheld or entry.text is None:
        return f"<li>{kind}</li>"
    return f"<li>{kind} {_e(entry.text)}</li>"


def _console_block(record: Record, verdict: Verdict) -> str:
    log = console_log(record.run, verdict.evidence_path)
    if isinstance(log, Gap) and log is not Gap.ABSENT:
        return f"<p>{_gap(f'The console log {log}.')}</p>"
    withheld = f"<p>{_e(_WITHHELD_CONSOLE)}</p>" if record.withheld else ""
    if isinstance(log, Gap) or not log.entries:
        return f"{withheld}<p>{_gap('No console messages.')}</p>"
    rows = "".join(_message(entry, record.withheld) for entry in log.entries)
    return (
        f"{withheld}{_kept_of(log, 'messages')}"
        "<figure><figcaption>The page's console messages during this step, in "
        f'its own words</figcaption><ul class="entries">{rows}</ul></figure>'
    )


def _confidence(confidence: float | None) -> str:
    if confidence is None:
        return _gap("no confidence reported")
    return f"{_e(f'{confidence:g}')} ({_UNCALIBRATED})"


def _reasoning_block(record: Record, verdict: Verdict) -> str:
    heal = verdict.heal
    if heal is None:
        said = (
            "Strict replay calls no model."
            if record.mode == "strict"
            else "No model ran for this step."
        )
        return f"<p>{_e(said)}</p>"
    bound = (
        _gap("The heal bound no element for this step.")
        if heal.bound is None
        else f"Bound to <q>{_e(heal.bound)}</q>, the page's own role and name."
    )
    rationale = (
        f"<p>{_gap('No rationale reported.')}</p>"
        if heal.rationale is None
        else "<figure><figcaption>The model's rationale, in its own words "
        f"({_UNCALIBRATED})</figcaption><blockquote>{_lines(heal.rationale)}"
        "</blockquote></figure>"
    )
    return f"<p>{bound}</p><p>Confidence: {_confidence(heal.confidence)}</p>{rationale}"


def _image(image: Image, alt: str, about: str) -> str:
    """`image`, at the path `report_record` validated: its alt text `alt` is fixed
    words, with a step's seq, and the element `about` names describes the step or
    the check in the record's words."""
    return (
        f'<img src="{html.escape(image.path)}" alt="{alt}" aria-describedby="{about}">'
    )


def _shot(shot: Image | Withheld | Gap, alt: str, about: str) -> str:
    """`shot`'s image and a link to it, why it was withheld, or that it is not
    recorded."""
    if isinstance(shot, Withheld):
        return f"<p>Withheld: {_e(shot.reason)}.</p>"
    if isinstance(shot, Gap):
        return f"<p>{_gap(shot)}</p>"
    return f'{_image(shot, alt, about)}<p class="links">{_links((shot.path,))}</p>'


def _side(seq: int | None, shot: Screenshot, said: str, about: str) -> str:
    """One side of a step's screenshots, which shows `said`; nothing when the
    record cites none."""
    if shot is None:
        return ""
    shown = _shot(shot, f"Step {seq}: {said}", about)
    return f"<figure><figcaption>{said.capitalize()}</figcaption>{shown}</figure>"


def _swipe(
    n: int, seq: int | None, first_look: Image, left_it: Image, about: str
) -> str:
    """The two screenshots of the timeline's entry `n` in one frame, the heal's
    first look left of the split and the step's own right of it, the split at the
    swipe's value, which the script sets; and a link to each."""
    return (
        '<figure class="swipe"><div class="ends"><span>Heal\'s first look</span> '
        "<span>As the step left it</span></div>"
        '<div class="frame">'
        f"{_image(first_look, f'Step {seq}: {_FIRST_LOOK}', about)}"
        f"{_image(left_it, f'Step {seq}: {_LEFT_IT}', about)}</div>"
        f'<label for="swipe-{n}">Swipe between the heal\'s first look and the page '
        "as the step left it</label>"
        f'<input type="range" id="swipe-{n}" min="0" max="100" step="1" value="50" '
        'aria-valuetext="50% heal\'s first look, 50% as the step left it">'
        f'<p class="links">{_links((first_look.path, left_it.path))}</p></figure>'
    )


def _screenshot_block(n: int, step: _Step) -> str:
    """The screenshots of the timeline's entry `n`: the heal's first look, then
    the page as the step left it, with a swipe between them when both are
    images."""
    verdict = step.verdict
    first_look = None if verdict.heal is None else verdict.heal.screenshot_ref
    left_it = verdict.screenshot_ref
    if first_look is None and left_it is None:
        return f"<p>{_gap('Not recorded for this step.')}</p>"
    about = f"shot-step-{n}"
    described = (
        f'<p class="muted" id="{about}">Action: '
        f"{_code_or_gap(step.action, 'not recorded')} &middot; Target: "
        f"{_target(step)}</p>"
    )
    if isinstance(first_look, Image) and isinstance(left_it, Image):
        return described + _swipe(n, verdict.seq, first_look, left_it, about)
    return (
        described
        + _side(verdict.seq, first_look, _FIRST_LOOK, about)
        + _side(verdict.seq, left_it, _LEFT_IT, about)
    )


def _tabs(record: Record, steps: Sequence[_Step], chosen: int) -> str:
    if not steps:
        return ""
    blocks = (
        ("a11y", _snapshot_block),
        ("network", _network_block),
        ("console", _console_block),
        ("reasoning", _reasoning_block),
    )
    # Each panel's block for each step, in `_TABS`' order.
    shown = (
        ("screenshot", [_screenshot_block(n, step) for n, step in enumerate(steps)]),
        *(
            (key, [block(record, step.verdict) for step in steps])
            for key, block in blocks
        ),
    )
    tabs = "".join(
        f'<button type="button" role="tab" id="tab-{key}" aria-controls="panel-{key}" '
        f'aria-selected="{"true" if key == _OPENED else "false"}" '
        f'tabindex="{0 if key == _OPENED else -1}">{label}</button>'
        for key, label in _TABS
    )
    panels = "".join(
        f'<div role="tabpanel" id="panel-{key}" aria-labelledby="tab-{key}" '
        f'tabindex="0"{"" if key == _OPENED else " hidden"}>'
        + "".join(
            f'<div data-step="{n}"{"" if n == chosen else " hidden"}>{each}</div>'
            for n, each in enumerate(contents)
        )
        + "</div>"
        for key, contents in shown
    )
    # Which step the panels show, one label per step, shown as the script
    # shows that step's blocks; a live region, so the change is announced.
    labels = "".join(
        f'<p class="for-step" data-step="{n}"{"" if n == chosen else " hidden"}>'
        f"Evidence of step {step.verdict.seq} {_chip(_verdict_look(step.verdict))}</p>"
        for n, step in enumerate(steps)
    )
    return (
        '<section aria-labelledby="evidence-title">'
        '<h2 id="evidence-title">Evidence for the selected step</h2>'
        f'<div aria-live="polite">{labels}</div>'
        f'<div class="tabs" role="tablist" aria-labelledby="evidence-title">{tabs}</div>'
        f"{panels}</section>"
    )


def _links(cited: Cited) -> str:
    if cited is None:
        return ""
    if not cited:
        return _gap("evidence not found")
    return " ".join(
        f'<a href="{html.escape(path)}">{html.escape(path)}</a>' for path in cited
    )


def _evidence_links(verdict: Verdict) -> str:
    heal = verdict.heal
    links = [
        _links(verdict.evidence),
        *(() if heal is None else (_links(heal.repair), _links(heal.record))),
    ]
    shown = " ".join(link for link in links if link)
    return f'<span class="links">Evidence: {shown}</span>' if shown else ""


def _to_its_card(verdict: Verdict) -> str:
    """The link from the panel's row of a check for the verifier to the card that
    shows how it was decided, by the verdict's place, since an id may repeat."""
    if verdict.check is None:
        return ""
    return (
        f'<p class="links"><a href="#check-{verdict.check.number}">'
        f"{_e(f'See how check {verdict.name} was decided')}</a></p>"
    )


def _unpassed(verdict: Verdict) -> str:
    finding = ""
    if verdict.finding is not None:
        category = _code_or_gap(verdict.finding.category, "no category")
        title = _e(verdict.finding.title) if verdict.finding.title else _gap("no title")
        finding = f"<p>Finding: {category} {title}</p>"
    why = _why(verdict)
    return (
        f"<li><p><strong>{_e(_subject(verdict))}</strong> "
        f"{_chip(_verdict_look(verdict))}</p>"
        f"{f'<p>{why}</p>' if why else ''}{finding}"
        f"<p>{_evidence_links(verdict)}</p>{_to_its_card(verdict)}</li>"
    )


def _expectation(record: Record, assertion: str) -> str:
    if isinstance(record.kept, Gap):
        return _gap(record.kept)
    for check in record.kept.script.assertions:
        if check.id == assertion and check.expect_index < len(record.kept.expectations):
            return _e(record.kept.expectations[check.expect_index])
    return _gap("not recorded")


def _passing(record: Record, kinds: Collection[str | None]) -> str:
    rows = [
        f"<li><code>{_e(v.name or '')}</code>: "
        + (_expectation(record, v.name or "") if v.kind == "assertion" else "held")
        + f"{_to_its_card(v)}</li>"
        for v in record.verdicts
        if v.kind in kinds and v.verdict in ("pass", "drift_consistent")
    ]
    return f"<ul>{''.join(rows)}</ul>" if rows else f"<p>{_gap('none')}</p>"


def _bindings(record: Record) -> str:
    rows = [
        f"<li><strong>{_e(_subject(v))}</strong>: bound to <q>{_e(v.heal.bound)}</q>, "
        f"the page's own role and name; confidence {_confidence(v.heal.confidence)}</li>"
        for v in record.verdicts
        if v.heal is not None and v.heal.bound is not None
    ]
    return f"<ul>{''.join(rows)}</ul>" if rows else f"<p>{_gap('none')}</p>"


def _diff(found: tuple[str, ...] | Gap) -> str:
    if isinstance(found, Gap):
        words = (
            "The heal diff: not recorded."
            if found is Gap.ABSENT
            else f"{found.capitalize()}, so no diff is shown."
        )
        return f"<p>{_gap(words)}</p>"
    rows = []
    for line in found:
        kind = (
            "head"
            if line.startswith(("---", "+++", "@@"))
            else {"+": "add", "-": "del"}.get(line[:1], "")
        )
        rows.append(f'<span class="{kind}">{_e(line)}</span>' if kind else _e(line))
    return (
        "<figure><figcaption>The proposal as a diff of the compiled script</figcaption>"
        f'<pre class="diff">{chr(10).join(rows)}</pre></figure>'
    )


def _accept(held: str) -> str:
    """The command that writes the proposal `held` names (API.md §7), for one
    `heal apply` would take."""
    return (
        f"<p>To accept it, run <code>aqa heal apply {_e(held)}</code> in this "
        "project: it writes the proposal to the compiled script and commits "
        "nothing, so review <code>git diff</code>, then commit it.</p>"
    )


def _healed(record: Record) -> str:
    """What a run that healed adds to the panel: the assertions that passed
    after its repair, what it bound, and its proposal: the diff and the command
    that accepts it, or why neither is shown. `heal apply` reads the proposal,
    not `run.json`, so a record without one still names the command."""
    proposal = record.proposal
    held = proposal.get("id") if isinstance(proposal, dict) else None
    named = f" <code>{_e(held)}</code>" if isinstance(held, str) else ""
    found = heal_diff(record)
    shown = "" if found is None else _diff(found)
    if isinstance(held, str) and found is not None and found is not Gap.NOT_ONE:
        shown += _accept(held)
    return (
        "<h3>Assertions that passed after the repair</h3>"
        f"{_passing(record, ('assertion',))}"
        "<h3>What the healer bound</h3>"
        f"{_bindings(record)}"
        f"<h3>Heal proposal{named}</h3>{shown}"
    )


def _classification(record: Record) -> str:
    look = _OUTCOMES.get(record.outcome)
    if look is not None:
        kind, icon, label = look
        words = label.removeprefix("heal proposed: ")
        return f"<p>Classification: {_chip((kind, icon, words))}</p>"
    reasons = "".join(
        f"<li>{_e(reason) if reason is not None else _gap("a reason that couldn't be read")}</li>"
        for reason in record.reasons
    )
    return (
        f"<p>Classification: {_chip(_ERRORED, record.outcome)}</p>"
        f"<p>The run ended <code>{_e(record.outcome)}</code>.</p>"
        f"{f'<ul>{reasons}</ul>' if reasons else ''}"
    )


def _panel(record: Record) -> str:
    unpassed = [v for v in record.verdicts if v.verdict != "pass"]
    listed = (
        f"<h3>Verdicts that didn't pass</h3><ul>{''.join(map(_unpassed, unpassed))}</ul>"
        if unpassed
        else ""
    )
    passed = (
        "<h3>What passed</h3>" + _passing(record, ("assertion", "invariant"))
        if record.outcome == "passed"
        else ""
    )
    healed = _healed(record) if record.proposal is not None else ""
    return (
        '<section aria-labelledby="verdict-title">'
        '<h2 id="verdict-title">Why aqa decided this</h2>'
        f"{_classification(record)}{listed}{healed}{passed}</section>"
    )


# What the section of a verified replay's checks for the verifier says first, and
# what it says when the run has none (#395).
_FOR_THE_VERIFIER: Final = (
    "These checks need a look at the page, so they go to a model, the verifier, "
    "unless something stops them first. aqa gives each verdict: an answer counts "
    "only when it cites exactly the screenshot and the element aqa gave the "
    "verifier. What the verifier said is in a dashed box."
)
_NO_CHECK: Final = "This run recorded no verdict on a check for the verifier."


# What a check's picture shows, as its caption and alt text say it: not that the
# verifier was sent it, since a check stopped after its look has one that wasn't.
_CAPTURED: Final = "The page as aqa captured it for this check"


def _picture(shot: Screenshot, check: Check, about: str) -> str:
    """The picture aqa captured for `check`, and never a step's."""
    if not check.looked:
        return f"<p>{_gap('No look at the page is recorded for this check.')}</p>"
    shown = _shot(Gap.ABSENT if shot is None else shot, _CAPTURED, about)
    return f"<figure><figcaption>{_CAPTURED}</figcaption>{shown}</figure>"


def _answer(said: Said | Gap) -> str:
    """What the verifier said, as text in a box that says whose words these are,
    each of its texts alone in a block; or, outside any box, that the record holds
    no answer. Only aqa's verdict is drawn as a status, so nothing here is, nor is
    anything a link."""
    if isinstance(said, Gap):
        words = (
            "No answer from the verifier is recorded for this check."
            if said is Gap.ABSENT
            else "What the verifier said couldn't be read."
        )
        return f"<p>{_gap(words)}</p>"
    unread = "a reference that couldn't be read"
    cited = "".join(f"<li>{_code_or_gap(r, unread)}</li>" for r in said.references)
    rationale = (
        _gap("No rationale reported.")
        if said.rationale is None
        else f"<blockquote>{_e(said.rationale)}</blockquote>"
    )
    fields = (
        ("Its answer", _code_or_gap(said.answer, "no answer reported")),
        ("Its rationale, in its own words", rationale),
        ("Its confidence", _confidence(said.confidence)),
        (
            "What it cited, as text",
            f"<ul>{cited}</ul>" if cited else _gap("none reported"),
        ),
    )
    listed = "".join(f"<dt>{name}</dt><dd>{value}</dd>" for name, value in fields)
    return (
        '<figure class="said"><figcaption>The verifier, a model, said</figcaption>'
        f"<dl>{listed}</dl></figure>"
    )


def _card(record: Record, verdict: Verdict, check: Check) -> str:
    """One check for the verifier: aqa's verdict and reason first, then the picture
    beside what the verifier said."""
    title = f"check-{check.number}-title"
    why = "" if verdict.reason is None else f"<p>Why: {_e(verdict.reason)}</p>"
    return (
        f'<div class="check" id="check-{check.number}" tabindex="-1" role="group" '
        f'aria-labelledby="{title}">'
        f'<h3 id="{title}"><code>{_e(verdict.name or "")}</code> '
        f"{_expectation(record, verdict.name or '')}</h3>"
        f"<p>aqa decided: {_chip(_verdict_look(verdict))}</p>{why}"
        f'<div class="both">{_picture(verdict.screenshot_ref, check, title)}'
        f"{_answer(check.said)}</div>"
        f"<p>{_evidence_links(verdict)}</p></div>"
    )


def _verifier(record: Record) -> str:
    """A verified replay's checks for the verifier, a card for each verdict on
    one, in the record's order; nothing for any other run."""
    if record.mode != "verified":
        return ""
    cards = "".join(
        _card(record, v, v.check) for v in record.verdicts if v.check is not None
    )
    said = (
        f'<p class="muted">{_e(_FOR_THE_VERIFIER)}</p>{cards}'
        if cards
        else f"<p>{_gap(_NO_CHECK)}</p>"
    )
    return (
        '<section class="verifier" id="verifier" tabindex="-1" '
        'aria-labelledby="verifier-title">'
        f'<h2 id="verifier-title">Checks for the verifier, a model</h2>{said}</section>'
    )


def _mode(record: Record) -> str:
    """What the run's mode does, in one line, as element content."""
    if record.mode == "verified":
        return (
            "replays as strict does, and asks a model, the verifier, about "
            '<a href="#verifier">the checks that need a look at the page</a>'
        )
    return _e(_MODES.get(record.mode, ""))


def _cost(record: Record) -> str:
    """What the run's model calls cost, a verified replay's as its own line
    labels it (#395)."""
    if isinstance(record.cost, Gap):
        return _gap(record.cost)
    figure = _e(f"${record.cost.normalize():f}")
    if record.mode != "verified":
        return figure
    return (
        f'verified {figure} <span class="muted">for all the verifier\'s calls. The '
        "replay itself calls no model, so it costs nothing.</span>"
    )


def _models(record: Record) -> str:
    if isinstance(record.kept, Gap):
        return _gap(record.kept)
    # Each model the run may call, by its `heal.perception` (ADR-0002's #315
    # amendment), or a verified replay's verifier.
    models = record.kept.models
    named = (
        ("healer", models.healer),
        ("vision_fallback", models.vision_fallback),
        ("verifier", models.verifier),
    )
    shown = []
    for role, model in named:
        if model is not None:
            fallback = model.fallback or "none"
            effort = model.effort or "the provider's default"
            shown.append(
                f"{role}: {model.provider} {model.model}, effort {effort}, "
                f"fallback {fallback}"
            )
    if shown:
        return _e("; ".join(shown))
    if record.mode == "strict":
        return _e("none: strict replay calls no model")
    return _gap("no model recorded")


def _header(record: Record) -> str:
    kept = record.kept
    goal = _gap("Goal: not recorded") if isinstance(kept, Gap) else _e(kept.goal)
    duration = (
        _gap(kept) if isinstance(kept, Gap) else _e(f"{kept.duration_seconds:.1f}s")
    )
    expectations = (
        f"<p>{_gap(kept)}</p>"
        if isinstance(kept, Gap)
        else "<ol>"
        + "".join(f"<li>{_e(text)}</li>" for text in kept.expectations)
        + "</ol>"
    )
    look = _OUTCOMES.get(record.outcome)
    chip = _chip(look) if look is not None else _chip(_ERRORED, record.outcome)
    spec = _code_or_gap(record.spec_id, "not recorded")
    facts = (
        ("Verdict", chip),
        (
            "Mode",
            f'<span class="badge">{_e(record.mode)}</span> {_mode(record)}',
        ),
        ("Duration", duration),
        ("Cost", _cost(record)),
        ("Model config", _models(record)),
    )
    listed = "".join(
        f"<div><dt>{name}</dt><dd>{value}</dd></div>" for name, value in facts
    )
    return (
        "<header>"
        f'<p class="eyebrow">aqa report &middot; spec {spec} &middot; run <code>{_e(record.run_id)}</code></p>'
        f"<h1>{goal}</h1>"
        f'<dl class="facts">{listed}</dl>'
        f"<h2>Expectations</h2>{expectations}"
        f'<p class="notice" role="note">{_PRIVATE}</p>'
        "</header>"
    )


def _chosen(steps: Sequence[_Step]) -> int:
    """The step selected as the page opens: the first that didn't pass."""
    return next((i for i, s in enumerate(steps) if s.verdict.verdict != "pass"), 0)


def page(record: Record) -> str:
    """The whole report of `record`, one HTML document."""
    steps = [_step(record, v) for v in record.verdicts if v.kind == "step"]
    chosen = _chosen(steps)
    title = _e(f"aqa report: {record.spec_id or 'a spec'}, {record.outcome}")
    return (
        "<!doctype html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        f'<meta http-equiv="Content-Security-Policy" content="{CSP}">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{title}</title><style>{STYLE}</style></head><body>"
        f"{_header(record)}<main>{_timeline(steps, chosen)}{_tabs(record, steps, chosen)}"
        f"{_panel(record)}{_verifier(record)}</main>"
        f"<script>{SCRIPT}</script></body></html>\n"
    )
