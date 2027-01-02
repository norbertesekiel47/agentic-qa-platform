# ADR-0025: Compiled scripts: meanings, locators, checks and step flags

- Status: Accepted
- Date: 2026-09-29

## Context
DATA_MODEL §7 fixed the compiled format's shape: targets with meanings and locators, steps with a required `side_effect` flag, and assertions per expectation. It didn't say how the compiler fills that shape in. The M0 pilot and a probe of Playwright 1.63 (LAB_NOTES, 2026-09-29) exposed the gaps:
- **Unnamed elements.** Most things the pilot's assertions check have no accessible name, test ID or id: the favorites count (`<span class="counter">` inside the favorite button), the article's date, its body and its tag list. Conduit has no test IDs at all, and `app-article-meta` renders twice (banner and footer).
- **Circular locators.** Locating an assertion's target by the text that assertion checks turns a real bug into drift. conduit-bug-001 (a wrong article date) would go to heal instead of failing in strict replay with no model calls.
- **Playwright's `Locator.normalize()`** bakes icon-font glyphs into names (`"\uf218\xa0New Article"`) and picks fragile selectors, such as a bare `form`.
- **Case.** Chromium's rendered text applies CSS `text-transform`, but accessible names don't. A benign restyle to uppercase would break a case-sensitive text check.
- **Substrings.** "Favorite Article" is inside "Unfavorite Article", and "1" is inside "10".
- **Dates.** Rendered dates depend on the browser's time zone. Conduit's seeded dates show correctly only between UTC−10 and UTC+13 (#21).
- **`side_effect`.** A wrong `false` lets a continuation or a heal repeat a purchase (ADR-0006 amendment). "The explorer infers the flag" didn't say how.
- **Benign cases (#20).** A heal may rebind a target but never change its meaning or an assertion, so meanings and patterns must describe the claim, not today's markup.

The decisions came out of the 2026-09-29 design review, followed by an adversarial review by Codex (gpt-6-astra). This ADR includes the findings accepted from that review.

## Options
- **Locators:**
  1. Playwright's `normalize()` as-is.
  2. Our own grammar, with no structural fallback for action targets, so every relabel drifts.
  3. Our own grammar, with validated fallbacks and a record of which locator resolved.
- **Text checks:**
  1. Regex only, as documented.
  2. Exact-case literals only.
  3. A case-insensitive, whole-word literal `text`, plus an explicit regex `pattern`.
- **`side_effect`:**
  1. The model's judgment.
  2. Network evidence or the model, with `false` only on positive evidence.
  3. Network evidence as a default that the model may lower with a reason.
- **Browser settings:**
  1. Pinned for every run and recorded in the compiled script.
  2. Pinned for benchmark runs only.
  3. Pinned, but replay reads the current config.

## Decision

### Meanings
A target's meaning says what the element is for and where it sits, never its current label. Examples: "the comment form's submit button", "the favorites count in the article banner". If an expectation claims a label, the label goes in an assertion.

### Locator grammar (option 3)
- **Kinds:**
  - role plus accessible name: private-use glyphs are stripped, whitespace and non-breaking spaces collapsed, then the name is matched exactly;
  - label;
  - placeholder;
  - test ID;
  - a stable id;
  - a constrained structural locator, built from stable class names, attributes and custom-element tags such as `app-favorite-button`.

  Never positional (`nth-child`), never generated class names, and never text-only locators for containers.
- **Scope.** Any locator may be scoped under a stable ancestor, such as `.banner` or `app-article-meta`. Uniqueness is checked inside the scope.
- **Action targets** (elements the agent clicks or types into) list role plus name first, then label, placeholder, test ID and stable id, then a structural locator.
- **Assertion targets are never located by what their claim says.** They use a test ID, a stable id, a role (with a name only if the claim doesn't mention it), or a structural locator.
- **Every locator is validated.** It must be unique and resolve to the element the agent used, both at compile time and on the confirmation replay (ADR-0024).
- **Targets used more than once.** A target used at several points must resolve with each of its locators at every use; otherwise it is split into separate targets. The favorite toggle is the pilot's example: it is clicked, then checked after its state changes.
- **The executor records which locator resolved each target.** M2 decides the rest before M3's numbers (#25):
  - what a fallback match means for verdicts;
  - how benign cases are scored when a fallback absorbs them;
  - whether a side-effect step may act through a fallback.

### Resolution per use
- **Action target:** needs a unique, actionable match.
- **Assertion target:** needs a unique match attached to the page. It doesn't have to receive pointer events, so `visible_unoccluded` can evaluate a covered element to false.
- **Negative check** (`not_visible`): resolves its scope. Zero matches inside the scope is a result, not drift.

### Text checks (option 3)
- **`text`** is a literal. It is matched case-insensitively, at word boundaries, against the element's normalized rendered text (whitespace collapsed, private-use glyphs stripped).
- **`pattern`** is a Python regex (`re.search`, flags explicit), for claims that need one.

The compiler prefers `text`. A claim that depends on case uses a `pattern`.

### `side_effect` (option 2)
- **`false` needs positive evidence.** All of these must hold:
  - the step's settle window ended in idle, not a timeout;
  - no write request (anything other than GET, HEAD or OPTIONS) went to any host;
  - no WebSocket message was sent;
  - the model agrees that the step changes nothing.
- **Late writes count.** A write that arrives before the next action counts against the step.
- **Anything else is `true`**, and `side_effect_basis` records why.
- **Only a person lowers the flag.** They edit the compiled script, and the pull request shows the edit. ARCHITECTURE §3.3's "humans can override in the spec" is withdrawn, because the spec has no such field.

### Browser settings (option 1)
- **Pinned for every run:** time zone UTC, locale en-US, viewport 1280×800, device scale factor 1 and a light color scheme.
- **Overrides:** per project (DATA_MODEL §9) and per spec (`browser:`).
- **Recorded.** The compiled script stores the settings it was explored under, and replay uses those.

This closes #21 for every run, not only the benchmark.

### Format additions (DATA_MODEL §7)
`schema_version` stays 1, because nothing has been compiled yet; the ADR-0006 amendment set the same precedent. New fields:
- **`browser`:** the pinned settings.
- **`coverage`:** the frozen coverage plan, giving each expectation's subject, claim, assertion IDs and required conditions.
- **`side_effect_basis`:** why a step's flag is `true`.
- **A `reload` action.**
- **`confirmed`:** whether the confirmation replay passed.
- **Scoped and structural locators.**

Two rules change:
- **`spec_hash`** covers the parsed frontmatter except `tags`. A mismatch makes the script stale.
- **Location.** Compiled scripts live at `<spec root>/.compiled/<spec id>.json`.

The heal-patch validator also forbids changes to `browser` and `coverage`.

## Consequences
- **Bugs fail without a heal.** conduit-bug-001 fails the article's date check in strict replay, because the date's target is found by structure, not by its text.
- **Benign relabels may not drift.** A validated fallback can absorb conduit-benign-001, so the manifest's `drift_consistent` depends on how M2 scores fallback matches (#25).
- **Sign-in clicks become side-effect steps**, because they POST. Heals get more conservative, and M6's continuation rebuild must handle skipped side-effect steps (#28).
- **Compiled-script diffs explain themselves.** Each assertion traces to a claim, and each side-effect flag to its basis.
- **The compiler owns locator generation**, so its rules are tested on the five real pilot pages (TESTING §2), not synthetic ones.

## Amendment (2026-10-02): reading a compiled script (schema version 1)

Building the strict reader (#45) and its reviews raised choices this ADR left open. DATA_MODEL §7, "Reading a compiled script", holds the rules; this records why.

- **Normalizing also strips soft hyphens and zero-width spaces.** Playwright 1.63 drops U+00AD and U+200B from accessible names, and rendered text keeps them, so `Pay&shy;ment` would otherwise miss a `text` of "Payment". A `name` or `text` is written already normalized. One that isn't could never match, so it is a format error, not drift later.
- **A locator names exactly one kind.**
  - *Options:* six optional fields with a rule, or one class per kind (`ByRole`, `ByLabel`, `ByPlaceholder`, `ByTestId`, `ByCss`) chosen by the kind the JSON names.
  - *Chosen:* one class per kind. `name` then exists only beside `role`, and the executor and the compiler dispatch on the class with nothing left optional. The JSON is the same either way.
- **A `css` value has no `>>`.**
  - *Options:* refuse it, escape it, or parse CSS to allow it inside quoted attribute values.
  - *Chosen:* refuse it. Playwright chains selectors at `>>` even after `css=`. On 1.63 a value chained into XPath and into an engine that enters frames. Escaping would hide the author's mistake, and an attribute value can write `\>\>`. A value must also leave no quote or escape open by Playwright's count, which includes quotes inside CSS comments: an open quote swallowed the separator Playwright puts before a scoped locator, and the inner locator chained into a frame (LAB_NOTES, 2026-10-02). Resolution must send the value as `css=<value>` (#45), so no other engine is reachable. Playwright's own pseudo-classes, such as `:has-text()`, would still work inside it, so the format refuses those too (amendment below, "generating locators", #52).
- **`side_effect_basis` goes only with a true flag.**
  - *Options:* refuse it on a false flag, or allow it.
  - *Chosen:* refuse it. A person who lowers a flag removes its basis in the same edit, so the pull request shows both.
- **A navigate stores a path on the start origin,** held to `start_url`'s rules, and the executor joins it as the start URL is joined (#89). Schema version 1 records no navigate to another allowed origin, because nothing needs one yet. One that does adds absolute URLs with the allowed-origin check.
- **Only the checks with fields are in schema version 1:** those §7 gives fields to, plus `not_visible` and `network_seen`. The rest are refused by name until their fields are defined: `probe_equals` in #48; `pixel_diff`, `contrast_min` and `model_verify` in M2. Adding a check is additive, so no committed script breaks and `schema_version` stays 1.
- **`browser` records every setting.** A missing one is an error, never the pinned default, because replay uses what the script records.
- **The loader, not the format, checks the parts against each other:** names that must exist or be unique, and repeated JSON keys. A repeated key matters because pydantic keeps the last one, so a hidden `"side_effect": false` would win (#46).

## Amendment (2026-10-02): resolving a target per use

Building resolution (#45) settled three choices that "Resolution per use" left open. DATA_MODEL §7 holds the rules.

- **A negative check's absence must be unanimous.**
  - *Options:*
    - the first locator whose scope resolves decides, so its zero matches is absence;
    - absence only when no locator finds the element.
  - *Chosen:* the second.
    - Under the first, a button relabeled from "Delete" to "Remove" finds nothing by role and name. A `not_visible` check would then pass in strict replay while the structural fallback still sees the button: a weaker check than the claim.
    - Under the second, any unique match resolves the element. Several matches are drift. The element is absent only when no locator finds one, none finds several, and at least one finds its scope empty.
    - An unscoped locator's scope is the page.
    - A negative check counts only visible matches, and its role locators see past the accessibility tree. A visible button under `aria-hidden` is seen rather than read as absent. A hidden element with the target's old name, such as a closed dialog's "Delete", can't resolve first and hide the visible, relabeled one a fallback finds. *Options:* count every match and let the executor judge visibility, which a hidden decoy defeats; or count visible matches only. *Chosen:* the second.
- **Actionable is one look at the page.**
  - *Options:*
    - visible, enabled, and a hit test finds the element: at the center of its first box, through its own root, and again after an instant scroll into view if the first test misses;
    - Playwright's trial click with a timeout, which also waits for stability.
  - *Chosen:* the first.
    - Resolution stays a single judgement, and the executor's loop owns waiting within `resolve_seconds`. A trial click would wait inside every locator's turn, so the waits would add up across fallbacks.
    - The rule is the same for every targeted step, `fill` and `select` included. That is stricter than Playwright's own fill, which skips the hit test, because a person can't fill a field under an overlay either.
    - An element in an open shadow root is tested through its own root, so it counts. Page locators never enter a frame, so a frame's element is no match. A native control hidden under its own label, as some styled checkboxes are, fails the hit test: drift, never a wrong action.
    - The hit test runs in the page's own world, so it is the page's word, not a control. A page can make it pass or fail, but not choose which element it judges. An error from it, such as an element removed between two checks, is drift; only a closed page raises.
- **`pattern` searches the normalized rendered text,** the same text `text` matches, so a pattern spans line items without `(?s)`. `url_matches` searches the URL as it is. The search runs in the runner on text the page controls, and Python's `re` can't be interrupted, so the executor bounds it (#46).
- **`text` is whole words only where its edges are word characters,** so "(3)" is found in "Cart(3)" while "1" isn't found in "10". Text written without spaces between words, such as Japanese, needs a `pattern`, and so does a number that starts with a sign or a decimal point, such as "-1", which would be found in "10-1".
- **Role names are matched by Playwright's own role engine.**
  - The name is matched with an anchored pattern built from the normalized name. The pattern lets private-use glyphs sit anywhere and lets a space be any run of whitespace and glyphs.
  - Each character other than an ASCII letter or digit is written `\uXXXX`, which Python and JavaScript read alike, so no character of a name becomes selector syntax. An astral character stays literal.
  - Playwright passes the pattern to JavaScript without the `u` flag, so an astral private-use glyph is matched as a surrogate pair (LAB_NOTES, 2026-10-02).
- **A scope is one element.**
  - *Options:* search inside every element the scope matches, or require the scope to match exactly one.
  - *Chosen:* exactly one. The scope is there to pick out one place, such as the banner rather than the footer. A scope that matches twice can't tell them apart, so its locator misses with "no scope".

## Amendment (2026-10-02): where the time-zone check gets its zone list (#90)

"Browser settings" pins a time zone and lets a project or a spec override it. #39 checked an override by name against `zoneinfo.available_timezones()` less `localtime`, a list the host supplies. Measured 2026-10-01 (LAB_NOTES): 598 names on macOS, and 498 on Ubuntu 24.04 with its own `tzdata` package, which lists `localtime` and leaves out 101 backward-compatible aliases such as `Asia/Calcutta`. Chromium accepts the aliases, so `timezone: Asia/Calcutta` would pass on a Mac and fail in CI, before the browser started: safe, but the answer depended on the machine.

- **Options:**
  1. *Keep the host's list.* No new dependency, and the answer stays host-dependent.
  2. *Depend on the `tzdata` package* (CPython's own IANA data, which the [zoneinfo docs](https://docs.python.org/3/library/zoneinfo.html#data-sources) recommend declaring a dependency on) and validate against its list only.
  3. *Accept canonical names only.* It needs a list of canonical names, so it needs option 2's data or a vendored list, and it refuses names Chromium accepts.
- **Chosen: option 2.** `tzdata` is pinned in `aqa-core` and in `uv.lock`, so one version of the list is the answer everywhere, and Renovate moves it (TECH_STACK §1). PyPI's `2026.4` is the release the IANA calls 2026d. Measured 2026-10-02 with `uv run --no-project --with tzdata==2026.4 python`, reading `importlib.resources.files("tzdata").joinpath("zones")`: 598 names, the same set as the maintainer's Mac gives from `zoneinfo.available_timezones()` (the issue's triage comment), with `Asia/Calcutta`, `America/Buenos_Aires` and `US/Pacific` in it and `localtime` out.
- **The list is the package's `zones` file, read directly (`aqa_core.browser.time_zones`),** not `zoneinfo.available_timezones()`, which adds the host's zone files (LAB_NOTES, 2026-10-02). A missing package is an error, not a fallback to the host's list.
- **Every accepted zone opens in Chromium.** `uv run pytest packages/runner/tests/test_time_zones.py` passes at `f36f74f`, on macOS with Playwright 1.63.0's Chromium 153.0.8010.12 and tzdata 2026.4, for all 598 names, `Factory` and the aliases included. The test sets each zone on one page with CDP's `Emulation.setTimezoneOverride`, clearing the override first because of a Chromium quirk (LAB_NOTES, 2026-10-02). The full list took 0.71 to 2.15 s over four runs, the first the slowest (`--durations=2`, same command and SHA, on 2026-10-02 with other test suites running). A context per zone, as `open_browser_session` opens one, took 18.7 to 23.2 s: one `launch`, then `new_context(timezone_id=zone)`, `new_page()` and `close()` per zone, timed with `time.perf_counter` at `44049ef`; that script isn't kept.
- **The shortcut is held to what a run does.** A second test sends every 30th zone, plus `UTC`, `Asia/Calcutta` and `Factory` (23 names today), and three refused names (`Mars/Phobos`, `utc`, `localtime`) through both the override and `new_context(timezone_id=…)`, and requires the same refusals and the same page reports.
- **Consequences:**
  - *A tzdata bump runs the whole-list test.* Renovate's weekly pull request (ADR-0031, where a minor bump joins the grouped one) turns red if the new list has a zone this Chromium refuses, which no one would otherwise notice until a spec named it.
  - *A bump can drop a name.* A spec or compiled script that names a removed zone then fails to load, as an unknown zone, and the pull request's tests don't read anyone's specs.
  - *Aliases are accepted and passed to Chromium as written.* A page may report the zone under another name (`Asia/Kolkata` as `Asia/Calcutta`, LAB_NOTES, 2026-10-01), so compare what a page renders, never the name.
  - *Nothing in the packages reads the host's zone list any more.*

## Amendment (2026-10-02): generating locators (#52)

Building the compiler's locator generation (#52) settled choices that "Locator grammar" and "Resolution per use" left open. DATA_MODEL §7 holds the rules, and the loader's rule for negative checks joins it with the loader (#46); this records why.

- **The five pilot pages.** "The five real pilot pages" in Consequences are the pages the five pilot specs visit, on the clean Conduit app, whose cases are all on the dev split (TESTING §5). One of the five is seen in two states:
  - the login page, signed out, with its form filled in;
  - the home page, signed in;
  - an article page as a signed-in reader, before and after favoriting it and reloading;
  - an article page as a signed-out visitor;
  - the editor, filled in.
- **A css value refuses Playwright's own pseudo-classes.**
  - *Options:*
    - leave them to the compiler, which doesn't write them;
    - refuse the names as written;
    - refuse them as Playwright reads them.
  - *Chosen:* the third.
    - Playwright 1.63 trims each selector part (`css=<value>`) with JavaScript's `trim()`, which reaches the value's end, then reads the value with its own CSS tokenizer, which decodes escapes and drops comments. Its parser then lowercases a pseudo-class name before checking it against its list. So `:HAS-TEXT(`, `:has\2d text(` and `:/**/visible` all reach its own engines, and the browser can parse none of them (LAB_NOTES, 2026-10-02).
    - Under the first option, a person's edit or a heal could locate by text, position or layout, which the grammar forbids. The second misses those spellings.
    - The format reads a value as that tokenizer does, so a name inside a quoted attribute value, a comment or an escaped colon is no pseudo-class.
    - A value is written trimmed. CSS reads a no-break space and 18 other characters `trim()` removes as part of a name, so a trailing one hid `:visible` from the format's reading but not from Playwright's (found by #52's security review). *Options:* model the trim, or refuse what it would remove. *Chosen:* refuse, at both ends so the rule is simple, from an explicit list, because Python's own whitespace differs from JavaScript's. An invisible character at the end of a reviewed edit is worth refusing anyway. A test computes the list from Chromium's `trim()`.
  - The list is Playwright's `customCSSNames` less the five standard names it also parses: `not`, `is`, `where`, `has` and `scope`.
    - One test reads the installed driver's list and checks it against the names the browser itself can't parse. A Playwright upgrade that adds a name fails until the format refuses it too.
    - Another test checks that each tricky value the format accepts matches as many elements under Playwright as under the browser's own `querySelectorAll`.
- **Standard positional pseudo-classes stay readable.** `:nth-child()` and its kin are CSS, so the format reads them, and a person may write one in a reviewed edit. The grammar forbids them, so the generator (#52) must not write one. M2's heal-patch validator should refuse a heal that writes one, because a heal is the model's edit, not a person's.
- **A negative check's target must be scoped.**
  - *Options:*
    1. In resolution: an unscoped locator's zero matches never establishes absence, so the check is drift.
    2. At load: the loader refuses a `not_visible` whose target has an unscoped locator.
    3. No rule: an unscoped locator's scope is the page.
  - *Chosen:* the second.
    - Under the third, an unscoped negative check finds its target absent on any page with no match, an error page included, so it passes when the app is broken.
    - An unscoped negative check is a structural error in the script, found when the script is read. That makes it a spec error (exit 5), as the loader's other checks are.
    - The first would make it drift, which M2 routes to heal as though the UI had moved.
  - The loader's check is #46's, and the generator (#52) must scope every negative-check target it writes. Resolution is unchanged, because a loaded script never gives it an unscoped negative check.
- **The generator takes an element, not only a ref.**
  - The snapshot gives a ref to what it shows as a node, and folds an inline element's text into its parent's. The favorites count, an inline span inside the favorite button, has no ref.
  - Whether an element gets one depends on its styling. The banner date has a ref with Conduit's CSS, which makes it a block, and had none in a probe without it (LAB_NOTES, 2026-10-02).
  - So `generate` takes the element a use put the target to, with the role and name its ref's line gives when it has one. How the agent points at an element with no ref is the navigator's (#53).
- **Only a control's name locates it.**
  - *Options:* name any role the snapshot names, or only controls.
  - *Chosen:* controls. A heading, paragraph or list item takes its name from its text, so locating one by name is a text locator for a container, which the grammar forbids.
- **What counts as stable.**
  - *Options:* an allowlist of known-good class names, or a rule that refuses what tools generate.
  - *Chosen:* the rule. An allowlist would be per app.
  - A token is one plain CSS identifier, so it needs no escaping and can't carry `>>`, a quote, a colon or a trimmed character. It has no generated prefix and no hash-like part, and it is no state class.
  - An id with any other character is left out, never escaped.
  - Attributes are `name` and `type` only. Other attributes are often text (`title`) or per item (`href`).
- **The scope is the nearest ancestor that makes the locator unique.**
  - *Options:* the nearest such ancestor, a list of landmarks, or nested scopes.
  - *Chosen:* the nearest, one level deep.
    - On the pilot it is the banner (`div.banner`) for everything the article page renders twice.
    - `html` and `body` never count, because every page has them.
- **A target whose text is checked is found by no name.**
  - *Options:*
    - compare the name with the coverage plan's prose claim;
    - drop a name the assertion's own check would accept;
    - give a text check's target no name at all.
  - *Chosen:* the third.
    - The prose has no fixed form, so whether it "mentions" a name is guesswork.
    - The second was built first and fell to #52's reviews. A name and the rendered text can share words without either accepting the other: `aria-label="Save"` on a button that reads "Save changes", text styled upper case for a case-sensitive pattern, or a count hidden from the name. A change to the text then changes the name too, and a locator by that name misses the element exactly when the check should fail, as under conduit-bug-003, where the button keeps "Favorite Article". That turns the failure into drift.
  - An assertion that checks no text, such as `visible_unoccluded` on the header's links, keeps a control's name.
  - With nothing else to tell the element apart, a text check's target gets no locator, and compiling fails by name.
- **Every locator is resolved before it is kept.**
  - The element's facts (tag, id, classes, attributes, labels and ancestors) are read in the page's own world, so they are the page's word. They are checked strictly, with bounded sizes.
  - Each candidate is resolved alone, for the use, on the live page, and kept only if it finds that element.
  - *Which element it found is judged outside the page's world.*
    - *Options:*
      1. compare the two elements in the page's own world;
      2. mark the element with a random attribute and read the mark back through Playwright's utility world;
      3. hold the element in a selector engine of our own that runs in the utility world.
    - *Chosen:* the third. #52's reviews defeated the first two.
      - Playwright's evaluation in the page's own world passes arguments through iterators the page can rewrite, and a page made two elements compare equal.
      - A mark is DOM state, which the page can move onto a decoy. Its listeners run when Playwright marks the target of `get_attribute`, and its hit test runs in the page's world. Waiting for an attribute could also hang for good on an element moved into another document.
    - The engine (`aqa-identity`, registered with `content_script=True`) keeps the used element in a closure in the utility world, and answers one query: is this the element it holds? It reads no DOM state and fires no event, and a query on an element that has left the document fails at once.
    - Engines reach only browser contexts created after them, so whoever opens the session calls `register_identity_engine` first. Generating without it is a programming error, which says so.
  - A page can make the generator build fewer or odder locators, but never one that finds another element (`test_the_page_cannot_fake_which_element_a_locator_found`, `test_a_page_that_tampers_with_the_trial_gets_no_locator_for_another_element`).
- **The work per element is bounded.**
  - Only the nearest 16 ancestors and the first 16 stable classes of a node are tried, and each scope is counted on the page once.
  - One element costs at most 400 tries, each a resolution or a count. Tries that run out keep the locators already found.
  - A page whose scripts busy-loop can still stall one call. Only a bound on the whole explore run's time closes that (ADR-0024, `minutes`).
  - Resolution's `is_enabled` waits on an element moved into another document, as `get_attribute` did. That is the executor's path (#46), outside the generator.
- **A target used at several points is split, never thinned.**
  - *Options:*
    1. keep one target, and drop the locators that miss at a later use;
    2. a later use joins the current target only if every one of its locators holds there, and otherwise starts a target generated there;
    3. as the second, but a use may join any earlier target of the meaning.
  - *Chosen:* the second.
    - The first keeps a target whole by weakening it: a locator that missed at one use would be gone at every use, and "Locator grammar" requires each one at every use.
    - The third would save a target when a state flips back, but which target a use gets would depend on the whole history. The second compares a use with the target before it, and nothing else.
  - *Holds* means two things. The locator is a kind the use allows: an assertion's target has no label or placeholder, and a text check's has no name. And, alone, it resolves for the use to the element used, or, at a negative check, finds its scope with nothing visible in it. So the favorite toggle splits: the click finds it by a name that favoriting changes, and the check after reloading reads its text.
  - `TargetUses` holds one meaning and whether any of its checks reads text (`checks_text`, from the coverage plan's checks, #41), so every use gets the same rule. Its errors name the meaning, which `generate_for_action` and `generate_for_assertion` are never given.
  - A class that flips with state now splits a target. A Bootstrap `btn-outline-primary` locator holds at the first click and misses at the second, so the second click starts a target (the known limit below).
- **A negative check's target is generated where the element was seen.**
  - The element is gone at the check, so the caller shows it to `TargetUses` while it is on screen (`see_for_negative_check`), and the target is made at the check (`add_negative_check`).
  - It uses an assertion's kinds, and every locator is scoped, as the loader requires (above, "a negative check's target must be scoped").
  - *Which scope:*
    - *Options:* the nearest scope that is unique where the element was seen; a list of landmarks; or the nearest that is unique where it was seen and also holds at the check.
    - *Chosen:* the third. On the pilot, `ul.nav` is the nearest unique ancestor of the header's links on the login page. The home page's feed tabs are a `ul.nav` too, so under the first option login's "no Sign in link" check had no scope. A list of landmarks would be per app.
    - So each locator is kept under every scope that finds the element where it was seen, nearest first. At the check, of each kind, the first whose scope is on the page with nothing visible in it is kept: on the pilot, `ul.navbar-nav`.
  - *An element still shown:*
    - *Options:*
      1. keep the locators that miss it and drop those that find it;
      2. let the first locator of each kind whose scope is on the page decide;
      3. look at every locator seen, and fail if any finds something visible.
    - *Chosen:* the third. #52's security reviews defeated the first two.
      - Under the first, a page that changes the attribute one kind uses, such as its test ID, keeps the element on screen with a target that misses it, so the check passes on every replay.
      - Under the second, a page that renames a button and its class keeps it on screen, while the bare `button` its toolbar holds, a later locator of the same kind, still finds it.
    - A visible match counts whether there is one or several, because several hide which one is the element.
    - The price is that a broad locator, under a far scope, may find another element like it, and then the check fails by name too.
    - A look the page breaks, as by navigating, establishes nothing, so it fails the check as well.
  - A check whose scope is gone, as on an error page, or whose element is still shown, gets no target, so compiling fails by name. So does a check of an element never seen, or one whose latest sighting failed. Every negative check, one that joins a target included, is judged against the latest sighting.
- **Known limits, for the callers (#53, #46):**
  - A class that flips with state, such as Bootstrap's `btn-outline-primary` and `btn-primary`, can't be told from a stable one. A target used before and after such a flip is checked at both uses, so the flip splits it (above).
  - A page can copy a filled secret into a name, a test ID or a placeholder, and a locator built on it would carry the secret. Before a script is written, its caller must drop, never redact, any locator that reveals a secret value.

## Amendment (2026-10-03): `probe_equals` and JSON paths (#48)

The Decision's "only the checks with fields" left `probe_equals` refused until #48. DATA_MODEL §7 holds the rules; this records why.

- **`probe_equals` takes `probe`, `json_path` and `value`.**
  - *Options:* (1) the planned check's `probe` and `value`, compared with the whole body; (2) those and a `json_path`, as `probe_baselines` has; (3) a path per probe, in a table beside `probe_baselines`.
  - *Chosen: 2.* A probe answers JSON, such as the pilot's `{"count": 2}`, and a claim is about one value in it. The baseline check already names its value by `json_path`, so both checks read a probe the same way. Compiling adds the path, as it adds a target's locators: the plan names the probe and the value from the spec alone, and only exploring sees the response.
  - *`value`* is an integer or a non-empty string, as the planned check's is (#41). `true` and `2.0` aren't `2`.
- **A JSON path is a small grammar, not JSONPath.**
  - *Options:* (1) RFC 9535 JSONPath, through a library; (2) `$`, then `.name` or `[index]` steps only.
  - *Chosen: 2.* A path selects one value. Wildcards, filters and slices select sets, and a quoted key's escapes are a second syntax to get right. It needs no dependency, and `aqa_core.compiled.json_path_steps` reads it. An index has at most nine digits: no array is longer, and Python's `int()` refuses a string of more than 4,300.
  - `probe_baselines.<name>.json_path`, a `NonEmpty` until now, takes the same grammar. The example's `$.count` already fits it.
  - A key with characters other than ASCII letters, digits, `_` and `-` can't be named yet. A probe that needs one adds a quoted form.
- **Additive:** a committed script stays valid, and `schema_version` stays 1.


## Amendment (2026-10-08): subject-contract schema and replay admission (#53 P7a)

The reviewed #53 v6 rulings MR and MR6 make location a config decision rather than a page-derived guess. Each reviewed subject is keyed by spec ID and zero-based expectation index. The decision's schema and grammar live in DATA_MODEL §7 and §9.

- **Every row requires a region and a part.** A region with a childless-element check alone can accept a flattened control or an unrelated childless decoy. A region without a part can accept a container holding the expected text. The required, value-independent part names the intended element; `leaf` defaults to false and adds childlessness when enforced. Region, PartSelector and Contract are shared core types, avoiding a config/compiled import cycle.
- **Rows are a list with distinct subject keys.** Config parsing validates strict fields, required part, the restricted grammars and duplicate `(spec, expect)` keys. Project loading also checks the named spec and index. A row cannot silently shift onto another subject or become a partial contract.
- **Provenance includes the contracts.** Every compiled script requires `compiled_by.subject_contracts`, the canonical hash of its spec's normalized `{expect, region, part, leaf}` rows sorted by index. Other specs' rows do not change it, and no rows has the hash of `[]`. A changed contract requires exploration again, as a changed spec does.
- **Replay checks agreement before accepting steps.** It refuses a different fingerprint, a listed expectation without its governing target contract, and every target sharing that target's semantic meaning without that contract. A listed expectation with no target is refused too. Refusal is a spec error before secret binding, browser launch or an intent. Correctly fingerprinted no-row scripts remain admissible.
- **Contracts become loadable with enforcement (D46).** P7a's target format still forbids unknown fields, including `contract`, so all scripts of listed specs fail closed. P7b adds Target.contract with region-rooted resolution, the held-region postcondition and the reviewed Conduit rows in one change. P7b precedes the compiler, and P7a's public replay refusal tests remain true afterwards.
  - Alternatives were a temporary blanket refusal removed in P7b, which would require changing an earlier boundary test, or one atomic schema/enforcement PR beyond the approved production-size bar. The persistent agreement rule gives each intermediate revision an enforceable format.
- **Consequences.** Handwritten fixture scripts carry the no-row fingerprint. Benchmark builders compute it from their own loaded temporary projects. Existing scripts missing the required field are invalid rather than silently upgraded. This adds no dependency, model call, paid resource or tenant surface. Target enforcement and Conduit rows remain P7b work.

## Amendment (2026-10-08): trusted subject engine and offered-handle verdict (#53 P7b-I)

The reviewed MR/MR6 contract is a location rule from config. P7b-I supplies its trusted engine and direct boundary; public generation, compiled target fields, admission/resolution integration and the five Conduit rows belong together to P7b-II. Until that integration lands, P7a continues to refuse every script of a listed spec. The engine alone does not make a contract loadable or enforce it in public replay.

- **The offered handle stays the offered handle.** `binding_verdict` returns Bind or a fixed Refused reason, never a replacement element. A listed use must be the region's one matching part, childless when leaf is required. The verdict does not consult copy detection for listed uses and does not choose by asserted text.
- **Authority stays in the utility world.** `register_identity_engine` registers both `aqa-identity` and `aqa-binding` before browser contexts open. Missing binding registration is a programming error. A random token holds the original region in an isolated closure. No DOM attribute carries that authority. The region must remain connected, in the same document and the region selector's unique original match. That document is the engine's own frame document, the one acquisition searched: Playwright sends a handle's queries to the frame that created it, so a region or offered element moved into another document, before or after the hold, is drift. Containment, exact part identity and leaf checks are native reads there. Separate diagnostics only refine a refusal; they cannot admit an element after the trusted predicate refused it.
- **Page nodes are read through prototype natives.** Every read of a page node goes through a prototype getter or method called on the node, because a form's named controls override the element's own properties even in the utility world (a `<fieldset name="ownerDocument" form=…>` makes the form's `ownerDocument` the fieldset). Each native is resolved on the engine's first utility-world query, which is as safe as resolving it at load because the page can't reach that world's globals. That holds while the engine is queried only in the utility world, so P7b-II queries it only through `ElementHandle.query_selector_all` (as `_query` does), `Locator.count` or `Locator.element_handles`, on a selector whose every engine is a content script. Other routes can run the engine's main-world copy, whose natives are the page's; measured ones include `evaluate_all`, `all_text_contents`, `all_inner_texts`, `wait_for_function` and a chain through a non-content-script engine, and by Playwright 1.63's source `eval_on_selector_all` and a selector `dispatch_event` do too. Load was ruled out because Playwright also evaluates the engine source in the page's main world: measured, a page whose `Object.getOwnPropertyDescriptor` throws made a load-time lookup break main-world calls such as `dispatch_event` (`test_a_page_poisoning_its_own_globals_keeps_main_world_actions`; LAB_NOTES).
- **Every attempted hold is cleaned up once.** A hold that failed or whose acknowledgement was cancelled counts: one drop attempt follows, then one handle-disposal attempt, even when the drop failed or was cancelled; nothing is retried or shielded. Successful cleanup retires the token on normal exit, body failure and cancellation, and the body's exception propagates unchanged. A failed drop is never taken as retirement, so a navigation inside a held region surfaces as the drop's Error. A cancellation or other non-Exception BaseException is always the exception raised, so `asyncio.run`, `asyncio.timeout` and `TaskGroup` still see it: one that ended the body is raised from the cleanup failure, and a cancelled drop keeps the body's error as its cause. Otherwise the latest cleanup failure is raised from the one before it (disposal from drop, drop from the body's error).
- **An empty locator alone proves nothing.** After a zero lookup, the direct negative boundary checks the original held region's identity and uniqueness together with all part visibility in one synchronous utility-world query. Region replacement, class movement, duplication or disconnection returns false, never an absence proof. The guarantee covers the light DOM and open shadow roots. Playwright's CSS pierces open shadow roots and native reads don't, so a held region that is or contains an open shadow host fails the read: drift or a refusal, never an absence or a part match. A region that itself lies in a shadow tree fails it too, because the original region must be the document's light-DOM match. User-agent shadow roots don't count. Region uniqueness counts matches through every open shadow tree, so a duplicate there is drift too. Absence covers what the engine and Playwright's CSS both reach, not rendered pixels: a part rendered inside a closed shadow root or a user-agent tree such as an SVG `<use>` instance is invisible to the engine and to every Playwright locator, and one inside a nested browsing context (iframe, frame, object, embed) is invisible to the engine and to every locator a compiled script can express, since page locators never enter a frame; either can still read as absent. That is a documented residual; trusted CDP detection of closed roots is an M2+ follow-up. Enumeration followed by later visibility or identity reads is rejected. P7b-II applies this same boundary to ordinary resolution and generation; P11 later activates every-locator confirmation.
- **Visibility follows pinned Playwright 1.63.** Display-none, hidden visibility and zero boxes are invisible. Display-contents observes its element or text children. Opacity zero and offscreen boxes retain Playwright's visible classification. This adds no occlusion or viewport policy. Direct controls compare the isolated predicate to Playwright on fixed fixture pages, and neither page-world overrides nor a form's named controls can change its answer.
- **Detection is a bounded refusal trigger for unlisted uses.** It walks the nearest sixteen ancestors below body. A branch tag path through a custom element reaches copies in sibling branches with the same tag and a different set of stable classes. Same-style repeats are not copies. Stable classes use the generator's existing identifier/state/generated-prefix/hash rules. Beyond sixteen ancestors, sixty-four children or eight copies it refuses too_many. Detected copies refuse unlisted_copies; missed layouts bind only the offered handle. No custom component or a different depth can miss copies; a reviewed row is the remedy. Direct capture tests retain the fifteen article-meta pairs and zero groups on login, home and editor.
- **The disposable App is test infrastructure.** It serves saved captures, explicit planted markup modes and template-inferred published-author markup, with reset, held-write barriers, a successful local WebSocket write and counters. Published markup is not a measured capture. Server cleanup joins its connections. This implements no P8 phase/reset/teardown behavior; listener-retirement and the standalone post-browser-teardown infrastructure recheck remain separate work.

The separate benchmark adapter's registration and actual script/config/fingerprint compatibility remain a pre-P7b-II-merge prerequisite under v6 §16. This unit imports no held adapter repair. It adds no dependency, model call, paid resource or tenant surface.

## Amendment (2026-10-08): target contracts in resolution, generation and admission (#53 P7b-II)

P7b-II makes the reviewed contract loadable together with its enforcement (D46). A compiled target gains `contract: {region, part, leaf} | null`, the five Conduit rows land in the pilot's config, and every public path that binds a subject runs the P7b-I engine on it. DATA_MODEL §7 and §9 hold the rules.

- **The contract lives on the target, and resolution applies it.** Locators stay relative. A locator repeating the region as its outermost scope was rejected: a hand edit or a generator bug could leave one locator unscoped, and only a validator would stop it. A field that resolution always applies can't be partly applied.
- **The handle is judged, not the selector.** Resolution holds the region's one element for the look and runs each locator under the region selector's match. A `:scope` sibling selector or an escaping scope can still find an element outside the region. So every scope's element must be inside the held region, and the found element must pass the held postcondition as the last read, after actionability for an action. A region relabelled, duplicated or replaced between holding and retrieving is drift. The executor dispatches an action only after the look has returned and the hold is released, so no action of ours navigates inside a held region.
- **Absence is one read.** After every locator's zero result, the engine's single utility-world read decides: the held region is still the selector's only match and none of its parts shows. Ordinary negatives and generation's looks share this boundary, and P11's every-locator negatives will reuse it. A missing, repeated, replaced, relabelled or removed region, one another document adopted (a detached document or a frame's), and one containing a shadow host are drift, never absence; the frame and shadow cases rest on the engine's frame-document and shadow-tree rules.
- **Errors are classified by evidence, never by message.** A navigation inside a held region breaks its release with Playwright's error; `BrowserSession.resolve` raises `DocumentChangedError` when its frame-change count moved, and the executor looks again. A region another document adopted makes Playwright refuse every utility-world query on it with its own error. Resolution therefore keeps its own main-world handle on the held region, and after an error it reads whether the region left the page's document. True is drift; anything else raises. A page that lies to that read only chooses between drift and the error: it can make an adoption raise, or a broken script drift, but never a binding or an absence.
- **Every use runs the verdict on the offered element.** `TargetUses` takes the meaning's contract, judges every add and sighting with `binding_verdict` first, and raises `BindingRefusedError` with the fixed reason. A refusal starts no target and keeps no sighting. Every candidate, look and target carries the contract, and a scope counts as unique inside the region. A meaning with no contract keeps P7b-I's rule: refused where copies are detected, otherwise bound as offered. A negative check's locators stay scoped, because the loader refuses an unscoped `not_visible` target; the region is an extra gate on top of the scope.
- **Admission agrees with the rows.** `contract_problems` admits a governed target only with exactly its row's contract. It refuses a contract that no row gives its target, because a forged region holding none of the subject would otherwise let a negative check prove absence while the subject shows. Heals may not change a contract (DATA_MODEL §7). P7a's boundary tests keep their literal messages.
- **Rows.** read-article 1 and 2, publish-article 3, favorite-article 0 and 1, all in `div.banner`, with the parts and leaf flags v6 measured; publish-article 3 rests on the shared article template, not a capture. No compiled Conduit script exists, so nothing migrates. Scripts #51 writes for a listed spec must carry the rows' contracts and the fingerprint, and #51 B3b's admission repeats `contract_problems` before its reset.
- **Consequences.** P7b-II must merge after the engine fix for shadow trees and the frame document. This adds no dependency, model call, paid resource or tenant surface. Each contracted look costs a few utility-world reads plus one main-world handle; the cost is unmeasured.

## Amendment (2026-10-09): compiling an explored path (#53 P2)

`aqa_core.compiler.compile_script(spec, config, plan, path, by)` turns an explore attempt into a compiled script; DATA_MODEL §7 holds the rules. It is pure core code with no I/O, so the attempt's tools (#53 P14) and the confirmation (#53 P16) share one compiler.

- **The input is the attempt's facts, not a script.** `ExploredPath` holds the attempt's steps by its own numbers, the numbers `finish` kept, and each bound check's target. A `PathStep` is the action's own fields (`navigate` takes `url`, `fill` takes `value`, `fill_secret` takes `secret`, `select` takes `option`, `press` takes `key`; `reload` and `click` take none) and the `Target` its element got from `TargetUses`. Compiling owns `seq`, the target's name, `side_effect`, `side_effect_basis` and `satisfies`.
  - *Options:* (1) the attempt writes compiled steps with placeholder target keys, which compiling renames; (2) it passes the `Target` values.
  - *Chosen: 2.* The producer invents no names. Targets are equal by value, so two uses that got the same target share one name, and a meaning `TargetUses` split keeps two.
- **Contracts are verified, never stamped.** A target must already carry its meaning's contract, which `TargetUses` gave it from `contracts_by_meaning`.
  - *Options:* (1) compiling stamps the row's contract on whatever target arrives; (2) compiling checks it and fails by name.
  - *Chosen: 2.* A target generated outside its region would otherwise gain a region its locators were never validated in. (D44: the contract comes from the row, never from the page.)
- **One error, then two postconditions.** Every problem compiling can see is in one `CompileError`, so the navigator's `finish` sees them together. That includes each target's contract checked against its meaning. Stage one also refuses a `fill_secret` naming a secret the spec doesn't bind, as replay's admission does. The built script must then pass the strict loader (`parse_compiled`) and replay's agreement check (`contract_problems`), so compiling can't write a script that the loader, the agreement check or replay's secret admission would refuse. Agreement stays the authority; the earlier contract check only reports it sooner. Replay's one-key rule for `press` lives in the runner, which core can't import, so compiling doesn't re-check it: the attempt must put in `path.steps` only presses `BrowserSession.press` accepted, and replay refuses any other at admission.
- **Problems quote no text the page or the attempt chose.** A step is validated through the `Step` union, and a failure is rebuilt from pydantic's error type and location: the step's number, a known action and a field from a fixed list, never pydantic's message, which quotes its input. A loader refusal becomes one fixed problem, since the loader's lines can quote a name the model wrote. `CompileError` is raised `from None`, outside any handler of its own, so it carries no cause and no context of compiling's (a caller that compiles inside its own `except` gives it that exception as context). A problem may quote plan and spec text, which no page saw.
- **What waits.** `probe_equals` (#53 P20), baseline probes (their follow-up) and required conditions (until ADR-0024's #55 amendment, which compiles them) are refused by name, as D35 refuses them before the browser. Every step was a side-effect step until #54 inferred the flag (its amendment below). `Provenance` is one value (models, price map, time) under the six-argument limit, and is validated where it is built.
- **Consequences.** This adds no dependency, model call, paid resource or tenant surface.


## Amendment (2026-10-12): dropped locators and refused bindings presented (#53 P13)

- **A candidate that spells a bound value is dropped before it is tried.** `TargetUses(..., drop=)` takes a predicate over locators; a candidate it names, or a scope (`drop(ByCss(css=scope))`), is never resolved, counted or handed to Playwright, at any use.
  - *Options:* (1) filter the locators after generation; (2) drop before the trial. *Chosen: 2*: after generation, a kind whose first working candidate carried the value would be lost, while before it the next candidate of the kind, or the next scope, is tried.
  - The navigator's attempt drops by replay's preflight rule (`Redactor.spells` on the locator's JSON, raw or JSON-escaped), so explore never compiles a locator its own confirmation would refuse. A role name comes from the scanned snapshot, so it holds a marker, not a value; it is dropped by the same rule anyway.
- **A subject contract is config, so it is refused, never dropped**: its region and part reach the browser in the subject's verdict before any candidate (ADR-0024's and ADR-0026's #53 P13 amendments).
- **A refused binding is presented by its contract.** `BindingRefusedError` keeps its message and carries its `contract` and `use`; `aqa_runner.reasons` gives it fixed text naming the contract's region and part, which the project config writes, in every run: for example `outside_region` reads "this check's subject binds only inside div.banner, and this element is outside it", and `unlisted_copies` on an action adds "; act under the target_meaning of a planned check whose contract covers it". `not_the_part` ends "(describe_parts lists an element's parts)", pointing to the parts tool #53 P19 adds (approved by the maintainer; ADR-0024's #53 P14 amendment).
  - *Options:* (1) the tool composes the text; (2) the error carries the facts. *Chosen: 2*, so the check tools (#53 P14) present it the same way.
- **Any other `LocatorError` is fixed text in a run that binds a secret**: it can name the element's tag, which the page chose. Outside one it keeps its words. A negative check's refusal (`NegativeCheckError`) keeps its words in every run (ADR-0026's #53 P14 amendment). A stale ref's `RefError` keeps its words in every run: it quotes only the ref the model wrote, which the argument check scanned.

## Amendment (2026-10-12): every locator at every use, on request (#53 P11)

`replay(..., every_locator=True)` resolves every target at every use with all its locators (`aqa_runner.locators.resolve_every`, through `BrowserSession.resolve(..., every=True)`); DATA_MODEL §7 holds the rules. The confirmation replay (#53 P16) and `aqa replay` (#53 P17) will ask for it. The default stays first-match, and with the flag off the executor's look is exactly the default `resolve`: what a fallback match means for verdicts is M2's (#25).

- **Positive uses are unanimous.** Every locator must find one element, and the same one. The binding engine's `is:` verb judges sameness in Playwright's utility world (`binding.same_element`), so a poisoned page world doesn't change the answer (tested).
  - *Options:* (1) move `aqa-identity` into this check, which edits P13's file; (2) a page-world `===`, which the trusted-read rule refuses; (3) `is:`. *Chosen: 3.*
  - A locator keeps its own miss, and one whose element isn't every locator's is `not unanimous`. The first locator's element is held, and each other locator's is compared, then released in turn: at most two handles are owned, any number of locators release without recursion, and every handle a locator's lookup returned is released once on every exit, a cancellation staying raised with a cleanup failure as its cause.
- **Negative uses.** A visible match by any locator, one or several, fails at once as `Shown` (#52's rule: several matches hide which one is the element). For a contracted target it must be the held region's part; any other visible match is a binding miss.
  - *A zero counts only when the same read proves its scopes.* `Locator.count` is one injected evaluation in the utility world, so each read composes the scopes' uniqueness (`has` and `has_not` with `nth(1)` at each level; since the #53 P11b amendment, hung on the page's root element with each query starting at the document node) and, for a contracted target, P7b's `in:` verb on the held region into the counted selector. A scope that leaves and returns around a read is drift, never absence.
  - *Options:* (1) that composed read; (2) a binding-engine verb that reads the scope itself, which can't evaluate role, label, placeholder or test-ID scopes, since only Playwright's engines do; (3) a scope read, the count and a second scope read, which reads a scope removed and restored around the count as absent (measured). *Chosen: 1.*
  - Absence is every locator's standing zero plus, for a contracted target, P7b's single region read. Anything else is drift.
- **One held region per look.** Every handle passes its postcondition, and a part replaced between two locators' reads is `not unanimous`.
- **`locator_index` (ADR-0024's #51 B5 amendment).** A positive use resolves only when every locator agrees, so a resolved target's index is 0. A failed `not_visible` keeps the index of the first locator that saw a visible match. Drift, absence and untargeted checks keep none, as by default.
- **Residuals.** An element another document adopts between its locator's read and the identity read makes the look raise; it never binds. Default replay's scope races are narrowed to the residuals the #53 P11b amendment names; its count-then-retrieve stays. Both modes keep two found in P11's security review (measured, follow-ups):
  - A cancellation inside one locator's lookup, after it retrieved a handle and before it returned it (its actionability or part check), leaves that handle unreleased (P7b-II's residual).
  - A `<form>` with a control named `nodeType` reads as no element to Playwright 1.63's `visible`, `has` and `has-not` engines, in every world: as a negative check's target it reads `Absent` while it shows, in both modes; as a scope, it is `no scope` under every locator. A contracted target never reads `Absent` this way: its region read judges visibility with the binding engine's own check, so a shown form part is `not the part` (drift) in both modes. Closed for `nodeType` by the #53 P11b amendment; a form control named `ownerDocument` still blinds a role scope (its residuals).
- **Consequences.** A script that default replay passes can fail confirmation, by design. A look costs every locator's reads, two per scoped negative locator, and an identity read per extra locator; the cost is unmeasured. This adds no dependency, model call, paid resource or tenant surface.

## Amendment (2026-10-14): normal negatives prove what absence accepts; a clobbered form reads as an element (#53 P11b)

Default replay's negative check proves a zero the way every-locator mode reads one before it accepts it, and both modes read through a form whose control is named `nodeType`. DATA_MODEL §7 holds the rules.

- **Context.** Normal `resolve` decides a negative check per locator, from reads taken one after another, and accepts absence when no locator found a visible match, at least one says `no match` and the rest say `no scope`. A scope that left and came back around one read gave an unproven miss three ways: the visible count read zero while the scope was out; the retrieval after a count of one found nothing; and `_scoped`'s preliminary scope count said `no scope`, which absence accepted beside another locator's honest `no match`. Each read `Absent` with the element shown (measured). Separately, Playwright 1.63's `visible`, `has` and `has-not` engines start `if (root.nodeType !== 1) return []`, and a form's named control is its `nodeType` (LAB_NOTES, 2026-10-08): a shown form target read `Absent` in both modes, and a form scope or region blinded P11's composed read.
- **Decision.**
  - *Prove at the one place absence accepts misses.* Outside a held region, `_resolve` re-reads each locator's `no match` or `no scope` with one more read (`_proven`): `no match` stands while each scope is one element with nothing visible in it, `no scope` while the scopes don't stand, by a read that must find the root element. A miss no read proves is `page changed`, a new `Miss` that absence never takes. Explore's negative check reads it as a broken look and fails by name. Held regions keep P7b's one region read.
  - *Judge visibility with the binding engine, and hang every filter on the root element.* A `shown:` verb replaces `.filter(visible=True)` on every negative path (`_match`, `_stood`, `_unstood`). The composed read's `has` and `has_not` filters hang on the page's root element, the one element a page can't make a form short of replacing its document element.
  - *Start every filter's query at the document node.* A has or has-not filter's query runs from the element it hangs on and sees only what is under it, so a query from the root element lost the root element itself and let a nested copy stand in for it. A `document:` verb returns the document node, and each query starts there, reading the page as `_scoped` does. Every count stays one utility-world evaluation; no page-world read is added.
- **Options.** For the proof: (1) at acceptance in `_resolve`, which closes all three paths; (2) a third proof at `_match`'s early return; (3) a proof per zero in `_match`, which leaves the preliminary scope count open; (4) an unproven zero reported as `no scope`, which a second locator's `no match` turns into absence. For the read's anchor: (a) filters on the document node, which Playwright's has and has-not refuse (its `nodeType` is 9); (b) filters and queries from the root element, which read `Absent` with the element shown for a scope that is the root element or has a nested copy, under every locator even on a page that doesn't change; (c) (b) plus a positive proof that the outer scope is one element and not the root, which turns a truly missing scope beside another locator's `no match` into drift; (d) P11's anchors with `shown:` and a form guard, which drift on empty form scopes where `Absent` is right; (e) reads with no filters, carrying an engine flag through `internal:or`, whose document-order sort walks properties a form overrides. Each was measured in real Chromium. *Chosen: (1), with filters on the root element and queries from the document node.*
- **Consequences.** A scoped negative locator costs one more read when absence is on offer. A normal negative check needs the engines registered (`register_identity_engine`), as every-locator mode already did. A contracted form part that shows now resolves; it was `not the part`. A scope or region that is the root element reads as any other. This adds no dependency, model call, paid resource or tenant surface.
- **Residuals (narrowed, not removed).** A visible match hidden between the count and the retrieval reads absent at that instant (count-then-retrieve). A scope gone across both its count and its proof reads as truly missing. The page can change between one locator's verdict and the next's. A page that replaces its root element with a form whose control is named `nodeType` blinds the filters: every-locator mode reads `no scope` and normal mode `page changed` for an empty scope, never `Absent`. On such a form, positive uses' handle reads misread or don't answer: `is_visible` reads False on a shown one, and `get_attribute`, `is_enabled` and `inner_text` don't answer within 10 s (a follow-up). Two more, as before this amendment, both found in its security review (measured, follow-ups):
  - Visibility is the matched element's own box, as Playwright's is: a `display:contents` shadow host whose shadow tree shows, an element with `visibility:hidden` holding a visible child, and a zero-height element with a positioned child all read as not visible in both modes, while their content shows.
  - A role scope on a form whose control is named `ownerDocument` reads as no element to Playwright's role engine, in the first read and the proof alike, so beside another locator's `no match` normal mode reads `Absent`. Generated scripts scope only by css.
- **Mode difference.** Every-locator mode reports the same event as `no scope`, which its absence never takes either (a follow-up: every-locator negatives report an unproven zero as page changed, as normal mode does).

## Amendment (2026-10-15): parts, binding an element with no ref (#53 P19)

Some subjects have no ref of their own in the AI snapshot: Conduit's favorites count is text inside the favorite button's name. `aqa_runner.navigator_parts.Parts` describes such an element's **parts** (CONTEXT.md) so a check can bind one, and never compiles a target from an element it can't bind. P19a adds the parts and their lifetime; P19b gives the navigator its `describe_parts` tool and lets the check tools take a part's ref.

- **The reading.** One page-world evaluation from the described element walks `children` depth-first and returns, of one moment, the elements and their facts: at most `PARTS = 12`, at most `DEPTH = 4` deep, in document order, each with its tag, classes, depth and rendered text (`RENDERED_TEXT`; none for an element that isn't HTML), the described element's own text, as it renders (`innerText`, without `RENDERED_TEXT`'s box check; none for an element that isn't HTML) and as the page wrote it (`textContent`), and whether an element outside it, not its ancestor, `aria-owns` one inside it (below). The facts, that text and that flag come back by value and parse through a strict `TypeAdapter` that bounds the facts' number, depth, tag and classes, so a page that breaks the walk's own bound is still refused; a tag holding whitespace or a control character is refused too: it shows unquoted, and its scan folds whitespace into spaces, so it could read as more parts on its line. A malformed page whose tag name the parser kept a no-break space in loses its whole description this way, which fails closed. Only then is one handle made per fact, by index, so a page that pads its element list can't choose how many handles exist. A fact that fails to parse, or a handle that isn't an element, is `PartError("the page described the element's parts as no element is")`; a Playwright error on an open page is `PartError("the element's parts couldn't be read: it left the page, or the page's scripts broke the reading")`; a document change while it reads is `DocumentChangedError`. Fixed words, never page text.
- **The page's word, checked at use.** The list is read in the page's world, so the page chooses it. A part binds only while the binding engine's `within:` verb (`binding.within`), in the utility world through its captured natives, finds it inside the described element, which must still be connected and in the engine's document; then it is `Seen(handle)`, with no role or name, and its check's `TargetUses` and subject contract decide, as for a ref's element. A held handle names one node: an inserted sibling or a reorder leaves a part's binding where it was. No locator a part gets is positional: one with no distinguishing locator is refused (`no locator of the grammar finds the span element alone`).
  - *Options for containment:* (1) a page-world `contains`, which a page can override; (2) the engine's verb. *Chosen: 2*, as P11's `is:`.
- **Lifetime.** A description's parts serve only the call of the turn after it (`Parts.turned`). Another description, a moved `BrowserSession.document_changes` count (a navigation, `pushState` or a removed frame; the description is voided) and `Parts.void` let them go. A use reads the count under the session's lock, beside its containment read, so a use queued behind another observation can't wait out a navigation (`test_a_part_whose_use_waited_out_a_navigation_for_the_page_is_void`); a page off the run's origins is refused first, as for any observation (`PolicyEventError`). A part's ref has the grammar `PART_REF`, `p<g>.<k>`: the attempt's g-th description, its k-th part. A part's ref from a description that doesn't serve this call reads "p1.2 is from an earlier describe_parts, and parts serve only the call after it: describe the element again", and any other "'p9.1' isn't a part describe_parts gave". `PartError` is a `RefError`, so `reasons` presents it as a snapshot ref's error, unchanged. P19b voids the parts at each action and every exit of the turn graph (below).
- **In the navigator (P19b).** `describe_parts(ref)` runs `Attempt.describe`: the attempt's refusal prelude first (an ended attempt, an argument spelling a bound value), then `Parts.describe` with the attempt's last observation as the snapshot the withholding rule reads (`Attempt.observation`, as `seen_element` takes it; none withholds every text). It dispatches nothing and writes no intent; a refusal is a tool error, `describe_parts did not run: <reason>`, with no parts. `assert_check` and `note_for_absence` take a part's ref in their one `ref` argument (`Attempt._seen`): a ref `PART_REF` matches is a part of the last description (`Parts.seen`), any other a snapshot ref (`seen_element`), so a part reaches its check's `TargetUses` as `Seen(handle)` and every target is still built through `Attempt.uses`. Actions take snapshot refs only, and `describe_parts` too, so `describe_parts("p1.2")` reads "'p1.2' isn't a ref in the current snapshot", as does an option's ref, such as `o1`, in a check that reads no probe (the #53 P20 amendment). Every action, run or refused, voids the parts before anything else. The turn graph calls `Parts.turned` once each turn's call has run, and `take_turns` voids them however it stops: a finish, a stop, a raised error or a cancellation. Tests: `test_describe_parts.py` (the Conduit page's count bound through `p1.2` with A1's target; a flattened button with no part and the check unbound; the whole button refused with P14's hint, then its part bound; an action, run or refused, two turns, the turn budget and a cancellation each letting the handles go, counted; a finish whose compiled locator for a part is `ByCss(css="span.counter")`, never positional; and two pages of bound values in classes, tags and texts, every text withheld, whose values reach no request message and no turn record, as written or as they show).
- **One owner per handle.** Every handle a call returns has exactly one owner at every await: the reading's local lists, a description, or a pending release. `_let_go` disposes each handle in a `finally` of the rest's, with `locators._let_go`'s precedence: a cancellation or other non-`Exception` already being raised stays raised, a dispose failure its cause. So a cancellation while void lets go, or while the reading lets its temporary go, still disposes every handle (tested by counting handles).
- **A part's line.** `- p<g>.<k> <tag>.<stable classes> "<text>"`, indented by depth, or the fixed words below in place of `"<text>"`. Only the classes `locator_generation.stable` accepts show (the generator's rule, made public). The page chose the tag, the classes and the text, so each is scanned as the page wrote it, stripped of `redaction.GAP` and normalized, then scanned again, and only then cut (the text to `TEXT_CHARS = 40`): ADR-0026's #53 ZW consumer rule. On ZW's gap-aware scan the scans carry the safety, and the scan of the joined lines alone already marked every value the tests planted: at `b86a06d`, before texts were withheld, with `_scanned` returning its input the gap tests (plan rows A9c and A9b) still passed, and they failed once the joined lines went unscanned too. The per-string scans are the consumer rule's, and they hold should the scan's gap set narrow. Since texts are withheld, a value in a part's text on a page that doesn't lie is in the described element's text too, so the text's own scans carry a part the page lists from outside its element (`test_a_part_the_page_lists_from_outside_its_element_shows_its_text_scanned`: the value cut only after its scans, and three gap spellings, each failing once neither the text nor the joined lines are scanned). The strip decides the cut: 45 U+200D, U+2060 or U+FE0F before `(1)` would otherwise fill the 40 characters and hide the text. The block a request carries is scanned, escaped and scanned again (P4).
- **A part's text is withheld while its element's text holds a bound value, the snapshot marks one on it, or an element outside it owns one inside it.** A value the page writes across elements inside the described one (`<button>Save <span>fake-</span><span>secret-49</span></button>`) is joined and marked in the AI snapshot, while each part's own text would show a piece no scan joins (P19a's security review, R1). When the run's scan (`Redactor.finds`, once over each text as the page gave it, as the snapshot's first scan reads the page's text) finds a bound value in either reading of the described element's own text, every part's line shows `(text withheld: the described element's text holds a test secret)` in place of its text, so the model reads `- p1.2 span.counter (text withheld: the described element's text holds a test secret)`. The header, each part's ref, tag, stable classes, depth and order stay, scanned as before, and every part still binds. The words are ours: a tag holds no whitespace and a shown class is one identifier, so no page string writes them verbatim; a lying page can imitate them in a tag with a blank that isn't whitespace (U+2800), which misleads but reveals nothing. Both readings are needed (measured in Chromium against the snapshot, which marks the joined value in each case): `innerText` alone misses pieces split by a `<br>` and HTML pieces inside an SVG `foreignObject`, `textContent` alone misses pieces around a `visibility: hidden` element, and `RENDERED_TEXT`'s box check reads nothing from a `display: contents` button, so `innerText` is read without it (with a hidden piece too, only that reading joins the value). Beside the two readings, the snapshot the model last read decides too: `Parts.describe(session, snapshot, ref)` takes its text, as `seen_element` does (P19b's tool passes its last observation to both), and every part's text is withheld when the described ref's line or a line under it (indented deeper, as `snapshot_refs.prune_frames` finds a subtree) holds a marker the scan wrote (`[SECRET:`), or when that text shows no line of the ref, which can't say it doesn't. This covers CSS generated content (`::before` or `::after` `content`, `attr()`) on or under the described element's line, which is in the snapshot's accessible name and in neither reading: with `.key::before{content:'tok_'}` before `fake49secretvalue` the snapshot reads `- button "[SECRET:TEST_PASSWORD] Copy" [ref=e1]`, and the model reads `- p1.1 span.key (text withheld: the described element's text holds a test secret)` where the part line would show `"fake49secretvalue"`; it covers any other piece only the accessible name joins there too. A marker on a line after the ref's subtree, at its depth or above, withholds nothing; page text that imitates a marker withholds texts, which reveals nothing. An `aria-owns` decides too (the second fix round's security re-review, F1). Playwright 1.63's snapshot visits each element once, an element's children and its shadow root's before the elements it owns, and resolves an owner's ids with its document's `getElementById`, so an owner outside the described element and earlier in the document takes an owned descendant's text onto its own line, outside the described ref's subtree (a textbox or `<input>` owner drops it from the snapshot altogether): with `<div role="note" aria-owns="a b"></div><p>Key: <span id="a">fake-</span> and <span id="b">secret-49</span></p>` the snapshot reads `- note: [SECRET:TEST_PASSWORD]` and `- paragraph [ref=e2]: "Key: and"`, a marker on no line of the paragraph's, neither reading joins the value, and the part lines would show `"fake-"` and `"secret-49"`. So the same evaluation, the page's word as its `children` are, also reads whether any element of the described element's document or of that document's open shadow roots, outside the described element and not its ancestor, `aria-owns` an element inside it, its ids split at whitespace and resolved as the snapshot resolves them; while one does, every part's text is withheld, and the model reads `- p1.1 span (text withheld: the described element's text holds a test secret)`. That covers an owner in an open shadow root, even inside another, an owner with several ids of which one names an element inside, and owner and element in a frame, whose ids resolve in the frame's document; an owner in a closed shadow root, which the snapshot never visits, or in a frame naming ids of its parent's document, which resolve in the frame's own, moves nothing and withholds nothing. An owner later in the document withholds too, though the snapshot has already shown its owned element in place, and so does an owner the snapshot never visits (one in `<head>`): harmless over-withholds. The described element's ancestor, or an element inside it, moves nothing out of its subtree, since the snapshot visits those descendants first, and an owner of the described element itself takes the whole subtree with it, under the ref's own line, where the marker rule reads it: none of these withholds. Tests: `test_a_parts_text_is_withheld_while_the_described_elements_text_holds_a_bound_value` (the siblings, the nested case of a marked `div` with the pieces right under it, a line break, a hidden piece, no box, and a control with the value elsewhere on the page whose pieces show), each also proving no piece reaches the request and the part still binds; `test_a_parts_text_is_withheld_while_the_snapshot_marks_a_bound_value_on_or_under_its_element` (that `::before` page, an `attr()` prefix, a marked line two levels under a list's own line, a marker in the text on a paragraph's own line, page text imitating a marker, and two controls whose texts show: generated content that joins no value, and a marked paragraph after the described button), each asserting the snapshot the decision reads; `test_a_parts_text_is_withheld_when_the_snapshot_given_has_no_line_of_its_element`; and `test_a_parts_text_is_withheld_while_an_element_outside_its_element_owns_one_inside_it` (two owned, one owned, one of three ids between two resolving nowhere, an owner after the element, an owner in a shadow root inside another, and owner and element in a frame, each with no piece in the request; and six controls whose texts show, as the snapshot shows their pieces itself: no owner, an owner inside the element, its ancestor owning one inside it, an owner of the element itself, an owner in a closed shadow root, and a frame's owner naming its parent's ids), each asserting the snapshot.
  - *Options:* (a) withhold every part's text when the described element's own text holds a bound value; (b) accept the split as SECURITY §5's fragmented-values residual and pin it with a test. *Chosen: (a)* (maintainer, session 17).
  - *Options for what neither reading joins (the fix round's security re-review, S1):* (i) a third reading, of generated content, in the same evaluation, which still misses any other way the accessible name differs from both readings; (ii) withhold also when the snapshot the model last read marks a value on the described ref's line or under it; (iii) an element-scoped aria snapshot taken with the description, which hands out a ref of its own; (iv) accept it as a residual. *Chosen: (ii)* (maintainer, session 17).
  - *Options for an owner outside the described element (the second fix round's security re-review, F1):* (a) a third reading in the same evaluation, withholding while an element outside the described one, not its ancestor, `aria-owns` one inside it; (b) accept it as SECURITY §5's fragmented-values residual. *Chosen: (a)* (maintainer, session 17).
- **Residuals.** The list is the page's word (a lying `children` lists another element, which `within:` then refuses). Parts in a shadow root or a frame aren't listed. A part with no distinguishing locator can't bind. A tag name keeps a character reference as written, since the HTML tokenizer decodes none there (`<x-fa&#xE001;ke-…>` stays literal text), and no scan spells a value as HTML references, as for any encoding the scan doesn't spell. Whether texts are withheld reads the described element's own text and its document's owners, which the page's scripts can lie about as about its `children`; a part listed from outside the element shows its own text, scanned. A value the page splits so that neither reading joins it, the snapshot marks it on no line of the described element's, and no element outside it owns one inside it, shows in pieces on part lines, as the snapshot shows them too (`<p><span>fake-</span><span aria-hidden="true">|</span><span>secret-49</span></p>` reads `- paragraph [ref=e1]: fake-|secret-49`): SECURITY §5's best-effort class of fragmented values. The owners are read when the parts are described, not when the model last looked: any change the page's scripts make in between that ends the outside ownership (the attribute removed or retargeted, owned ids renamed or removed, or the owner removed, moved inside the described element or made its ancestor) shows on part lines the pieces that the snapshot the model read joined and marked on the owner's line (`- note: [SECRET:TEST_PASSWORD]` above `- paragraph [ref=e2]: "Key: and"`), while the next snapshot shows them itself (`- paragraph [ref=e4]: "Key: fake- and secret-49"`); an owner added in between withholds. Where the snapshot marks the joined value in a name and shows its pieces in the text beside it (an `aria-hidden` separator or a descendant's `aria-label` between them: `- button "[SECRET:TEST_PASSWORD]" [ref=e1]: fake-|secret-49`), the part texts are withheld and the snapshot's own line still shows the pieces. The snapshot's marker judges the page as the model last saw it: generated content that appears or changes after that look (its element inserted under a rule already there, a `content` rule, or an attribute `attr()` reads, set by the page's scripts after the snapshot) can join a value the snapshot never marked, and its DOM piece then shows on a part line, while the next snapshot marks the joined value. A part's text is its whole rendered text, scanned before its cut, so a page with a large rendered text costs up to twelve copies of it, each scanned twice, and the described element's text twice more, each scanned once, where the snapshot scans it once; a bound taken before the scan could split a value, so none is. A cancellation that lands while Playwright is still making a handle, inside `BrowserSession.locate` or an `evaluate_handle` call, leaves that handle unowned until its document goes, since the call never returns it (as P11's residual for a locator's lookup).
- **Consequences.** A description costs one evaluation for its facts, in which the search for owners reads every element of the document and of its open shadow roots, one evaluation per part, and a pass over the snapshot's text, and each use a utility-world hold; unmeasured. In the navigator a description costs a turn, and its block rides in the next request. This adds no dependency, model call, paid resource or tenant surface. Tests: `packages/runner/tests/test_navigator_parts.py` and `test_describe_parts.py`, in real Chromium.

## Amendment (2026-10-18): probe options, binding a probe_equals check while exploring (#53 P20)

The #48 amendment left one gap: compiling a `probe_equals` adds the `json_path` of the value its probe reads, but only exploring sees the response, and until now it couldn't read one, so explore refused every probe check (ADR-0024's D35). Exploring now offers each probe's values as **probe options** (CONTEXT.md) and the navigator binds a check to one.

- **What an option is.** After the attempt's reset and before its browser opens, explore reads once each probe a planned `probe_equals` check reads (`probes.read_once`), in the plan's order, each probe once however many checks read it. Every value in the body that is no object or array, under keys the #48 grammar can name (`json_path_steps(f"$.{key}") == (key,)`, so the compiled grammar is the one authority), offers its JSON path, in the body's order (`probes.leaf_paths`). Options are numbered `o1`, `o2`, ... on from each other across probes. Only the paths are kept; the body is dropped once they are taken, and no value is shown, stored or compiled from the read.
- **The block.** Each turn's request lists the options in a `<probes>` block, one line per option, `o1 count $.count`, scanned, escaped and scanned again as every block is (ADR-0024's #53 P20 amendment), so a key holding a bound value shows as its marker and a key that would close a block can't. `assert_check(check_id, ref)` binds a `probe_equals` check to the option its ref names, which must be one of that check's probe's options and whose path must spell no bound value (`redactor.finds`); anything else binds nothing, with fixed words. The binding is `ProbePath(json_path)`, which `compile_script` writes as the assertion's `json_path`; a probe check bound to no path, or any other check bound to one, fails the compile by name.
- **Three caps, each per probe.**
  - *64 KiB of body, cut off while it is read* (`runner_request(..., limit=)`, ADR-0026's #53 P20 amendment), so an app can't make the runner hold more than about that.
  - *Paths of at most 128 characters* (`OFFERED_PATH_CHARS`). Measured on plan-v2's sketch: a 64,886-byte body with one 64,000-character key over 100 values listed 6,401,681 characters in every request; at 128, 100 paths of 126 characters list 13,691. A probe whose body holds a longer path still offers the rest, and its block ends with a fixed line naming no key or value, `count: values under paths over 128 characters aren't offered`, so the model and the turn record see why a value is missing (Codex's delta review DF1).
  - *1 to 100 options.* A probe that can't be read, or whose response offers no path or more than 100, stops the attempt `gave_up` (3) before the browser: `probe count offers no option: <why>`, with `reasons`' fixed text for a read that failed. A block or an event at the gate still decides the exit (6, 13). A probe that answers 404 awaits its options instead, read again before each turn (the #193 amendment below).
  - *No aggregate cap.* The app controls keys, values and counts, which the caps bound per probe; how many probes a plan reads is the spec's, trusted config the model's plan only selects from. A cap across probes would make one probe's size stop another's check and need a rule for which (plan-v2 Q-G, root).
- **Never a stable read.** The capture asks what the response's structure offers, not a value to compare, so a value that keeps changing mustn't stop it. A bound check is evaluated through the #48 stable read, by `assert_check`, again by `finish` (D11), and by the confirmation's replay.
- **Departures from plan v6's wording, each decided.** The option rides the existing `ref` slot, as a part's does, so `assert_check` keeps one argument (the maintainer, Q-A); dispatch is by the check's type, so a ref such as `o1` in a check that reads no probe still reads "'o1' isn't a ref in the current snapshot". Only the paths are kept, not the parsed response (the maintainer, Q-C). Options are `o<n>`, so snapshot refs `(f\d+)?e\d+`, parts `p<g>.<k>` and options differ by their first letter (root).
- **Residuals.** A probe whose resource the explored path creates (a 404 until an action makes it) can't be explored in M1: its capture offers nothing (the maintainer, Q-E; follow-up #193, closed by the #193 amendment below). Replay's and `evaluate`'s stable reads stay bounded in time only, so a bound check's evaluation during explore and replay can still read a large body (plan-v2 Q-F; follow-up "Cap a probe's body in its stable reads"). Baseline checks stay refused by name. A key a JSON path can't name has no option. A probe check's option is chosen by its path's key names alone, with no subject contract. Once an evaluation of the check doesn't pass, it binds no other option (the #213 amendment below), but the option it binds first, or one it moves to while every evaluation passed, can be a decoy key that passes (`{"saved": 0, "drafts": 2}` for "two are saved"), compile, confirm and hide a regression: the system prompt asks for the option whose path names the expectation's subject, and to keep it when it fails. Each `assert_check` call and its outcome stay in the turn records, and the published file names the bound `json_path`.
- **Consequences.** A plan with probe checks adds each probe's listing to every navigator request, at most about 14,000 characters per distinct planned probe; Conduit's count probes add one short line. No dependency, paid resource or tenant surface. Tests: `packages/runner/tests/test_probes.py`, `test_runner_requests.py`, `test_navigator.py`, `test_navigator_probes.py` and `test_explore_probes.py` (real Chromium, scripted model), `packages/core/tests/test_compiler_probes.py`.

## Amendment (2026-10-18): a probe check that didn't pass keeps its option (#213)

The P20 amendment's residual let a `probe_equals` check that failed be bound again to another option until one passed. The model never sees a probe's values, so a pass found that way shows only that some key holds the expected value, and a decoy key compiles into the script's `json_path` and confirms.

- **Decision.** Once an evaluation of a `probe_equals` check doesn't pass, by `assert_check` or by `finish`, the check keeps the path it read for the rest of the attempt (`Attempt._pinned`, by check ID). `assert_check` with another option of its probe is then refused before any read, as a tool error the attempt survives, and the binding stays as it was: `assert_check did not run: a1 didn't pass on o1, so it keeps o1 for the rest of this attempt`. The same option binds again and is read again, and a later pass doesn't lift the pin. The refusal is code, not prompt (the maintainer, 2026-10-18).
- **Edges, each decided.** Every outcome but `pass` pins: `failed`, `check_timed_out` and `not_evaluated` alike. A real key that goes missing or won't hold still is as much a regression as a value that differs, and a look that didn't answer says nothing in favour of another option. The pin is the check's, not its probe's or its expectation's: another check that reads the same probe binds any of its options. A check that never bound, or whose calls were all refused, binds any option of its probe. A `probe_equals_baseline` check is still refused by name before it reads an option (P14), so it has nothing to keep. The pin holds the path, and the refusal names the path's option by the ref the attempt gave it.
- **Options.** (1) Keep the option once an evaluation of its check didn't pass; (2) keep the first option bound, whatever its outcome, which also keeps a chance pass on the wrong key that a move to the right one would expose; (3) keep it only after a value mismatch, which lets a check whose key went missing move to a decoy. *Chosen: 1.*
- **Residuals.** The first option bound, and one moved to while every evaluation passed, are chosen by key names alone, so a decoy that passes still compiles and confirms. A wrong first option that fails is kept, so its check fails where another option might have passed. The pin lived on the attempt; since #56 (ADR-0024's amendment) it is the run's, `Attempt.pinned`, carried by check ID and path to every later attempt, a failed confirmation's non-passing checks included, and named by the option's fresh ref, since each capture numbers its options anew. A pinned path a later probe no longer offers binds no other option. A new run binds afresh.
- **Consequences.** No request text changes: the system prompt, the eleven tools and the blocks stay as P20 left them, and the refusal shows only in the results after a refused call. No dependency, model call, paid resource or tenant surface. Tests: `packages/runner/tests/test_navigator_probes.py` and `test_explore_probes.py` (real Chromium, scripted model).

## Amendment (2026-10-22): `side_effect` from the egress proxy's evidence (#54)

Option 2 says what `false` needs. This says where each condition's evidence comes from, which step a write counts against, and when the flags are final. A wrong `false` is the failure: a continuation or a confirmation would repeat the step.

- **The evidence is the egress proxy's, not the page's events.** The proxy is the browser's only way out (ADR-0026). It tells the open phase's watchers the method of each request it reads that isn't GET, HEAD or OPTIONS as sent, a CONNECT included, before it forwards or refuses it (`EgressProxy.watch`): fetch sends `patch` as written, a write. A CONNECT opens a tunnel (https or a WebSocket) whose requests and messages it can't read, so every window from then on is `tunnelled`. *Options:* (1) Playwright's page `request` and `framesent` events; (2) the proxy. *Chosen: 2.* A probe of Playwright 1.63 (LAB_NOTES, 2026-10-18) found three writes that reach the app and that page events miss, and a WebSocket frame that `framesent` misses.
- **Which step a write counts against.** A write joins the window of the latest action, as the page's own requests do (`Traffic.proxied`), so it counts against that step, and against the step after it too when it lands in the window before that step's own, since finding a step's element (resolution scrolls it into view) runs there and a page's scroll handler can write; and, as a later write, against every step before it: the only point the evidence proves no earlier step can still act is a fresh browser. A navigation isn't one, since a popup or a SharedWorker outlives it. The start URL's load, step 0, is a step like any other.
- **Every window must be heard.** `prepared_session` subscribes each session it makes right after building it, before it yields (`BrowserSession.watch`). A window opened before that isn't `heard`, and a step any of whose windows from its own on wasn't heard has no positive evidence. A new phase starts with no watcher, and a session prepared in it subscribes again.
- **The rule** (`aqa_core.compiler.side_effect_basis`). `false` only when the step ran, every run of it showed positive evidence (the attempt's, and a passing confirmation's), and the model listed it in `finish`'s `changes_nothing`. Otherwise `true`, with one fixed reason per condition it fails, joined by `; ` in this order: `settle: the page was still busy when settling's wait ran out`, `network: a write request`, `network: a write request came later, which it may have caused`, `network: an encrypted or WebSocket connection was open, which the egress proxy can't read`, `model: finish didn't list it in changes_nothing`. A step with a run that showed no evidence, or with none, keeps `no positive evidence that the step changes nothing`. *Options for the network reason:* the write's method and path, or fixed words. *Chosen: fixed words, in every run.* A method token and a path are the page's choice, can carry user data or a token into a committed file, and a heal model may read that file later. The proxy passes only the method, so no URL crosses.
- **The model's agreement.** `finish(steps, satisfies, changes_nothing)`, `satisfies` being ADR-0024's #55 amendment's and unrelated to the flag: the path's steps, and in `changes_nothing` those, and 0 for the start URL's load, that the model says change nothing the app keeps. Left out, it lists none, so every step stays `true`; a number the path doesn't keep lowers nothing. The start's load is safe only when 0 is listed and its run showed positive evidence (the maintainer, on the plan): choosing a start URL says where to load, not that loading it changes nothing.
- **When the flags are final.** `finish` compiles every step `true`: its script is provisional. Explore infers the flags once the attempt's browser has closed and `end_phase` has joined every connection, so no write can still reach the app, and again after a confirmation that passed, whose runs can only raise a flag (ADR-0024's #54 amendment). A write the proxy reads during teardown joins the latest window, so it counts against every kept step and the start.
- **The guarantee's boundary.** The proxy can't see a GET, HEAD or OPTIONS whose handler changes the app, a change kept only in the browser (storage, or a cookie a script sets), a write the page puts off until after its browser has closed (a timer, such as a debounced save after typing), or the app's own time-based work. There, the model's agreement is the only guard. The executor's step 0 stays `false` for `aqa run`'s replays: that must change before any automatic resume or heal retry.
- **Consequences.** The navigator's request changes: INSTRUCTIONS' finish bullet, `finish`'s description and its schema, which strict tools require in full, so a cassette recorded before #54 needs recording again. No dependency, model call, paid resource or tenant surface. Tests: `packages/core/tests/test_compiler_side_effect.py`; `packages/runner/tests/test_navigator_side_effects.py`, `test_explore_side_effects.py` and `test_session_writes.py` in real Chromium; and `test_egress_proxy.py`'s watch tests.

## Amendment (2026-10-25): a link's stable path (#58)

The live explores of read-article and login found nothing to tell one link from its siblings. The AI snapshot gives the global feed's article previews no name. A text check may not locate the header's links by their names, and only their `href` differs. So every click on a preview and every text check on a header link was refused: "no locator of the grammar finds the a element alone".

- **Decision.** An `a` element's `href` is a stable attribute when it is a root-relative path (`/` first, never `//`; an absolute URL, even to the page's own origin, is not one), with no query or fragment, and every segment is a plain identifier (a letter, then letters, digits, `-` or `_`) with no generated part: none of five or more characters mixing letters and digits, none of eight or more hex digits, none of five or more digits. Structure then offers `a[href="/editor"]`, after `name` and `type` and before the classes, and so does a link ancestor as a scope (`aqa_runner.locator_generation._stable_path`). The generated-prefix and state-class rules for classes don't apply to path segments: `css-grid-for-layouts` is a slug's words.
- **What stays out.** A slug with a generated part, such as publish-article's `Benchmarks-we-trust-5d7dc78d`. Conduit's create handler appends `crypto.randomUUID().slice(0, 8)`, which can be all digits or all hex letters, hence the hex and digit rules. A title the run types is words like any seeded title, so a page a run creates is kept out only through its generated suffix: an app whose slugs carry none would have its created pages located by their URLs. Also numeric ids, a query or fragment, another origin and a relative path. The reader already accepts the selector: the hand-written read-article fixture uses one.
- **Consequences.** A link that already had a class or bare-tag structure may now be found by its path first. Tests pinning such targets name the new locator. No request, dependency, model call, paid resource or tenant surface changes. Tests: `packages/runner/tests/test_link_paths.py` (the ten feed previews and the header's links on the pilot's home rendering, each excluded href, and an element that keeps its other locators beside or inside a link whose href can't be a stable path: the page-side read gives such an href as null, never cut to the facts' 1,024-character bound), plus the updated pins in `test_locator_generation.py` and `test_navigator_checks.py`.

## Amendment (2026-10-26): word breaks between rendered boxes (#58)

#58's live explore of publish-article bound the article's tag list for `text_in_target` "testing", and the check failed: the list's innerText was `"testingbenchmarks"`. Conduit's tag pills are `inline-block` `li` elements with no whitespace between them, and innerText joins atomic inline boxes to their neighbours with nothing between, so the whole-word literal never matched. read-article passed only because its article has one tag.

- **Decision.** Rendered text, as `text_in_target` (`BrowserSession.text_of`) and `text_visible` (`visible_text`) read it, is innerText with a word break between two sibling element boxes where an atomic inline box, an element whose computed `display` is `inline-block`, `inline-flex`, `inline-grid` or `inline-table`, sits beside another; a block is a line of its own (`aqa_runner.locators.READ_TEXT`). A box joins a text node or an inline element beside it as it renders, so `un<b style="display:inline-block">believ</b>able` reads `unbelievable` and `$<b ...>5</b>` reads `$5` (review, session 24: the first form broke around every box, which split such words). An element with no atomic box inside reads as its innerText alone, as before. Around one, its own text nodes read as they render, with its `text-transform` applied and a hidden element's left out; a `display: none` child is left out; a `display: contents` child's children read as its parent's; a `br` is a line break. `rendered_text`, which `visible_text` reads the body by, reads HTML elements only, as Playwright's innerText does, and `text_of` refuses any other.
- **What doesn't change.** A count inside an inline span still reads as one word (`Cart(3)`), since the whole-word rule of ADR-0025 decides matches across inline boundaries. Text checks still normalize whitespace, so whether a break is a space or a line doesn't matter. No request, cassette or compiled script changes.
- **Consequences.** Atomic inline boxes are common: a `button` is one by default. So reading the page's body for `text_visible` now takes the walk wherever the page has one, at one style computation per element. Tests: `packages/runner/tests/test_text_reads.py::test_text_reads_break_words_between_rendered_boxes` (Conduit's pill markup, an uppercased pill, a hidden one, and the inline count as the control), `test_text_reads_break_words_only_between_sibling_boxes` (a box inside a word and after a sign, an inline child beside a box, `inline-flex`, `inline-table`, `display: contents`, a line break, a hidden parent and `text-transform` beside a box) and `test_rendered_text_reads_no_element_that_isnt_html`.

## Amendment (2026-10-26): a link that holds no image (#58)

#58's live explore of post-comment bound a1, then spent 32 turns refused on a2, `text_in_target` "reader" on the new comment's author name link: "no locator could be generated for this element". Conduit's comment card holds two `a.comment-author` links with the same path, the author's image and the author's name, and the header's profile link has that path too. A text check may not locate the name link by its name, so only what the links hold told them apart, and the grammar had no structure for that.

- **Decision** (maintainer, session 24, with the scope by the run's typed value below). Structure gives a link that holds no `img` each of its structures again with `:not(:has(img))`, after all of its plain ones: `a[href="/profile/reader"]:not(:has(img))`, `a.comment-author:not(:has(img))`, `a:not(:has(img))`, each alone and then under its nearest custom-element ancestor (`aqa_runner.locator_generation._structural`). Whether the link holds an image is one more fact the page's world gives (`image`), and like every fact it only proposes: each candidate is resolved before it is kept. `:not()` and `:has()` are standard pseudo-classes, which the reader already accepts.
- **What stays out.** A link that holds an image gets no such candidate, since none could find it. No other element gets one.
- **Consequences.** On Conduit's article page, post-comment's name link is found by `a[href="/profile/reader"]:not(:has(img))` alone: the header's link and the card's image link both hold images. A page with two comments by the same author still needs the scope below. The candidates come after every plain structure, so a link that already had a locator keeps it, and no committed script or cassette changes. Tests: `packages/runner/tests/test_link_paths.py::test_a_comment_authors_name_link_is_found_as_the_link_that_holds_no_image` (Conduit's two cards, jake's and reader's, under the header) and `test_every_locator_replay.py::test_a_link_that_holds_no_image_loads_and_replays_by_every_locator` (the loader reads such a locator back, and it resolves alike at the default replay and the confirmation's).

## Amendment (2026-10-26): a scope by the run's own typed value (#58)

The link that holds no image (above) finds post-comment's author name link on Conduit's page as it is. Two comment cards by one author would still be identical in everything a locator may read: tag, classes, paths and the author's name. Only the comment each card holds tells them apart, and a check's own text can't be that, since finding the card by the text a check verifies is circular (REVIEW.md, read-article row 5).

- **Decision** (maintainer, session 24, option (b)). A css locator may carry `holds_value: {step, value}`: the `seq` of an earlier `fill` step of the same script and the value that step types (`aqa_core.compiled.HeldValue`). It finds only the elements whose text holds the value where `aqa_core.text.has_text` would (`aqa_runner.locators.holding`): whole words by Python's `\w`, a letter beyond ASCII included; any run of whitespace for a space; private-use glyphs, soft hyphens and zero-width spaces allowed anywhere; case ignored. It is a JavaScript regex with the u flag, sent through `internal:has-text` as `Locator.filter` sends one, since a Python pattern can't carry that flag. The u flag folds case one character to one, so where a value's own character expands (ß to ss) the regex takes either, and where the page's does, the scope finds fewer elements than `has_text` would, never more (review, session 24, which found the first form's ASCII boundaries let `foo` match inside `éfoo`). The value is the script's own literal, typed by the run, never page text.
  - *Shape.* The maintainer approved `holds_value: <seq>`. The script also carries the value, so resolution reads it from the locator, as it reads every other part of a locator, and needs no access to the steps. The loader holds the two together.
  - *The text it reads* is Playwright's `has_text`: the element's text nodes and its descendants', hidden ones included, not rendered text. A card's identity is what it holds, and a scope never decides a check.
- **Generating** (`aqa_runner.locator_generation._first_held`). Only when no kind's candidate finds an action's or an assertion's element, alone or under a scope, does each kind try its candidates again under each scope holding each value the attempt's completed `fill` steps typed (`Attempt._typed`): the nearest step's first, then the nearest scope, keeping the first that finds the element. So a page that already gave a locator gives the same one, and every candidate is still resolved alone to the element before it is kept. A scope holding a value a `text_in_target` check of the meaning reads is dropped (`Attempt._dropping`, with `TextInTarget.reads`), so is every held scope when such a check is a pattern, and so is one spelling a bound value, so explore never builds what the loader refuses. A negative check's target is never scoped this way, and a value with no word left once normalized is never held.
- **The loader** (`aqa_core.project._held_values`) refuses a held value that names no `fill` step (a `fill_secret` has no literal), isn't exactly that step's value, or isn't filled before every step that uses its target. It also refuses one a `text_in_target` check of its target reads: the value and the check's literal hold one another. Found by its check's own text, a target would be missing, which is drift, wherever that text is missing, which is a failure. A target whose text check is a pattern holds no value at all (review, session 24): whether a pattern reads a value is never tested, since a pattern runs only inside a run's bounded text search, and `^(a+)+$` against a long run of `a` would hang admission and explore alike. No problem quotes the value.
- **Compiling** renumbers a held value's step from the attempt's number to the script's, as it renumbers the steps, and fails by number when `finish` doesn't keep the step it names.
- **Why it stays honest.** Replay types the same value at the same step, so the scope finds the same card on the clean app. If the comment never posts, no card holds the value: the scope is `no scope`, so the check is `binding_unresolved`, and post-comment's row 0 (`text_in_target` on the comment list) still fails as `expectation_violated`. A negative check under such a scope is absent only where the card stands, never because it is missing. The every-locator confirmation applies as to any locator, and a rebinding may replace the locator like any other, while the fill step it names stays.
- **Limit** (review, session 24). A scope holds a value only while the page's text holds it. A held target used after a reload or a navigation, once the typed text is gone from the page, finds no scope: a check of it is `binding_unresolved` and an action on it drifts. So the scope suits what the run typed and the page then shows, such as a posted comment, not what a reload clears, such as an unsent field's value, which is no text at all. `finish` evaluates every bound check on the page the attempt ends on, so a check whose held text is already gone there compiles nothing.
- **Consequences.** The retry runs only where generating found nothing, so no committed script or cassette changes. `TargetUses` takes the values as a callable (`typed`), read at each new target, so its `add` keeps its signature. No dependency, paid resource or tenant surface changes. Tests: `packages/core/tests/test_compiled.py` (the shape), `test_parse_compiled.py` (each refusal, and each way a check reads the value), `test_compiler.py` (the renumbered step, and a step `finish` drops), and `packages/runner/tests/test_held_values.py` (two cards by one author: the posted one found as typed, by case and spacing and by whole words of it; no card, both cards, more than it holds and part of a word give `no scope`; a negative check under the scope, absent only while the card stands; each also with every locator. Generating: the link two cards share, scoped by the first value typed earlier that one card holds, and refused with no value or with every held scope dropped. Through an attempt on a page that posts the comment: the author's name link bound under `div.card` holding the nearest value typed, and `finish` compiling it; and the comment's text, which its check reads, never scoped by it, so the check is refused; a catastrophic pattern check refused at once; the nearest step's value taken before a nearer scope; a test secret and a blank fill never held, with no copy of the secret in any file or the script). `test_parse_compiled.py` also covers another target's check, which may read the value, and a `select` or `fill_secret` use before the fill, which is refused.

## Amendment (2026-10-27): a target resolves only when every locator agrees (#25)

Maintainer decision (2026-10-27): drift unless every locator agrees. This settles the three questions "Locator grammar" left to M2. DATA_MODEL §7 holds the rules.

- A target counts as resolved only when every locator finds the same element, as the #53 P11 amendment already plans for `aqa replay`. Otherwise the step drifts, and heal rebinds it.
- So a match through a fallback alone is never a plain pass, and no side-effect step acts through a fallback.
- Under conduit-benign-001 the submit button now drifts instead of passing through `button[type=submit]`.

## Amendment (2026-10-27): the visual checks (#253)

Maintainer decision (2026-10-27). DATA_MODEL §7 holds the fields.

- **`contrast_min`** is computed from styles, in M2. Its fields are `target` and `min_ratio`.
- **`pixel_diff`** comes after #251. Its fields are `target`, `baseline`, `baseline_sha256`, `max_diff_ratio` and `pixel_threshold`. Its baselines live in the repo, pinned by sha256 (PRD §8 Q4), and heal can never change one.
- **`visible_unoccluded`** stays as M1 built it (ADR-0024's #48 amendment).
- #254 builds both checks.

## Amendment (2026-10-27): a contracted subject that a benign change moves (#229)

Maintainer decision (2026-10-27): inconclusive, counted as a miss.

- Heal never changes a contract. When a benign change moves a contracted subject (conduit-benign-002), heal ends `inconclusive`, and its reason says a reviewed config edit is needed.
- The manifest keeps `drift_consistent`, so the pair counts as a miss in M3's numbers.
- M2 has no build work for it beyond #245's `inconclusive` path.

## Amendment (2026-10-27): the action tools refuse a meaning that names a multi-word label (#234)

Maintainer decision (2026-10-27). This enforces "Meanings" in the navigator's tools; #258 builds it.

- A `click`, `fill` or `select` whose meaning contains the element's accessible name returns a tool error, when that name is more than one word and the spec doesn't quote it.
- No committed cassette re-records. post-comment is re-explored once, about USD 0.15, and the check kept in #234's comment returns to `bench/harness/test_pilot_compiled.py`.

## Amendment (2026-10-28): a heal-written locator spells no claim (#261)

#241's validator refuses an assertion's target rebound to a label or a placeholder, or to a role's name when its text is checked. A heal could still spell the claim in a css attribute value, such as `ul[aria-label="Classic Hoodie M"]` for a check of "Classic Hoodie M". Then any element carrying that text, such as a recommendations card, could make a failing check pass.

- **The rule** (`aqa_core.heal_patch`). A locator the heal wrote on a target an assertion reads, at every level, scopes included, carries no string that meets a `text_in_target` check of the target's meaning as that check would. A literal is held as whole words, ignoring case (`has_text`), and a pattern is found anywhere (`has_pattern`). The strings are a testid, a held value, and every string and name in a css value, escapes decoded and comments dropped (`aqa_core.compiled.css_strings`). Each problem is a fixed reason after its field's JSON pointer, quoting neither the string nor the claim.
- **Choices** (coordinator, 2026-10-28):
  - *Pattern claims.* (1) Run in-process: a reviewed but catastrophic pattern against a heal's string would stall the heal with no deadline, against *Bounded text searches* (ADR-0024) and the #58 amendment. (2) The bounded child process. (3) Refuse every heal-written string on a pattern-checked meaning, as #58 does for held values: that contradicts the ticket and leaves such targets unhealable. **Chosen: 2.** A search that runs out of time, or whose child fails, refuses the locator, since it established neither a match nor its absence.
  - *Whose claims:* every text check on the target's meaning, as `checks_text` and the generator read it, not only those naming the target.
  - *Which strings:* every decoded string and name, which needs only the tokenizer and covers ids, classes and paths, rather than attribute values alone.
  - *Direction:* the string holds the literal. #58's two-way `TextInTarget.reads` would refuse structural names that share a word with the claim, such as `div.cart` against "Cart (3 items)".
- **Core holds the bounded search.** The child's code, its 2 s bound and `SearchTimeoutError` move from `aqa_runner.text_search` to `aqa_core.text`, which adds `any_has_pattern`: one child per pattern and field, every string under one bound. The runner imports them. The heal rules are core's (the #241 amendment, ADR-0023), so core starts a child process now. Only the compiler is pure (the #53 P2 amendment), and one copy of the child keeps one set of isolation rules: fixed code, `-I`, no environment.
- **Not covered:** a claim split across strings (`[aria-label^="Classic"][aria-label$="Hoodie M"]`); part of a claim (`[aria-label*="Hoodie"]`); slugged or encoded forms (`classic-hoodie-m`); case under a case-sensitive pattern (`[aria-label="classic hoodie m" i]`); locators the heal didn't write, which a person reviewed; and the targets of actions alone. Role names, labels and placeholders are refused on these targets already.
- **Known false positives,** which fail safe: a string that holds the literal as words but mirrors no text, such as `button[type=submit]` against a check of "submit". The heal picks another locator, or ends inconclusive.
- **Consequences.** A field that holds a string, on a target with a pattern claim, costs one process start, about 25 ms (ADR-0024's *Bounded text searches*). The loader's held-value rule is unchanged, and it still runs no pattern. No dependency, paid resource or tenant surface changes. Tests: `packages/core/tests/test_heal_patch.py`.

## Amendment (2026-11-14): computing contrast_min from styles (#254)

The #253 amendment gave `contrast_min` its fields, `target` and `min_ratio`, and said it is computed from styles. This one settles how, for strict replay. DATA_MODEL §7, *Contrast*, holds the rules and the ten fixed reasons.

- **Choices** (#254's spec, 2026-11-13):
  - *Where the background comes from.* (1) The paint stack alone: whatever `elementsFromPoint` lists at the text, its colours composited. Positioned siblings, covers and layers that take no pointer events would all have to be composited in paint order from styles, which they don't fully give. (2) A screenshot's pixels at the text: that is `pixel_diff`'s path, behind #251's masking and OCR checks, and it needs an image comparison this slice doesn't add. (3) The text's ancestors, from its parent out to the root element, guarded by a hit test at the text that must find the parent first and only its ancestors after it (R5). **Chosen: 3.** Anything else painted at the point is refused, not guessed at.
  - *The canvas.* Chromium's own canvas colour shows in no style. Probed with Playwright 1.63's headless shell (2026-11-13): under an emulated dark colour scheme, a page that sets no background and declares no colour scheme paints its canvas `rgb(18, 18, 18)`; under light, `<meta name="color-scheme" content="dark">` darkens it while the root's computed `color-scheme` stays `normal`. (1) Assume white: a dark canvas would pass light text as legible or fail dark text that is. (2) Infer it from `color-scheme`: the meta tag shows that the computed value doesn't say. (3) Refuse. **Chosen: 3** (R9). A page that leaves its root and body transparent is refused rather than passed. The maintainer may want white assumed under `color_scheme: light`; that would be a later amendment.
  - *What a refusal is.* (1) `failed`: an expectation violation the page may not have. (2) `not_evaluated`, as `visible_unoccluded`'s frame refusal is: later checks aren't evaluated, the run is `errored`, and `aqa replay` exits 3. **Chosen: 2**, for consistency, even though a refusal stops checks that could still run. A refusal wins over any ratio, so no partial reading is ever reported.
  - *Which text decides.* Every counted text node in the target is read, and the lowest ratio decides, so a child with its own colour can't hide behind the target's. The background walk stops at the first opaque colour, or at one it can't read (R8), since that colour's opacity is unknown.
  - *Where the arithmetic is.* The page script only reads computed styles and the hit test. Parsing, compositing, luminance and the ratio are Python (`aqa_runner.contrast`), so WCAG's arithmetic gets exact unit tests with no browser. The page can still lie through `getComputedStyle`, as it can through the hit test ("resolving a target per use").
- **Not covered,** computed without it or not read:
  - layers that take no pointer events, which the hit test doesn't list;
  - a cover or backdrop that reaches only part of the text, away from the point the hit test reads;
  - `text-shadow` and `-webkit-text-stroke`, which are ignored: they mostly add legibility, so ignoring them leans to a false failure, not a false pass;
  - `::first-letter` and `::first-line` colours;
  - text in SVG, in form-control values or placeholders, in generated content, or in a descendant's shadow root, none of which counts; and text under a `display: contents` parent, which R5 refuses;
  - an ancestor background that doesn't reach the text, such as one on a `display: contents` element or one clipped away;
  - native control appearance, read as its computed background colour;
  - large-text thresholds: `min_ratio` is the author's.
- **This slice builds `contrast_min` only.** Explore still lists an expectation that needs it as unsupported: planning it changes the plan's request, which every recorded plan cassette hashes, so it waits for a pre-approved re-record. `pixel_diff` waits for #251. Each has a follow-up, and #254 stays open.
- **Consequences.** One page evaluation per check, bounded as `visible_unoccluded`'s is, and no model call, so strict replay still builds no model client. No dependency, paid resource or tenant surface changes. Heal treats the check as every check that reads a target: it may rebind the target's locators, by no label or placeholder, and never changes `min_ratio`. Tests: `packages/core/tests/test_compiled.py`, `test_load_compiled.py` and `test_heal_patch.py`; `packages/runner/tests/test_contrast_ratio.py` (the arithmetic and the order of the cases), `test_contrast.py` (each computed layout and each case, in Chromium), `test_executor_checks.py`, `test_reasons.py`, `test_replay_assertion_repairs.py`, `test_heal_bind.py`, `test_replay_result.py` and `test_replay_result_heals.py`; and `packages/cli/tests/test_replay_contrast_pages.py` on `tests/fixtures/pages/contrast/`.

## Amendment (2026-11-16): a cap on contrast_min's page-script answer (#326)

The #254 amendment's page script, `READ_STYLES`, answers with one entry per counted text node, and each entry holds a layer for the node's parent and for every ancestor up to the root element. Nothing bounded either count, or what each entry holds. DATA_MODEL §7, *Contrast*, holds the rule: the runner checks the answer's size, then its shape. On #326's escalation, the maintainer accepted this amendment and its measured numbers, with the caps it adds beyond #326's spec: 7 keys on a node, 2 on a layer, and 128 characters in a colour. The maintainer also accepted that an honest target over a cap ends `not_evaluated` with R10, where it was read before.

- **The problem.** `lowest_ratio` checks the answer's shape with pydantic, then works through every node's layers. Both are synchronous, so the `asyncio.timeout` that bounds the read (`resolve_seconds` plus the executor's 1 s margin) can't cut them short: the event loop is held until they end, and the deadline is seen only afterwards. The page decides the answer's size: it can override a built-in the script calls, such as `Array.prototype.push`, or nest its text as deep as it likes. #309's security review held the event loop for 10.55 s with an answer of 100,000 nodes of 31 layers each. A page can also send a node or a layer once and fill many slots with it. Playwright's serializer sends an object it already sent as a reference, and the Python client hands back the same dict for each, which the shape check and the arithmetic then read once per slot. #326's security review held the event loop past the read's bound that way, inside the node and layer caps, with one layer that had spare keys.
- **Choices** (#326's spec, 2026-11-16, and its security review). *Where the limit sits:*
  1. In the page script alone. It runs in the page's world, so the page can undo any limit there.
  2. In the runner, before the shape check: one pass that reads lengths alone, over at most 1,000 nodes and their 64 layers each, and trusts no part of the shape. The page script also stops its walk once it holds 1,001 counted nodes, as a courtesy to honest pages: a large target's answer then stays small, and so does Playwright's deserialization of it, which is synchronous too.
  3. The shape check and the arithmetic in a thread or a process with a timeout. A thread holds the GIL while it runs, as ADR-0024's *Bounded text searches* measured for `re`, so the event loop stalls anyway, and a thread can't be stopped. A process costs a start per check, about 25 ms (the same section), and the answer must be copied to it.
  4. pydantic's `max_length` on the two lists, so the shape itself holds the caps. How much of an over-long list pydantic-core validates before it refuses one is its choice, not ours, and an upgrade can move it.

  **Chosen: 2.** The runner's check is the control; the script's stop is not one.

  *What the caps cover:*
  1. The slots alone, nodes and layers, as #326's spec had it. It left key counts and string lengths out, as costing in proportion to what the page sent. A dict repeated by reference breaks that: it is sent once and checked in every slot, with each key it holds and its colour.
  2. The slots, and no shared references. An honest answer shares layers too: `READ_STYLES` reads each element's styles once (`styled`), and every node under that element reuses its layer.
  3. The slots, and in each slot no more keys than its shape names (7 for a node, 2 for a layer) and no colour over a cap.

  **Chosen: 3**, which the maintainer accepted on the escalation. Only the colours are parsed, so they are the only strings capped. A string where the shape wants a number or a boolean is refused by its type without being read, and a key the shape doesn't name is refused without its value being read.
- **The values.** At most 1,000 counted text nodes in an answer (`MAX_NODES`), at most 64 layers on a node (`MAX_LAYERS`), so a parent at most 64 elements deep, counting itself, `<body>` and `<html>`, and at most 128 characters in a text or background colour (`MAX_COLOUR_CHARS`). None is configurable.
  - A target is one element, such as a notice or a button.
  - 64 is twice the tree depth of 32 that Lighthouse 5's DOM-size audit called the sweet spot (`MAX_DOM_TREE_DEPTH` in `lighthouse-core/audits/dobetterweb/dom-size.js` at v5.0.0; later versions report the depth with no threshold).
  - The colour cap was probed with Playwright 1.63's headless shell (2026-11-16), through `getComputedStyle` of `rgb()`, `hsl()`, `hwb()`, `lab()`, `lch()`, `oklab()`, `oklch()`, `color()`, `color-mix()` and relative colours with long components. The longest serialization was 57 characters (`color(prophoto-rgb -0.123457 1.22346 0.323457 / 0.423457)`), and the longest `rgba()` was 26, so 128 is more than twice the longest.
  - An honest target over any cap now ends `not_evaluated` with R10 where it was read before: a false refusal, never a false pass (the maintainer's call on the escalation).
- **The measurement.** The worst answers the caps admit are 1,000 nodes of 64 layers each, in two forms:
  1. Every colour at the cap. The text is black at alpha 0.5, over 63 `rgba(0, 0, 0, 0)` layers and a last `rgb(255, 255, 255)`, and each colour but the white is padded with zeros to 128 characters. The shape check, the background walk, parsing and compositing all reach every layer, each at the longest colour.
  2. Every value of the wrong type or under the wrong key. Each node's six values besides `layers` have the wrong type, and each of its 64 layers is one dict with two keys the shape doesn't name, so the shape check records 262 errors per node.

  Measured with Python 3.14.10 and pydantic 2.13.5 (pydantic-core 2.46.5) on an Apple M4 Pro, arm64 macOS 27.2, at `27ed4bf5`, the commit #326's branch starts from: the caps are checked before everything this times and change none of it. In three runs of each command below, the best of three `lowest_ratio` calls took 0.171 s, 0.184 s and 0.175 s for the first and 0.065 s, 0.066 s and 0.058 s for the second. Both are inside the 0.25 s #326's spec set as the bar. The third command is the plain answer this amendment first measured, with short colours: 0.132 s, 0.134 s and 0.133 s.

  ```bash
  uv run python -c 'import timeit; from aqa_runner.contrast import lowest_ratio; clear = "rgba(0, 0, 0, 0." + "0" * 111 + ")"; text = "rgba(0, 0, 0, 0.5" + "0" * 110 + ")"; layers = [{"colour": clear, "image": False}] * 63 + [{"colour": "rgb(255, 255, 255)", "image": False}]; node = {"slotted": False, "x": 10.5, "y": 17.0, "hit": True, "colour": text, "effects": False, "layers": layers}; answer = {"shadow": False, "width": 1280.0, "height": 720.0, "nodes": [dict(node, layers=list(layers)) for _ in range(1000)]}; print(len(clear), len(text), lowest_ratio(answer), min(timeit.repeat(lambda: lowest_ratio(answer), number=1, repeat=3)))'
  uv run python -c 'import timeit; from aqa_runner.contrast import ContrastRefusedError, lowest_ratio; node = {"slotted": 0, "x": "", "y": "", "hit": 0, "colour": 0, "effects": 0, "layers": [{"a": 0, "b": 0}] * 64}; answer = {"shadow": False, "width": 1280.0, "height": 720.0, "nodes": [node] * 1000}; print(min(timeit.repeat("try: lowest_ratio(answer)\nexcept ContrastRefusedError as refused: print(refused.case)", globals=globals(), number=1, repeat=3)))'
  uv run python -c 'import timeit; from aqa_runner.contrast import lowest_ratio; layers = [{"colour": "rgba(0, 0, 0, 0)", "image": False}] * 63 + [{"colour": "rgb(255, 255, 255)", "image": False}]; node = {"slotted": False, "x": 10.5, "y": 17.0, "hit": True, "colour": "rgba(0, 0, 0, 0.5)", "effects": False, "layers": layers}; answer = {"shadow": False, "width": 1280.0, "height": 720.0, "nodes": [dict(node, layers=list(layers)) for _ in range(1000)]}; print(lowest_ratio(answer), min(timeit.repeat(lambda: lowest_ratio(answer), number=1, repeat=3)))'
  ```
- **R10, not a new reason.** For an answer over a cap the runner reads none of the target's styles, so R10's words, `contrast_min could not read its target's styles`, are true of an honest large target too. An R11 would change the ten fixed reasons and everything that lists them, for a case R10 already states truly. R10 now comes right after R1: the caps need nothing from what the answer means, and a refusal wins over any ratio, so no partial reading is reported.
- **Not covered.** What remains grows only with what the page sent. That is Playwright's own transfer and deserialization of the answer, which no cap here bounds and in which a reference is one small entry. Nor do the caps bound the time the page takes to produce the answer, beyond the read's bound.
- **Consequences.** No dependency, configuration, paid resource or tenant surface changes. Tests:
  - `packages/runner/tests/test_contrast_ratio.py`: answers at and over each cap, the issue's 100,000 nodes of 31 layers, and dicts shared by reference with spare keys or a long colour, each refused within 1 s.
  - `test_contrast.py`: targets at and over the node and layer caps, in Chromium, and the walk's stop at 1,001 nodes.
  - `test_executor_checks.py`: pages that override `Array.prototype.push` or `map` to inflate the answer past a cap, or to repeat one layer with spare keys or a long colour in every slot, each refused within the check's bound.

## Amendment (2026-11-16): pixel_diff against a committed baseline (#324)

The #253 amendment gave `pixel_diff` its fields, `target`, `baseline`, `baseline_sha256`, `max_diff_ratio` and `pixel_threshold`, and said its baselines live in the repo, pinned by sha256, where heal can never change one. This one settles how strict replay compares it, now that #251's masked, OCR-checked capture has landed. It supersedes the reading amendment's refusal of `pixel_diff` by name ("Only the checks with fields are in schema version 1"): the check is in schema version 1, which stays 1. DATA_MODEL §7, *Pixel diff*, holds the rules and the eleven fixed reasons.

- **Choices** (#324's spec, 2026-11-16):
  1. *Where baselines live.* (1) Beside the spec file. (2) A top-level `baselines/`. (3) Beside the compiled scripts. **Chosen: 3**, `<spec root>/.compiled/baselines/`, with `baseline` a path relative to it: a baseline pins a compiled check, so it is reviewed in the same diff, and nothing lists `.compiled/`, so a directory there breaks no reader. The path is plain names joined by `/`, none starting with `.`, the last ending in `.png`, so it can't be absolute, climb out or name a hidden file; the loader refuses a link at `baselines/`, on the way or at the file, and replay reads it through no link and only as a regular file, by the walk `aqa report` already used, moved to `aqa_core.unlinked` for the three to share. The maintainer may prefer another place.
  2. *How a baseline is captured.* (1) A command or flag that writes baselines into the repo. (2) A "missing, so save it there" behaviour. (3) A person copies the crop a failed or refused check leaves in the run record, then pastes its sha256. **Chosen: 3**: it is the smallest path through replay's own capture, it keeps every write to the repo a person's edit, and it can't become an automatic update. The maintainer may want an `aqa` capture command later.
  3. *When the crop is saved.* Only when the check fails or is refused with P7 to P11, only under `RunSetup.screenshots`, which only `strict_replay` sets, and never cited in `replay.json`: ADR-0033 keeps an image only where something didn't complete, and `replay.json` stays as it is. The `aqa replay` line already prints the record's path for a run that doesn't pass. ADR-0033's #324 amendment records it as the fifth path that saves an image.
  4. *The crop isn't OCR-checked again.* It holds only pixels of a `Screenshot` that passed the capture's checks, so it shows less than the full screenshot evidence already saves under the same policy.
  5. *Where the box comes from.* (1) A page script's `getBoundingClientRect`, which the page can override. (2) Playwright's `ElementHandle.bounding_box()`, which Playwright 1.63 reads from DevTools' box model (`DOM.getBoxModel`). **Chosen: 2**: no page script reads it. Crops are in CSS pixels, since both capture paths give CSS-pixel images at any `device_scale_factor`.
  6. *Rounding, partial targets and a moving one.* The rectangle rounds as Playwright's `enclosingIntRect` does, with its 1/1000 px tolerance: a known rule that absorbs float noise in layout values. A target only partly in the viewport is refused (P3), not compared in part, since a partial crop would compare different areas as the scroll changes, and nothing is scrolled. The box is read again after the capture, and another rectangle is refused (P5): a target that animates would otherwise read as a false `expectation_violated`, where #324 prefers a refusal to a guess. This adds one refusal beyond the issue's list.
  7. *The comparison and the field ranges.* (1) A perceptual metric (YIQ, pixelmatch-style anti-aliasing detection). (2) A pixel differs when the largest of its four channel differences exceeds `pixel_threshold`, and the share of differing pixels is compared with `max_diff_ratio` as exact fractions. **Chosen: 2**: integer arithmetic, tested exactly, with no colour-science choice to defend. `max_diff_ratio` stays below 1 and `pixel_threshold` at most 254, because the edge values make a check that can never fail, a weaker proxy than the expectation (AGENTS.md §6). The maintainer may want a perceptual metric.
  8. *The page before the baseline.* P1 to P6 are about the page and come first, P7 to P11 about the baseline after, so the crop exists before any baseline refusal and the capture path works on a check's first run. A refusal stops the checks after it, as `contrast_min`'s do, so a script with N missing baselines takes N runs to capture them all.
  9. *Decoding.* (1) A PNG decoder in the standard library's terms, `zlib` and `struct`. (2) Pillow. **Chosen: 2**, declared in the runner at 13.0.0: a decode in Python holds the GIL beside the egress proxy's event loop for a time that grows with the viewport, which may be up to 10,000 px a side, while Pillow decodes in C. It is already locked and installed through RapidOCR, which already decodes every OCR-checked screenshot with it, so declaring it adds no bytes and no new parser. The baseline's size is read from its own PNG header before Pillow decodes any pixel, so a baseline that claims a huge size is refused (P11) undecoded, and Pillow opens it as a PNG only.
- **Maintainer decisions** (2026-11-16, on PR #331):
  - Choice 9, Pillow 13.0.0 as a declared runner dependency: accepted.
  - Choices 6 and 7, accepted as built: the comparison metric (a pixel's largest RGBA channel difference over `pixel_threshold`, and the share of differing pixels at most `max_diff_ratio`, compared as exact fractions), the narrowed ranges (`max_diff_ratio` < 1, `pixel_threshold` ≤ 254) and P5.
  - Making a baseline gets one more step: before committing a crop as a baseline, the person looks at it for anything sensitive (DATA_MODEL §7, *Pixel diff*; ADR-0033's #324 amendment).
- **Not covered:**
  - perceptual or anti-aliasing-aware comparison, masks or ignore areas inside a crop, and per-platform baselines: a baseline holds for the script's `browser` settings and the platform that rendered it;
  - a target in a child frame (P1), partly outside the viewport (P3) or that needs scrolling to show;
  - a baseline taken live for a run that fills a secret: ADR-0034's render isn't the live page, so it won't match, and is captured with a run of the same script;
  - showing images or diffs in the run viewer, citing the crop in `replay.json`, or saving a diff image;
  - explore planning the check: an expectation that needs it stays `unsupported` with `needs: pixel_diff`, so re-exploring a spec loses a hand-written check, as it loses a hand-written `model_verify` (ADR-0024's #256 amendment). #254 stays open for it.
- **Consequences.** One box read before the capture and one after, each bounded as `visible_unoccluded`'s look is, one masked capture within its own bounds, one baseline read and an in-memory comparison: no model call, so strict replay still builds no model client, and no paid resource or tenant surface changes. Pillow 13.0.0 is declared at no added bytes (TECH_STACK §1). The arithmetic is in `aqa_runner.pixel_diff` and the refusal is `PixelDiffRefusedError`, presented by `aqa_runner.reasons` as fixed text. Heal treats the check as every check that reads a target: it may rebind the target's locators, by no label or placeholder, its drift goes to a repair, and the `/assertions` rule refuses a change to `baseline`, `baseline_sha256`, `max_diff_ratio` or `pixel_threshold`. Tests: `packages/core/tests/test_compiled.py`, `test_load_compiled.py` and `test_heal_patch.py`; `packages/runner/tests/test_pixel_diff_compare.py` (the arithmetic, with no browser), `test_pixel_diff.py` (each outcome and refusal through the evaluator, the crop file, and the masked render's crop in a run that fills the red test secret, in Chromium), `test_reasons.py`, `test_executor_runs.py`, `test_replay_assertion_repairs.py`, `test_replay_result.py` and `test_replay_result_heals.py`; and `packages/cli/tests/test_replay_pixel_diff_pages.py` on `tests/fixtures/pages/pixel_diff/`, which follows the documented way of making a baseline.

## Amendment (2026-12-11): probe options for a resource the explored path creates (#193)

The P20 amendment left a residual: a probe whose resource the explored path creates answers 404 until an action makes it, so its capture offered nothing and the attempt stopped `gave_up` (3) before the browser. Such a probe now defers its options: the attempt goes on, and the probe is read again under the capture's rules until it offers. ADR-0024's #53 P20 amendment points here for the phase.

- **Options.** (1) Read the probe again before each turn's request, once `_spent` lets the turn go, until it offers. (2) Read it again only after a step the navigator dispatched, the issue's "after the step that should create it". (3) Let `finish` read the probe and bind it. (4) A tool that reads a probe. *Chosen: 1* (#193's spec, 2026-12-11). `finish` compiles only when every planned check is bound, and the system prompt never asks for it while one isn't, so option 3 needs a prompt change; option 4 changes the tool list and gives the model a lever on the runner's own traffic. Either changes every navigator request, so every navigator cassette would be re-recorded (TESTING §4). Option 1 is simpler code than option 2 for the same bound, and it also sees a resource the page creates on its own timer.
- **Only 404 defers.** `probes.read_once` reports a 404 as `ProbeNotFoundError`, a `ProbeError` with the same message as before, so every existing handler, reason text and test still holds, and a caller tells a 404 apart by its type. A 404 is the status that says "not made yet". Every other status, 401, 403, 410, 5xx or 204 among them, points to a broken or guarded endpoint, and stopping before the browser saves the run's spend. The other capture stops are unchanged: a refused read, an unreachable origin, a 200 whose body can't be read and a 200 that offers no path or more than 100 still end the attempt before the browser, with the same texts and exits (3, 6, 13).
- **Later reads keep the capture's rules.** The capture and each later read are one function, `explore._offering`, through `explore._leaves`: one `probes.read_once` through the run's egress gate within `resolve_seconds`, the body cut off at 64 KiB, paths of at most 128 characters, 1 to 100 options, only the paths kept, never a stable read. A probe that answered 404 *awaits* its options (`Offered.awaiting`, in plan order). Before each turn's request it is read once (`explore_turns._reread`), unless the run was interrupted or the attempt has ended. A probe that has offered is never read for options again in the attempt. Its options join `Attempt.offered`, numbered on from those already offered, which keep their refs, with its cut line when it held more, so `assert_check` binds them unchanged, and the #213 and #56 pins name a pinned path by its late ref once its probe offers. A 404 keeps it awaiting. Any other failure of a later read ends the turns `gave_up` with the capture's own words, `probe count offers no option: <why>`, and a refusal or an unreachable origin still decides the exit at the gate (6, 13).
- **The bound.** In one attempt each awaiting probe is read at most `actions_per_attempt + 1` times: once at the capture and at most once before each turn. Every read falls inside the phase's minutes budget, as the turns do.
- **The words.** While a probe awaits, the `<probes>` block lists one fixed line for it, in plan order, after the option and cut lines, naming only the probe and the status: `count: offers no option yet, since it answered 404; it is read again before each turn`. It is scanned and escaped as every line is, and the block is left out only when nothing is offered and nothing awaits. When an attempt's turns end with a probe still awaiting, and not in a `restart`, the run stops for each such probe after the turns' own stops: `probe count offers no option: it answered 404 on each of its 3 reads`, the attempt's read count. The run then ends `gave_up` (3) unless a more decisive outcome holds, and `aN: never bound` is still listed.
- **Recorded requests don't change.** The system prompt, the tool schemas and descriptions, the plan request and the block for an attempt that awaits no probe are as before. No committed cassette's user message holds a `<probes>` block, so no cassette is re-recorded and nothing is spent. A plan whose probes all answer 200 at the capture sends the same requests and reads each probe as often as before.
- **Residuals.** While a probe awaits, each turn waits for its read, up to `resolve_seconds` per awaiting probe. A resource that a step makes and another takes away before the next turn is never seen. A 404 that means a wrong endpoint, not a resource still to be made, is read until the turns end, and the never-offered stop names it then, not before the browser. A probe's options are listed from the turn after the step that made its resource. A later read that fails leaves the probes after it unread in that turn.
- **Consequences.** No dependency, model call, paid resource or tenant surface. Tests: `packages/runner/tests/test_probes.py` (the 404 told apart), `test_navigator.py` (the awaiting line), and `test_explore_probes.py` (real Chromium, scripted model: a probe the path creates explored, compiled, confirmed and published; no probe value or bound value in a request, the record or the published script; late options numbered on from another probe's, whose refs stay; a probe that never offers ending `gave_up` after its `actions_per_attempt + 1` reads; a `restart` while a probe awaits starting a new attempt, with no never-offered stop; a later read that fails, or is refused at the gate, ending the turns as the capture would), on the fixture app's `created` probes, which answer 404 until a given write arrives after the last reset.

## Amendment (2026-12-23): `made_on`, and explore as a writer of baselines (#369)

The #324 amendment left a `pixel_diff` for a person to write, and its baseline for a person to copy. Explore now compiles a planned one, takes its first baseline in the confirmation and publishes it with the script. ADR-0024's #369 amendment has the options, the order of publishing, the gates and the measurements; this one is what changes in the compiled format and in #324's choices.

- **`PixelDiff` gains one optional field,** `made_on: { os, browser }`, both non-empty strings. `os` is `platform.system()`, `platform.release()` and `platform.machine()`, joined by spaces, and never a host name; `browser` is `chromium ` and the version of the browser the confirmation launched. It is what decision D10 (ADR-0024's 2026-12-10 amendment) asks each baseline to record, and it explains a later mismatch. Replay ignores it: a baseline made elsewhere is compared like any other, and fails or passes on its pixels. *The factory's choice; the maintainer hasn't reviewed it:* D10 asks for a record only, so nothing warns or refuses on a difference.
- **The schema version stays 1.** The field is optional and scripts are published without null fields, so every committed script loads and is written back as before, a hand-written `pixel_diff` without it included. A heal patch that touches `/assertions/<n>/made_on` is refused, as one that touches the baseline, its pin or a tolerance is (`packages/core/tests/test_heal_patch.py`).
- **It supersedes in part #324's choice 2,** "a person copies the crop a failed or refused check leaves in the run record, then pastes its sha256", whose reason was that every write to the repository stays a person's edit. A person can still do that. But the format requires a baseline, so a script explore publishes would name a file that doesn't exist unless explore wrote it. What the choice protected stays: a baseline is never updated automatically, since a run never overwrites or deletes one, and `aqa replay`, `aqa run` and heal write none. A person's review moves from making the image to looking at it before committing it, which explore's warning asks for.
- **It supersedes two lines of #324's *Not covered*:** explore plans the check since #327 and compiles it since this amendment, and re-exploring a spec replaces a hand-written check with what the new plan holds.
- **Where a baseline goes** is #324's choice 1, unchanged. Explore's files are `<spec id>/<check id>-<first 12 hex digits of the image's sha256>.png` below `.compiled/baselines/`, so a spec whose ID can't be a folder name there can't have a planned `pixel_diff`: it is a spec error (5) before the browser opens.
- **Consequences.** No dependency, model call, paid resource or tenant surface.

## Amendment (2026-12-23): a click on a hidden radio or checkbox goes through its own label (#409)

This changes two sentences of the 2026-10-02 amendment, "resolving a target per use", which stay as written there: "A native control hidden under its own label, as some styled checkboxes are, fails the hit test: drift, never a wrong action", and "The rule is the same for every targeted step, `fill` and `select` included". A `click` on a radio or checkbox that is hidden under its own label is now made on that label, when the label takes the click. Every other step, and a click a heal inserts, keeps the old rule. DATA_MODEL §7, *Resolution per use*, holds the conditions.

The choices below are #409's spec writer's and the orchestrator's, accepted by the factory's orchestrator on 2026-12-23, and choice 13's rules on the script's other steps and choice 14 on 2026-12-24; **the maintainer is told of them and hasn't reviewed them.**

- **What failed.** Many design systems clip the native control and style its label. Measured through a real session (Playwright 1.63.0, Chromium 153.0.8010.12, macOS), such a control could not be picked: explore generated no locator for it, every locator of a replay missed `not actionable`, and Playwright's own click on it timed out, since "`<label>` intercepts pointer events". A click on the label picks it. A visible Radix `button[role=radio]` took a click already and still does, but the same button clipped under a label card failed as a native input does. A transparent input laid over its label worked before too, so the fixture page clips its controls.
- **Choices.**
  1. *Which controls.* (1) `<input type="radio">` and `<input type="checkbox">` alone. (2) Those, and a `<button>` whose explicit role is `radio` or `checkbox`. (3) Any control with a label. **Chosen: 2.** The spec had chosen 1, and the orchestrator changed it: the issue names Radix-style pickers, they fail for the same reason, and a button has `labels` of its own. An input's `type` decides, not its role, so a checkbox with `role="switch"` counts, and a `<button role="switch">` doesn't.
  2. *What proves the click.* (1) The control's checked state. (2) A `click` event sent to the control. **Chosen: 2.** The state would also fail a step when the app drops the choice or sets it late, which would turn a real bug into an error. The spec's own checks must find that.
  3. *A click that didn't reach the control.* (1) Complete the step. (2) Fail it, with its intent unresolved. **Chosen: 2.** Completing it would let a run go on with the wrong choice and blame the app. The cost: a page whose label cancels its own activation and sets the choice in script fails the step, where it drifted before. Both end `inconclusive`. Nothing falls back to a second click, a click on the control, `force`, a scripted `click()` or a key press.
  4. *A control that is drawn and covered by something else, with its label clear.* (1) Click the label. (2) Refuse it. **Chosen: 2.** The rule is for a control that is hidden, or that its own label covers. A cover is drift, as it is for any other control.
  5. *A link inside the label.* (1) Refuse any label that holds one. (2) Judge the point. **Chosen: 2.** "I agree to the Terms", with a link, is a common checkbox label, and only the point clicked matters.
  6. *Two labels, one of them hidden.* (1) Count the visible ones. (2) Refuse. **Chosen: 2.** Picking one of two would be a guess.
  7. *A transparent label.* (1) Accept it, as `is_visible` does. (2) Refuse it. **Chosen: 2.** A person sees nothing there.
  8. *What the target resolves to.* (1) The label. (2) The control. **Chosen: 2.** The every-locator agreement, the role gate, the side-effect anchor and subject contracts all judge the control.
  9. *How resolution knows it is a click.* (1) One rule for every action. (2) A use of its own, `"click"`, beside `"action"`. **Chosen: 2.** Under 1, a `fill` whose locator now finds a hidden checkbox would go from drift to a failed step with an unresolved intent.
  10. *The click a heal inserts to uncover a target.* (1) The same rule as any click step. (2) Only an element that takes the click itself, as on `main`. **Chosen: 2.** The factory's orchestrator decided it on 2026-12-23, under the maintainer's 2026-12-22 delegation. This branch built 1 first. An inserted click could then press a committed `side_effect: true` step's label, so the step's effect happened twice (#440). Comparing what the two clicks press closed that shape, and review then found five more ordinary ones, such as a card around the label, and a rare one. Under 2, an inserted click lands only on an element that `main` could pick already, whatever the page looks like. That holds wherever the click gets its element: when the healer picks it, when its step drifts and is rebound, and when replay finds and clicks it (`locators.use_of`). Once a person accepts the heal, the click is a committed one, and it follows the rule for those. The cost: a heal can't pick a hidden checkbox to uncover something. It can still pick that checkbox's visible label.
  11. *What the record says.* (1) A field saying the label took the click. (2) Nothing. **Chosen: 2.** The rule is fixed, so the target and the page decide it, and a field would be one more format to document.
  12. *A control with no box.* (1) Refuse it. (2) Accept it in replay. **Chosen: 2.** Explore can't pick it without a ref (below), but a script that names it replays.
  13. *A click step that a heal rebinds to a control hidden under its label.* (1) The role gate alone, as for a replay-safe step on a shown control. (2) That, and the anchor a `side_effect` step needs: one of the step's own committed locators, alone, still finds the control. (3) Both, and no other step of the committed script may press the control: no other click finds it, and no key the script presses may click it. **Chosen: 3.** The factory's orchestrator decided the anchor on 2026-12-23, under the same delegation, and the rules on the other steps on 2026-12-24, after two security reviews. `main` refuses every rebind to a hidden control, for a plain step and a `side_effect` step alike, because it can't click one.
     - *Under 1*, a step rebound to a hidden checkbox that a later committed `side_effect: true` step presses through its label pressed it first. Nothing holds a rebound step's writes, so the app got the `POST` twice.
     - *Under 2*, that still happened when one of the drifted step's own locators found the other step's checkbox alone. The generator writes such a locator itself: for a page's only native checkbox it adds a bare `input[type=checkbox]`, which later finds whichever checkbox is the only one left.
     - *The script's other clicks.* The rebind is refused when any one locator of another committed click finds, alone, the control or a label of it, an element that holds one of them, or an element in one, read through slots and shadow hosts (`binding.may_press`). Each locator counts, not the target they make: the other step may have drifted in the same change, and a heal could then take it to that control by the one locator that still finds it. A locator is judged as for an assertion, as in the target check below, so an element that is hidden or covered for now counts, and the look scrolls to nothing.
     - *The keys the script presses.* A `press` step names no element, and nothing says now what will have the focus when it runs. So the rebind is refused when the committed script presses any key that may click the control (`keys.may_click`). Every key may, but for a short list: `Tab`, `Shift+Tab`, `Escape`, `Backspace`, `Delete`, `Home`, `End`, `PageUp`, `PageDown`, `Control+a` and `Meta+a` (`ControlOrMeta+a` is one of the two), and one printable character other than a space, alone or with Shift. `Enter` counts only when the control is a `<button>`: it clicks no native radio or checkbox, and scripts press it to submit a form. Any other spelling counts, a wrong one and `NumpadEnter` included. Each of the 211 names Playwright 1.63.0's layout takes was pressed on a focused checkbox, radio and button, alone and under six sets of modifiers (Chromium 153.0.8010.12, macOS). Only the space, the Enters and the arrows clicked one, the number pad's 2, 4, 6 and 8 among the arrows, and nothing on the list did. An access key didn't fire there, so an `Alt` combination counts for a page's own shortcut.
     - *Where.* The other step may come before the drifted one or after it. The healer's early check and the gate both ask for the anchor and for these two rules (`repairs._unvouched`). The two are only for a rebound click that would go through a label, so a replay with no rebind asks nothing more of the page. An inserted click never goes through a label, so it isn't asked.
     - *What it costs.* A step can't be healed onto a hidden option that none of its own locators finds, that another click of the script finds too, or that a key the script presses may click, wherever that key goes. A click that shares the drifted step's target is another click, so an option hidden under its label that the script clicks twice isn't healed at all. Another click on something that holds every option, such as the whole form, stops the heal too, and so does one on something around the control alone, such as a box that holds only the checkbox. The run ends `inconclusive`, as on `main`.
     - *What it leaves, which `main` refuses.* Each of these still sent the app the `POST` twice, and a run through each ended `drift_consistent`, so the outcome doesn't warn the reviewer.
       - The page changes between the look and the other step, so that a locator that found nothing alone, or several elements, then finds the control. A step of the script itself can change it, such as a "Continue" that removes a second matching label.
       - The page's own script presses the control for another element, such as a button outside its label or a "select all" checkbox, or for a key on the list above, such as a one-letter shortcut. No rule here can see that.
     - *With no heal at all*, a step whose every committed locator finds another step's hidden control alone now presses it through its label, where `main` drifts. That follows from this amendment's change, not from the rule for a heal. It was measured with a target whose one locator is `input[type=checkbox]`: the generator also writes a labelled control's role, name and label, and a replay needs them all to agree.
  14. *A control that the page hides once the gate has looked at it.* (1) Click it through its label, as any committed click. (2) When the gate saw no label, click only the control itself. **Chosen: 2**, by the factory's orchestrator on 2026-12-24. Under 1, a rebound click that was asked for none of choice 13's rules could still go through a label, and the app got the `POST` twice. Under 2, the click waits for the control and then fails its step, as on `main`. A step no heal rebound isn't gated, and keeps the rule as it is.
- **One question, asked twice.** `binding.label_for_click` answers with the label or nothing, in one read by the binding engine, in Playwright's utility world. Resolution asks it, so explore, replay and heal accept the same controls, and `BrowserSession.click` asks it again as it clicks, so what it clicks is what the page shows then. The engine is asked only about a radio or checkbox, whose kind Playwright's own css engine reads in that world too. The label then gets the click's own checks, the page's and the frames', before the settle window opens.
- **The proof.** Before the click, a listener on the window, in the capture phase, waits for a `click` event whose target is the control, and the runner already awaits its answer. So a handler that navigates, submits a form or removes the control doesn't lose it, and a click the page sends the control itself counts. When no event came, `click` raises "click: the click on the control's label didn't reach the control". A click that fails or is cut off waits for nothing more of the page, so a page that stops answering fails the step within `dispatched`'s limit and leaves the session's lock free.
- **The label's checks come last (#440).** The listener is added first and the label's two checks run after it, right before the click. Adding it runs the page's own `addEventListener`, and a page that patches that could move another origin's frame into the label once the label was checked. A page can still change between those checks and the press, as it can under a plain button (ADR-0026's residual).
- **The target check, and labels (#440).** ADR-0024's #335 amendment refuses an `uncover` pick that a target of the script already finds, a guard the maintainer accepted on 2026-11-22. One comparison is new, because a committed target can now be a control hidden under its label: `repairs.found_by_the_script` also refuses a pick that is a label, or sits in one, when a target of the script finds that label's control (`binding.labelled_control`, read in the utility world). Nothing else is compared. A link, a button or a field in such a label takes the click for itself, and is refused too, which is safe. The refusal is in fixed words: `uncover did not run: this element is a label, or in one, whose control a target of the script already finds`.

  *Not guarded, here or on `main`, and filed as #442:* a picked element around a committed one, such as the dialog around a committed button; one inside a committed one, such as the text in that button; a visible checkbox whose label a target of the script finds; and a rebind of a replay-safe step onto another step's shown control, or onto the label of another step's control, shown or hidden, when it passes the role gate. Each can press a committed step's control before that step does. One of them ends worse here: when a step is rebound onto a hidden control's label and another step clicks the control itself, the app got the `POST` twice and the run ended `drift_consistent`. `main` sent it once and ended `inconclusive`, because it can't click the hidden control. A rebind onto the hidden control itself isn't one of these: `main` refuses it whatever the step, and here choice 13 says when it passes and what that leaves.
- **Found while building, beyond the spec's list of other controls.** An image map at the label's point is refused whole: Chromium's hit test returns the image, never the `<area>`, and on a probe page the click followed the area's link. A button inside an open shadow root at the point is found by going down into that root. An SVG link (`xlink:href`) counts as a link.
- **What the checks can't see.**
  - A page that swaps the element at the point between the look and the press. The proof reports it afterwards, when the other element has already taken the click.
  - A script's own handler on the label, or on something in it, that does something else too.
  - A page that forges the event the proof listens for, or blocks it: the listener runs in the page's world.
  - A click at another point than the one judged, in two cases. For a label larger than the viewport, Playwright clicks the middle of the part in view. For a label whose first box is a sliver under about 1 px², the engine judges the sliver, and Playwright skips it and clicks the next box.
  - A control inside a closed shadow root at the label's point.
- **What explore can't reach.** Playwright's snapshot gives a ref only to an element that has a box and takes pointer events, so the navigator can't pick a control with no box or with `pointer-events: none`. `display: none` and `visibility: hidden` stay refused everywhere.
- **Red.** With the fixture page and the tests alone (this branch's two commits before the change, on `40eec8b5`), `uv run pytest packages/runner/tests/test_label_clicks.py` failed 20 of its 26 tests, and `uv run pytest packages/runner/tests/test_label_click_runs.py` failed 17 of its 23. The other 6 of each pin what stays the same, except the page that stops answering, which passes there because Playwright's wait for the covered control is cut off instead. The explore tests failed on "click did not run: the option the spec chooses: no locator of the grammar finds the input element alone for an action" ("the button element" for the button). The replay tests failed on `(1, 'drifted', ('not actionable', 'not actionable', 'not actionable'))`.
- **Red, for #440.** With the tests alone, on this branch's code that let an inserted click go through a label and compared what two clicks press, all 16 cases for a heal's click in `test_label_click_runs.py` failed. For a committed card around the control and its label, one with its own click handler, one around the label only, a list item, a card around a wrapping label, and a `<summary>` in the label, the app got `/did/subscribe`, `/did/express`, `/did/subscribe`: the heal's click had pressed the committed step's control first. A drawer's closing label was refused, because its opening label is a committed target, which `main` allows. An inserted click whose checkbox the page had hidden by replay completed through its label, and one whose step drifted was rebound to a hidden checkbox and pressed that. The rest failed on the refusal's words, or on a button in the label that was accepted. `test_a_click_made_for_an_action_never_goes_through_the_label` failed because `click` took no use. On the code before their own fix, `test_the_label_is_checked_once_the_page_has_seen_the_proof_start` failed for both kinds, since the label was clicked with the frame in it, and `test_a_click_lets_go_of_the_label_and_the_listener` found both handles kept.
- **Red, for the rebind.** With their tests alone, `test_a_step_is_never_rebound_to_a_hidden_control_a_later_step_presses` and `test_the_gate_refuses_that_rebind_from_a_repair_that_never_checked_it` failed on two `POST /did/subscribe` requests each, where they expect none.
- **Red, for the comparison and for choice 14.** With their tests alone, on the code that asked for the anchor only, the eleven cases of `test_a_step_is_never_healed_onto_a_hidden_control_another_click_finds`, the same eleven of `test_the_gate_alone_refuses_a_hidden_control_another_click_finds`, and `test_a_control_hidden_after_the_gate_is_never_pressed_through_its_label` failed on two `POST /did/subscribe` requests each, where they expect none, or one when the other step had already sent its own. The first case has the locators the generator writes. The twelfth, `in-its-label-once-picked`, came with the change, and is red in the same way without the rule (below).
- **Red, for the keys and for an element in the control.** With their tests alone, on the code that compared clicks only, the five cases of `test_a_step_is_never_healed_onto_a_hidden_control_a_key_may_click`, the same five of `test_the_gate_alone_refuses_a_hidden_control_a_key_may_click`, and the two new cases of each of the click rule's tests, `in-the-control-outside-its-box` and `in-the-control-over-its-label`, failed on two `POST /did/subscribe` requests each, where they expect none, or one when the key had already sent its own. The first two key cases have the locators the generator writes. `test_a_script_that_picks_a_hidden_checkbox_with_a_key_replays` and `test_a_renamed_radio_is_healed_in_a_script_that_searches_with_enter` hold what must still work, and passed before the change too.
- **Red, for an element around the control.** With its test alone, on the code that compared what is in the control but not what is around it, `a-box-around-the-control-alone` failed in both of the click rule's tests, on two `POST /did/subscribe` requests where they expect none. `main` refuses that rebind and sends none. `a-box-around-its-label-alone` came with it, to hold the comparison with what is around the label, and passed before the change too.
- **Green.** With #409's change, the same commands passed 26 of 26 and 23 of 23, with #440's 33 of 33 and 40 of 40, with choice 13's comparison of clicks and choice 14 33 of 33 and 70 of 70, with its rule on keys 58 of 58 and 87 of 87, and with an element around the control 58 of 58 and 91 of 91.
- **Planted faults.** Each was planted alone on a copy of the branch. Both files were run on each of the first eight, and the tests that hold #440's rules on the rest. Without a fault, the copy passes.

  | Fault | What turned red |
  |---|---|
  | One label only: the engine accepts two | `test_a_control_whose_label_may_not_take_its_click_is_not_actionable`, both kinds, on its page with two labels: the control was picked |
  | The label's hit test: whatever is at the label's point counts | the same test, on "a label under a cover" and "a label no pointer reaches"; `test_a_covered_label_is_drift_in_a_replay_that_never_heals`, both kinds; `test_a_heal_uncovers_a_covered_label_and_then_picks_its_option`, both kinds; and the 16 cases for a heal's click, whose covered option no longer drifts |
  | The control at the point: never looked for | the same test, both kinds, on "a link at the point": the click followed the link |
  | The drawn-and-covered control: its label takes the click anyway | the same test, both kinds, on "a drawn control under a panel that leaves its label clear": the control was picked |
  | The engine's read done in the page's world (`content_script=False`) | `test_the_page_cant_choose_which_element_is_clicked`, both kinds: the page's own "Buy" button got the click, and the proof said so afterwards |
  | The step's kind: any action may go through the label | `test_only_a_click_goes_through_the_label`, and `test_a_fill_or_a_select_that_finds_a_hidden_checkbox_stays_drift` for `fill` and `select` |
  | The step's kind at the side-effect anchor: `repairs._found_alone` asks for `"action"` | `test_a_heal_rebinds_a_renamed_option_and_picks_it_through_its_label`, both kinds, with `side_effect: true` |
  | The proof: any answer counts | `test_a_click_that_didnt_reach_the_control_raises` and `test_a_click_nothing_proves_fails_its_step_with_the_intent_unresolved`, both kinds each |
  | A pick to uncover with: its locators written for a click step (#440) | `test_a_hidden_control_is_no_pick_whatever_the_script_clicks`, all seven cases; `test_a_hidden_control_is_no_pick_when_the_script_clicks_its_labels_summary`; `test_a_hidden_button_with_the_role_is_no_pick_either`; `test_a_heal_uncovers_with_a_visible_label_and_never_its_hidden_control` |
  | The target check: the control of the pick's label not compared (#440) | `test_a_label_of_a_control_the_script_clicks_is_no_pick`, all three cases |
  | The target check: only a pick that is a label, not one in a label (#440) | the same test: `in-the-label` and `a-button-in-the-label` |
  | The target check: two labels of one control compared too (#440) | `test_a_drawers_closing_label_uncovers_a_step_before_its_opening_label`: the closing label is refused |
  | An inserted click whose step drifted: rebound as a committed click (#440) | `test_an_inserted_click_is_never_rebound_to_a_hidden_control` |
  | An inserted click in replay: found and clicked as a committed one (#440) | `test_an_inserted_click_never_goes_through_a_label_at_replay` |
  | `BrowserSession.click`: its use ignored (#440) | `test_a_click_made_for_an_action_never_goes_through_the_label`, both kinds |
  | A rebind to a hidden control: the anchor not asked (#440) | `test_a_step_is_never_rebound_to_a_hidden_control_a_later_step_presses` and `test_the_gate_refuses_that_rebind_from_a_repair_that_never_checked_it`: the app gets the `POST` twice |
  | A rebind to a hidden control: the anchor asked of an inserted click too (#440) | `test_an_inserted_click_is_never_rebound_to_a_hidden_control`: refused, but not in `main`'s words |
  | Another click's control: the rule gone | all sixteen cases of `test_a_step_is_never_healed_onto_a_hidden_control_another_click_finds` and all sixteen of `test_the_gate_alone_refuses_a_hidden_control_another_click_finds`, each on two `POST`s |
  | The rule asked by the gate only | the sixteen cases of the first |
  | The rule asked by the healer's early check only | the sixteen cases of the second |
  | The other click's whole target compared, not each locator | both, on `the-other-drifted-too` and `through-one-target` |
  | Only the clicks after the drifted step compared | both, on `already-pressed` |
  | A click that shares the drifted step's target not compared | both, on `through-one-target` |
  | The other click's element judged as for a click, not an assertion | both, on `in-its-label-once-picked` |
  | Only the control's labels compared, not the control | both, on `the-control`, `the-other-drifted-too`, `through-one-target`, `in-the-control-outside-its-box`, `in-the-control-over-its-label` and `a-box-around-the-control-alone` |
  | An element in the control not compared | both, on `in-the-control-outside-its-box` and `in-the-control-over-its-label` |
  | An element around the control not compared | both, on `a-box-around-the-control-alone` |
  | The label itself not compared | both, on `as-generated`, `its-label`, `from-a-side-effect` and `already-pressed` |
  | An element around the label not compared | both, on `a-box-around-its-label-alone` |
  | An element in the label not compared | both, on `in-its-label`, `in-its-label-once-picked` and `slotted-in-its-label` |
  | Slots and shadow hosts not climbed | both, on `a-shadow-host-around` and `slotted-in-its-label` |
  | The rule asked of a shown control too | `test_a_shown_control_another_click_finds_is_still_rebound_to`, all three cases; `test_an_inserted_click_is_never_rebound_to_a_hidden_control` and `test_a_control_hidden_after_the_gate_is_never_pressed_through_its_label`, refused in other words or sooner |
  | A key that may click the control: the rule gone | all five cases of `test_a_step_is_never_healed_onto_a_hidden_control_a_key_may_click` and all five of `test_the_gate_alone_refuses_a_hidden_control_a_key_may_click`, each on two `POST`s |
  | The key rule asked by the gate only | the five cases of the first |
  | The key rule asked by the healer's early check only | the five cases of the second |
  | Only the keys after the drifted step counted | both, on `already-pressed` |
  | `Enter` counted for a control that isn't a button | `test_a_renamed_radio_is_healed_in_a_script_that_searches_with_enter`: refused |
  | `Enter` counted for no control | both, on `enter-on-a-button` |
  | `Alt` with a character called harmless | both, on `a-key-with-alt`; `test_a_key_nothing_calls_harmless_counts_as_one_that_may_click`, on `Alt+s` and `Shift+Alt+s` |
  | A literal space called harmless | `test_every_key_that_clicks_a_focused_control_counts_as_one_that_may` |
  | A fixed list of keys that click, any other spelling harmless | both, on `a-key-with-alt`; `test_every_key_that_clicks_a_focused_control_counts_as_one_that_may`, and all 24 spellings of `test_a_key_nothing_calls_harmless_counts_as_one_that_may_click` |
  | A typed character counted | `test_a_renamed_radio_is_healed_in_a_script_that_searches_with_enter` and `test_every_key_that_clicks_a_focused_control_counts_as_one_that_may` |
  | `Tab` counted | the same two |
  | A click the gate saw no label for: made for a click step anyway | `test_a_control_hidden_after_the_gate_is_never_pressed_through_its_label` |
  | The label's checks: before the listener again (#440) | `test_the_label_is_checked_once_the_page_has_seen_the_proof_start`, both kinds |
  | The label's handle, or the listener's: kept (#440) | `test_a_click_lets_go_of_the_label_and_the_listener`, for each |
- **Consequences.** No change to the compiled format, the heal-patch validator, a prompt, a tool, the snapshot, an existing refusal's words or a cassette. The healer can answer an `uncover` pick with one more fixed refusal, and so a `rebind` pick, whose step the gate can fail with the same words. No dependency, model call, paid resource or tenant surface. Tests: `packages/runner/tests/test_label_clicks.py` (resolving, clicking and proving) and `test_label_click_runs.py` (explore, replay and heal), on `tests/fixtures/pages/labels/options.html`.

## Amendment (2026-12-24): a `name` with dots, and React's `useId` (#456)

This extends "Locator grammar" and the 2026-10-02 amendment's "What counts as stable", which stay as written there. DATA_MODEL §7, *Stable*, holds the rule. The choices below are #456's spec writer's, accepted by the factory's orchestrator on 2026-12-24; **the maintainer is told of them and hasn't reviewed them.**

- **What failed.** Both were found on Medusa's unchanged storefront, with the runner's own generator.
  - The checkout's billing City is `<input placeholder=" " name="billing_address.city">`. It has no id and no test ID, its label points to an id no element has, and every other field shares its classes. `stable` accepts one plain identifier, so the runner ended with "the billing city: no locator of the grammar finds the input element alone for an action". Any nested form has such names.
  - The credit card option got `#headlessui-radio-_r_f_`. `useId` counts, so the id stayed the same along one path through the shop and differed along another. A script could compile with it, pass its confirmation, and drift later with no change in the app.
- **Choices.**
  1. *A `name` with dots.* (1) Write it in quotes, `input[name="billing_address.city"]`, from a closed set of characters. (2) Write it as an escaped identifier, `input[name=billing_address\.city]`. (3) Leave it refused. **Chosen: 1.** Under 3, a field that only its `name` tells apart can't be compiled. Under 2, our code would have to escape a value the page chose, and be right about it for CSS and for Playwright's splitter. Under 1 it escapes nothing: inside a double-quoted CSS string only a quote, a backslash, a line break and a NUL end or change the string, Playwright's splitter adds `'`, a backtick and `>>`, and none of these is in the set, nor is any character JavaScript's `trim()` removes. The reader took this form already, as it does `a[href="/editor"]`.
     - *The set.* ASCII letters, digits, `_`, `-` and `.`, a letter first, no empty segment: `[A-Za-z][A-Za-z0-9_-]*(\.[A-Za-z0-9_-]+)+`, matched whole. A `name` that is `stable` is still written without quotes, so no locator of a plain name changes. Anything else is left out, never escaped or cut. An id, a class, a `type` and a tag stay one plain identifier.
     - *A generated segment* is refused by the rule a link's path has: a hash-like part, eight or more hex digits, five or more digits, or an ID `useId` made. So a segment may be all digits, up to four, as a form names its rows (`items.0.name`), and `lines.48213.qty` is refused as a record's number. The prefix and state-class rules don't apply: `user.active` is a field.
     - *Length.* No cap but the facts' 1,024 characters, as for a plain name. A heal still never tries a css value over 100.
  2. *Which tokens hold an ID `useId` made.* (1) Any that holds React's form, whatever stands around it. (2) Those that also start with a known library's prefix, such as `headlessui-` or `radix-`. **Chosen: 1.** A false match costs one candidate: the element keeps its other locators, or the runner refuses it by name. A miss costs a script that drifts later. A list of libraries would miss an app's own component.
     - *The pattern* is `[-_][rR]_[0-9a-v]+(?:H[0-9a-v]+)?_`, searched for anywhere in an id, a class, a `name`, a `type`, a tag, a path's segment or a dotted name's. The hyphen may come first because an app's `identifierPrefix`, such as React's documented `my-first-app-`, goes inside the delimiters: `_my-first-app-r_1_`. The colon and guillemet forms need no pattern, since no plain identifier has either.
     - *One pattern, two readers.* `aqa_runner.binding.USE_ID` is the one copy. The generator compiles it, and the binding engine's JavaScript `stable`, which tells copies apart by their classes, takes it as it takes `$ROLES`.
- **What `useId` writes**, read in React's own published files, because the issue's version numbers were one release off. *n* and *tree* are base 32 (`toString(32)`), and *P* is the app's `identifierPrefix`, unchecked, empty by default.

  | `react-dom` | On the client | On the server, and on the client while it hydrates |
  |---|---|---|
  | 18.0.0, 18.2.0, 18.3.1, 19.0.0, 19.0.9 | `:` *P* `r` *n* `:` | `:` *P* `R` *tree* [`H` *n*] `:` |
  | 19.1.0, 19.1.10 | `«` *P* `r` *n* `»` | `«` *P* `R` *tree* [`H` *n*] `»` |
  | 19.2.0, 19.2.9, 19.3.1 | `_` *P* `r_` *n* `_` | `_` *P* `R_` *tree* [`H` *n*] `_` |

  Sources, in the npm tarballs. Client and hydrating, `mountId`: `cjs/react-dom.development.js` (18.3.1, line 16569) and `cjs/react-dom-client.development.js` (19.0.0, 7060; 19.1.0, 6847; 19.2.0, 9045; 19.3.1, 9431). Server, `makeId` or `useId`: `cjs/react-dom-server.node.development.js` (18.3.1, 1922; 19.0.0, 8660; 19.1.0, 9113; 19.2.0, 10219; 19.3.1, 1155).
- **A script compiled before.** `stable` is the generator's rule: the reader, the loader and replay never ask it. A script that holds `#headlessui-radio-_r_f_` still loads and replays, and `schema_version` stays 1. When that id moves, its target drifts as any does, and a heal writes new locators, none from such an id. No committed script holds one, and every `name` and `type` locator in them is what the generator still writes.
- **Limits.**
  - A person's token can read the same, such as `cell_r_2_c_3`. It costs that candidate only.
  - An `identifierPrefix` that ends in a letter or a digit hides the form inside a longer ID: `radix-_appr_1_` is still taken for stable. Without the leading `[-_]`, the pattern would refuse ordinary tokens such as `order_number_2`.
  - Nor is an ID seen whose delimiters a library stripped, such as `radix-r1`.
  - `items.0.name` names a row by its index in the app's own data, as `items_0_name` already does. If the rows change order, it finds another row's field.
  - Two copies that differ only by a class in this form now count as alike to the binding engine, as they do for a hash class.
- **Red.** With the tests alone, on `d20e469c`: `uv run pytest packages/runner/tests/test_dotted_names.py` failed 4 of its 7 tests, explore's on "fill did not run: the billing city: no locator of the grammar finds the input element alone for an action", and `uv run pytest packages/runner/tests/test_use_ids.py` failed 7 of its 10, explore's on "step 1 ran, and the page settled", since the click went through `#headlessui-radio-_r_f_`. The other 3 of each are pins of what stays the same: the names and tokens refused already, the tokens near React's form that stay stable, the committed scripts' locators, and the older script that replays. So are the four tokens added to `test_copy_class_filter_agrees_with_generator_grammar`, and the tests that each reader takes a quoted value whole (`test_heal_patch.py`, `test_parse_compiled.py`, `test_redaction.py`, `test_heal_bind.py`).
- **Green.** With the change, the same commands passed 7 of 7 and 10 of 10.
- **Planted faults.** Each was planted alone on a copy of the branch. Without a fault, the copy passes.

  | Fault | What turned red |
  |---|---|
  | The quoted form gone from `_structures` | the 4 red tests of `test_dotted_names.py`: explored and replayed, healed, as a scope, and every name of the set |
  | The set matched with `match` and `$` | `test_a_name_outside_the_closed_set_is_never_written`, on the name that ends in `\n` |
  | `[^.]` for a later segment's set | the same test; asked one at a time, all 19 names that hold a character outside the set there are written, or make the format's reader raise |
  | `[^.]` for the first segment's set | the same test; asked one at a time, `a"b.c` and `a[b].c` |
  | `\w` for the set | the same test, on `é` and the Arabic digit |
  | A segment's `+` made `*` | the same test, on `a..b` and `a.` |
  | A segment's generated parts not asked about | the same test, on the hash first and last, the record's number, the hex digits and the `useId` form |
  | Four digits refused, a state word refused in a segment, or a cap of 100 characters | `test_a_name_in_the_closed_set_is_written_quoted`, on `items.1234.name`, `user.active` and the name of 1,024 characters |
  | A dotted `type` written in quotes too | `test_a_dot_is_for_a_name_only` |
  | The pattern gone from the generator | the 7 red tests of `test_use_ids.py`; `f-_r_1_.city` in the closed set's test; and `test_copy_class_filter_agrees_with_generator_grammar` on its first three new tokens |
  | The pattern gone from the engine's JavaScript | the same three cases of that test |
  | `r` for `[rR]` | `test_an_id_react_made_inside_a_longer_one_finds_nothing`, on the three `_R_` tokens |
  | No `H` part | the same test, on `radix-_R_2H1_` alone |
  | `_` for the leading `[-_]` | the same test, on `radix-_my-app-r_1_` |
  | `[0-9]` for `[0-9a-v]` | the same test, on `_r_f_`, `_r_1a_` and `_R_1lcq_`, and explore's two |
  | The leading `[-_]`, or the closing `_`, dropped | `test_a_token_near_reacts_form_stays_stable`, on `r_1_x`, `order_number_2` and `radix-_appr_1_`, and on `row_r_text_x` |
  | Every `name` written in quotes | `test_the_committed_scripts_attribute_locators_are_still_what_it_writes` |
  | The pattern refused by the reader (`_one_selector`) | `test_a_script_compiled_with_such_an_id_still_loads_and_replays` |
  | `css_strings` gives no quoted string | `test_a_heal_finds_no_assertion_target_by_a_string_spelling_its_claim`, on "a dotted name's segment" and the older cases |
  | `_positional` searches the css as written | `test_a_positional_pseudo_class_named_in_a_quoted_value_passes` |
  | The loader's `_held` skips scopes | `test_a_scope_found_by_a_dotted_name_holds_only_a_value_its_step_fills`, and the older cases |
  | `Redactor.spells` leaves out a scope, or a css value | `test_spells_finds_a_bound_value_in_a_dotted_name_a_locator_or_its_scope_holds`, and the older test |
  | A heal's cap of 100 characters gone | `test_a_locator_string_over_100_characters_is_never_written`, on "a_dotted_name" and the older cases |
- **Consequences.** No change to the compiled format, its reader, the loader, the heal-patch validator, an error's words, a prompt, a tool or a cassette, and none under `packages/core/src`. A part's description shows the model only stable classes, so a class in this form is no longer shown there. No dependency, request, model call, paid resource or tenant surface.

## Amendment (2026-12-24): a field takes a fill when half of eight points in it are free, though its center is covered (#458)

This changes one sentence of the 2026-10-02 amendment, "resolving a target per use", which stays as written there: "The rule is the same for every targeted step, `fill` and `select` included." A `fill`, a `select` or a `fill_secret` on a field whose center is covered is now made when enough of the rest of the field is free. The reason given there still holds, that a person can't fill a field under an overlay either: such a field has no free point, so it is still drift. A click keeps its rule, a committed one's label (#409) included, and so does a click a heal inserts. DATA_MODEL §7, *Resolution per use*, holds the conditions.

The choices below are #458's spec writer's and the factory orchestrator's, accepted by the orchestrator on 2026-12-24 under the maintainer's general go-ahead of 2026-12-22 for M3; **the maintainer is told of them and hasn't reviewed them.**

- **What failed.** A floating label is drawn over its field until the field holds text. On Medusa's unchanged storefront it is 90 by 20 px, 12 px in from the top and the left of a field 144 by 44 px, so it covers the field's center. Its `for` names no element, but its own `onClick` focuses the field, so a person fills it by clicking anywhere in it. The hit test asked only about the center. Explore generated no locator ("no locator of the grammar finds the input element alone for an action"), and a replay's locators all missed `not actionable`. Nothing behind the test needs the center: `BrowserSession.fill` sets the value in one script, and `select` uses Playwright's `select_option`, neither with the pointer.
- **Choices.**
  1. *What the rule lets through.* (A) Test a small, fixed set of other points in the field's first box, and take the field when enough of them are free. (B) Accept a cover at the center when it is a small element, not a control, inside the field's own wrapper. (C) Both. (D) No hit test for these steps, as in Playwright's own fill. **Chosen: A.** It is the issue's own outcome, that a person can click somewhere in the field, and it guesses nothing about whose element the cover is. Under B, "its own wrapper" is a guess from a DOM the page shapes: libraries nest the label differently, so it misses real floating labels and accepts a loading veil in the wrapper. C carries the same guess. D fills a field under any overlay. The cost of A: a cover that isn't the field's own counts the same, so a tooltip, or a dialog with no backdrop, that leaves enough of the field free is let through on purpose. A person fills such a field too.
  2. *Which points.* (1) The centers of the other cells when the box is cut three by three: 1/6, 1/2 and 5/6 of its width and height, less the center. (2) Quarter points, eight again. (3) The centers of five by five cells, 24. (4) The centers of the four side cells alone. **Chosen: 1.** Quarter points fail as soon as the label is more than half the field's height, such as 24 px in a field of 44. Five by five refuses a one-line label as wide as the field. The four side cells nearly tie, with a limit of two: for one straight-edged cover they always give the eight's answer. They never look at a corner, though. With a label across the field and a badge of 40 by 11 px in each corner, 23% of the box is free, and the four say fill where the eight refuse. The eight cost four more hit tests in one script, asked only once the center has missed. They lie inside a rounded box whatever its `border-radius`, and are the same mirrored, so a right-to-left page gets the same answer.
  3. *How many of them.* Three, four, five or six. **Chosen: four**, half of them, and the lowest limit that refuses every cover coming in from one side past the center. The table of limits below says what each lets through and refuses.
  4. *Which steps.* (a) `fill`, `select` and `fill_secret`. (b) `fill` and `select` alone. **Chosen: a.** A password field under a floating label is the same pattern, and under b a sign-in form that has one can't be explored. What `fill_secret` checks, the secret's origin and its field, runs apart from the hit test and is unchanged.
  5. *One use for these steps or two.* (1) One. (2) `"fill"`, for `fill` and `fill_secret`, and `"select"`. **Chosen: 2**, since the element must be one the step can act on: of a kind `BrowserSession.fill` fills, and editable now, or a `<select>`. Under 1, a `fill` whose locator finds a partly covered `<select>` or checkbox would go from drift to a failed step with its intent unresolved. The kinds are read by one script that the fill itself runs (`page_scripts._FILLED_BY`), so the two can't come to differ. Playwright's `is_editable` alone isn't enough: it is true for a checkbox and a file input. A read-only field stays drift.
  6. *Where the test runs.* (a) In the page's world, beside the test of the center. (b) In the binding engine, in Playwright's utility world. **Chosen: a.** The hit test is already the page's word, not a control: a page that forges it could make the center pass today, and gains nothing new here. It still can't choose the element. Moving every hit test to the utility world would be a change of its own. The script holds the limit, compares the count with it, and answers yes or no, as the center's test does. The first version compared the count in the runner, and there a page did gain something: it can make a number arrive as `None` (LAB_NOTES, 2026-12-24), so the comparison raised `TypeError`, and `aqa replay` exited 1 with no `replay.json` and never ran the command's next spec.
- **What was measured.** Each page was drawn in real Chromium through the runner's own session (Playwright 1.63.0, Chromium 153.0.8010.12, macOS). *Free area* counts a grid of about 1 px. *Center* is the old answer. The next three columns say how many of each set's points were free. *Answer* is what this branch's own code said. The field is 144 by 44 px where a row doesn't say.

  | Page | Free area | Center | 3 by 3, of 8 | Answer | Quarter points, of 8 | 5 by 5, of 24 |
  |---|---|---|---|---|---|---|
  | Medusa: a label 90 by 20 from 12 px in | 70% | covered | 7 | fill | 7 | 13 |
  | The same label at the exact center | 70% | covered | 8 | fill | 6 | 16 |
  | The same label, 24 px high | 64% | covered | 7 | fill | 3 | 13 |
  | Medusa's password: that label and a 52 by 20 eye button | 56% | covered | 6 | fill | 6 | 10 |
  | A label as wide as the field, 20 px high | 52% | covered | 6 | fill | 6 | 10 |
  | A `<select>` under a 90 by 20 label | 70% | covered | 8 | fill | 6 | 16 |
  | A field 56 px high, a label 100 by 24 from 16 px in | 69% | covered | 7 | fill | 6 | 16 |
  | A label with `pointer-events: none`, or behind the field | 100% | free | 8 | as before | 8 | 24 |
  | An icon 24 by 24 at the center of 40 by 40 | 61% | covered | 8 | fill | 0 | 16 |
  | An icon 20 by 20 at the right | 93% | free | 7 | as before | 8 | 21 |
  | A label across, and a 40 by 44 button at the right | 37% | covered | 4 | fill | 4 | 8 |
  | A low field, 24 px high, a label 90 by 20 at its center | 45% | covered | 6 | fill | 0 | 10 |
  | A low field, 24 px high, a label 90 by 20 from 12 px in | 45% | covered | 3 | refuse | 3 | 5 |
  | The same, 200 px wide | 60% | covered | 3 | refuse | 3 | 10 |
  | A low field, 24 px high, a label 110 by 20 at its center | 33% | covered | 0 | refuse | 0 | 10 |
  | A textarea 400 by 200, a label 120 by 24 at its center | 96% | covered | 8 | fill | 8 | 24 |
  | A textarea 400 by 200, a card 280 by 140 at its center | 51% | covered | 0 | refuse | 0 | 16 |
  | A tooltip over a corner, 60% by 60% | 63% | covered | 5 | fill | 5 | 16 |
  | A bar over the top 45% | 55% | free | 5 | as before | 5 | 14 |
  | A bar over the top 52% | 48% | covered | 3 | refuse | 3 | 10 |
  | A bar over the top 80% | 20% | covered | 3 | refuse | 0 | 5 |
  | A sticky header over the top 70%, on a page that can't scroll | 30% | covered | 3 | refuse | 3 | 5 |
  | A sticky header over field and label, on a page that scrolls | 70% | covered | 8 | fill | 6 | 16 |
  | Scrolled out of its container, under its label | 70% | covered | 8 | fill | 6 | 16 |
  | Clipped to its left 40% (`overflow: clip`) | 40% | covered | 3 | refuse | 3 | 10 |
  | A dialog with no backdrop over the middle 380 of 600 px | 36% | covered | 6 | fill | 0 | 10 |
  | A full overlay, a transparent cover, a `showModal` backdrop, a cookie banner, drawn or in a frame | 0% | covered | 0 | refuse | 0 | 0 |
  | Its own label over the whole field | 0% | covered | 0 | refuse | 0 | 0 |

- **Why four.** For one straight-edged cover over the center, by arithmetic:

  | Limit | What it lets through | What it refuses |
  |---|---|---|
  | 3 of 8 | also every bar, panel or header that covers up to five sixths of the field, so as little as 17% free | |
  | **4 of 8** | at worst a cover of a corner that leaves 31% of the box free, or a band across the middle that leaves 33% | every cover from one side past the center; at worst one that leaves 78% free |
  | 5 of 8 | the same: no single such cover leaves exactly 4 | two covers that leave 4, such as the label across with a button at the right |
  | 6 of 8 | | also a tooltip over a corner (63% free), and a 90 by 20 label from the left in a field 32 px high (59% free) |

- **The share is of points, not of area.** So a cover that leaves 31% of the box free can pass, and one that leaves 78% can fail.
- **What stays drift, though a person could fill it.**
  - A field wholly under its own label. A click on that label may focus the field, but no point finds the field itself. Bootstrap's and Material's labels take no pointer events, so they cover nothing.
  - A low field, under about 30 px high, whose label runs from its left edge past its center, with up to 60% of it free. None of the sets takes it at half without also taking a panel from one side.
- **Edges.**
  - *A field in a scrolled container, or under a sticky header.* The scroll into view comes first, as before, and the points are read where it left the field.
  - *A field clipped by `overflow: clip`, or wider than about one and a half viewports.* The points out of sight aren't free.
  - *A field drawn in several boxes*, such as an inline `contenteditable` that wraps: its first non-empty box, as for the center.
  - *An open shadow root:* through the field's own root, as before. An overlay in the page's own tree still covers it.
  - *A field in a frame* is never reached: a page locator doesn't enter a frame, so it is `no match` before and after. A cookie banner that is a frame is a cover like any other.
  - *Chromium's `elementFromPoint`* gives the cover for a point less than 1 px above its top edge or left of its left edge. So a test page keeps its covers 2 px or more away from a point they leave free.
- **One table for the uses.** `locators.USES` maps an action's name to its use. Explore reads it for each call, and `use_of` reads it for replay and heal, so the three can't disagree. `use_of` still gives `"action"` for a click a repair inserted. A `fill` or a `select` a repair inserted, which only a person's patch can hold, gets the field's own use. `acts` now says "neither an assertion nor a negative check": a list of the uses that act would let a later one skip the hit test altogether.
- **What an older script does.**
  - *With every locator* (`aqa replay`, `aqa run` and explore's confirmation), a target that resolved resolves the same way. A target that was drift, because each of its locators found the same partly covered field, now resolves, and a heal is no longer asked to uncover it.
  - *In the default order* (`executor.replay` without `every_locator`, which in this repository is `bench/harness/pilot_replay.py`), one more thing can change. When the first locator finds a partly covered field and a later one finds another field, the first now wins, where the later one did. That is what "in order" means. With every locator it is drift before and after, and only the first miss's word changes, from `not actionable` to `not unanimous`.
  - The five scripts Conduit has committed resolve as they did, all 14 of their `fill` and `fill_secret` steps.
- **Red.** With the fixture page and the tests alone (this branch's first commit, on `6d3788a3`), `test_covered_fields.py` failed 21 of its 50 tests and `test_covered_field_runs.py` failed 6 of its 8. The other 31 pin what must not change. The explore tests failed on "fill did not run: the address's postal code: no locator of the grammar finds the input element alone for an action", for the `select` on the same of its "select element", and for the `fill_secret` on "no locator could be generated for this element (withheld: the run has a test secret)". The heals had missed `not actionable` where `not unanimous` is expected, and the strict replay ended `inconclusive`.
- **Red, for a page that lies about numbers.** With their tests alone, on the code that compared the count in the runner, seven tests failed on that `TypeError`: `test_a_page_that_lies_about_numbers_gets_the_same_answer` for resolution in order and with every locator, explore's generator and a repair's gate; the explore and the heal case `on-a-page-that-lies`; and `test_aqa_replay_on_a_page_that_lies_keeps_its_record_and_runs_the_next_spec`.
- **Green.** With the change, the same two files passed 50 of 50 and 8 of 8, and again once `main` at `be7388d9` was merged. With the count compared in the script, and `main` at `dd24b00a` merged, they passed 54 of 54 and 11 of 11.
- **Planted faults.** Each was planted alone on a copy of the branch, and both files were run on it. Without a fault, the copy passes. The last two rows came with the tests for a page that lies. The others were planted before those tests, on the first 58, so they don't name them. *The layout test* is `test_explore_resolution_and_a_repair_agree_on_a_covered_field`.

  | Fault | What turned red |
  |---|---|
  | Explore: the navigator passes `"action"` | `test_a_field_under_its_label_is_explored_by_its_ref_then_replays`, all three steps |
  | Heal: the generator is given `"action"` | `test_a_heal_rebinds_a_field_under_its_label_and_fills_it`, with a side effect and without |
  | Heal: the side-effect anchor asks for `"action"` | that test, with a side effect; the layout test on each of the twelve layouts a step acts on |
  | `fill_secret` keeps `"action"` | the layout test on the same twelve; `test_a_secret_goes_only_into_its_covered_field_on_its_origin`; the explore test for `fill_secret` |
  | `acts` lists the old uses alone | 31 of the 58 tests, among them the layout test on every cover that must be refused, and on the field scrolled out of its container; every refused kind and state; and both drift tests of `test_covered_field_runs.py` |
  | A limit of 3, and any one point | the same eight tests for each: the layout test on its seven layouts with three free points, and `test_any_four_free_points_are_enough_and_any_three_are_not` |
  | A limit of 5 | the layout test on its three layouts with four free points, and the same test of any four |
  | Quarter points | the layout test on the low field with a label at its center, the badge and both sets of five dots, and the same test of any four |
  | One point asked twice, another never | the layout test on the badge, one set of five dots, the clipped field and the right-to-left panel, and the same test of any four |
  | The page's document, not the field's own root | the layout test, on the field in an open shadow root |
  | The bounding box, not the first box | `test_a_wrapped_field_is_judged_by_its_first_line`, on its first line's middle |
  | The kind not asked, for a `fill` | `test_a_covered_element_the_step_cant_act_on_is_not_actionable` on a checkbox, a file input, a `<select>` and a `role="textbox"`; `test_a_covered_field_the_step_cant_fill_is_drift_with_no_intent` on a `<select>` |
  | The kind not asked, for a `select` | the first of those, on a text field |
  | Read-only not asked | the same, on a read-only field |
  | Enabled not asked | the same, on a disabled `<select>` |
  | The rule asked for a click step, for an inserted click, or in `UNOCCLUDED` | `test_a_click_and_what_a_person_sees_still_go_by_the_center`, for each of the three |
  | The count of free points compared in the runner | the seven tests above, on `TypeError` |
  | The limit given to the script as an argument | the four cases of `test_a_page_that_lies_about_numbers_gets_the_same_answer`, and the explore and the heal case `on-a-page-that-lies`: the argument is lost too, so a field with enough free points drifts |
- **Consequences.** No change to the compiled format, the heal-patch validator, the record, a miss's word, a prompt, a tool, the binding engine or a cassette. No dependency, model call, paid resource or tenant surface. A covered field costs one or two more reads and one script per locator, asked only once the center has missed twice. Tests: `packages/runner/tests/test_covered_fields.py` (the points, the limit, the kinds and the agreement) and `test_covered_field_runs.py` (explore, replay and heal), on `tests/fixtures/pages/fields/address.html`.

## Amendment (2026-12-24): a rebound click is refused when it may press what another step of the script presses (#442)

This closes items 4 and 5 of #442. The #409 amendment above asked its two rules on the script's other steps only of a rebound click that would go through a label. A click rebound to a shown control, or to a label, now gets rules of its own, before the step's intent, from the healer's early check and from replay's gate alike (`repairs._pressed_again`).

It changes these sentences of the #409 amendment, which stay as written there:
- choice 13's first option, "The role gate alone, as for a replay-safe step on a shown control": a step on a shown control now gets more than the role gate;
- choice 13's "The two are only for a rebound click that would go through a label", and the sentence after it, "An inserted click never goes through a label, so it isn't asked": the two rules, as written, are still only for that click, but every other rebound click is asked the rules below, and the healer asks them of an inserted click too;
- in *Not guarded, here or on `main`, and filed as #442*, what it says of a rebind onto another step's shown control, or onto the label of another step's control. The other shapes in that paragraph are `uncover` picks and stay as they are (#475).

**Who chose.** Choices 1 to 7 and 12 are the factory orchestrator's, of 2026-12-24. Choice 12, the seven roles that choice 3 marks and *What it leaves* follow this branch's own security review of that day. Choices 8 and 9 and the calls marked so are the spec writer's, and choices 10 and 11 the builder's. All were made under the maintainer's general go-ahead of 2026-12-22 to finish M3, which ADR-0024's #371 amendment quotes. **The maintainer is told of them and hasn't reviewed them.**

- **What failed.** A step whose control is gone was healed onto a control that another step of the script presses, or onto that control's label. The role gate let it through, nothing holds a rebound step's writes, and both steps then pressed the control. Measured in real Chromium with a scripted model, counting each `POST` the app got, on the code at `be7388d9` and with the rule. Without the rule, every one of these runs ended `drift_consistent`, so the outcome didn't warn the reviewer.

  | The drifted click was healed onto | `POST`s without the rule | With it |
  |---|---|---|
  | a button, a link, a shown checkbox, or a `div` with a click handler, that a later side-effect click presses | 2 | 0 |
  | that button, when the other step came first | 2 | 1, its own |
  | that button, when the drifted step is a side effect too and its anchor passes | 2 | 0 |
  | the label of a checkbox, hidden or shown, when the other step clicks the checkbox, clicks the label, or presses Space | 2 each | 0 |
  | a form's button, when a side-effect Enter in a field submits the form | 2 | 0 |
  | one button, for two drifted steps in one run | 2 | 1, the first step's |
  | the label of an `<input type="submit">`, when a side-effect Enter follows | 2 | 0 |
  | one part of a button, a link, a `<div role="button">` or a button in a shadow root, when the other step clicks another part of it | 2 | 0, or 1 when the other step came first |
  | a menu item, an option or a tab, when a side-effect Enter follows, and a switch, when a side-effect space does | 2 | 0 |
  | an option, when a side-effect Enter in its combobox's field picks it | 2 | 0 |

  The last three rows were measured on `204c4450`, which had the rest of the rule.
- **Choices.**
  1. *What to do with such a rebind.* (1) Accept it and say so, as until now. (2) Hold the step's writes, as an inserted step's are. (3) Refuse it before the step's intent. **Chosen: 3.** Under 1 the app gets the request twice, and no person looks until the run is over. Under 2 a side-effect step can't be held at all, since it has to write. Neither can a `GET` with an effect, a change kept in the browser, or anything on https, where the proxy can't read. Under 3 nothing is sent, on any scheme, and the run stays resumable. Holding the writes as well would catch what no comparison can see, and is #476.
  2. *Which other clicks count.* (1) Only those with `side_effect: true`. (2) Every other click, wherever it comes. **Chosen: 2**, as #409 has it. Under 1 a replay-safe control could still be pressed twice, such as a checkbox ticked and then unticked, which changes what a later submit sends. The earlier steps count too, because nothing records which element a step pressed.
  3. *Which keys count for the picked element, what is around it and what is in it.* (1) Any key that may click it, in any `press` step, as #409 has it for a hidden control. (2) None. (3) Only the keys of `press` steps with `side_effect: true`, and only for the kinds of element that key clicks. **Chosen: 3.** Under 2 a form's button would be pressed by the rebound click and again by the script's Enter. Under 1 no button could be healed in a script that types Enter anywhere. A replay-safe key showed at explore that what it presses sends no write, so it isn't the side effect AGENTS.md §6 protects.
     - *The kinds* (`binding.clicked_by`). Enter, `NumpadEnter`, `\r` and `\n` click a button of any kind (`<button>`, an `<input>` of type `button`, `submit`, `reset`, `image`, `file` or `color`, `<summary>`) and a link (`<a>` or `<area>` with an `href`, SVG's included). A space clicks a button of any kind, a checkbox and a radio. The arrows, and the number pad's 2, 4, 6 and 8, click a radio. An explicit role `button`, `link`, `checkbox` or `radio` counts as that kind, since the page's script gives such an element its keys (the spec writer's call). For the same reason `menuitem`, `menuitemcheckbox`, `menuitemradio`, `option`, `tab`, `treeitem` and `switch` count for Enter and for a space (the orchestrator's, after the security review). That covers a combobox, whose Enter in its field picks an option, because a key is asked by the kind it clicks and not by where it is pressed. An element with another role, or with none, counts for no key unless its own kind does. The modifiers held down don't matter. A key that clicks nothing by itself, such as `Alt+s`, doesn't count, even as a side effect: a page's own shortcut is #476 (the spec writer's call).
     - *Measured,* by pressing each key on a focused element of each kind and noting the `click` events (Playwright 1.63.0, macOS): exactly those kinds were clicked, and an Enter in a form's field clicked the form's default button. `test_each_key_counts_for_the_kinds_of_element_it_clicks` repeats it.
     - *The focus isn't known.* No `press` step names an element, so any element of the kind may be the key's.
  4. *Which keys count for a label's control.* When the pick is a label, sits in one or holds one, and the label's control isn't the pick itself, #409's rule on keys holds for that control as it is (`repairs._a_key_may_click`): every key that may click it, replay-safe or not. Hidden or shown is the page's to change after the look, so the control counts either way (the spec writer's call). A shown checkbox gets choice 3's rule whether its label wraps it or names it with `for`.
  5. *Two steps that the script itself says press one control.* (1) Every other click counts, as #409 has it. (2) None counts whose locators overlap with the drifted step's. (3) Two don't: a click through the drifted step's own target, and one through a target whose committed `locators` are the same list, in the same order, under the same `contract`. **Chosen: 3.** Under 1, a side-effect control that two steps press could never be healed: its step needs the anchor, and the anchor is what makes the other click find it. Under 2, a locator as broad as the generator's own `input[type=checkbox]` would make two controls one. Lists under different contracts name two elements (the spec writer's call). #409's stricter count for a pick that is itself the hidden control stays as it is.
  6. *When the flags of those two steps differ.* (1) The exemption covers them too. (2) For a replay-safe step, a click with `side_effect: true` always counts, whether it shares the step's target, an equal list or nothing. **Chosen: 2**, which the spec writer recommended. The script's own flags say that the two clicks differ, and no side effect may be repeated by itself (AGENTS.md §6). Under 1, a wizard whose steps are both "Continue" sent its order twice when its replay-safe first step was healed onto the second one's button.
  7. *Which steps are asked.* Every rebound `Click`, with a side effect or not. It goes by the step being a click and never by `Acting.use`. A rebound `fill`, `fill_secret` or `select` presses nothing, and a check's target is acted on by no step, so none of these is asked.
  8. *Which bindings of the other clicks are read.* Each target as committed, and as the run's script binds it now when an earlier repair of the run rebound it. So two drifted steps are never both healed onto one control, unless choice 5 exempts them. Each locator counts alone, read as for an assertion, as in #409. A click a repair inserted is no step of the committed script and isn't counted.
  9. *An inserted click whose own step drifts.* The healer asks it the rule, because it is a click. The gate can't, since a target a repair added has no committed binding to judge by (`repairs.added_target_refusal`). There, the hold keeps its write from the app, as before.
  10. *A click that shares the drifted step's target, when choice 6 counts it.* (1) Compare it like any other, by its locators. (2) Refuse at once. **Chosen: 2** (`OtherSteps.along`). A rebind moves the target for both steps. If the other click is still to come, it presses the pick, whatever the committed locators find now. If it has already run, it pressed what the target found then, which nothing records, so the pick may be that. Under 1, the healer would offer such a pick when none of the committed locators finds it, and only the gate, where the target is already moved, would refuse it.
  11. *A label's control and the kinds of choice 3.* `_a_key_may_click` counts an Enter for a `<button>` only, which is right for the radio or checkbox it was written for. A label can also name an `<input type="submit">`, and an Enter on that sent the second `POST` (the row above on the label of an `<input type="submit">`). So the kinds are asked of a label's control too. That can only refuse more.
  12. *A click on a part of a control.* (1) It may press the part, as at first, so only an element around the other step's or in it counted. (2) It may also press the innermost control that the part is or sits in: a link, an `<area>` with an `href`, a `<button>`, a `<summary>`, or an element with an explicit role that counts for a key. **Chosen: 2.** Under 1, an icon and a caption in one button were two things, since neither is in the other. The innermost one is enough: two controls, one in the other, already count as one press, and two buttons side by side in one tile are still two.
- **One comparison** (`binding.may_press`). What a click on an element may press is the element, the innermost control that it is or sits in (choice 12), and the control of each label that it is, sits in or holds. Two clicks may press the same thing when any of the first one's is, holds or sits in any of the second one's, through slots and shadow hosts. #409's rule uses the same comparison now. It is one read in Playwright's utility world, through natives the binding engine captured.
  - *A label is asked for its control, never a control for its labels.* The comparison as #409 wrote it read the labels through the `labels` getter of `HTMLInputElement` or `HTMLButtonElement`. On a link, a `div`, a `<select>` or a label that getter throws `Illegal invocation`, and the gate turns what a look throws into a refusal. A rule built on it refuses every heal onto such an element, and looks careful: the app gets no second `POST` either way. The tests that must still heal a link, a `div` and a `<select>` show it, and so do the tests that ask for the refusal's own words (LAB_NOTES, 2026-12-24).
- **The refusals** are in fixed words, scanned as the others are, and come after the anchor, the keys before the clicks: `a repair rebound this step's target to an element whose click may press what a key the script presses may click, so the step did not run`, and `a repair rebound this step's target to an element whose click may press what another click of the script presses, so the step did not run`.
- **Why the exemption lets no side-effect control be pressed more often than the script presses it,** as far as the comparison sees. What it can't see is in *What it leaves*. Take a rebound click that runs.
  - *Its step is replay-safe.* Then the comparison found no click with `side_effect: true`, through any target, its own included, that may press what it presses, as the page is at that look. Only replay-safe clicks are exempt for it.
  - *Its step is a side effect.* It has its anchor, and the clicks exempt for it are those through its own list. Let `n` be the number of the script's clicks through that list. The comparison found no click outside them that may press what it presses, so a control it presses gets at most `n` presses, all from them. The script itself makes `n` clicks through that one list: replayed with no heal on a page where the list finds the control, it presses it `n` times.
  - *What this doesn't show.* That the list found one element at explore: two side-effect clicks with one list may have named two controls, one after the other. When the changed page shows both at once, and one of the first step's own committed locators finds the second one, a wrong pick at the first step presses it, and the second step presses it again. That is what ADR-0024's #244 amendment already accepts of the anchor. Nor does it show that a replay-safe click has no effect: an exempt one may have an effect that its flag denies.
- **What it costs.** Each of these is a right heal, which ended `drift_consistent` without the rule and ends `inconclusive` with it. Each has a test, in `test_rebind_presses.py`.
  1. One control behind two targets whose lists differ, such as a toggle that is opened, and then closed under another name, or a button clicked once by its icon and once by its caption.
  2. A button in a card or a row that another step clicks, or the card around it. The same goes for an item of a tree and the item it is under, and for a tab and the button in it that closes it.
  3. A button or a link in a script with a side-effect Enter anywhere, such as one that submits a form with Enter. The same goes for a menu item, an option, a tab, an item of a tree and a switch, and for a space or an arrow and their kinds.
  4. A new control in the place of one an earlier step pressed, when that step's locator goes by place, such as a wizard's last button.
  5. A control's renamed label, when another step clicks the control itself, such as a tick and then an untick.
  6. A link in the label of a checkbox that another step ticks. A click on the link never reaches the checkbox, and the comparison doesn't tell them apart (the spec writer's call: safer than a second notion of what takes a click).
  7. A renamed label, in a script that presses a space, an arrow or any other key #409 counts, even one typed into a field.
  8. A control that the old locator of an earlier healed step finds (the spec writer's call: both bindings count).
  9. A control pressed first with no effect and then with one, such as a Save whose first press only shows what is missing. In the other order, the side-effect step is healed and runs, and the gate then stops the replay-safe step that shares its target.

  A script with very many clicks can also run out of its `resolve_seconds`, 10 by default, since every locator of every other click is looked for. On a page of 200 rows, on a Mac under other work (a load average of about 30 on 12 cores), a look at 10 other clicks with three locators each took 0.9 s. One at 40 didn't end within the 3 s that a budget of 2 gives, and was refused.
- **What it leaves.** These are the cases known so far, and each can end `drift_consistent`. Each was measured on this branch and sent the second `POST`. The ones marked *pinned* have a test in `test_rebind_presses.py`.
  - *The page's own script presses the pick for a key that clicks nothing by itself,* such as a one-letter shortcut (#476, pinned).
  - *The page's own script presses one button for a click on another,* such as a "Quick order" whose handler clicks "Buy now", when one step picks the one and another step clicks the other. No read of the page shows a handler.
  - *A replay-safe Enter or space presses the pick,* which has the focus after the click (pinned), or a replay-safe Enter in a field submits the form whose button was picked (pinned). The rule doesn't count a replay-safe key. The script's own flag says that the key has no effect, a script that goes on by keyboard after a click is ordinary, and the same key pressed the control that explore clicked.
  - *Two parts of a card,* or of any element with no kind or role that says it takes a click, whose own handler takes the clicks on both (pinned). No read of the page shows that handler either.
  - *A `<div>` with no role that sends a form,* beside a side-effect Enter in the form's field, which sends it too. With a `<button>` in its place, the rebind is refused.
  - *A control that changes its name when it is pressed,* such as "Add to cart" to "Added", when the other step finds it by its name only, whichever of the two steps comes first. At the look, that step's locators find nothing. The same goes for a control whose row changes its words when it is pressed, such as "Due today" to "Watered now", when the other step finds it by them (`holds_text`, the #434 amendment). That one was measured later, by #434's security review at `4b6be332`.
  - *Any other change of the page between the look and the other step,* such as a locator that found two elements and then finds the pick alone (pinned).
  - *The wizard above, when both of its steps are side effects* (pinned).
  - *Two parts slotted into a button in a closed shadow root,* which the comparison can't see into.
  - *Two buttons side by side in one link, tree item or other control that takes both clicks itself* (#488). Choice 12 keeps two such buttons as two controls, so the request of the one around them goes out twice.
  - *A step healed onto another form's field* (#488). It leaves the focus there, so the script's own Enter sends that form, and a later click on its button sends it again. A `fill` isn't asked the rule at all (choice 7), and no key counts for a text field (choice 3).
  - *Rare ones:* two `select` steps on one `<select>` that saves on `change`, an `<option>` of a list box that another step's `select` sets, and a label whose control, a custom element, sits in a second label.

  The comparison is of elements, so two buttons with one effect, such as a form's two submit buttons, count as two controls. The `uncover` picks that the #409 amendment lists aren't covered here (#475).
- **Red.** The tests of `133fe188` on the source of `be7388d9`, in a scratch copy, one file at a time (`.venv/bin/pytest packages/runner/tests/<file>`): `test_rebind_presses.py`, 82 failed and 21 passed, `test_press_comparison.py`, 24 failed, and `test_label_click_runs.py`, 6 failed and 88 passed. Each refused case failed on its `POST`s, as in the table above. Each cost failed because the run healed, with the `POST`s the script itself sends. The other three are the inserted click, the replay-safe click that comes after a side effect through one target, and the page that stops answering. The 21 are the pins of what still heals, of a replay with no drift, of the hold and of what the rule leaves, which pass before and after.
- **Green.** `test_rebind_presses.py`, 103 passed, and `test_press_comparison.py`, 24 passed, both at `163a8089`. `test_label_click_runs.py`, 94 passed, on that commit's code but for docstrings edited after the run began. The other 20 files that the spec lists, which cover the healer, replay's repairs, the binding engine and the CLI's heals, passed with no edit.
- **Planted faults.** Each was planted alone in a scratch copy of `163a8089`, and run with `test_press_comparison.py` and the cases of `test_rebind_presses.py` it should turn red. With none planted, the same cases passed.

  | The fault | What turned red |
  |---|---|
  | the rule not asked | `test_the_gate_lets_go_of_each_labels_control` (refused, admitted), `test_a_click_is_never_healed_onto_what_another_step_presses` (a-button, a-link, a-shown-checkbox, a-div-with-a-handler, a-hidden-controls-label, a-hidden-controls-label-clicked, a-hidden-controls-label-and-space, a-shown-controls-label, a-card-around-the-label-alone, a-card-around-the-control-alone, a-select-by-its-label, enter-on-a-button), `test_the_gate_alone_refuses_what_another_step_presses` (a-button), `test_an_inserted_click_is_never_healed_onto_what_a_committed_one_presses`, `test_a_control_pressed_with_no_effect_and_then_with_one_is_not_healed` (one-target, equal-lists) |
  | asked by the step's use, not its kind | `test_an_inserted_click_is_never_healed_onto_what_a_committed_one_presses` |
  | asked only of replay-safe steps | `test_a_click_is_never_healed_onto_what_another_step_presses` (from-a-side-effect, a-third-step-beside-equal-lists), `test_the_gate_alone_refuses_what_another_step_presses` (from-a-side-effect) |
  | asked by the gate only | `test_a_click_is_never_healed_onto_what_another_step_presses` (a-button, enter-on-a-button), `test_an_inserted_click_is_never_healed_onto_what_a_committed_one_presses` |
  | asked by the healer's early check only | `test_the_gate_alone_refuses_what_another_step_presses` (a-button, enter-on-a-button), `test_a_control_pressed_with_no_effect_and_then_with_one_is_not_healed` (one-target, equal-lists) |
  | the labels' controls not compared | `test_two_clicks_may_press_one_thing_whatever_kind_each_element_is`, `test_a_key_counts_for_what_is_around_an_element_in_it_or_named_by_its_label`, `test_a_click_is_never_healed_onto_what_another_step_presses` (a-hidden-controls-label, a-shown-controls-label, a-card-around-the-label-alone, a-card-around-the-control-alone, a-select-by-its-label, enter-on-a-labelled-submit) |
  | only what is around the pick compared | `test_two_clicks_may_press_one_thing_whatever_kind_each_element_is`, `test_a_click_is_never_healed_onto_what_another_step_presses` (in-the-other-steps-control, in-a-shadow-host-the-other-step-clicks) |
  | only what is in the pick compared | `test_two_clicks_may_press_one_thing_whatever_kind_each_element_is`, `test_a_click_is_never_healed_onto_what_another_step_presses` (around-the-other-steps-control, a-card-around-the-control-alone) |
  | slots and shadow hosts not climbed | `test_two_clicks_may_press_one_thing_whatever_kind_each_element_is`, `test_the_controls_of_labels_around_or_in_an_element_are_not_the_element`, `test_a_key_counts_for_what_is_around_an_element_in_it_or_named_by_its_label`, `test_a_click_is_never_healed_onto_what_another_step_presses` (in-a-shadow-host-the-other-step-clicks) |
  | labels read through the input's and the button's getters | `test_two_clicks_may_press_one_thing_whatever_kind_each_element_is`, `test_the_controls_of_labels_around_or_in_an_element_are_not_the_element`, `test_each_key_counts_for_the_kinds_of_element_it_clicks`, `test_a_key_counts_for_what_is_around_an_element_in_it_or_named_by_its_label`, `test_the_gate_lets_go_of_each_labels_control` (refused, admitted), `test_a_click_that_presses_nothing_of_another_step_is_still_healed` (a-link, a-div-with-a-handler, a-select), `test_a_click_is_never_healed_onto_what_another_step_presses` (a-link, a-div-with-a-handler, a-hidden-controls-label) |
  | only the later steps counted | `test_a_step_a_repair_inserted_shares_no_committed_steps_control`, `test_a_click_is_never_healed_onto_what_another_step_presses` (the-other-step-first, two-drifted-onto-one), `test_a_control_an_earlier_healed_steps_old_locator_finds_is_not_healed` |
  | the binding in use not read | `test_a_target_a_repair_rebound_counts_as_committed_and_as_it_is_now`, `test_a_click_is_never_healed_onto_what_another_step_presses` (two-drifted-onto-one), `test_the_gate_alone_refuses_what_another_step_presses` (two-drifted-onto-one) |
  | the committed binding of a healed target not read | `test_a_target_a_repair_rebound_counts_as_committed_and_as_it_is_now`, `test_a_control_an_earlier_healed_steps_old_locator_finds_is_not_healed` |
  | no exemption for the step's own target | `test_which_other_clicks_count` (its-target, its-target-twice-an-effect, its-target-then-replay-safe), `test_a_click_that_presses_nothing_of_another_step_is_still_healed` (one-target-twice, a-label-one-target-clicks-twice) |
  | no exemption for equal lists | `test_which_other_clicks_count` (an-equal-list, an-equal-list-both-effects, an-equal-list-then-replay-safe, an-equal-list-under-an-equal-contract), `test_a_click_that_presses_nothing_of_another_step_is_still_healed` (equal-lists, equal-lists-both-replay-safe) |
  | any overlap of lists exempted | `test_which_other_clicks_count` (an-equal-list-in-another-order, a-shorter-list), `test_a_control_behind_two_targets_whose_lists_differ_is_not_healed` |
  | equal lists in another order exempted | `test_which_other_clicks_count` (an-equal-list-in-another-order) |
  | a contract's difference ignored | `test_which_other_clicks_count` (an-equal-list-with-no-contract, an-equal-list-under-another-contract) |
  | the flags not compared in the exemption | `test_which_other_clicks_count` (its-target-then-an-effect, an-equal-list-then-an-effect), `test_a_click_is_never_healed_onto_what_another_step_presses` (a-wizards-side-effect-step), `test_the_gate_alone_refuses_what_another_step_presses` (a-wizards-side-effect-step), `test_a_control_pressed_with_no_effect_and_then_with_one_is_not_healed` (one-target, equal-lists), `test_a_replay_safe_click_after_a_side_effect_through_one_target_is_refused` |
  | a click of the step's own target, moved along, not counted | `test_a_control_pressed_with_no_effect_and_then_with_one_is_not_healed` (one-target), `test_a_replay_safe_click_after_a_side_effect_through_one_target_is_refused` |
  | replay-safe keys counted for a shown control | `test_the_gate_lets_go_of_each_labels_control` (refused), `test_each_key_counts_and_apart_those_pressed_as_a_side_effect`, `test_a_click_that_presses_nothing_of_another_step_is_still_healed` (a-button-and-a-replay-safe-enter, a-checkbox-its-label-wraps-and-a-replay-safe-space) |
  | the kinds of element ignored | `test_each_key_counts_for_the_kinds_of_element_it_clicks`, `test_a_key_counts_for_what_is_around_an_element_in_it_or_named_by_its_label`, `test_a_click_that_presses_nothing_of_another_step_is_still_healed` (a-checkbox-and-enter, a-link-and-space, a-div-with-no-role-and-enter) |
  | only the pick's own kind read, not what is around it or in it | `test_a_key_counts_for_what_is_around_an_element_in_it_or_named_by_its_label`, `test_a_click_is_never_healed_onto_what_another_step_presses` (enter-on-a-link-around, enter-on-a-button-in-a-card) |
  | an explicit role counted for no key | `test_each_key_counts_for_the_kinds_of_element_it_clicks`, `test_a_click_is_never_healed_onto_what_another_step_presses` (enter-on-a-role) |
  | the kind of a label's control not read | `test_a_key_counts_for_what_is_around_an_element_in_it_or_named_by_its_label`, `test_a_click_is_never_healed_onto_what_another_step_presses` (enter-on-a-labelled-submit), `test_the_gate_alone_refuses_what_another_step_presses` (enter-on-a-labelled-submit) |
  | a label's control asked only for side-effect keys | `test_the_gate_lets_go_of_each_labels_control` (refused), `test_a_renamed_label_is_not_healed_in_a_script_that_types_a_space` |
  | a wrapped checkbox judged as its label's control | `test_the_controls_of_labels_around_or_in_an_element_are_not_the_element`, `test_a_click_that_presses_nothing_of_another_step_is_still_healed` (a-checkbox-its-label-wraps-and-a-replay-safe-space) |
  | the controls' handles kept | `test_the_gate_lets_go_of_each_labels_control` (refused, admitted) |
- **After the security review** (choice 12 and the seven roles of choice 3).
  - *Red.* The tests of `0016e3bd` on the source of `204c4450`, in a scratch copy: the 13 new refused shapes of `test_rebind_presses.py`, each through the healer and through the gate alone, failed on the `POST`s of the table above. The new test of a right heal and the new pins of what is left passed, as they do with the change. In `test_press_comparison.py`, 2 failed and 22 passed.
  - *Green* at `d66d48e3`: 133 and 24 passed, and `test_label_click_runs.py`, which #409's rule shares the comparison with, 94 passed. No right heal that a test pins as healed is refused by the change.
  - *Planted faults,* each alone in a scratch copy of that commit's source, with the cases it should turn red:

    | The fault | What turned red |
    |---|---|
    | no innermost control | `test_two_clicks_may_press_one_thing_whatever_kind_each_element_is`, `test_a_click_is_never_healed_onto_what_another_step_presses` (a-part-of-a-button, a-part-of-a-button-from-a-side-effect, a-picture-in-a-link, a-paragraph-in-a-link, a-part-of-a-link-clicked-before, two-parts-of-a-link-both-drifted, a-part-of-a-role-button, a-part-slotted-in-a-shadow-button), `test_the_gate_alone_refuses_what_another_step_presses` (a-part-of-a-button) |
    | the innermost control read without slots or shadow hosts | `test_two_clicks_may_press_one_thing_whatever_kind_each_element_is`, `test_a_click_is_never_healed_onto_what_another_step_presses` (a-part-slotted-in-a-shadow-button) |
    | the innermost control read past the first | `test_two_clicks_may_press_one_thing_whatever_kind_each_element_is` |
    | the role `menuitem` left out | `test_two_clicks_may_press_one_thing_whatever_kind_each_element_is`, `test_each_key_counts_for_the_kinds_of_element_it_clicks`, `test_a_click_is_never_healed_onto_what_another_step_presses` (enter-on-a-menu-item) |
    | the role `menuitemcheckbox` left out | `test_each_key_counts_for_the_kinds_of_element_it_clicks` |
    | the role `menuitemradio` left out | `test_each_key_counts_for_the_kinds_of_element_it_clicks` |
    | the role `option` left out | `test_each_key_counts_for_the_kinds_of_element_it_clicks`, `test_a_click_is_never_healed_onto_what_another_step_presses` (enter-on-an-option, enter-in-a-combobox) |
    | the role `tab` left out | `test_each_key_counts_for_the_kinds_of_element_it_clicks`, `test_a_click_is_never_healed_onto_what_another_step_presses` (enter-on-a-tab) |
    | the role `treeitem` left out | `test_each_key_counts_for_the_kinds_of_element_it_clicks` |
    | the role `switch` left out | `test_each_key_counts_for_the_kinds_of_element_it_clicks`, `test_a_click_is_never_healed_onto_what_another_step_presses` (space-on-a-switch) |
- **Existing tests that changed,** all in `packages/runner/tests/test_label_click_runs.py`. `test_a_shown_control_another_click_finds_is_still_rebound_to` pinned the harm, two `POST`s in each of its three cases. It is now `test_a_step_is_never_healed_onto_a_shown_control_another_click_finds`, which expects none, and `test_the_gate_alone_refuses_a_shown_control_another_click_finds` asks the same of the gate alone. In `test_a_control_hidden_after_the_gate_is_never_pressed_through_its_label` and `test_an_inserted_click_is_never_rebound_to_a_hidden_control`, the script's other step now clicks something else, since the new rule would refuse the pick before the thing they test can happen. Both keep every assertion.
- **Consequences.** No change to the compiled format, the heal-patch validator, a prompt, a tool, a cassette or an existing refusal's words. A replay with no rebind asks nothing more of the page, and strict replay still builds no model client. The healer can answer a `rebind` pick with two more fixed refusals, whose step the gate can fail with the same words. No dependency, model call, paid resource or tenant surface. The reason for every choice is safety: no benchmark case, spec or app was weighed.

## Amendment (2026-12-24): the check for copies stops at an amount of work, not at a depth (#464)

This changes "Detection is a bounded refusal trigger for unlisted uses" in the 2026-10-08 amendment (#53 P7b-I), which stays as written there. It replaces "It walks the nearest sixteen ancestors below body", and "Beyond sixteen ancestors" in "Beyond sixteen ancestors, sixty-four children or eight copies it refuses too_many". The rest of that bullet still holds, what counts as a copy included. DATA_MODEL §7, *At every use*, holds the rule. Choices 1 to 3 below are #464's spec writer's, accepted by the factory's orchestrator on 2026-12-24. Choice 4 is its builder's in the first round, at one read for a thousand characters. For the second round, the security review proposed a hundred characters, and that a class attribute is counted before its names are asked for (choice 5). The approval check found which attribute to count, and the orchestrator decided all three. **The maintainer is told of these choices and hasn't reviewed them.** Their reason is the runner's correctness, and no benchmark case.

- **What failed.** The check answered "too many copies" at the seventeenth ancestor, whatever the page held. So a list option that a page shows once was refused with "the page repeats this element too often to tell its copies apart", in explore and in heal, once 17 elements were above it. Wrapped layouts of that depth are ordinary in apps built from component libraries. On a page with no custom element the check can find no copy at any depth, so there the depth was all that refused.
- **Why there is a limit.** The page chooses how much there is around an element, and the check is one synchronous call on the page's main thread, which nothing cuts short. Explore and heal stop waiting for it (`evaluation.bounded`, `repairs.cut_off`): after `resolve_seconds` and a second more the use fails with `UnansweredError`, and gets no target. So a slow check binds nothing wrong, but it costs the run a use, on a page the runner could have read. The sixteen ancestors didn't limit the work: on `main`, a page 16 deep held the check for over 20 s (below).
- **Choices.**
  1. *What limits the check.* (1) A higher bound on depth. (2) No bound. (3) A limit on what it reads. **Chosen: 3.** Under 1, any number refuses some ordinary page, and none limits the work, since the slowest page tried on `main` is 16 deep. Under 2, how long a check takes would be the page's to choose, and a use would end on the callers' time limit, which says nothing of why.
  2. *What a read is, and how many.* One read is an ancestor the walk steps to, a child in a list it goes through, or a character of a class attribute it compares. Whatever is counted is counted before its cost is paid. *Limits*, below, names what isn't counted. Characters count because elements alone would leave the 16-deep page as slow as it was: its cost is in its class lists. The limit is 1,000,000 (`aqa_runner.binding.COPY_READS`), with no setting. The heaviest ordinary page tried takes 40% of it. 100,000 would refuse a page 16 deep with 64 like siblings a level (154,576 reads), which binds on `main`.
  3. *What it answers at the limit.* A reason of its own, `too_much_to_check`: "the page holds too much around this element to check it for copies". `too_many` now means only more than eight copies or sixty-four children. If a copy was found before the limit, the answer is `unlisted_copies`, which is true and says more.
  4. *Tags.* The spec's three kinds of read left one cost out. Comparing two tags of the same length can read both, and looking for the hyphen of a custom element's tag reads one. A page can clone an element with a tag of 1,000,000 characters as cheaply as any other: 20,000 of them held the check for 6.8 to 6.9 s on `main`. So a hundred characters of a tag count as a read too. At a thousand, 990 ancestors that share a tag of 1,000,000 U+4E2D stayed under the limit and held the check for 7.5 to 7.6 s: that character's low byte is the hyphen's, so the browser's search stops at each one. No ordinary tag has a hundred characters, so no count above changes.
  5. *When a class attribute is counted, and which.* The check asks for the attribute's length first, and for `classList` only if the reads are there. On a page with no doctype, asking for `classList` can split the names again, and in the first round it came before the count: a class list of 26,000,000 characters cost up to 0.7 s. (1) `getAttribute(node, "class")`. (2) `getAttributeNS(node, null, "class")`. **Chosen: 2,** the attribute that `classList` reads. (1) answers with the first attribute whose name reads `class`, in whatever namespace. With an empty one before each real one, it counted nothing: a page 16 deep that is refused at once held the check for 11.5 to 12.3 s, and its element was bound (`3b3fe5c8` with that one line changed, load 42).
- **What now binds, and what is newly refused.**
  - An element with no copies binds at any depth. What was a copy within sixteen ancestors is one at every depth, with the same limits of eight copies and sixty-four children.
  - **An element that binds today can be refused,** when checking it takes more than 1,000,000 reads. That is the price of a limit that holds.
  - An element more than 16 deep whose copies the check can't see now binds as offered, as it already did nearer to `<body>`. The check doesn't see a repeat with no custom element around it, one with the same stable classes, or copies that are direct children of a shadow root, where `parentElement` ends (#492). That is as it was on `main`, and a reviewed contract row is still the remedy.
  - A heal's pick that is refused for the new reason takes another turn, as `too_many` does, and the model reads the reason's code, a fixed word.
- **How it is walked.** The verdict stays one query in the utility world, through the engine's natives. The answer's length tells the cases apart: none binds, the element alone is `too_much_to_check`, two to eight are the copies, and nine are too many. The path is built by appending, the way down ends where nothing matches or at the ninth copy, the element's own class list is read once a level, and no list of children is copied whole.
- **The measurement.** Made with the command below at `3b3fe5c8` and, for `main`, at `82949d39`, on an Apple M4 Pro (12 cores) under macOS 27.2, with Playwright 1.63.0's headless shell. The Mac was busy with other work, so each time has the machine's load beside it (the one-minute average): the fastest and slowest of three calls. The reads are the check's own count.

  | Page | `main` | Load | This branch | Reads | Load |
  |---|---|---|---|---|---|
  | 17 plain divs | under 1 ms, refused, `too_many` | 30 | under 1 ms, binds | 17 | 37 |
  | 40 plain divs | under 1 ms, refused, `too_many` | 30 | under 1 ms, binds | 40 | 37 |
  | 400 plain divs | under 1 ms, refused, `too_many` | 30 | under 1 ms, binds | 400 | 37 |
  | 40 deep, 8 like siblings a level, class lists of 160 characters | 1.7 to 2.8 ms, refused, `too_many` | 30 | 2.8 to 4.7 ms, binds | 50,272 | 37 |
  | the same with 64 siblings a level | 14.5 to 16.4 ms, refused, `too_many` | 30 | 19.8 to 22.0 ms, binds | 401,896 | 40 |
  | that page in a shadow root | 15.3 to 26.3 ms, refused, `too_many` | 30 | 20.1 to 29.7 ms, binds | 401,896 | 40 |
  | 16 deep, 64 like siblings a level, the same lists | 14.7 to 15.9 ms, binds | 30 | 8.6 to 9.5 ms, binds | 154,576 | 40 |
  | a chain of 50,000 | under 1 ms, refused, `too_many` | 34 | 16.1 to 40.5 ms, binds | 99,999 | 40 |
  | one class list of 999,980 characters, its names all different | 43.2 to 58.0 ms, binds | 34 | 41.5 to 55.4 ms, binds | 999,993 | 40 |
  | 4,000,000 comments in a sibling branch | 0.0 to 10.9 ms, binds | 34 | 0.0 to 12.2 ms, binds | 18 | 40 |
  | 4,000,000 elements in a sibling branch | 329 to 596 ms, binds | 34 | 103 to 130 ms, refused, `too_much_to_check` | 1,000,001 | 40 |
  | 4,000,000 siblings of the element's parent | 0.0 to 26.2 ms, refused, `too_many` | 30 | 0.0 to 34.8 ms, refused, `too_many` | 2 | 31 |
  | 20,000 tags of 1,000,000 characters in a sibling branch, unlike the element's at the end | 6.8 to 6.9 s, binds | 36 | 33.6 to 34.3 ms, refused, `too_much_to_check` | 1,000,117 | 40 |
  | 16 deep, 64 like siblings a level, one class list of 1,000,000 characters (a-a-a-) on each | 23.2 to 23.7 s, binds | 106 | under 1 ms, refused, `too_much_to_check` | 1,000,003 | 40 |
  | that page, with an empty `class` in another namespace before each | 24.0 to 24.2 s, binds | 69 | under 1 ms, refused, `too_much_to_check` | 1,000,003 | 39 |
  | 990 deep, one tag of 1,000,000 U+4E2D on each | 908 to 913 ms, refused, `too_many` | 66 | 751 to 753 ms, refused, `too_much_to_check` | 1,000,101 | 39 |
  | no doctype, one class list of 26,000,000 characters | 1.2 to 2.4 s, binds | 65 | under 1 ms, refused, `too_much_to_check` | 26,000,006 | 38 |
  | 3,000 deep, 64 like siblings a level, 1,000 attributes on each | 0.3 to 1.1 ms, refused, `too_many` | 65 | 120 to 187 ms, binds | 194,936 | 38 |
  | the same with 10,000 attributes on each | 0.4 to 10.4 ms, refused, `too_many` | 66 | 1.1 to 2.1 s, binds | 194,936 | 30 |

  On the six saved pages of `pilot_renderings`, none of the 581 elements takes more than 99 reads. Every page of the table now ends within 0.8 s, except the one with 10,000 attributes on each element, which binds after 1.1 to 2.1 s (*Limits*). The first round's head, `30c22f68`, took 7.5 to 7.6 s for the 990 ancestors, which it bound, and up to 0.7 s for the page with no doctype (load 49).

  ```bash
  uv run python - <<'EOF'
  import asyncio, os
  from aqa_runner.binding import SCRIPT
  from packages.runner.tests.pilot_pages import PAGES, RENDERINGS
  from playwright.async_api import async_playwright

  HELP = """(source) => {
    let reads = 0; window.count = (n) => { reads += n; };
    const engine = (0, eval)(source);
    const counting = (0, eval)(source.replace("left -= count;", "left -= count; window.count(count);"));
    const make = (tag, names = "") => Object.assign(document.createElement(tag), { className: names });
    // A span under `above` elements, the lowest a `low`, each the last of `like` like siblings,
    // with an empty `class` in another namespace before its own if `decoy`, and `more` attributes.
    window.deep = (above, { like = 1, names = "", tag = "div", low = "x-item", decoy, more = 0, at = document.body } = {}) => {
      const kinds = [low, tag].map((each) => {
        const kind = document.createElement(each);
        if (decoy) kind.setAttributeNS("urn:decoy", "class", "");
        if (names) kind.className = names;
        for (let i = 0; i < more; i++) kind.setAttribute("a" + i, "");
        return kind;
      });
      for (; above > 0; above--, at = at.lastChild) {
        const kind = kinds[above > 1 ? 1 : 0];
        for (let n = 0; n < like; n++) at.append(kind.cloneNode());
      }
      return at.appendChild(make("span"));
    };
    // A `tag` under an x-item and `first`, beside a like branch that holds `n` of `kinds`.
    window.beside = (n, kinds, { tag = "span", first = "first" } = {}) => {
      const main = document.body.appendChild(make("main"));
      const [own, other] = [first, "second"].map((names) => main.appendChild(make("div", names)).appendChild(make("x-item")));
      for (let i = 0; i < n; i++) other.append(kinds[i % kinds.length].cloneNode());
      return own.appendChild(make(tag));
    };
    // `n` characters of class names, all different.
    window.words = (n) => {
      let s = "";
      for (let i = 0; s.length < n; i++) s += "u-" + i.toString(36).replace(/[0-9]/g, (d) => "ABCDEFGHIJ"[d]) + " ";
      return s.slice(0, n);
    };
    window.reads = (e) => { reads = 0; counting.queryAll(e, "copies"); return reads; };
    window.timed = (e) => {
      const ms = [];
      for (let i = 0; i < 3; i++) {
        document.body.append("changed"); // so that no call reads the lists the last one left behind
        const at = performance.now(); engine.queryAll(e, "copies"); ms.push(performance.now() - at);
      }
      return [engine.queryAll(e, "copies").length, window.reads(e), Math.min(...ms), Math.max(...ms)];
    };
  }"""
  QUIRKS = "no doctype, one class list of 26,000,000 characters"
  LISTS = "names: words(160)"
  SHADOW = "at: document.body.appendChild(document.createElement('div')).attachShadow({ mode: 'open' })"
  LONG = "((b) => { const [x, y] = ['x', 'y'].map((end) => document.createElement(b + end)); return beside(20000, [x, y], { tag: b + 'z' }); })('b'.repeat(999999))"
  MADE = {
      "17 plain divs": "deep(17, { low: 'div' })",
      "40 plain divs": "deep(40, { low: 'div' })",
      "400 plain divs": "deep(400, { low: 'div' })",
      "40 deep, 8 like siblings a level, class lists of 160 characters": f"deep(40, {{ like: 8, {LISTS} }})",
      "the same with 64 siblings a level": f"deep(40, {{ like: 64, {LISTS} }})",
      "that page in a shadow root": f"deep(40, {{ like: 64, {LISTS}, {SHADOW} }})",
      "16 deep, 64 like siblings a level, the same lists": f"deep(16, {{ like: 64, {LISTS} }})",
      "a chain of 50,000": "deep(50000)",
      "one class list of 999,980 characters, its names all different": "beside(0, [], { first: words(999980) })",
      "4,000,000 comments in a sibling branch": "beside(4000000, [document.createComment('')])",
      "4,000,000 elements in a sibling branch": "beside(4000000, [document.createElement('b')])",
      "4,000,000 siblings of the element's parent": "((e) => { for (let i = 0; i < 4000000; i++) e.parentElement.before(document.createElement('b')); return e; })(deep(2))",
      "20,000 tags of 1,000,000 characters in a sibling branch, unlike the element's at the end": LONG,
      "16 deep, 64 like siblings a level, one class list of 1,000,000 characters (a-a-a-) on each": "deep(16, { like: 64, names: 'a-'.repeat(500000) })",
      "that page, with an empty `class` in another namespace before each": "deep(16, { like: 64, names: 'a-'.repeat(500000), decoy: true })",
      "990 deep, one tag of 1,000,000 U+4E2D on each": "((tag) => deep(990, { tag, low: tag }))('\u4e2d'.repeat(1000000))",
      QUIRKS: "beside(0, [], { first: words(26000000) })",
      "3,000 deep, 64 like siblings a level, 1,000 attributes on each": "deep(3000, { like: 64, more: 1000 })",
      "the same with 10,000 attributes on each": "deep(3000, { like: 64, more: 10000 })",
  }


  async def main() -> None:
      async with async_playwright() as playwright:
          for name, build in MADE.items():
              browser = await playwright.chromium.launch(chromium_sandbox=True)
              page = await browser.new_page()
              await page.set_content(("" if name == QUIRKS else "<!doctype html>") + "<body hidden></body>")
              await page.evaluate(HELP, SCRIPT)
              answer, reads, least, most = await page.evaluate(f"timed({build})")
              print(f"{name} | {answer} | {reads:,} | {least:.1f} to {most:.1f} ms | {os.getloadavg()[0]:.0f}", flush=True)
              await browser.close()
          browser = await playwright.chromium.launch(chromium_sandbox=True)
          page, all_reads = await browser.new_page(), []
          for name in PAGES:
              await page.set_content((RENDERINGS / f"{name}.html").read_text())
              await page.evaluate(HELP, SCRIPT)
              all_reads += await page.evaluate("[...document.querySelectorAll('body *')].map(reads)")
          print(f"the saved pages: {len(all_reads)} elements, at most {max(all_reads)} reads")
          await browser.close()


  asyncio.run(main())
  EOF
  ```
- **Red, first round.** With the tests alone, at `53462333`: `uv run pytest packages/runner/tests/test_deep_targets.py` failed 4 of its 9 tests, at 17 and at 40: explore's on "click did not run: the page repeats this element too often to tell its copies apart", and heal's on `inconclusive` for `drift_consistent`. At 16 all pass, so only the depth made the difference. `uv run pytest packages/runner/tests/test_binding.py` failed 15 of its 133, and `uv run pytest packages/runner/tests/test_reasons.py` 1 of its 78, on `KeyError: 'too_much_to_check'`. The counted pages read 1,500,019 (a branch), 176,400,912 (class lists) and 1,200,024 (tags), where the tests allow 1,000,010. The fourth, 1,500,000 siblings, is a pin: `main` reads few of them, and only a copy of the whole list would fail.
- **Red, second round.** With the tests alone, at `bff45c9d`, `uv run pytest packages/runner/tests/test_binding.py` failed 6 of its 136. `test_with_no_doctype_a_class_list_past_the_limit_is_never_asked_for` read 1,200,006, where only 6 come before the class list. The counted page of long tags, now 800 characters each and counted by the hundred, read 1,800,038. The other four failed because the test's counter now counts a class list each time it is asked for, and the check asked twice. `test_a_custom_element_beside_one_of_another_class_is_a_copy_itself` passed: it holds a branch of the walk that no test held (the code review's note), and its red is in the table of faults.
- **Green.** With the changes, `test_binding.py` passed 136 of 136, `test_deep_targets.py` 9 of 9 and `test_reasons.py` 78 of 78.
- **An older test's page changed.** `test_detector_ancestor_limit_is_a_refusal` expected `too_many` 18 deep, on a page that now binds. It is now `test_detector_read_limit_is_a_refusal`, with one assertion as before: a page 18 deep whose class lists come to more than 1,000,000 characters, expected `too_much_to_check`.
- **Planted faults.** Each was planted alone in a scratch copy, and the tests of `test_binding.py` that ask the check were run. Without a fault, each copy passes. In the tables:
  - *every depth* is `test_copies_and_children_have_the_same_limits_at_every_depth`;
  - *at the limit*, *one past it* and *a copy first* are cases of `test_past_a_million_reads_the_check_says_so_unless_it_found_a_copy`;
  - *a read* is `test_a_read_is_an_ancestor_a_child_or_a_character_of_a_class_list`;
  - *counted work* is `test_the_costliest_pages_make_the_check_read_no_more_than_its_limit`, whose *hidden class lists* each follow an empty `class` in another namespace;
  - the *18-deep* test is `test_detector_read_limit_is_a_refusal`;
  - *no doctype* is `test_with_no_doctype_a_class_list_past_the_limit_is_never_asked_for`;
  - *a copy itself* is `test_a_custom_element_beside_one_of_another_class_is_a_copy_itself`.

  In the lines that the second round changed, or that its tests first hold, at `3b3fe5c8`, with 79 tests:

  | Fault | What turned red |
  |---|---|
  | The class list asked for before it is counted, as in the first round | *no doctype*, *a read*, and *counted work* on a branch, on class lists, on hidden class lists and on tags |
  | The class attribute counted with `getAttribute(node, "class")` | *counted work* on hidden class lists |
  | Class lists not counted | the *18-deep* test, *one past it*, *no doctype*, and *counted work* on a branch, on class lists, on hidden class lists and on tags |
  | A class list counted as one read | the *18-deep* test, *one past it*, *no doctype*, and *counted work* on class lists, on hidden class lists and on tags |
  | A class list counted after it is split into names | *no doctype*, and *counted work* on class lists and on hidden class lists |
  | The element's own class list read for each sibling | *a read* |
  | A read for each thousand characters of a tag, as in the first round | *counted work* on tags |
  | A tag's length not counted | *counted work* on tags |
  | A sibling of the element walked as the branches farther up are, so that it isn't found itself | *a copy itself* |

  In the other lines, which the second round left as they were, at `3ce32ae3`, with that commit's 76 tests:

  | Fault | What turned red |
  |---|---|
  | No limit on reads | the *18-deep* test, *one past it*, and *counted work* on a branch, on class lists and on tags |
  | The bound of sixteen ancestors kept | *every depth*, all fifteen cases at 17, 40 and 400 |
  | One read more allowed | *one past it* |
  | One read fewer allowed | *at the limit*, and *a copy first, same list* |
  | A limit of 100,000 | the same two |
  | The limit answered as `Bind` | the *18-deep* test and *one past it* |
  | The limit answered as `too_many` | the same two |
  | Copies found before the limit dropped | *a copy first*, both cases |
  | Copies kept only once their whole list is gone through | *a copy first, same list* |
  | Elements in a branch not counted | *one past it*, and *counted work* on a branch and on tags |
  | Siblings on the way up not counted | *one past it* |
  | Ancestors not counted | *one past it*, and *counted work* on tags |
  | A list of children copied whole for the answer | *counted work* on siblings |
  | The same on the way down | *counted work* on a branch and on tags |
  | The same on the way up | *a read*, and *counted work* on siblings |
  | More than sixty-four children answered with the element alone | *every depth*, the four cases of 65, and three older tests |
  | Sixty-four children refused | *every depth*, the four cases of 64, the *18-deep* test and one older test |
  | Nine copies answered as `unlisted_copies` | *every depth*, the eight cases of 9 and 65, and three older tests |
  | Eight copies answered as `too_many` | *every depth*, the four cases of 8, and one older test |
  | Only the nearest tag asked about for a custom element | 35 of the 76, old and new |

  Two parts of *How it is walked* have no test, because leaving them out costs time and no reads: that the way down ends where nothing matches, and that the path is built by appending.
- **Limits.**
  - *What isn't counted.* Three things the page chooses:
    - Text and comments beside an element, which the browser passes over.
    - How many children a parent has, which the browser counts when the check asks. That is why 4,000,000 of them cost a little time and two reads. It passes over each once, as it does the text and comments, so this work ends with the page.
    - The number of attributes on an element, which finding its class attribute goes through. Cloned elements share their attributes, so a page can have many cheaply, and this work has no limit of its own: 192,000 like siblings on 3,000 levels cost 0.1 to 0.2 s with 1,000 attributes each, and 1.1 to 2.1 s with 10,000. `main` goes through them on sixteen levels at most, so on a page like that it is faster than this check. Only the callers' time limit helps then: explore and heal stop waiting, and nothing is bound.
  - The limit is on one check. Each use of a meaning with no contract makes one.
  - `too_many` can still be untrue for sixty-four children, which needn't be copies. It was so before, and #483 is about it.
  - The generator's own sixteen ancestors (`_ANCESTORS_TRIED`) stay. They limit which scopes are tried and refuse nothing by themselves, so an element that only something farther up tells apart still gets "no locator of the grammar finds the li element alone", which is true.
- **Consequences.** No change to the compiled format, a locator, the loader, strict replay, which never asks the check, the heal-patch validator, a prompt, a tool or a cassette, and none under `packages/core`. No dependency, request, model call, paid resource or tenant surface.

## Amendment (2026-12-24): a row by the spec's own words (#434)

A `css` locator may carry `holds_text`: a list of runs of words of the spec's `goal` or `steps`, each of which the element holds. As a scope it finds the one row, of several alike, that the spec names. Explore writes it last and for a step's target alone, and leaves out none of the spec's words that the row and what is around it hold, out to `<body>`. Nothing changes for a script without it. DATA_MODEL §7 holds the rules (*Row text*, *Row by its text*, *A row's text*, and what the loader, admission and the heal-patch validator refuse).

The choices below are #434's spec's, accepted by the factory's orchestrator on 2026-12-23, but for *Which row* and *Three more ways to another row's button*, which it settled on 2026-12-24, after the first build and after security reviews of the second, the third and the fourth. **The maintainer is told of the choices and hasn't reviewed them.**

- **What failed.** Two rows alike in tag, class and attributes, each with an icon button that has no accessible name, got no locator: `no locator of the grammar finds the button element alone for an action`. Six kinds of row markup failed so in real Chromium (Playwright 1.63.0, macOS, a real `BrowserSession`). Only the rows' text tells such buttons apart.
- **Why #58 chose "never page text".** An assertion whose element is found by the text it verifies can hide a missing text as drift: the element isn't found, so nothing fails. So a scope holds only a value the run itself typed, and never one a check of the target reads.
- **Why that doesn't reach an action's target.** An action establishes no expectation. If its row's words break, the step drifts and nothing is dispatched, which is what a renamed button does today, and an action's target is already found by names, labels and placeholders the page wrote. So the rule is kept by keeping row text away from every target a check reads. The generator writes none for an assertion, for a negative check, or for a step whose meaning a `text_in_target` check reads, and `TargetUses._allows` starts a new target when a later check needs the element. The loader refuses a script that has one there, whoever wrote it. `TargetCheck` leaves `model_verify` out, so the loader names that check too.
- **The options.**

  | Option | Why it was or wasn't chosen |
  |---|---|
  | Text read from the page | Turned down. Any text can be the one that differs, such as a price, a count or a date, and that changes or moves to another row. It also puts words the page chose, a person's name among them, into a committed file. |
  | **The spec's own words that the row holds** | **Chosen.** The row is found by what the author called it, the words are already reviewed, and admission can check them. The cost: a row the spec doesn't name stays refused. |
  | A scope by role and name | Turned down. It needs no new field, but a `listitem`, an `article` and a plain `div` get no name, and a `row`'s name is all its text, so a changed count is drift. |
  | No change | Turned down. The app would have to add a name or a test ID first. |

- **Why the match looks inside the row.** Playwright joins an element's text nodes with nothing between them, so `<b>Sweet Basil</b><span>Water daily</span>` reads `Sweet BasilWater daily`, where `sweet basil` is no whole word. Most frameworks write rows with no white space between their elements. The spec's measurement, of two rows, each with an icon-only button:

  | Row | Generator before | `holds_value`'s match on the row | Match on the row or one element inside it |
  |---|---|---|---|
  | `<li class>`, white space between its elements | refused | 1 | 1 |
  | `<li class>`, no white space between them | refused | **0** | 1 |
  | `<div class>`, its name directly in the row | refused | 1 | 1 |
  | `<tr>` with no class, no white space | refused | **0** | 1 |
  | `<li>` with no class | refused | 1 | 1 |
  | The same `data-testid` in every row | refused | **0** | 1 |

  So `locators.css_query` keeps the elements that hold the words in their own text or in that of one element inside them. The words match by `locators.holding`, unchanged. `holds_value` keeps its match, since changing it could change what a committed script finds; its gap on such rows gets an issue of its own.
- **Choices.**
  1. *The words come from the spec, not from the page.* This keeps "never page text" as #58 wrote it, and gives up the rows the spec doesn't name. It is the choice most worth a review.
  2. *`expect` gives no words.* It holds the claims the checks verify, while `goal` and `steps` say what to do.
  3. *Admission checks the words.* Without that, "no page text enters the script" would rest on the generator alone. The check is in `admission.accepted`, which `admissible` ends with. The spec named `admissible`, but explore's look at whether a script is up to date calls only `accepted`, and a script that replay would refuse is never up to date (#216).
  4. *The match looks inside the row*, unlike `holds_value`'s, for the reason above.
  5. *A row is picked by a word of four characters or more.* Otherwise "the" or "1" can pick a row by chance: the spec's prototype bound one by "the 1". Shorter words narrow down what a longer one picks, and are written with it. The cost: a row the spec calls only "Tea" or "Ana" is refused until the spec gives a fuller name. A refusal is the safe side.
  6. *A bare tag may be a scope when it holds the words.* The generator leaves bare tags out because they name every element of their kind. The words remove that reason, and a plain table row has nothing else.
  7. *Heal never rebinds a row target, even if another locator finds the pick alone.* Once a row has gone, the last look-alike button is found alone by its class, so a wrong pick would press another row's control.
  8. *Heal also stops on a covered row target.* An `uncover` turn wouldn't change the target, but its request would carry the row's words. **The cost, a limit: a dialog over a row's control ends the run `inconclusive`, where the same dialog over any other target can be closed.**
  9. *The rule holds for `fill`, `select` and `fill_secret` too.* A scope changes none of their own checks. So a field in a table's row, whose label covers its center, is found by the row's words and filled by the #458 amendment's rule (`test_a_covered_field_is_found_by_its_rows_words`).
  10. *A run is at most 100 characters*, the longest string a heal already accepts in a locator, *and a list at most 64 runs.* A spec of 182 words shares 60 runs with a page of 17,205 words, so the second bound is there to have one, not to be met.
  11. *`holds_text` is a list of plain strings,* also for one run, so that a script has one form of it. A run names no step, unlike `holds_value`, so an object would add nothing.
- **Which row: every ancestor that holds more of the spec's words.** The spec let one scope hold one run, the longest first, from whichever ancestor held it. Strict replays on later pages of the same app showed that this can press another row's button, and so can its opposite, the nearest ancestor first. Each cell says whose button a real strict replay pressed on the later page, or that it drifted, with the locator the generator wrote on the first page (`test_a_later_page_ends_in_the_named_row_or_in_drift`; each other rule was planted in a scratch copy of the second build, `1bc80e01`):

  | Later page | The longest run alone (first build) | The nearest ancestor alone | The orchestrator's decision, to the letter | **Built** |
  |---|---|---|---|---|
  | A word of the spec beside the button, by chance, is later beside another row's: in a box, in a box with a small word ("from"), in a table's cell (3 pages) | the named row's | **another row's** | drift | drift |
  | Such a word is beside every button, and later not beside the named row's | the named row's | drift | drift | drift |
  | The same, with the rows in another order | the named row's | the named row's | the named row's | the named row's |
  | The row holds two of the spec's runs, and later one of them is in another row: "due today", "pending" (2 pages) | **another row's** | drift | drift | drift |
  | The spec names the heading over the rows, and later only another row there has a button: the named row is gone, or its button is (2 pages) | **another row's** | drift | drift | drift |
  | The named row is later in the other group | **another row's** | the named row's | drift | drift |
  | A word beside the button by chance, and a heading over the rows | **another row's** | **another row's** | **another row's** | drift |
  | The row's name is shorter than the word beside its button | **another row's** | **another row's** | **another row's** | drift |
  | The row's name has three letters: in a list, under a heading (2 pages) | **another row's** | **another row's** | **another row's** | drift |
  | Another group has a row of that name too | **another row's** | **another row's** | **another row's** | drift |
  | The row holds two such buttons, and has an id, or a class, of its own (2 pages) | **another row's** | **another row's** | **another row's** | drift |
  | **Another row's button was pressed, of 17 pages** | **12** | **10** | **7** | **0** |
  - *Planted again in the final source,* the three rules press another row's button on the same 12, 10 and 7 pages, and on 6, 6 and 1 of the 12 later pages added since (*Three more ways*, below).
  - *The decision:* two scopes, nested when they differ, the nearest and the one with the longest run; every run of the spec's words in each, not only the longest; and more drift as the accepted cost.
  - *What is built is stricter,* because the letter still pressed another row's button on seven of these pages. It scoped by two ancestors where a cell, a row and a group each hold more than the last, so the row was the one left out. And it kept only runs with a word of four characters, so "Bob" and "ivy" were left out.
  - *The rule.* Nothing on a page says which ancestor is the row: a word beside the button can be another row's tomorrow, a heading is every row's, and a class can go from one row to the next. So each ancestor, out to `<body>`, that holds a run no nearer one holds is a scope, by every run it holds, inside the next such one out. A scope that can't be written is never skipped: the control stays refused, as before.
- **Three more ways to another row's button, and what closes them.** A security review of `1bc80e01` replayed later pages on which that rule still pressed another row's button. The orchestrator's aim in answering it: a script that explore wrote ends in the named row or in drift, and where that can't be had, explore refuses the control, as it does today. More drift and more refusals are the accepted cost.
  1. *The look ended inside the row.* It went out to the nearest ancestor its css finds alone without words, which was meant to be the list. It can as well be a cell or a box in the row, and then nothing out from there was written, the row's name included. **Now the look always goes out to `<body>`, which is a scope like any other.** Each page is one of `test_a_later_page_ends_in_the_named_row_or_in_drift`:

     | First page, then the later one | Pressed at `1bc80e01` | Now |
     |---|---|---|
     | The button's cell has a class that a pending order's has; later that is Bob's order, not Alice's | **Bob's** | drift |
     | The same with a class of the row that is due; and with a cell whose `id` is made of its row's name (2 pages) | **the thyme's** | drift |
     | The list has one row, whose two such buttons are in a box; later only another plant's row is left | **the thyme's** | drift |
     | A menu with two such buttons is open in one row at a time | **the thyme's** | drift |
     | A row has a class of its own under a heading the spec names; later the other group's Alice has the class and all the words | **the other Alice's** | drift |
     | The cells have numbered `id`s, and the rows are later the other way round | refused at explore | the named row's |
     | The box around a row's two buttons has a class of its own, `overdue`, that later is another's | refused at explore | the named row's |

  2. *The name was beside the row.* In `<dt>Alice</dt><dd>pending [button]</dd>`, pair after pair, the list holds the name whichever row has the rest, so once Alice's order was shipped and Bob's was pending, the replay pressed Bob's. **Now explore refuses the lists it recognizes as having their names beside their rows.** Of an ancestor's children, the *rows* are those that hold a look-alike of the control: one of its tag and of the same classes, of those the grammar would write. The control is refused when a *name* holds a run that no nearer ancestor of the control's holds (`test_a_list_whose_names_are_beside_its_controls_is_refused`, 28 pages). There are three kinds of name:
     - *two or more children that aren't rows, alike in the same way or bare text, that take turns with the rows:* not all in one place among them, and one at least between two;
     - *two or more headings of one level, `dt`, `th`, or `tr` that hold one of these, with something else between two of them,* whatever their classes. They needn't take turns, because a group may have no rows. In a table, the other `tr` that aren't rows are names along with them. It is asked of children that aren't rows, and again of every heading, because a group's may hold a look-alike of its own; the one the control is in is never a name;
     - *in the nearest list, the first ancestor with two or more rows, each row of another tag than the control's own, or of another class that the grammar would write:* the row that an order's details are under, or a group's own row with a button. Rows told apart only by a class a tool made, or by a state such as `selected`, are of one kind.

     The first is the third build's. The other two, and comparing classes as the grammar would write them, came from a security review of `332a5d14`, which replayed 15 lists on which it still pressed another row's button, in runs that passed:

     | The list, on `332a5d14` | Pages | Now |
     |---|---|---|
     | The name's own row has such a button too, and is of another kind: an order over its row of details, a `<dt>` with a button, a group's row with a button (2 pages) | 4 | refused |
     | The same, all rows of one kind: bare expandable rows, a chat that names the writer once, a flat file tree | 3 | still pressed |
     | Only the named group has rows: under `<h3>`s, under `<tr><th>` rows with two people and with three, and with the empty group first | 4 | refused |
     | A class tells one name, or one button, from the others: a heading that says its order's state, a first `<dt>`, a class a tool made, a class no css can write | 4 | refused |

     Then the next security review, of `24c2205f`, found that a heading which holds a look-alike itself was a row, so the second kind never asked about it, and the third doesn't when the control's nearest list is inside its group, or when both rows are a bare `tr`:

     | The list, on `24c2205f` | Now |
     |---|---|
     | `<h2>To do [button]</h2>` over a `<ul>`, then `<h2>Done [button]</h2>` over another, with no element around either pair | refused |
     | A `<tr><th>To do</th><th>[button]</th></tr>` over each group's rows | refused |
     | `<dt>Alice [button]</dt>`, and a `<dd>` with two boxes that each hold such a button | refused |

     - *Why it is asked twice.* Asked only of all the headings, those with a look-alike among them, the rule loses a list it refused before: when each order's own row holds a `th`, the rows between two people's heads are heads too, so nothing is between any two (`a-table-head-over-rows-with-heads`). Asked only of the headings, it loses another, a `<tr><th>Orders</th></tr>` with the person in a plain `tr` under it (`a-name-in-a-plain-row-under-each-table-head`). `24c2205f` refused both, and they are tests now. So what the new question adds is only refusals.
     - *Why not the first rule the orchestrator wrote.* It asked for two or more such children wherever they are, and only in the nearest list, and it allowed a better rule with the same effect on the review's pages. Planted in a scratch copy, it refused 6 of the 19 later pages the second build had, all with their rows in groups under headings. It also refused every table whose rows have two such buttons with cells of text beside or between them, and it took a list with two such buttons to an order, whose nearest "list" is one order's box. The rule here refuses none of the 19 nor of those tables, and does refuse that list. Both refuse five of the review's six pages, and neither the sixth, a name whose cell spans its rows. The rule here misses one page that the other refuses, a line of names over a line of buttons.
     - *The first two kinds are looked for at every ancestor, not only in the nearest list.* So a heading over each group, with no element around the two, is refused too when the spec names the heading: it is a name beside its rows, one level out.
     - *Classes are compared by the binding engine's `stable`,* the same text as the generator's rule in JavaScript, so that what is alike here is what one css would find (`binding.STABLE`).
     - *It doesn't recognize every such list, and the search for more is closed.* The orchestrator decided so on 2026-12-24: one look at a page can't tell them all apart, and every rule refuses more. *What stays open* has the general limit.
  3. *A row inside the named row had the only button left.* "Delete the comment from Alice that says hello world" became `button.icon` in the `div.comment` that holds Alice's words. Once that comment had no button of its own and held Carol's reply, the replay deleted Carol's. So did a list inside a list's row, and a box with "Water today" in one (3 pages, `carol` and `seedlings` pressed at `1bc80e01`, drift now). **Now what is found in a row must be in no row inside it:** the nearest element around it that the scope's css matches must hold every run too, and the scope is the only one there that does (`locators.in_its_row`). This holds when every scope between the control and the row holds words, as explore writes them. With one between them that holds none, which only a person writes, the control can be in a row inside the row: `button.icon` in `div.body` in the named `li.plant` pressed a seedling's button once the plant's own was gone, in the review of `24c2205f`.
     - *It is asked of an element found alone, never used to choose one.* As a filter it would tell Alice's button from Carol's when both are there. But when Bob's comment says "hello world" and Alice's, inside it, says "thanks", the two together hold the words: Bob's is the row, Alice's one inside it, and a filter would leave Bob's button alone, where `1bc80e01` drifted. So a row and one inside it that both have the button are `ambiguous`, and explore refuses the control there, as before (`test_a_row_and_one_inside_it_each_with_the_button_is_drift_or_refused`).
     - *Every scope with row text is asked, not only the innermost,* as the decision has it: a box that holds "Water today" can itself be in a row inside the row.
     - *Explore writes no css that an element between the control and the scope has too,* since that one would be the nearer. A row whose css is all shared with a box in it is refused: a bare `<div>` whose button is in another bare `<div>`.
     - *A row's css names the row itself, so the loader refuses one that doesn't.* Explore writes only plain css, but a person can edit a script, and `closest` reads less than Playwright's css does. A row `> li.plant` in the scope `ul.plants`, or `li.plant, > li`, loaded at `332a5d14` and ended its replay `errored`; `:scope > li.plant` was drift on a page that had the row. So `css` beside `holds_text` may not start with a combinator, on its own, after a comma or in `:is()`, `:not()` or `:where()`, nor use `:scope` (`test_a_rows_css_starts_at_the_row`). Playwright's own pseudo-classes, such as `:visible`, were refused in every css locator before this amendment. A comma in `:has()` is read as any other, so `li:has(b, > i)` is refused though it is valid, which the message says, and `li:is(:has(b), :has(> i))` says the same.
     - *How it is asked:* by the binding engine, in the utility world, through the DOM's own `closest`, so the page's scripts can't answer. One level of it, since a Playwright `has` filter in another escapes every backslash again at each level.
- **What it costs: a harmless change can end `inconclusive`.** A replay drifts once any of those words is gone, though the named row and its button are as they were:
  - *in the row:* "Water the sweet basil, which is due today", once the row says "Due on Friday". Also a word that says nothing about the row: "Take the sweet basil from the shelf", once the row's note reads "1 left, of Kew" and not "1 left, from Kew";
  - *around it, anywhere on the page:* a heading the spec names is reworded, another row that the spec also names is gone, or a passing message that explore read with the rest is no longer there;
  - *in its markup:* each scope's css must still match, so a renamed class or another tag on any element that is a scope is drift too, and there are more of them now;
  - *a row inside it:* the first reply with the same button under the named comment.

  **A heal doesn't repair it:** a target found by its row's text gets no turn (choice 7), so the run ends `inconclusive` until explore runs again (`test_a_change_of_the_rows_other_words_ends_inconclusive`). An author can avoid the first two by leaving words that may change, and don't matter, out of `goal` and `steps` (DATA_MODEL §6).
- **And a control can stay refused.** What was explored at `1bc80e01`, then at `332a5d14`, and now:
  - *Of the 85 pages the second build's own tests and fixtures looked for a row on,* 58, 57 and 57. The one: a row holding 64 runs on a page that holds one more of the spec's words outside it, which is the 65th.
  - *Of 24 ordinary layouts of a list, written before measuring, each with 3 specs,* 54 of the 72, then 50, and 50 now. The four: rows of bare `<div>`s with the button in an inner bare `<div>`, for two of the specs (the third was refused before); and, for the spec that has the most words, a table whose groups are header rows, and a heading over each group with no element around either. Lists of bare `<div>`s in bare `<div>`s, `<dl>` pairs, a grid of cells, and a comment with a reply that has the button too were refused before and are now.
  - *None of those 50 has two headings of one level beside its list, which the second kind of name refuses.* So ten more pages were written, again before measuring, each with the same 3 specs. All 30 were explored at `332a5d14`, and 25 are now. The five, each when a heading holds a word of the spec that the row doesn't, a word such as "the" included:
    - a cart with an `<h2>` over its table and another, "Summary", after it, for all 3 specs;
    - an `<h2>` over the list and another after it, or over a section before the list, for the longest of the specs (2 pages).

    With a box around each heading and what is under it, or with an `<h1>` over the list, the cart is explored. A row that holds two headings of one level itself, such as a card with an `<h4>` for its name and one over its button, is refused too, found after those ten. The rule can't spare these as it is written: a cart and its summary look like Alice's orders and Bob's empty group. Asking for two rows beside the headings would spare them all and still refuse every page of the review of `332a5d14` that is refused now. It would then take a list whose groups have their rows in a box of their own, once one group is empty, and a list that has one such control. That trade is open.
  - *Nor does any of those 34 pages have two groups whose headings hold such a button.* So 17 more were written before measuring, each with the same 3 specs. 43 of the 51 were explored at `24c2205f`, and 34 now. The counts above are the same at both. The nine:
    - two groups one after the other with no element around either, as lists or as the rows of one table body, when a group's heading holds a word of the spec that the control's row doesn't, "the" included (8);
    - a heading with such a button over the list and a heading after it, for the longest of the specs (1).

    **The first is an ordinary page, and the spec can name one control on it without doubt:** "Water the sweet basil" is refused in a list under "Plants in the kitchen", for the "the" that both headings hold. Where the headings hold no button, it was refused before. With a box, or a `<tbody>`, around each group, every one of them is explored, and so is a page with one group.
  - *Nor do those 17 show a table whose rows each have a `<th>`,* with another row, such as a note, between two of them. Each such row counts as a heading, so the other items are names. "Water the sweet basil, not lemon thyme" got a locator there with `24c2205f`'s rule and is refused now, by the code review of `4b6be332`. "Water the sweet basil" is explored with both. An element around each group is no way out here. Leaving the other items out of the spec is.
  - *The third kind of name refuses a list whose rows differ by class,* striped ones included, when the spec has a word that a row of another class holds and the control's own row doesn't. "Remove the sweatshirt, which leaves the shorts and the cap" is refused in a striped table of four rows, and explored when all have one class. "Remove the sweatshirt" is explored in both.
  - *Going out to `<body>` made no ordinary page drift.* Each of the 24 layouts' scripts then met six later pages: the same rows, turned round, one added, one gone, another's state changed, its own state changed. Of 324 looks at `1bc80e01`, 14 drifted, and 13 of 300 at `332a5d14` and now, all of them once its own state had changed and the spec named the state. None found another row's button.
- **Generating** (`locator_generation._by_row_text`). It runs only when no kind found the element, alone, under a scope or under one holding a typed value, so every element that got a locator before gets the same one. The page is then asked once for its ancestors' text, and that text says only which of the spec's words are there: Playwright's own match and the identity engine, both in the utility world, decide what is found.
  - *The text is read as Playwright's text selectors read it:* no script or style, a submit button's value, and what an open shadow root holds. So a word that no scope could find isn't written, and none that one could is left out.
  - *An answer no element gives* leaves no locator, as a wrong shape does. That includes a date past the year 9999, which Playwright can't turn into one of Python's: at `332a5d14` a page that answered so ended explore with a `ValueError` (`test_a_page_that_lies_about_its_text_never_gets_another_rows_button`). The read of the element's own facts, one call earlier, has the same hole on `main` (#482).
  - *At a bound, nothing is written.* A control stays refused when an ancestor that holds more of the words holds over 64 runs or a word over 100 characters, when one of its words spells a bound value, when no css finds it alone by its words, when a shadow root keeps farther ancestors out of sight, and at the bounds below. A control in a subject's region is refused when an ancestor outside the region holds more of the words, such as a heading over it, since no locator of that target can look outside (`test_a_subject_whose_words_go_on_outside_its_region_is_refused`).
  - *Sixteen scopes, not sixteen ancestors.* The look counts the ancestors that hold more of the words, so depth alone refuses nothing here: a control in 200 boxes gets its locator, one with 16 scopes does, and one with 17 doesn't (`test_a_control_is_not_refused_for_its_depth_alone`, `test_a_row_is_looked_for_in_sixteen_scopes`). The check for copies has no bound on depth any more either (the #464 amendment above), so neither control needs a subject contract.
  - *1,048,576 characters read,* the ancestors' tags, ids and classes counted too. The text of nested elements counts again at each level, unless an ancestor holds nothing the nearer one doesn't, so a stack of plain wrappers costs little. A page of 8,000 short rows is within it.
  - *400 tries, shared with everything else.* When they run out while the row is looked for, nothing found so far in only a part of the row is kept: at `1bc80e01`, a control found in the scope that picks the row, but not yet in the whole, was, so the short words were lost and a later page got another row's button pressed. Every budget from 1 to 39 tries now ends in all the scopes or in a refusal (`test_out_of_tries_a_row_leaves_every_scope_or_nothing`).
  - *What a look costs.* Measured on an Apple M4 Pro at a load average of 17, with a spec of 182 words and the named row last: at 50 rows explore takes 0.2 s and one look of a replay 0.05 s, at 500 rows 0.5 s and 0.2 s, at 2,000 rows 2.5 s and 0.9 s, and at 4,000 rows 6.0 s and 2.2 s. In the same minutes `1bc80e01` took 2.1 s and 0.7 s at 2,000 rows, and refused 4,000. The largest page measured has 8,000 rows: with a short spec, 9.9 s and 4.0 s. At load averages of 40 to 50 every figure was about twice as high, so there one look at that page came near the 10 s of `resolve_seconds`. A look that passes them ends in drift. The rules for a list's names added nothing that shows: at load averages of 115 to 171, `332a5d14` and this source, in turn, took 0.2 to 0.4 s and 0.1 s at 50 rows, and 2.5 to 3.3 s and 1.0 s at 2,000. Asking the headings twice added nothing that shows either: at load averages of 28 to 67, `24c2205f` and this source, in turn, took 2.1 to 2.8 s and 0.8 to 1.0 s at 2,000 rows, as boxes and as the rows of a table that each hold a `th`.
- **Heal.** `heal._taken` ends the heal after its first look when any locator of the drifted target has row text at any level: `the target is found by its row's text, which a heal neither writes nor replaces, so no model was asked`. The heal-patch validator refuses row text in a locator a heal wrote, for a rebound or an added target, and any change to the locators of a committed target that has it, so a scripted repair and an edited proposal file are held to the same. A heal of another target leaves a row target as it was.
- **What stays open.** Each of the first five can press another control than the spec means, in a run that passes if its checks do. `test_a_later_page_that_still_ends_in_another_row` keeps pages of the first four, 17 in all, each a strict replay whose run passes, so that a change of them is seen.
  1. *Another row that comes to hold the words.* The named row must be gone, or its text another. Then a row need only hold each run somewhere, in any order and in any cell: `John` and `Smith`, two cells, are both in `Smith | Elton | St John`; `order` and `12` in `Order | 15 | $12.50`; `John Smith` in `John Smith Jr`, and in another person's note, "replaces John Smith". The words of a heading can come from a row too.
  2. *A name that no text says.* An image's `alt`, any other attribute and a field's value aren't read. When a row's name is only there, "Take the sweet basil from the shelf" leaves the script holding `from`, a word long enough to pick a row, and the replay presses the button of whichever row says "from". The same goes for a spec that calls the row by words the page doesn't show, when another long word of it is in that row alone by chance.
  3. *A name outside the control's own row.* **A word that only something outside the control's own row holds says nothing about which row it is, so a script that rests on one can press another row's button once the named row has changed.** Explore refuses the three kinds of list above, and no rule that looks at one page can refuse them all. Known examples: groups one after the other, each under a box that holds its heading and such a button side by side (found by the security review of `4b6be332`; with the button inside the heading itself, explore refuses), expandable rows all of one kind, or told apart only by a class a tool made or by a state, a chat that names the writer once, a flat file tree, a grid whose names are in a pinned column, tabs over one list, a filter's `<select>` whose options are the names, a side list of names, a cell that spans its rows (`rowspan`), a name over its column, a line of names over a line of buttons, and a list that has one record when it is explored.
  4. *A row in a row.* A row of another tag or class inside the named one, whose css isn't the scope's, once the named one has no button of its own. And a row around the named one, once the named one lacks some of the words and the one around it says them: a row's text is all the text in it, the inner row's name included. If the button's own box is no scope, the named one must have lost its button too. If it is one, as `p` holding `hello world` is, the named one can still have it.
  5. *Not about words.* The row's one icon button does something else now; and when the control is the only one of its kind in a row that has a class or an id, the grammar's css finds it there with no words at all, as before this amendment: `button.icon` in `tr.due` presses the button of whichever row is due.
  6. *A page that lies to explore's read* can hide some of the words. The scope then has fewer, and at explore still finds the element used.
  7. *Words that inline markup splits from the rest* count as whole words: `<b>Basil</b>ton` holds `basil`.
  8. *A script written without spaces between words.* A word is what Python's `\w+` reads, so such a sentence is one long word and gives one run, or a refusal past 100 characters. The row must hold the whole sentence between word breaks, so in practice the control stays refused. Spaces, quotes or other punctuation around the name in the spec make the name a word of its own, and it then needs four characters, so a name of three or fewer is refused there too.
  9. `aqa report` and `run.json` show the locator that found a target, and so the spec's words, as they show any other locator.
- **Checked at random.** A script outside the repository made random first pages, of eleven shapes of list with ids, classes, groups, headings, menus and rows in rows, explored a named row's button on each, and looked for it on five random later pages. At `24c2205f`, whose rules for a list's names have only been added to since, with three seeds: 659 locators and 3,295 looks, 28 of which found another row's button. In 27 the list had one such control when it was explored (item 3). In one it was the button of a row around the named one, which still had its own button but no longer said the word in that button's box (item 4); a test keeps that page now. At `1bc80e01`, with another seed: 125 locators, 625 looks and 25 such buttons, 18 of them not in item 3's case. The shapes are the author's, so this shows no rate for real pages.
- **Red.** Each test failed before the change it is for:

  | Commit | Command | Result there |
  |---|---|---|
  | `b0ac9169`, before the field | `pytest packages/core/tests/test_compiled_row_text.py` | 42 failed, 6 passed: `holds_text: unknown key` |
  | | `pytest packages/runner/tests/test_row_text.py` | 77 failed, 5 passed. Explore's failed on `click did not run: the button that waters the plant the spec names: no locator of the grammar finds the button element alone for an action`, and every replay because the script doesn't load |
  | | `pytest packages/runner/tests/test_row_text_heals.py` | 5 failed: the script doesn't load |
  | `bab1fea7`, before the list and the row rule | the same three | 48 failed, 7 passed; 92 failed, 23 passed; 7 failed |
  | `70c81423`, the list with the first build's rule | `pytest packages/runner/tests/test_row_text.py` | 33 failed, 82 passed. On 11 of the 16 later pages it had then, the replay pressed another row's button |
  | `850aac87`, with no words on the ancestor that ends the look | the same, on a later page where a class that only the pending order's row has is on Bob's | the replay pressed Bob's button |
  | `1bc80e01`, with only `_TRIES` read when a look starts, so that a test can lower it | the same | 30 failed, 109 passed. On nine of the 12 later pages added after it, another row's button was pressed, two were refused at explore, and the other 19 tests' locators lacked the outer scopes |
  | | `pytest packages/runner/tests/test_row_text_shapes.py` | 18 failed, 21 passed: nine lists with names beside their rows got a locator, with 11 tries left of the budget the row's own scope was missing, and a control 25 boxes deep was refused |
  | `332a5d14`, before the second and third kind of name | the same, whose lists are strict replays now | 14 failed, 47 passed: on 14 lists explore wrote a locator, and the replay pressed another row's button in a run that passed |
  | | `pytest packages/runner/tests/test_row_text.py` | 1 failed, 139 passed: the `ValueError`. The covered field's test came after, with #458 |
  | | `pytest packages/core/tests/test_compiled_row_text.py` | 8 failed, 62 passed: a row's css that names no row loaded |
  | `24c2205f`, before a heading with a look-alike was asked | `pytest packages/runner/tests/test_row_text_shapes.py` | 3 failed, 66 passed: on the three lists above the replay pressed another row's button, in runs that passed |
  | | `pytest packages/core/tests/test_compiled_row_text.py` | 9 failed, 63 passed: the message didn't say that a comma in `:has()` counts |
- **Green.** With the change, the same commands pass: 72 of the core file, 141, 69 and 7.
- **Planted faults.** 113, each planted alone on a copy of the branch, with its tests run before and after. Without a fault they pass.

  | Fault | What turned red |
  |---|---|
  | *Each run of the list, not only the first* | |
  | The match reads the first run alone | `test_a_scope_holds_words_in_its_own_text_or_an_elements_inside_it`, on a second run the row lacks; `test_a_later_page_ends_in_the_named_row_or_in_drift`, three pages |
  | The loader and admission see the first run alone, or the last alone (2 faults) | `test_no_check_reads_a_target_found_by_its_rows_text`, all 18 cases; `test_no_target_shares_a_text_checked_meaning_and_its_rows_text`; `test_a_script_holds_only_the_specs_own_words`, on `the second isn't` and `one of three is` |
  | Admission stops at the first run the spec says | `test_a_script_holds_only_the_specs_own_words`, the same two |
  | The validator compares the first run alone | `test_a_heal_keeps_a_row_targets_locators`, on `other words later in the list`, `a run less` and `a run more` |
  | Explore looks for a bound value in the first run alone | `test_explore_never_scopes_a_row_by_a_bound_value`, on `the row's second run` |
  | A replay's start does | `test_a_replay_of_a_row_text_that_spells_a_bound_value_doesnt_start` |
  | *Which row* | |
  | The longest run alone; the nearest ancestor alone; the decision to the letter (3 faults) | `test_a_later_page_ends_in_the_named_row_or_in_drift`, as in the table above |
  | Two scopes only, the nearest and the outermost | `test_a_later_page_ends_in_the_named_row_or_in_drift`: another row's button on 12 pages |
  | The longest run of each scope alone | `test_a_later_page_ends_in_the_named_row_or_in_drift`: another row's button on eight pages; `test_every_run_of_the_specs_words_the_row_holds_is_written`, five cases |
  | Runs without a word of four characters left out | `test_a_later_page_ends_in_the_named_row_or_in_drift`: another row's button on two pages; `test_every_run_of_the_specs_words_the_row_holds_is_written`, on `short` |
  | Short words pick a row; a rule of five characters (2 faults) | `test_a_row_the_spec_doesnt_tell_apart_stays_refused`, three cases, and `test_one_word_of_a_run_has_four_characters`; `test_one_word_of_a_run_has_four_characters`, two cases |
  | The look ends at the first ancestor its css finds alone | `test_a_later_page_ends_in_the_named_row_or_in_drift`: another row's button on six pages |
  | `<body>` is left out | `test_a_row_is_held_to_what_the_page_says_right_in_its_body` |
  | The look ends at 16 ancestors; a box that holds no more is counted as text again (2 faults) | `test_a_control_is_not_refused_for_its_depth_alone`, both depths, and 200 |
  | 17 scopes are written; 16 are refused (2 faults) | `test_a_row_is_looked_for_in_sixteen_scopes`, on 17 and on 16 |
  | Out of tries, what a part of the row found is kept | `test_out_of_tries_a_row_leaves_every_scope_or_nothing` |
  | A scope no css finds alone is skipped | `test_a_row_the_spec_doesnt_tell_apart_stays_refused`, on `a word no css finds alone`; `test_no_run_is_left_out_for_a_dropped_scope` |
  | Every ancestor is a scope, also one that holds no more | `test_the_named_rows_button_is_found_whatever_the_row_is_made_of`, all six; `test_a_farther_ancestor_that_holds_no_more_is_no_scope` |
  | The bare tag first | `test_a_rows_own_css_comes_before_its_bare_tag` |
  | The control is looked for in the part that picks the row, not then in the whole | `test_a_later_page_ends_in_the_named_row_or_in_drift`: another row's button on one page |
  | A scope isn't counted before it is kept | `test_a_row_is_found_by_the_first_css_that_finds_it_alone` |
  | *A name beside its row* | |
  | Such a list is taken | `test_a_list_whose_names_are_beside_its_controls_is_refused`, all 28: another row's button; `test_a_heading_beside_its_list_is_a_name_beside_its_controls` |
  | Two of a shape are enough, wherever they are; or when they aren't all in one place (2 faults) | `test_a_later_page_ends_in_the_named_row_or_in_drift`: two pages are refused at explore; `test_text_around_a_list_that_is_no_rows_name_refuses_nothing`, five cases and four |
  | They may all be in one place; one of a shape is enough (2 faults) | the same test, on `cells-between-two-buttons` |
  | Nothing takes turns | `test_a_list_whose_names_are_beside_its_controls_is_refused`, eight lists |
  | Bare text is no name | the same test, on `names-with-no-element-of-their-own` |
  | Any element of the control's tag is a look-alike | `test_a_later_page_ends_in_the_named_row_or_in_drift`: two pages are refused; `test_text_around_a_list_that_is_no_rows_name_refuses_nothing`, all eleven |
  | The nearest list alone is asked | `test_a_list_whose_names_are_beside_its_controls_is_refused`, on `two-buttons-to-an-order` and two of the lists of the review of `24c2205f`; `test_a_heading_beside_its_list_is_a_name_beside_its_controls` |
  | A row of another kind is no name | `test_a_list_whose_names_are_beside_its_controls_is_refused`, three lists |
  | Any other row is a name; or one of another kind in any list, not the nearest alone (2 faults) | `test_text_around_a_list_that_is_no_rows_name_refuses_nothing`, on `a-row-in-another-state`, and on `a-box-with-such-a-button-beside-the-list` |
  | Headings must take turns too; or have a row between two of them (2 faults) | `test_a_list_whose_names_are_beside_its_controls_is_refused`, ten lists, and `a-first-table-head-with-no-orders` |
  | Two headings are enough, with nothing between them | `test_text_around_a_list_that_is_no_rows_name_refuses_nothing`, on `two-notes-before-the-rows` and `a-comment-between-two-notes` |
  | A comment between two headings counts | the same test, on `a-comment-between-two-notes` |
  | Other text needn't take turns either, of what isn't a row, or of every child (2 faults) | `test_a_later_page_ends_in_the_named_row_or_in_drift`: two pages are refused; `test_text_around_a_list_that_is_no_rows_name_refuses_nothing`, all eleven; `test_a_control_that_is_a_heading_itself_is_not_its_own_rows_name` |
  | A heading that is a row is no name | `test_a_list_whose_names_are_beside_its_controls_is_refused`: another row's button on the three lists of the review of `24c2205f` |
  | Headings are asked only along with those that are rows | `test_a_list_whose_names_are_beside_its_controls_is_refused`, on `a-name-in-a-plain-row-under-each-table-head` and `a-table-head-over-rows-with-heads` |
  | The plain rows beside table heads are no names | the same test, on the first of those two |
  | The control's own heading is a name | `test_a_control_that_is_a_heading_itself_is_not_its_own_rows_name` |
  | A table row with a head is no heading; any table row is one (2 faults) | `test_a_list_whose_names_are_beside_its_controls_is_refused`, the six lists with table heads; two of those lists, and `test_text_around_a_list_that_is_no_rows_name_refuses_nothing` on `a-tables-first-and-last-rows` |
  | Any class but a state's tells two apart; one past the first 16 does (2 faults) | `test_a_list_whose_names_are_beside_its_controls_is_refused`, on `a-class-a-tool-made` and `a-class-no-css-writes`, and on `a-class-past-the-ones-tried` |
  | Classes count in the order they are written | the same test, on `classes-in-another-order` |
  | A state does | `test_text_around_a_list_that_is_no_rows_name_refuses_nothing`, on `a-row-in-another-state` |
  | A heading's class does; a table row's does (2 faults) | `test_a_list_whose_names_are_beside_its_controls_is_refused`, on `a-heading-in-a-state` and `a-first-term-with-a-class`, and on `two-table-heads-with-no-orders` |
  | *A row inside the row* | |
  | The control may be in a row inside the row | `test_a_later_page_ends_in_the_named_row_or_in_drift`: another row's button on two pages; `test_a_row_and_one_inside_it_each_with_the_button_is_drift_or_refused` |
  | It is asked before it is counted, so it chooses between two | that test: Bob's button |
  | A scope may be in a row inside the row; or is asked before it is counted (2 faults) | `test_a_later_page_ends_in_the_named_row_or_in_drift`: another row's button on one page each |
  | Any element around it that the css matches will do | `test_a_later_page_ends_in_the_named_row_or_in_drift`: another row's button on three pages; the test of two buttons |
  | An element is the nearest to itself | `test_a_row_no_css_tells_from_a_box_inside_it_is_refused` |
  | Explore writes a css that a box inside has too | `test_a_scope_is_found_by_what_no_box_inside_it_shares` |
  | *The bounds* | |
  | More than 64 runs are cut to 64 | `test_a_row_that_holds_more_runs_than_the_format_takes_is_refused`, on 65 |
  | A word past 100 characters is left out | `test_a_row_the_spec_doesnt_tell_apart_stays_refused`, on `past the bound, and another` |
  | A run past 100 characters is cut | `test_a_run_past_the_bound_is_held_in_runs_that_overlap` |
  | Text past the bound is ignored; it is read in part (2 faults) | `test_ancestors_text_is_read_whole_or_not_at_all` |
  | *What is read and matched* | |
  | The match reads the row as a whole, as `holds_value` does | `test_the_named_rows_button_is_found_whatever_the_row_is_made_of`, four cases; `test_a_scope_holds_words_in_its_own_text_or_an_elements_inside_it`, four; `test_a_replay_presses_the_named_rows_button`, on `reordered` |
  | The match reads the elements inside the row and not its own text | `test_the_named_rows_button_is_found_whatever_the_row_is_made_of`, on `its-own-text`; `test_a_scope_holds_words_in_its_own_text_or_an_elements_inside_it`, two cases |
  | Elements that touch are read as one word | `test_the_named_rows_button_is_found_whatever_the_row_is_made_of`, five cases; `test_every_run_of_the_specs_words_the_row_holds_is_written`, five; `test_a_later_page_ends_in_the_named_row_or_in_drift`, all 31 |
  | Scripts and styles are read; a button's value isn't; a shadow root's text isn't (3 faults) | `test_a_rows_words_are_read_as_a_scope_finds_them`: three cases, two, and one |
  | Ancestors past a shadow root aren't missed | `test_a_row_past_a_shadow_root_leaves_no_locator` |
  | The element a scope finds isn't compared with the one used | `test_a_page_that_lies_about_its_text_never_gets_another_rows_button`, all six: another row's button got a locator |
  | The page's answer isn't checked | `test_a_page_that_lies_about_its_text_never_gets_another_rows_button`, on `it-isnt-text` |
  | Only an answer of another shape is refused, not a date Python can't read | the same test, on `it-is-a-date-past-the-year-9999` |
  | *Who may be found by it* | |
  | An assertion gets row text | `test_only_a_steps_target_whose_text_nothing_checks_is_found_by_its_row`, on `an assertion`; `test_explore_finds_no_checks_target_by_its_row` |
  | A negative check does | `test_explore_notes_no_absence_by_its_row` |
  | A target found by its row serves a later check | `test_a_target_found_by_its_row_serves_no_assertion_of_its_meaning` and `test_a_target_found_by_its_row_serves_no_negative_check_of_its_meaning` |
  | An action of a text-checked meaning gets row text | `test_only_a_steps_target_whose_text_nothing_checks_is_found_by_its_row`, on `a meaning whose text is checked`; `test_explore_finds_no_target_by_its_row_whose_text_a_check_reads` |
  | The loader lets a target share a text-checked meaning | `test_no_target_shares_a_text_checked_meaning_and_its_rows_text` |
  | The loader lets a check read a row target; or `model_verify` alone (2 faults) | `test_no_check_reads_a_target_found_by_its_rows_text`: all 18 cases, and its three of `model_verify` |
  | Row text comes before a typed value | `test_a_value_the_run_typed_comes_before_the_specs_words` |
  | A scope `drop` names is tried | `test_no_run_is_left_out_for_a_dropped_scope`; `test_explore_never_scopes_a_row_by_a_bound_value` |
  | Only a click's target is found by its row; a covered field takes no fill, or only with all eight points free (3 faults) | `test_a_covered_field_is_found_by_its_rows_words` |
  | *Whose words* | |
  | Admission: no word check; the entries read as one text; `expect` counts (3 faults) | `test_a_script_holds_only_the_specs_own_words`: its seven refusals, the two `across` cases, and `in expect alone` |
  | The generator takes words from `expect`; it takes none from `goal` (2 faults) | `test_explore_refuses_a_look_alike_the_spec_doesnt_tell_apart`, on `named in expect alone`; `test_a_look_alike_is_explored_by_the_specs_words_then_replays`, both cases |
  | *Heal* | |
  | No stop | `test_a_drifted_row_target_ends_the_heal_and_asks_no_model`, both cases; `test_a_change_of_the_rows_other_words_ends_inconclusive`; `test_a_heal_by_vision_alone_of_a_row_target_sends_no_screenshot`; `test_a_row_text_in_any_locator_at_any_level_ends_the_heal` |
  | The stop comes after the covered turn; it looks at the first locator alone (2 faults) | `test_a_drifted_row_target_ends_the_heal_and_asks_no_model`, on `covered`; `test_a_row_text_in_any_locator_at_any_level_ends_the_heal` |
  | A scope's scope isn't looked at | the five tests of *No stop*; `test_a_heal_keeps_a_row_targets_locators`, all eight cases |
  | The validator lets a heal write row text; or looks at the locator itself and not its scopes (2 faults) | `test_a_heal_writes_no_row_text`; `test_a_heal_adds_no_target_found_by_its_rows_text`; `test_a_heal_keeps_a_row_targets_locators`, two cases |
  | The validator lets a row target's locators change | `test_a_heal_keeps_a_row_targets_locators`, all eight |
  | *The format* | |
  | No bound of 100; no bound of 64; an empty list (3 faults) | `test_malformed_row_text_is_rejected`, a case each |
  | `null` is written in a full dump | `test_a_script_without_it_is_written_as_it_was` and `test_a_script_with_it_is_written_with_it_and_reads_back` |
  | Any spelling, normalized or not | `test_malformed_row_text_is_rejected`, four cases |
  | A row's css may start anywhere; only the start of the whole css is held to it; `:scope` is taken (3 faults) | `test_a_rows_css_starts_at_the_row`: all nine cases, four and two |
  | A comment, a string or an escape is read as css | the same test, two cases; `test_a_rows_css_may_be_any_other_css`, on a title that holds `> :scope` |
  | Any css is held to it, with no row's text | `test_a_rows_css_starts_at_the_row`, all nine cases, each of which also loads its css without row text |
- **Consequences.** `schema_version` stays 1. The format refused the field until now, so no committed script has it, and nothing changes for a script without it: not how it loads, is written, is admitted, resolves or may be healed. That includes its dump in full, nulls written: the field is left out of it when it isn't given (`exclude_if`), since `canonical_hash` of that dump is how a benchmark's rebinding patch names its script. The first build wrote `"holds_text": null` there, and GitHub's run of the benchmark harness's tests failed on `rebinding base hash is stale` (LAB_NOTES, 2026-12-24). No change to a prompt, a tool, the snapshot, a tool result, the healer's requests or a cassette: no cassette held a refusal of the grammar that could now turn into a click. The refusal's words are the same. `TargetUses` takes the words as an optional argument, empty by default, which only `Attempt.uses` gives. No model call, dependency, paid resource or tenant surface. Tests: `packages/core/tests/test_compiled_row_text.py`, `packages/runner/tests/test_row_text.py`, `test_row_text_shapes.py` and `test_row_text_heals.py`, on `tests/fixtures/pages/rows/plants.html`.

## Amendment (2026-12-24): a label is found by its `for`, also from the box that shows only it (#463)

Two changes. A `<label>` whose `for` is one stable identifier gets the locator `label[for=price_asc]`. And a click that is refused on a box means the label in it, when that label is all the box shows. So a choice whose own control isn't drawn at all can be made through its words. This adds to the sentence "Attributes are `name` and `type` only" of the 2026-10-02 amendment, "generating locators", which stays as written there. DATA_MODEL §7 holds the rules (*Stable*, *Structure*, *A click on a box that shows only its label*).

**Who chose.** The choices are the factory's, of 2026-12-24: its intake's, its spec writer's and its orchestrator's, made under the maintainer's general go-ahead of 2026-12-22 to finish M3, which ADR-0024's #371 amendment quotes. The orchestrator chose where `for` goes (choice 2) and that a click on such a box means the label (choice 5). On 2026-12-25, after a security review, it decided that the words the model read must be the label's own (choice 6). **The maintainer is told of the choices and hasn't reviewed them.**

- **What failed.** In a store's sort list each option is a control with `display: none` and a label that is like the other rows' but for its `for`. The control is in no accessibility tree and stays refused, as the #409 amendment says. The label has no role, the `label` kind of locator finds a control and not a label, and nothing else told the rows apart. A second cause showed only when the first was fixed. Playwright's snapshot folds a box that holds nothing but a box of text (`inlineTextIntoGeneric`, 1.63.0), and the outer one keeps the ref. So the row reads `- generic [ref=e19]: Lowest price first`, `e19` is the row's `<div>`, and neither the navigator nor the healer is offered the label. The refusal was `no locator of the grammar finds the div element alone for an action`. Had the `<div>` had a locator, the click would have gone to its center, which in a row wider than the label chooses nothing.
- **Choices.**
  1. *How the label is found.* (1) By its `for`. (2) By its own text, which needs a new kind of locator and finds an action's target by words the page wrote. (3) By its control, which is found hidden and clicked through its label. That undoes the #409 amendment's rule for `display: none`. **Chosen: 1.**
  2. *Where `for` goes among the structure candidates.*

     | Place | What it does | |
     |---|---|---|
     | **With `name` and `type`, before the classes** | A `for` says which option the label is, and a class may say only which one is chosen now. It is also tried before a label with many classes spends the 400 tries on them | **Chosen** |
     | After the classes, before the bare tag | A label that a class finds today keeps its locator. But of two options, the one not chosen can be the only label with its class. It is then found as "the one not chosen", which presses the wrong label once the page starts with the other option chosen | Turned down |
     | After the bare tag | The same fault, and a page's only label stays `label`, which drifts once there is a second one | Turned down |

     `stable` doesn't close that gap: it refuses a class that is a plain state word, such as `selected`, and not `chosen-row`. What the chosen place costs, for a target explored or healed from now on (a committed script keeps its locators):
     - **A label that a class of its own finds today gets `label[for=…]` instead, and drifts when the id is renamed, not when the class is.**
     - A label that its test ID or id alone finds today gets `label[for=…]` as a second locator. A replay needs both to agree, so it drifts when either is renamed.
     - An element that a class of a label around it scopes today is scoped by that label's `for` instead.
     - A `for` that two labels share is tried under every scope before the first class. So it can end up under a scope where a class alone would do, and near the 400 tries the label can lose the class locator it gets today.
  3. *Which values are written.* (1) A rule of its own for a `for`. (2) `stable`, as for an `id`. **Chosen: 2**, written without quotes. Nothing is escaped, quoted or cut, so what a page writes can't end the selector or add to it. Only a label's `for` is read. One that can't be written, whatever its length, costs the label nothing else.
  4. *Whether the control is asked about.* (1) Yes: the label must name a control that is there. (2) No. **Chosen: 2.** A click on a label does what the page does, as a click on any element does. The catch: a label whose `for` names nothing gets the locator too, and the step completes with nothing chosen, so only the spec's checks notice. One whose control submits a form submits it.
  5. *The box that shows only its label.*

     | Way | What it gives | What it costs |
     |---|---|---|
     | Only a label with a ref of its own | No second rule | The list this began with stays refused: a label has a ref of its own only when its row draws something else too |
     | **A click on the box means the label** | The list, in explore and in heal | A ref on one element can mean another, so the rule must say when, and one more read of the page when a box is refused |
     | An action may take a part's ref | The label, once the model asks for the box's parts | Explore only, for the healer has no such tool, a turn more, and another tool text for the model |
     | A locator for the box | No second rule | The click goes to the box's center and misses the label |

     **Chosen: the second.** "Actions take snapshot refs only" (the #53 P19 amendment) still holds: the ref is the snapshot's.
  6. *When a box means its label.* (1) The snapshot's line says so. (2) The page says so. (3) Both. **Chosen: 3.** The line alone can't: two labels side by side, or a label with other text, read as one text, `PickNext`. The page alone can't either: a row with a named image, which the model was shown, holds one label too. So the line has no name and ends in its text, with none under it, and **that text is the label's own words, all of them and nothing else**. And one read of the box finds exactly one visible `<label>` in it at any depth, whose rendered text is all of the box's. Outside the label it finds no visible control, no text that a style sheet writes, no open shadow root and no `<slot>`, in at most 1,000 elements. Something undrawn doesn't count unless the snapshot has words for it, nor does an image with no name, which the snapshot leaves out. One undrawn thing outside the label counts all the same: what a style sheet writes before or after an element with `display: none`, even when the snapshot has no words for it, as for a `counter()`.

     **How the words are compared (2026-12-25).** The first build asked only that the line ended in some text, and compared what the box and the label draw. The security review of `846aa0bb` showed that the snapshot reads more than is drawn, so a click by the word `Subscribe` could press the label `Delete my account`, in explore and in a heal that ended `drift_consistent`:

     | In the row, outside its label | What the snapshot gave the row |
     |---|---|
     | `::before` or `::after` text of an element with `display: none`, the control too | `Subscribe Newest first` |
     | The same text with `visibility: collapse` | `Subscribe Newest first` |
     | Text in a `<canvas>` or a `<video>`, or that a script puts in a `<br>` or an `<img>` | `Subscribe Newest first` |
     | `aria-owns` on the row, naming a label elsewhere | `Newest firstDelete everything` |
     | Any of the first three, and an `aria-owns` elsewhere that claims the row's label | `Subscribe`, and none of the label's words |

     (1) Refuse each of these by itself: a style sheet's text whoever draws it, text that isn't drawn, `aria-owns` in the box. (2) Compare the words that the model was given with the label's. **Chosen: 2**, the orchestrator's rule, as this build wrote it. It needs no list of what Playwright reads, which could miss a case or change with its version. It also refuses what (1) doesn't: a label of whose words an element elsewhere claims a part, so that `Anything but the Newest first` reads `Newest first`, and a label whose words changed between the look and the comparison. That comes once, before the locators are written, and isn't repeated at the press. A style sheet's text outside the label counts whoever draws it now, as in (1).
     - The label's words are those it draws, with the text of its own `::before` and `::after` when each is one plain string. White space isn't compared, nor is letter case, which a style sheet can change (`text-transform`).
     - The words that the model was given have been scanned for secrets, and the comparison is in the browser. So no value the run binds reaches Playwright by it.
     - What it costs: a box keeps its refusal when the snapshot gives the label other words than the comparison takes from it. A `<br>` in the label does that, since the snapshot puts no space between the two lines (`Newest firstof all`). So do a soft hyphen, and a picture or a quote in the label's own `::before`. So does text that a style sheet writes on an element inside the label, such as a ` *` after a `<span>` or an icon font's glyph: the snapshot reads it, and the comparison adds only the label's own `::before` and `::after`.
     - What stays open is the same for any ref, a label's own included: a page whose accessibility tree says other than what it draws can mislead the model.
  7. *When the label is asked about.* (1) First. (2) Only once the box itself is refused. **Chosen: 2**, so no bind that works today changes. **What that leaves (#497):** a row with a locator of its own, such as a test ID, is still clicked at its center. When the row is wider than its label, the step runs and nothing is chosen. A heal does the same: a label whose row has gained a test ID is rebound to the row, and if no check notices, the run ends `drift_consistent`. `main` does so too.
  8. *Which calls.* (1) Every one that takes a ref. (2) Clicks. **Chosen: 2**: explore's `click`, and the rebind of a committed click.
     - A `fill`, a `select` and a check keep the box. A check reads the element that was picked, and the label's place and style aren't the box's.
     - So does a drifted click whose target a check reads too, since the rebind would change what the check reads. The cost: an option that is clicked and checked through one target isn't healed from such a row, as today.
     - So does a click that a heal inserts, and the rebind of one. No committed locator vouches for it, and #475 is open on what it may press.
     - So does a point of vision fallback. On the words it finds the label already, and beside them it says nothing about it.
  9. *What is judged from then on.* (1) The box. (2) The label. **Chosen: 2.** The generator, a subject's region and part, the check for copies, the anchor of a side-effect step and the #442 amendment's rule all get the label, as an element with no ref of its own. A label that is refused is refused in the words that one with a ref gets. When there is any doubt whether the box means a label, the box's own refusal stands, word for word. A heal's basis says `element`, as for a point of vision fallback. No field says that the pick was a box.
- **What nothing here knows.** The control isn't in the accessibility tree, and no check reads a checked state. So neither its `aria-checked`, nor a check that an option is selected, nor a replay can tell that an option is already chosen. A replay clicks every time: a radio stays chosen, and a checkbox toggles. The spec's own checks prove the outcome.
- **`side_effect`** is decided by the network, as for any click: a click whose control posts a form is `true`, whatever `finish` agreed. What it doesn't see is what it doesn't see for a button: a choice kept in the browser, or sent by `GET` over plain http.
- **Limits.**
  - A label still has no ref to be picked by when it has text beside it in its box, when it is one of two inline labels there, or when its box has a name, such as a table cell, whose name is its text.
  - A label with no `for`, such as one that wraps its control, or with one that is generated, has a dot or is like `option1`, is found only as before: by a test ID, an id, a class or, by the #434 amendment, its row's words.
  - A number after a hyphen counts as stable, as in an `id`: `item-48213` is written.
  - Which control has the id is the page's to say, at each run. Nothing compares it with the one that was explored.
  - A `fill` or a `select` aimed at such a label now finds it, and then does what it does on a label with a class of its own. A `fill` writes nothing and fails. A `select` goes through to the label's `<select>`, since Playwright's `select_option` follows a label.
- **Red.** The tests as committed before the rule for a box, at `51107147`, on macOS: `.venv/bin/pytest packages/runner/tests/test_label_for.py`.
  - With the source of `4b6be332`, before either change: 28 of 64 failed, each with what that source says or writes: `the label element` or `the div element` in the refusal, or `label.plain-row` as the locator.
  - With the source of `105451fd`, which writes the `for` and doesn't have the rule for a box: 14 of 64 failed. Every click on the box was refused with `the div element`, the heals ended `inconclusive`, and in the gate's test the healer had nothing to offer, so the step drifted and never came to the gate.
  - For the words that the model read, the tests of `e29a8ac1` with the source of `846aa0bb`: 16 of 80 failed. Each heal by other words than the label's ended `drift_consistent`, with the label pressed.
- **Green.** With all of it, at `285e144e`, the same command passes: 80 of 80. At `8bfd99e5`, before the words were compared, so did, one file at a time, `test_label_clicks.py` (58), `test_label_click_runs.py` (94), `test_rebind_presses.py` (133) and the three cassette files (20, 3 and 15), none of them changed, and `test_row_text_heals.py` (10), which holds three new tests: a click is never healed onto the button that a row's words find for another step, and a heal onto the same button in another row still goes through. They hold what the #434 and #442 amendments do together, and passed before this change too.
- **Planted faults.** 46, each planted alone in a copy, with tests of `test_label_for.py` that it can reach, on macOS. All of them pass without a fault. The generator's nine, and the eleven of *Who is asked, and when* and *What a heal judges* that aren't marked, were planted at `218b3c9a`. The other 26, at `5728081c`, take the place of 19 of the first 39, since that commit changed the code those were planted in. Two faults turned nothing red at first, and each has a test or a page now: a page that breaks the reading, and white space. In the table, `shows_only`, `may_show_more`, `changed_after` and `other_words` are the tests named in full where they come first.

  | Fault | What turned red |
  |---|---|
  | *The generator* | |
  | No candidate for a label's `for` | 24 tests: those that are red with `4b6be332`'s source, but for the four of them that are about a box and weren't run here |
  | `stable` isn't asked | `test_a_for_that_isnt_one_stable_identifier_is_never_written`; `test_a_label_with_no_for_to_write_keeps_its_class`, on `option1` |
  | `for` comes after the classes | `test_a_labels_for_comes_before_its_class_and_its_tag`; `test_a_labels_for_follows_what_already_names_the_label`, both cases; `test_an_option_is_found_as_itself_and_not_as_the_one_not_chosen` |
  | `for` comes after the bare tag | the same three, `test_a_labels_stable_for_is_written` and `test_a_pages_only_label_is_found_by_its_for` |
  | Any element's `for` is read | `test_no_other_elements_for_is_read` |
  | A `for` is read whatever its length and characters | `test_a_for_that_cant_be_read_costs_the_label_nothing` |
  | A label's `for` isn't a scope | `test_an_element_in_one_of_two_labels_is_scoped_by_the_labels_for` |
  | `drop` isn't asked about the candidate; or about the scope (2 faults) | `test_a_for_that_spells_a_bound_value_never_reaches_playwright`, a case each; for the first, also two tests that see the candidates through `drop` |
  | *What a box may show* (at `5728081c`) | |
  | Of two labels, the first is meant | `test_a_box_that_may_show_more_than_its_label_is_refused_as_a_box`, on `a-label-in-the-label` |
  | A label that isn't drawn counts | `test_a_click_on_a_box_that_shows_only_its_label_means_the_label`, on `an-undrawn-label` |
  | Other text that the box draws is allowed | `test_a_box_that_changed_after_the_model_looked_is_refused_as_a_box`, on `another-text` |
  | A style sheet's text outside the label isn't asked about; that of the box itself isn't (2 faults) | `changed_after`, on `a-text-of-the-rows-style` |
  | A style sheet's text counts when it isn't drawn; when it is hidden; when it is empty (3 faults) | `shows_only`: `an-undrawn-text-of-the-rows-style`, `a-hidden-text`, `an-empty-text-of-the-rows-style` |
  | A control isn't asked about | `changed_after`, on `its-control` |
  | A control that isn't drawn counts | `shows_only`, and the first list's case of `test_a_choice_that_isnt_drawn_is_explored_by_its_label_then_replays` |
  | A slot isn't asked about; an open shadow root isn't; 1,001 elements are taken (3 faults) | `may_show_more`: `a-slot`, `a-shadow-root`, `1001-elements` |
  | The box is read in the page's world | `shows_only`, on `a-page-that-lies` |
  | *What the model read* (at `5728081c`) | |
  | The words aren't compared | `other_words`, which is `test_a_box_whose_words_arent_its_labels_is_refused_as_a_box`; ten of the 13 cases of `test_a_click_is_never_healed_onto_a_label_by_other_words_than_its_own`, the other three holding a style sheet's text outside the label, which is refused by itself too; `changed_after`, on `other-words` |
  | The text of the label's own style isn't among its words; it isn't spaced as the snapshot spaces it; it keeps its quotes (3 faults) | `shows_only`: `text-of-the-labels-style` and `a-box-of-the-labels-style`, the second alone, both |
  | Such a text counts when it collapses | `other_words`, on `of-the-labels-style-that-collapses` |
  | Letter case is compared; white space isn't collapsed (2 faults) | `shows_only`: `capitals-of-the-labels-style`, `white-space-the-labels-style-keeps` |
  | The quotes that the snapshot puts around a text are read as the text's | `shows_only`, on `words-the-snapshot-quotes` |
  | The line's name isn't asked about; the lines under it aren't (2 faults) | `may_show_more`: `a-row-with-a-name`, `images-with-names-and-a-label-with-no-text` |
  | *Who is asked, and when* | |
  | A page that breaks the reading ends the call in Playwright's words (at `5728081c`) | `test_a_page_that_breaks_the_reading_of_a_box_leaves_its_refusal` |
  | The rule serves the rebind of a click that a heal inserted (at `5728081c`) | `test_a_heal_of_a_click_a_heal_inserted_keeps_the_box` |
  | The box is clicked, not the label | `shows_only`; `test_a_choice_that_isnt_drawn_is_explored_by_its_label_then_replays`, on the first list; `test_a_label_that_is_all_its_row_draws_is_clicked_by_the_rows_ref` |
  | The label is asked about before the box, in explore; in a heal (2 faults) | `test_a_row_with_a_locator_of_its_own_is_clicked_itself`; `test_a_heal_binds_a_row_with_a_locator_of_its_own`, both cases |
  | The rule serves a `fill` and a `select`; a check and a note for absence (2 faults) | `test_every_call_but_a_click_keeps_the_box` |
  | In a heal it serves a check, and a click whose target a check reads; a click that the heal inserts (2 faults) | `test_a_heal_of_anything_but_a_committed_click_keeps_the_box`: the first two cases, the third |
  | *What a heal judges* | |
  | The box is judged in the label's place | `test_a_side_effect_click_is_healed_onto_a_label_a_committed_locator_finds` |
  | The label isn't judged | `test_a_row_is_never_healed_onto_the_label_of_what_another_step_presses` |
  | What was said of the box's region is kept | `test_a_box_outside_the_region_says_nothing_of_the_label_inside_it` |
  | The read of the box has no bound | `test_a_box_the_page_never_answers_for_is_refused_as_a_box` |
- **Consequences.** No change to the compiled format, the loader, the validator, admission, how a locator is resolved, `BrowserSession.click`, a prompt, a tool, an error's words or a cassette, and none to a committed script. What the generator writes changes for a label with a stable `for`; no committed script, recording or test expected another locator on a label. A click that was refused costs one more read of the page. No dependency, model call, paid resource or tenant surface. Labels are committed targets more often now, and #475 stays open on what a click that a heal inserts may press. Tests: `packages/runner/tests/test_label_for.py`, on `tests/fixtures/pages/labels/sorting.html` and pages of its own. Nobody has run it on Medusa's own page.

## Amendment (2026-12-25): a label's `for` that is a path (#531)

A `<label>` whose `for` is a path gets a locator, in quotes: `label[for="product/sort/title:asc"]`. It is #456's quoted form of a `name`, with another closed set of characters and for a label's `for` alone. DATA_MODEL §7 holds the rule (*Stable*, *Structure*).

**Who chose.** The factory's intake, spec writer and orchestrator, on 2026-12-25. The orchestrator chose that only a path gets the form (choice 2). **The maintainer is told of the choices and hasn't reviewed them.**

- **What failed.** The *Sort by* list of Medusa's unchanged storefront. It gives its six labels one test ID, hides their radios, and builds each `for` in code: `product` for *Relevance*, and five paths such as `product/sort/title:asc`. #463 writes a `for` only when it is `stable`, one plain identifier, so those five were refused with "no locator of the grammar finds the label element alone for an action". #531 found it with no planted case on, by walking the committed specs at `76dc92ec` with the runner's own session and locator code, and no model call.
- **Choices.**
  1. *How such a value is written.* (1) In quotes, from a closed set of characters. (2) As an escaped identifier, `label[for=product\/sort\/title\:asc]`. **Chosen: 1**, for #456's reasons: under 2 our code would have to escape a value the page chose, and be right about it for CSS and for Playwright's splitter. The reader takes the quoted form already.
  2. *Which values.* A *part* is what a plain identifier is: an ASCII letter, then ASCII letters, digits, `_` or `-`.

     | Set | What it does | |
     |---|---|---|
     | **A path: two or more segments joined by `/`, each one part, or two parts joined by one `:`** | Takes the store's five values. React 18 and 19.0 write `useId` between two colons, and the shape alone refuses that: it leaves a part empty (`x/:r1:/y`) or puts two colons in a segment (`x/field:r1:input`), whatever the app's prefix spells, but for one with a slash (*Limits*) | **Chosen** |
     | Parts joined by `/` or `:` in any order, as #531's outcome has it | Takes `sort:asc` too. But `field:r1:input` is then three plain parts, so React's form needs a pattern of its own, which must find a count such as `r1` behind any prefix | Turned down |
     | The chosen one, with more than one colon in a segment | Takes a person's `x/a:b:c`, and needs that pattern too | Turned down |

     The cost: a `for` with a colon and no slash is still refused by name. No page we have needs one, and the landed test that pins `a:b` as refused doesn't move.
  3. *What a part starts with.* (1) A letter, as a segment of a link's path does. (2) A digit too, as a later segment of a dotted name may. **Chosen: 1.** A form counts its rows (`items.0.name`), and nothing here shows a `for` that does. No part is empty.
  4. *What a generated value is.* The rule of a link's path, asked of each part: a hash-like part, eight or more hex digits, five or more digits, or an ID `useId` made. Asked of a whole segment, it would miss `a:deadbeef` and take `title:v2` for a hash. The prefix and state-class rules don't apply, as for a dotted name: `x/open` is written.
  5. *Which attributes.* (1) A label's `for`. (2) An `id` and a `name` of this shape too. **Chosen: 1.** What was refused is a label. An `id`, a `name`, a class, a `type`, a tag and a link's path keep their rules.
- **How it is used.** The value is matched whole and written as it stands. One that doesn't match gives no candidate, and is never escaped or cut. No cap on its length but the facts' 1,024 characters, and a heal still never tries a css value over 100. Its place is the one a `for` has: after `name` and `type`, before the classes, for the label and for what a label holds. A `stable` `for` is still written without quotes. A label with a path that was found by a class or its tag gets the path instead, and one found by a test ID or an id gets it as well.
- **What each separator lets through.** In a double-quoted CSS string only a quote, a backslash, a line break and a NUL end or change the string. Playwright's splitter adds `'`, a backtick and `>>`, and trims white space. None of them is in the set.
  - `/` is text there. It starts no comment, since `*` isn't in the set.
  - `:` is text there too, and starts no pseudo-class, even when it spells one of Playwright's own (`x/list:visible`) or a positional one (`x/a:first-child`). The format's reader and the heal-patch validator skip strings when they look for pseudo-classes. The validator's search for a claim reads the string whole, so a heal can't find an assertion's target by a path that spells the claim.
- **What it adds to.** These stay as written there.
  - The #456 amendment: "The colon and guillemet forms need no pattern, since no plain identifier has either." A path isn't a plain identifier, and it may hold a colon. The colon form still needs no pattern, for the reason in choice 2. A guillemet is in no set.
  - The #463 amendment's choice 3, that a `for` is written only when it is `stable`, without quotes. Still nothing is escaped or cut. Its limit on a label whose `for` can't be written now holds for one that is neither `stable` nor such a path.
- **Limits.**
  - `x/r1:input` is written. React never writes its ID with one colon, so a person did, or a library that stripped one. The second is the limit that the #456 amendment names for `radix-r1`.
  - An app's `identifierPrefix` that itself holds a slash can hide React's ID, when there is text on both sides of it: `field:app/r1:input` is written. So is the form of 19.2 and later, whose pattern spans no slash or colon, when the prefix holds either: `radix-_app/r_1_`, `x/field-_a:r_1_`.
  - `item-48213` alone is still written, as `stable` has it, and `x/item-48213` isn't, as in a link's path.
  - A person's `sort:asc`, `x/a:b:c` or `x/1st` gives no candidate. The label is then found as before: by a test ID, an id, a class or its row's words.
- **Red.** The tests at `a0dfaa65` with the source of `76dc92ec`, on macOS: `.venv/bin/pytest packages/runner/tests/test_label_for_paths.py` failed 4 of 7. Explore's ended on "click did not run: the option the spec chooses: no locator of the grammar finds the label element alone for an action", the heal ended `inconclusive`, and no path was written or offered. The other three are guards, which pass on that source too, and so are the cases added to `test_heal_patch.py` and `test_heal_bind.py`.
- **Green.** At `a0dfaa65` the same command passes, 7 of 7.
- **Planted faults.** 27, each planted alone in a copy of the source of `a0dfaa65`, on macOS. Without a fault, every test named passes. `written` and `never written` are `test_a_for_that_is_a_path_is_written_quoted` and `test_a_for_that_is_no_plain_path_is_never_written`. The values are those that the fault gets wrong when the rule is asked about each by itself.

  | Fault | What turned red |
  |---|---|
  | *The rule* | |
  | No candidate for a path | the four red tests above |
  | Any character but `/` and `:` in a part | `written` and `never written`, since the format's reader raises on `x/a"b`; by itself, each of the 14 values that hold such a character after a first letter |
  | `\w` for the set | `never written`, on `x/aé` |
  | `match` and `$` for `fullmatch` | `never written`, on the value that ends in a line feed |
  | More than one colon in a segment | `never written`, on `x/field:r1:input` and `x/field:my-app-r1:input` |
  | Generated parts asked of a segment, not of a part | `never written`, on `x/a:deadbeef`; `written`, on `x/title:v2` and `x/r1:input` |
  | Generated parts not asked about | `never written`, on the five of them |
  | A digit or `_` first | `never written`, on `x/1st`, `x/_a` and `x/a:1` |
  | One segment allowed | `never written`, on `sort:asc`; `test_a_for_that_isnt_one_stable_identifier_is_never_written`, on `a:b` |
  | An empty part allowed | `never written`, on six values such as `/x`, `x//y` and `x/a:` |
  | Parts joined by `/` or `:` in any order | the two of "one segment", with `field:r1:input`, `x/field:r1:input` and `x/field:my-app-r1:input` |
  | A cap of 100 characters | `written`, on the path of 1,024 |
  | The prefix and state rules asked of a part | `written`, on `x/open` |
  | *Its place* | |
  | After the classes | `test_a_path_has_the_place_of_any_for` |
  | After the bare tag | the same test, and `written` |
  | Before `name` | the same test |
  | Not a scope | the same test |
  | Every `for` in quotes | `test_a_labels_stable_for_is_written` |
  | *What else gets it* | |
  | A `name`, a `type`, an `id`, a class (4 faults) | `test_a_path_is_written_for_a_labels_for_only`, each |
  | *The readers* | |
  | `drop` isn't asked about a candidate | `test_a_path_that_spells_a_bound_value_never_reaches_playwright`, and the four tests that see the candidates through `drop` |
  | `_one_selector` reads the css as written, strings too | `written` and `never written`: the reader raises on `x/list:visible` |
  | `_positional` reads the css as written | `test_a_positional_pseudo_class_spelled_by_a_labels_path_passes`, and three older cases |
  | `css_strings` gives no quoted string | `test_a_heal_finds_no_assertion_target_by_a_string_spelling_its_claim`, on "a part of a label's path", and older cases and tests |
  | A heal's cap raised to 1,000 characters | `test_a_locator_string_over_100_characters_is_never_written`, on "a_path_in_a_labels_for" and the older cases |
- **Consequences.** No change to the compiled format, its reader, the loader, the heal-patch validator, admission, how a locator is resolved, a prompt, a tool, an error's words or a cassette, and none under `packages/core/src` or `bench/`. No committed script holds a `label[for` locator, and no landed assertion changed. No dependency, request, model call, paid resource or tenant surface. Nobody has explored Medusa's `sort-products` with it: that is #391's.

## Amendment (2026-12-25): a control that the snapshot leaves unnamed is found by the name its own lines spell (#532)

This extends "Locator grammar" and the 2026-10-02 amendment, "generating locators", where a role locator takes the name that the ref's line in the snapshot gives. A control whose line has no name can now get the one that the lines under it spell. DATA_MODEL §7 holds the rule (*Names*).

**Who chose.** The choices are the factory's, of 2026-12-25: its intake's, its spec writer's and its orchestrator's. The orchestrator decided that #234's error covers the name read (choice 5) and that a page that stalls at the question ends a heal (choice 4), and took the security review's fix for *A bound value in pieces*, below. **The maintainer is told of the choices and hasn't reviewed them.**

- **What failed.** At Medusa's unchanged checkout, every ref in the *Credit card* choice was refused with `no locator of the grammar finds the … element alone for an action`. The choice is a `<span role="radio">` with a generated id, named by a `<p>` inside it. Playwright 1.63.0's snapshot reads `- radio [ref=e21] [cursor=pointer]:`, with `- paragraph [ref=e23]: Credit card` under it. In `mode="ai"` it leaves a name out once every element that gave part of it has a line of its own (`removeRedundantNames`, in the driver's `ariaSnapshotDistiller.ts`). So a link named by its heading and a control named by an image's `alt` have none either. The runner took a name from the ref's own line only.
- **Choices.**
  1. *Where the name comes from.*

     | Way | What it gives | What it lets through, or costs | |
     |---|---|---|---|
     | Ask the page, by a snapshot of the element alone | The exact name, in Playwright's default mode | It takes the place of the snapshot that `aria-ref` resolves in, so the turn's other refs die: 3 of 3 did. The text it returns has been through no scan for secrets, and the model may never have seen it | Turned down |
     | Take it from one line under the ref | Little code | Wrong when two lines make the name: words and a price are `Express 10.00` | Turned down |
     | **Join all the lines under the ref, then have the role locator confirm it** | The name in the common cases, from text that was scanned and that the model was given | It misses a name that the lines don't spell. That control stays unnamed, as before | **Chosen** |
  2. *What is read* (`name_under`). Only a ref whose line has a role that a name may locate, no name, and lines under it. Those lines are read in order. An element with a name gives that name, and nothing under it is read. One without gives its text and what is under it. A property, such as `/url`, says nothing, nor does anything in an element marked `[aria-hidden]`. The parts are joined with one space and normalized.
  3. *The bound.* 100 characters, which is where a heal already drops a string as no stable name and where a row's text ends. A longer text under a control is a card's content. Past the bound there is no name, and none is cut. Nor is there one when a line that counts can't be read, such as a name written `/like this/`, or when the name holds a lone surrogate. A name on a control's own line keeps no bound.
  4. *How the page confirms it* (`_with_name_under`). One question before any candidate is tried: is the element among the matches of the role locator by that name, the query that resolution would make, on the page as it is now? It spends none of the 400 tries. (1) Offer the name as one more candidate and ask nothing first. (2) Ask first. **Chosen: 2.** A wrong name could spend the tries under every scope and cost the control a locator it has today. In an assertion it would take the place of the role alone.
     - A locator that `drop` names, such as one that spells a bound value, whole or in pieces, is never asked about.
     - When the answer is no, or the page breaks the question, the control is unnamed. It keeps the locators it got before, or its refusal word for word.
     - A page that never answers it ends a heal in the words of any read that isn't answered. For that the question is asked where the locators are made, which a heal cuts off, and not where the ref is found, which it waits for.
  5. *Who takes the name.*

     | Reader | What it takes |
     |---|---|
     | An action's locators: explore's `click`, `fill`, `fill_secret` and `select`, and a heal's `rebind` and `uncover` | The confirmed name, first, as `role` + `name` |
     | An assertion's, and a negative check's | The confirmed name when no check reads the target's text, else the role alone |
     | The tool error for a meaning that holds the element's label (the #234 amendment) | The name as read, not confirmed: the words are what the model saw, and the target's locator holds them once the page confirms them. Its words don't change |
     | The digest that spots a repeated refusal, a heal's basis, and the box that shows only its label (the #463 amendment) | The line alone, as before. A basis says `radio`, and the locators offered show the name |
  6. *What the model is shown.* (1) Put the name on the control's line. (2) Nothing new. **Chosen: 2.** The line has the role, the ref and `[cursor=pointer]`, right above its words, and that is the ref to pick. So no prompt and no recording changes.
- **A bound value in pieces.** The spec assumed that this adds no place where a value is written. The security review showed that it did.
  - *What it found.* The parts of a name are joined with a space, and the scan finds a value only as it is written. With the made-up card number `4000fake12345678` bound, a choice that shows it as `4000 fake 1234 5678` compiled to `role=radio, name="4000 fake 1234 5678"`. On `main` it compiles to `span`, or is refused beside another card. A value with no space that the page cuts over two lines got through as well, and one with a space that is cut inside a word. A compiled script is committed, and a heal's repair and proposal hold the same locators. A name on the control's own line, such as `<button>fake-sec ret-49</button>`, already did this on `main`.
  - *How it is closed.* Explore and a heal both drop a role locator whose name holds a bound value as it is written, with every space taken out of the name, or with every space taken out of the name and of the value (`name_in_pieces`, by `Redactor.finds_in_pieces`, which reads OCR's text for ADR-0035). They ask it of every role locator, so a name on the control's own line is held to it too. The page is never asked about such a locator, and none is tried.
  - *What an ordinary control loses.* A short value can be in a name by chance once the spaces are out: with `fake` bound, `Half a key` holds it. That control is then found without its name, by a class, an id or what else it has. When the name is on its own line, a check that reads no text, or one that it isn't visible, doesn't get its role alone either, which a control with no name does. When nothing else tells it apart it is refused, in the fixed words of a run that binds a secret (`no locator could be generated for this element`). A run that binds none loses nothing.
  - *Where else the name could be said.* Nothing had to change. #234's error and a refusal are fixed words, explore's journal holds no locator, and a heal's basis takes the control's own line alone. That line can show a value in pieces, on `main` too, and so does the snapshot saved beside it: SECURITY §5's fragmented reflections.
  - *What is left.* A locator's other texts are read as written only, as on `main`: a test ID, a placeholder, a label's text and a row's text (#537). So are a committed script at admission, the check before explore publishes, which is a second line behind this one, and a target's meaning, which is the model's own words. A value shown with punctuation between its groups, such as `4000-fake-1234-5678`, isn't found in a role locator's name either. A name on a control's own line could already hold one. For a name read from the lines under a control it is new with this amendment: such a choice was refused before, or found without its name (#537).
  - *An escape that the scan cut.* Playwright writes a backspace in a name as `\b`. With `bfake-value-49` bound, the scan takes that `b` too, and what is left isn't JSON. Reading it raised a `JSONDecodeError`, on `main` too for a control's own line. Such a name now reads as none.
- **What it costs.**
  - A control that only a test ID, a class or its tag found gets `role` + `name` as well, when it is explored or healed from now on. A replay needs every locator to agree, so it drifts when its name changes. A link around a card, such as a title with a price, is one, up to 100 characters. A link whose name is printed does so already.
  - A turn, when the model's meaning names such a choice by its label.
  - One question to the page for each such control.
- **Limits.**
  - The lines aren't always the name. `<strong>Save</strong><em>all</em>` reads `Save all`, and the name is `Saveall`. A `<br>` reads `Paynow` for `Pay now`. A field or a `<select>` inside the control, and an `aria-label` that the snapshot doesn't show, differ too. The page says no, and the control stays unnamed. No second spelling is tried.
  - The snapshot can print hidden words with no mark. In a button that holds `<div aria-hidden="true"><p>x</p></div><p>Go</p>` it leaves the wrapper out and gives both paragraphs a line without `[aria-hidden]`, so the lines read `x Go`. The page says no here too.
  - The lines can hold a value and not a label. A `contenteditable` with `role="textbox"`, no name and its text in a `<p>` reads that text. The page doesn't confirm it, so no locator gets it.
  - #234's error can hold a control to words that aren't its name, such as that text, or every option of a `<select>` with no label. It takes a meaning that has all of them in a row.
  - A page with long runs of spaces can make matching a role locator's name very slow (#538). That is older than this, and the question matches with the same pattern.
  - Two choices with one name are scoped where something around them tells them apart, and refused where nothing does.
  - A ref inside the control, such as its words, its box or an unnamed radio in it, still means itself, and keeps its refusal.
  - The question is asked once, before the locators are made. Each locator is then found alone on the page as it is, and a replay finds it again.
  - In explore, a page that stops answering during the question holds the call as it does during the generator's other reads that hold the element. Only a heal cuts those off.
- **Red.** On macOS, `.venv/bin/pytest packages/runner/tests/test_names_under.py`:
  - With `main`'s source of `76dc92ec`, the file doesn't import: there is no `name_under`.
  - With the source of `7f4d30f9`, which reads the lines and uses them nowhere, the tests of `f10cb230` failed 7 of 30. The click on the choice: `no locator of the grammar finds the span element alone for an action`. The meaning that holds its label: refused in those words, and not in the label's. Of the 14 pages that an action is tried on, 10: no name. The check on a choice beside another: `… for an assertion`. The heal: `inconclusive`. The other two put a fault in the question, which wasn't there.
  - For *A bound value in pieces*: with the source of `1826dfda`, the tests of `367f9f6f` failed 3 of 30. Explore wrote the name of three buttons of four: a value cut inside a word, one with no space cut in two, and one on the button's own line. The fourth, a value cut at its own space, was already dropped. The heal took the first button it was offered, `name="fake-api-to ken-for-49"`. The name with the cut escape raised `JSONDecodeError`.
- **Green.** At `0ffea229`, 28 of 28 passed. Two of the 30 tests share the session of others there, and a check that a choice is gone is new. That run and the one at `221c7cc9`, which lacks that check, took 19 to 25 seconds, at a load average between 21 and 61. At `439a536c`, which has the rule for a value in pieces and `main` with #531, 30 of 30 passed, in 26 seconds.
- **Planted faults.** 31: 26 in a copy of `0ffea229`'s source, and the five of *A bound value in pieces* in a copy of `439a536c`'s, each planted alone, with the tests of that commit, on macOS. Without one, each copy passes. The test of a busy page ran for its own fault only. *Action* and *assertion* are `test_an_action_gets_the_name_under_a_control_that_the_page_confirms` and `test_an_assertion_gets_the_name_under_a_control_when_no_check_reads_its_text`; *spells* and *no name* are `test_the_lines_under_a_control_spell_its_name` and `test_lines_that_dont_spell_a_name_give_none`.

  | Fault | What turned red |
  |---|---|
  | *What is read* | |
  | The control's own line isn't asked about a name | `test_nothing_is_read_under_any_other_line`, on `its-line-has-a-name`; action, on `a name on its line` |
  | Any role is read | the same test, on `no-control` |
  | What is under an element with a name is read too | spells, on `a-name-and-nothing-under-it` |
  | An `[aria-hidden]` element is read; only what is under it is (2 faults) | spells, on `nothing-hidden`, both; action, on `a hidden part`, the first |
  | `[aria-hidden]` is looked for in the name too | spells, on `a-quoted-key` |
  | A property counts | spells, on `no-property`; action, on `a link by its heading` |
  | A line that can't be read is left out | no name: `a-name-like-a-regex`, `a-control-character`, `a-frame-left-out` |
  | A longer name is cut; the bound is 101; it is 99 (3 faults) | no name, on `101-characters`, and action, on `101 characters`, for the first two; spells and action, on 100 characters, for the third |
  | An empty name counts | no name: `none`, `no-words`, `only-a-glyph`; action |
  | A lone surrogate is written | no name, on `a-lone-surrogate` |
  | The lines after the control's are read | 17 tests, those of a choice beside another among them |
  | The parts are joined with nothing; the name isn't normalized (2 faults) | 6 tests and 8, action and three cases of spells or more among them for each |
  | A quoted text keeps its quotes; a quoted key keeps its `''` (2 faults) | spells, on `a-quoted-text` and on `a-quoted-key`; for the first, 4 tests more |
  | *What the page says* | |
  | The name isn't confirmed | assertion: `a name the lines spell otherwise`, `a name that changed`, `a page that breaks the question`; action, by its count of questions |
  | The name is used whatever the checks read | assertion, on `a choice whose text is read` |
  | `drop` isn't asked before the question | `test_a_name_that_spells_a_bound_value_is_never_asked_about` |
  | A page that breaks the question ends the use | assertion, in Playwright's words |
  | The question is asked while the ref is found | `test_a_page_that_goes_busy_at_the_question_ends_the_heal`: the heal never ended by itself, and the test's own limit of 60 s cut it |
  | *A bound value in pieces* | |
  | Explore's rule doesn't ask | `test_a_name_that_spells_a_bound_value_is_never_asked_about` |
  | A heal's rule doesn't ask | `test_a_heal_never_writes_a_name_that_spells_a_bound_value` |
  | Spaces are taken out of the name and not of the value | both, on the value cut inside a word |
  | A name whose escape was cut raises; it is read as it is written (2 faults) | `test_a_name_that_the_scan_cut_an_escape_of_is_none`; for the second, no name too, on `a-control-character` |
  | *Who takes the name* | |
  | The locators don't take it | `test_a_choice_is_explored_by_the_name_under_it_then_replays`, action, assertion and `test_a_heal_writes_the_name_under_a_choice` |
  | #234's error doesn't take it | the first of those |
  | A heal's basis takes it | the last of those |
- **Consequences.** No change to the compiled format, its reader, the loader, how a locator is resolved, a prompt, a tool, a refusal's words or a cassette, and none to a committed script. `locators.py` gains `role_query`, which gives the query that resolution makes for a role locator, and `locator_generation.py` `name_in_pieces`. No dependency, model call, paid resource or tenant surface. Tests: `packages/runner/tests/test_names_under.py`, on `tests/fixtures/pages/labels/paying.html`, which has the store's markup, and pages of its own. Nobody has run it on Medusa's own page: exploring those specs is #391's.

## Amendment (2026-12-25): a select moves the pointer onto its list first (#448)

A `select` step now moves the pointer onto its list before it chooses, as a person's pointer would be there. So a panel that an earlier click opened under the pointer closes, and the next control is free. This changes one sentence of the #458 amendment, which stays as written there: "`BrowserSession.fill` sets the value in one script, and `select` uses Playwright's `select_option`, neither with the pointer." That is still true of `fill`, and no longer of `select`. DATA_MODEL §7, *Resolution per use*, holds the rule.

**Who chose.** The factory: its intake, its spec writer and its orchestrator, on 2026-12-25. Its intake had `fill` and `fill_secret` move the pointer too. The spec writer narrowed that to `select`, and the orchestrator accepted it. **The maintainer is told of the choices and hasn't reviewed them.**

- **What failed.** A click on a header's link leaves the pointer there, and a panel that shows while the link or the panel is hovered stays open. A person's pointer then goes to the next control, and the panel closes. A `select` moved nothing, so the panel stayed open over what lay under it. Explore refused the next click there ("click did not run: … no locator of the grammar finds the button element alone for an action"), and a strict replay drifted with `not actionable`, though the app works for a person. On 2026-12-25, at `76dc92ec`, every step of all 33 committed specs was walked with the runner's own session. One step was stopped by this, the one after the `select` in Medusa's `update-cart`.
- **Choices.**
  1. *Which steps move the pointer.* (1) `select` alone. (2) `fill` too. (3) `fill_secret` as well. **Chosen: 1.**

     | | `select` | `fill` too | `fill_secret` too |
     |---|---|---|---|
     | A walked step needed it | yes, one | no: every step after a typed field worked | no |
     | Steps of committed scripts that would send the page something new | 0 | 10 | 4 more |
     | What it can break | a tip that opens on the list covers the next control | the same after every field, and forms are filled field by field | the same, and the move runs the page's handlers next to the binding checks |

     For `fill_secret` the whole binding check would have to run twice: before the move, so that a refused step moves nothing, and after it, since the move runs the page's handlers. #533 holds the `fill` and `fill_secret` half.
  2. *How it moves.* (1) `page.mouse.move` onto a point that the hit test finds free. (2) Playwright's `hover()`. (3) Off the page, or to a corner. **Chosen: 1.** `hover()` waits for the list's center to be free and for the list to hold still. So it waits out the action's limit and moves nothing under a floating label, which #458 lets a `select` act through, or on a list that keeps moving. Off the page closes the panel too, but also one that holds the list itself, and then the choice can't be made. The table below has the times.
  3. *Which point.* The list's center, or else the first free one of the #458 amendment's eight. A point is free when the hit test finds the list there, through the list's own root. Nothing is scrolled.
  4. *Where a point's coordinates come from.* (1) The page's script that tests the points. (2) DevTools' box of the list, with the script saying only which of the nine points are free, in text with one character a point. **Chosen: 2.** The script runs in the page's world, so its numbers are the page's to forge, and `Infinity` or `NaN` given to the mouse kills Playwright's driver (LAB_NOTES, 2026-12-25). Whatever the page answers, the pointer goes to one of nine points of the list's own box, or nowhere. A style sheet can still put that box far away. With nine such styles, up to `scale(1e30)` and `matrix(1e308, …)`, the box's numbers stayed under 1e33, and the mouse took the center of each.
  5. *When.* (1) After today's checks and once the settle window is open, just before the choice. (2) Before the checks. (3) After the choice. **Chosen: 1.** A refused `select` moves nothing. What the hover sends belongs to the step: explore's `side_effect` inference reads it, and for an inserted step the write hold covers a write among it. A choice can redraw the page or leave it, and then there is no list to move to. Whether the pointer is on the list already isn't asked: that is one more read, to skip a move that changes nothing.
  6. *When the pointer can't move.* (1) The choice is made without it, as before. (2) The step fails. **Chosen: 1**, since 2 would break choices that work today. That covers a list with no free point or no box, an `Error` of Playwright's from the reading or the move, and a list in a frame: no compiled target is in one, and the frame's own hit test can't see what the page draws over it. The step doesn't wait or try again for the move, and the record says nothing about it.
- **What was measured.** The whole `select` on the fixture page, with the panel open and an action limit of 2 s, at `f13e7873` on macOS (Playwright 1.63.0), by a script outside the repository: the median of five, and one run for `hover()`. *Closed* is the panel, after the choice.

  | List | Before | The move | `hover()` first |
  |---|---|---|---|
  | The page as it is | 6 ms, open | 17 ms, closed | 46 ms, closed |
  | A label over its center | 8 ms, open | 21 ms, closed | 2,013 ms, open |
  | One that never stops moving | 9 ms, open | 23 ms, closed | 2,009 ms, open |
  | Covered at all nine points | 5 ms, open | 11 ms, open | 2,007 ms, open |

  A strict replay of a click on the link, a `select` and a click on the button under the panel passes with the move. Without it, the third step is `drifted`, `not actionable`.
- **What a check reads afterwards.** The page with the pointer on the list, as a click leaves it on what it clicked. So `visible_unoccluded` on a control that the old panel covered now passes, and `contrast_min` or `pixel_diff` on something that changes while the list is hovered reads it in that state. Explore, its confirmation and replay all read the same state.
- **What an older script does.** A compiled script with a `select` moves the pointer from now on. If its list sends a write when it is hovered, the script would still say `side_effect: false` for a step that now writes, until it is explored again. No script with a `select` is committed. Conduit's five hold 10 `fill` and 4 `fill_secret` steps, which act as before, so the five weren't replayed for this.
- **Residuals.**
  - A `fill` or a `fill_secret` still leaves an old panel open (#533). The way round is a click on the field first, which is an ordinary step.
  - A tip or a panel that opens on the list itself can cover the next control. A step on that control is then refused, where before this it wasn't.
  - A page whose hover handler hides, disables or replaces the list makes the choice fail, as it does for a click. Where the step's target is a label (the #463 amendment), a hover handler that changes the label's `for` sends the option to another list of the same page, and the step passes (#539).
  - A hover handler that never returns now fails the `select` at the step's time limit, where before this the choice was made. In a strict replay with a limit of 2 s: "the action didn't finish within 2 s".
  - The hit test is the page's word, and it comes just before the move. A page that forges it, or moves the list between the test and the move, can have the pointer rest over something else, a frame from another origin included. That gets a move of the pointer, never a click, a key or text. The security review forged nothing and let a list jump between a free place and one under such a frame: the pointer landed on the frame in 3 of 12 tries.
- **Red.** The tests with the source of `76dc92ec`, on macOS: `.venv/bin/pytest packages/runner/tests/test_hover_panels.py` failed 3 of 5 at `7fb8f19c`, and the same 3 with the tests of `9b4b70d6`, which add two pages that lie. With the tests of `0c33186c`, which add a page whose hit test throws and the test of a held write, 4 of 6 failed on the source of `c408259d`: with no hover there was no write to hold. The list was hovered on none of the five pages, explore's last click "did not run" in the words above, and the field under the list's own tip still resolved. The other two pin what must not change.
- **Green.** With the change, at `0c33186c`, the same command passes: 6 of 6.
- **Planted faults.** Each was planted alone at `9b4b70d6` and put back, and the named test was run by itself: `.venv/bin/pytest packages/runner/tests/test_hover_panels.py::<test>`. What names *held*, and the fault without `suppress(Error)`, were planted at `0c33186c`. *Onto* is `test_a_select_moves_the_pointer_onto_its_list`, *all the same* is `test_a_select_the_pointer_cant_reach_is_made_all_the_same`, and *held* is `test_a_write_the_lists_hover_sends_is_held_for_an_inserted_select`.

  | Fault | What turned red |
  |---|---|
  | The move is left out | *onto*, on all five pages; `test_a_click_under_the_old_panel_is_explored_then_replays`, on explore's last click; *held* |
  | The center only, not the other eight points | *onto*, on the label over the center alone |
  | `hover()` in place of the move | *onto*: the label and the moving list aren't hovered, and no page has the one move |
  | The pointer goes off the page | *onto*: the choice in the list inside the panel times out |
  | The coordinates come from the page's script | *onto*, on the page that answers `Infinity`: `Mouse.move: Connection closed while reading from the driver` |
  | The settle window opens after the move | *onto*, by the count of windows at the move; *held*, where the move returns only once the proxy has read the write. A request alone doesn't show it: the spec writer planted this fault and the hover's `GET` still came in the right window |
  | The move comes before the checks | *all the same*, on the page off the allowed origins |
  | No hit test: always the center | *all the same*, on the covered list and on the two pages that lie |
  | The page's answer is read past its ninth point | *all the same*, on the page that finds the list at a tenth point alone: `IndexError` |
  | The page's answer is used as it came, not made text first | *all the same*, on the page that makes it arrive as nothing: `TypeError` |
  | Playwright's `Error` isn't suppressed | *all the same*, on the page whose hit test throws |
  | A list in a frame is moved to | *all the same*, on the frame |
  | `fill` moves the pointer too | `test_a_fill_leaves_the_pointer_where_it_was` |
- **Consequences.** No change to how a target is found, to `click`, `fill`, `fill_secret` or `press`, the compiled format, the record, the heal-patch validator, a prompt, a tool or a cassette. No dependency, model call, paid resource or tenant surface. A `select` costs one script, one read of a box and one move more. Tests: `packages/runner/tests/test_hover_panels.py`, on `tests/fixtures/pages/hover/cart.html`.

## Amendment (2027-01-01): the heals that a claim's spelling ended are counted, and the rule for what follows (#301)

The #261 amendment refuses a locator that a heal wrote when one of its strings spells a text check's claim on the target's meaning. So a target whose only stable locators spell the claim can't be healed, and its run ends `inconclusive`, exit 3. #301 asks whether that should stay. It was found by reading the code, not by measuring. This amendment makes such heals countable before #392 runs the dev baseline, and states what follows from the number before there is one. What a heal does is unchanged.

- **What is counted.** The refusal has two forms, and each has its own count in every run's receipt, and so in `report.json`:
  - `heals_claim_dropped`, for a literal claim. `heal._dropping` never tries a candidate or a scope that spells it. When that alone dropped at least one, and generation then found no locator, the heal remembers the pick. If the heal then gives up, its `basis.said` ends with `aqa_core.heal_patch.CLAIM_DROPPED`.
  - `heals_claim_refused`, for a pattern claim. The validator refuses the whole repair with `CLAIM_SPELLED`, and the heal gets no further turn. Its words are as they were.
- **Where it is read.** In the drifted subject's reason in `replay.json`. `scoring.finished_run` compares how the reason starts, and the words in it, with constants that it imports from the packages. It keeps two integers and no text. A reason can quote the page, so one that isn't a heal's own is never counted, whatever it holds. A heal's own reason can quote the page too: one that gave up because a look at the page failed holds up to 200 characters of Playwright's error, which the page can choose in a run that binds no test secret. So a page that wrote the words of `CLAIM_DROPPED` there would be counted. The benchmark's pages are ours, and nothing guards against it: before the rule is applied, each of C's rows is read in its run's `replay.json`. No score, figure, exit code or results file reads the counts.
- **They are upper bounds.**
  - A dropped locator might not have found the element alone either.
  - The pick may have been the wrong element.
  - The pattern form refuses a whole offer, even when its other locators are clean.
  - A lost row may have been lost for another reason too.
- **C can also miss a row.** Two kinds of run are left out: one where the whole run stopped on a later turn of the heal (`no_response` or `record_error`), though the dropped pick might have healed it, and one that a command's stop cut short, whose receipt has 0 and 0.

**The rule,** stated before any number. **C** comes from both apps' dev baseline reports together.

- **C = 0 or 1: keep the refusal and count it.** Nothing in the heal changes after the baseline. #394 runs at the baseline's commit. #301 closes with the counts, the command and the commit, and the total is published beside heal accuracy.
- **C of 2 or more: the "let through" option opens as a new ticket for the maintainer,** with an ADR first, since it amends the #261 rule. #394 waits for it. If the heal then changes, the baseline is run again at that commit. If every lost row is of the pattern form, that ticket first weighs the narrower remedy: the generator drops a locator that meets a pattern and tries the next, as it does for a literal. That keeps the refusal whole.

**How C is defined.** It is the number of scored rows that were lost and whose scored run, the last of the pair's, has a count above 0. A row was lost when the scorer's own flag says so: `exact_match` false for a bug, `healed` false for a benign change. So a bug that was detected but not matched exactly counts when such a heal is in its run. That leans towards asking the question. `bench/harness/claim_count.jq` computes C and prints each row, and bench/README.md, *Heals that a claim's spelling ended*, has the command. It fails unless it is given one full dev baseline report for each of two apps, and on a receipt without both counts, so an old, verified or partial report can't read as 0.

**The threshold is the factory's choice.** The manifest's dev rows expect 8 heals, 3 on Conduit and 5 on Medusa. One lost row can be one page's naming, and two is not. The maintainer hasn't reviewed the rule, and can change the threshold until #392 runs, and not after.

**Turned down**
- *Letting such a locator through now.* The refusal fails safe, and no check is designed yet that would keep an assertion from being satisfied by its own locator's text. There is also no number that says it is worth it.
- *Dropping a locator that meets a pattern in the generator now.* It changes what a heal does, so the baseline would measure another heal than the one that #301 asks about.
- *Telling the model why a pick was refused.* It changes the request, and the recorded heals with it.
- *Putting the counts in the results file.* No published figure uses them. The command's whole output is committed beside the results instead.

**Planted faults.** Each was planted alone in a scratch copy of the branch, and turned these tests red. *Bind* is `uv run pytest packages/runner/tests/test_heal_bind.py -k "claim or no_locator or stops_answering or dropped or what_a_try"`, run with only the words that the fault is about; *scoring* is `uv run pytest bench/harness/test_scoring.py`; and *count* is `uv run pytest bench/harness/test_claim_count.py -k ClaimCountTests`. In the table, *only when it did* is `test_a_heal_says_the_claims_spelling_dropped_a_locator_only_when_it_did`.

| Fault | Command | What turned red |
|---|---|---|
| `literal_claim_spelled` left out of `_dropping` | *bind* | `test_a_locator_that_spells_a_literal_claim_is_never_written`, `test_a_heal_left_with_only_locators_that_spell_a_literal_claim_gives_up`, and *only when it did*, on the scope |
| The new words added to the next turn's results text | *bind* | `test_a_heal_left_with_only_locators_that_spell_a_literal_claim_gives_up` |
| The words added to every heal that gives up | *bind* | `test_a_pick_no_locator_it_may_write_finds_takes_another_turn`, and *only when it did*, on the two pages where it isn't true |
| The words added when the whole run stopped | *bind* | `test_a_model_that_stops_answering_after_a_dropped_locator_says_only_that`, and `test_a_model_that_stops_answering_after_an_outside_pick_asks_for_no_config_edit`, since the fault adds the region's words too |
| A locator that another rule drops too is counted | *bind* | *only when it did*, on the id that is too long |
| What one try dropped is kept for the next | *bind* | `test_what_a_try_dropped_before_the_page_changed_says_nothing_of_the_next` |
| The validator takes a string that spells the claim | *bind* | `test_a_heal_with_one_locator_that_meets_a_pattern_claim_is_refused_at_once` |
| How the reason starts left out of the scorer | *scoring* | `test_a_reason_that_is_no_heals_and_quotes_one_is_none` |
| The last-run rule left out of `claim_count.jq` | *count* | `test_only_a_lost_row_whose_scored_run_has_one_counts` and `test_reports_of_two_commits_name_both` |
| The split check left out of it | *count* | `test_a_report_of_another_split_than_dev_is_refused` |
| Either half of the check for one report of each of two apps left out of it | *count* | `test_anything_but_one_report_of_each_app_is_refused` |
| Its check of `kind`, `overlay`, `partial` or `completed` left out, one at a time | *count* | `test_a_report_that_is_no_full_baseline_is_refused`, on that field |
| The check that a count is a number, is 0 or more, or is whole left out of it, one at a time | *count* | `test_a_receipt_without_both_counts_is_no_silent_zero` |

**Consequences.** `basis.said`, and the verdict's reason that quotes it, get longer in one case (DATA_MODEL §7). `results.py write` and `run.py --resume` refuse a receipt without both counts. #392 hasn't run, so no report that is needed lacks them. Every `schema_version` stays as it is. No locator, offer, request, prompt, tool, cassette, verdict or exit code changes. *Cost impact:* none. No model call is added, and the tests call no provider.
