# ADR-0034: Once a secret is filled, a screenshot is a render of a scrubbed snapshot

- Status: Accepted (amended 2026-10-28: the render restores each select's chosen option, #272; #250's OCR check is inside `take_screenshot`, ADR-0035; 2026-11-14: the paths that save one, ADR-0033; 2026-11-20: a live capture DevTools couldn't take is made again, once, #337; 2026-12-24: a render that navigates gives no picture, #452; 2026-12-25: a render that would show a document its scrub didn't walk gives no picture, #499; 2026-12-25: a page can't keep a typed value out of the last checks of its render, #516)
- Date: 2026-10-27

## Context
- **#171 moves #50's masking criterion to M2** (ADR-0033). A saved screenshot must not show a bound field's value, even on a page that adapts to the capture. ADR-0033 sets the bar: the masking happens where the capture happens, not in anything the page can reach, and checks before and after the capture, retries, and masking a rectangle afterwards are not proof.
- **The page holds the value.** It is on one of the secret's destinations, so a page that wants the value on screen can always draw it itself. That is reflection: best-effort under SECURITY §5, and #250's OCR check. What a capture can promise is narrower: nothing a field holds, and no text or attribute the DOM carries, shows a bound value.
- **Most pilot runs fill a secret.** Four of the five Conduit pilot specs bind `TEST_PASSWORD` (ADR-0033), so withholding every screenshot once a secret is filled would leave the pilot almost none.

## Options
1. **Playwright's `mask`.** A page hid its overlay with CSS and removed it with a MutationObserver (M1; LAB_NOTES 2026-10-07; ADR-0033).
2. **A browser-drawn mask or a frozen page.** Measured by #171's first plan (`.scratch/ticket-171/plan-v1-value-removal.md`, Chromium 153): `Overlay.highlightNode` isn't in `Page.captureScreenshot` (3,333 red pixels before and after); `Page.setWebLifecycleState` frozen leaves rAF and interval movers moving on a visible page (12 of 12 captures moved); `Page.captureScreenshot` times out under `Debugger.pause`; `Emulation.setScriptExecutionDisabled` drops a pending timeout, an image's `onload` and a MessagePort message, so it changes the app under test; `Animation.setPlaybackRate(0)` misses an animation on a page-made `DocumentTimeline`.
3. **Value removal.** Empty every text field from an isolated world for the capture and restore it after. It passed 0 leaks in 8 on pages that ignore the mask, but three reviewers defeated it with pages that adapt (reviews/171-interrogate.md):
   - a type flip to `submit`, `button` or `reset` copies the value into the button's label: 8 leaks in 8;
   - a write-back and clear inside one frame passes the post-check: 10 in 10;
   - a clone or swap that stays out of the document at both checks and shows for one frame: 10 in 10 and 9 in 10;
   - an element-scoped or an ancestor frame's view transition escapes the transition check: 3 in 3;
   - a hidden contenteditable escapes detection by computed style: 10 in 10;
   - the restore is unbounded under a hung renderer (3.01 s and 8.01 s against a 0.5 s budget), and after a route change it can type the value into a different field.
4. **Snapshot and re-render.** Scrub a serialized snapshot of the page with the run's scan, render it with no script and no network, and capture that.
5. **No screenshot once a secret is filled.** Safe, and it leaves four of five pilot specs with almost none.

## Decision
**Option 4: the prototype's variant B, with its residuals 1 to 3 closed** (the coordinator, 2026-10-27; reviews/171-prototype.md). `aqa_runner.screenshots.take_screenshot(session)` does this:

- **The predicate is per browser session.** Until `fill_secret` hands the page a test secret's value, the screenshot is the live page's, from one DevTools `Page.captureScreenshot`. The session flags the value as handed over just before the fill runs, so a fill that fails partway counts too. A run that binds nothing always gets the live page. An explore attempt's fresh browser starts on the live path until its own first fill. A value the app's server shows before that is reflection, and #250's.
- **From then on, the snapshot.** Under the session's lock and origin checks, DevTools takes `Page.getLayoutMetrics` for the scroll, `Page.captureSnapshot` for the MHTML archive, and `DOMSnapshot.captureSnapshot` for each field's value and each node's computed `-webkit-user-modify`. None of the three runs anything in the page's worlds.
- **Every archive part is scrubbed.**
  - Each part is decoded, text by its charset. Every span the run's scan finds is cut out, first in the raw text, then in the text with HTML's character references decoded, where a span takes every reference it touches.
  - Text is served to the render as UTF-8 of exactly the scanned text, whatever its encoding was, so the renderer reads nothing the scan didn't.
  - A binary part is served as it is.
- **Field values are scrubbed and dropped.** Values come from the DOM snapshot in its flat-tree order: shadow roots' content, slotted nodes, slot fallback, and each frame's document at its element. A value is dropped (made empty) when the scan finds a bound value in it, or when it shares `SHARED_RUN` = 4 consecutive characters with one, compared casefolded with gaps removed, or all of a shorter one. The render drops a field value it shows that the snapshot didn't hold by the same rule, before its capture: a `value` attribute, or a field in a frame whose document the snapshot leaves out.
- **Editing hosts are emptied.** Every element with a `contenteditable` attribute and every editing host is emptied in the render.
- **Why N is 4.** A test secret has at least 4 bytes besides gaps (SECURITY §5, #53 ZW), so any larger N would let a whole short secret, or a 4-character prefix a `maxlength` left, show. A smaller N drops more ordinary values that share a common trigram with a password. The tests check both sides: 3 shared characters are kept, 4 are dropped.
- **The scrub runs in a thread,** inside the render's own `CAPTURE_SECONDS`, so a large archive holds up neither the event loop nor the egress proxy on it. An archive over `ARCHIVE_CHARS` (130,000 characters) is withheld before it. The cap is set on CI's runner, the slowest host measured: there a page of text took 16.3-18.8 s a million archive characters to snapshot, scrub and render, about 3x #171's Mac (draft PR #278, run 40665062271). So an archive at the cap takes up to 2.4 s, half the bound. Conduit's pages are 109,090-123,091 characters, so the pilot keeps its screenshots.
- **The render.** It runs in a new context of the session's browser, with JavaScript off and service workers blocked, at the session's viewport, scale, colour scheme and locale. The context inherits the launch's fail-closed proxy, and every request is answered from the archive or aborted.
  - Before the render loads the page: frames' `cid:` references are rewritten to the page's own origin, so every frame is same-origin, and `<template shadowmode>` becomes `shadowrootmode="open"`.
  - One evaluation walks every document's flat tree. Its fields (element and an input's `type`), frames and elements with a `contenteditable` attribute must match, in order, what the snapshot held before the scrub, so a cut that took markup is caught. The snapshot side leaves out what Blink's archive leaves out: `<noscript>`, hidden inputs, elements with a `hidden` attribute and frames in `<head>`, each with all it holds. The walk gives each field its typed value (a button's label and a file input are left as they are) and each checkbox and radio button its checked state, hides a frame it can't reach (sandboxed onto an opaque origin), empties editable elements and scrolls to the live position. *Amended 2026-12-25:* a document in any element but an `iframe` or a `frame` isn't walked, and a picture that would show one is withheld (#499). *Amended 2026-12-25:* a second pass reads the text that the flat tree leaves out, and empties the elements with a `contenteditable` attribute there, since an SVG `<use>` can draw a copy of them. The match stays on the flat tree. The walk reads what a page could name by the prototypes' own, and every animation is settled before the checks look (#516).
  - The field values and text the render then shows are scanned again, which catches a value the render's parser joins (a NUL it drops).
  - Playwright then captures the render in CSS pixels, as the live capture is (`animations="disabled"`, `caret="hide"`, `scale="css"`), and the context closes.
- **Withheld (`ScreenshotWithheldError`, nothing written).** The capture's reason never quotes the page. It is withheld when:
  - a part is in an encoding Python can't decode;
  - a binary part spells a bound value;
  - a spelling is left in any served text after the scrub;
  - the archive is over `ARCHIVE_CHARS`, isn't 7-bit MIME or names no page;
  - the page's checks and snapshot, or then the scrub and render, take over `CAPTURE_SECONDS` (5 s);
  - any DevTools or Playwright call fails, or DevTools replies in a shape the capture doesn't read;
  - any node the page draws is editable with no `contenteditable` around it (designMode, or editing turned on by an adopted style sheet or a shadow-root `<style>`, which a render can't reproduce);
  - the render's fields, frames, options and editable elements don't match the snapshot's;
  - a customizable select in the render shows a copy of an editable option's content;
  - the render's field values or text spell a bound value.
  - *Amended 2026-12-25 (#499):* a document in the render is still loading, or the picture would show one that the walk didn't reach, such as one in an `<object>`, an `<embed>` or a `<fencedframe>`.
  - *Amended 2026-12-25 (#516):* anything in the render is in a closed shadow root, which the walk can't enter.
  - A page off the allowed origins raises `PolicyEventError`, and a frame change during the snapshot raises `DocumentChangedError`, as every observation does.
- **A `Screenshot` can't be forged.** Only `take_screenshot` makes a `Screenshot`: its constructor refuses without the module's key. `RunRecord.write_screenshot(name, shot)` writes it once, only to a record whose scan is the session's. A record therefore never holds an image no capture scrubbed.

### Measured
The prototype (reviews/171-prototype.md; Chromium 153.0.8010.12 headless shell, Playwright 1.63, macOS, sandbox on, 8 captures a case, a leak being more than 30 red pixels):

| Set | Variant B leaks | Note |
|---|---|---|
| Reviewers' 15 adaptive attacks | 0 of 8 each | 5 controls failed: values weren't restored in frames or shadow roots |
| Owner's 13 tricks, DPR 1 and 2 | 0 of 8, except a `maxlength` partial fill, 8 of 8 | closed here by N = 4 |
| Contenteditable split by an empty `<b>` or a comment | 8 of 8 | closed here by emptying editing hosts |
| A value with `&<"` after a type flip | withheld 8 of 8 | closed here by the decoded pass |
| `@media (scripting: none)` content | shown 8 of 8 in the render, 0 live | a residual |

| What MHTML carries | |
|---|---|
| Carried | text, attributes, document `<style>` (script-added rules too, as their own `cid:` parts), images, same-origin and cross-site frames, open and closed shadow roots (inline styles only), the main scroll. *Amended 2026-12-25:* also the documents in `<object>` and `<embed>` elements, and SVG images, each as its file holds it (#499) |
| Not carried | live field values, script-ticked checkboxes, 2D canvas (10,000 red pixels to 0), WebGL, adoptedStyleSheets, shadow-root `<style>`, font files, inner scroll, `<noscript>`, hidden inputs, elements with a `hidden` attribute, frames in `<head>` |

| Conduit fidelity, B (share of pixels that differ / differ strongly) | home | article | login | settings | editor |
|---|---|---|---|---|---|
| 1440 px | .030 / .021 | .025 / .018 | .011 / .008 | .017 / .012 | .013 / .009 |
| 390 px | .101 / .073 | .106 / .076 | .048 / .034 | .055 / .043 | .055 / .037 |

Fallback fonts replace Source Sans, and the icon font shows boxes. The live page saw none of 31 event types, no mutation, no observer callback, and no change to focus, selection or value across 6 snapshots and 6 captures. A snapshot took 2-4 ms (median) on a 46- and a 15,005-node page, and waited out a busy main thread (1,397 ms on a page blocking 1.5 s). A variant B capture of Conduit took 505-555 ms, against 14-22 ms live.

This build, at `ae646afd`, same browser and host:

- **The suite.** `test_a_saved_screenshot_shows_no_bound_value_whatever_the_page_does` runs 43 cases: 39 pages, with 4 of them also at scale 2. They cover every reviewer attack above, the prototype's attacks on a snapshot and its scrub, and the owner's tricks. Each case saves 8 captures with the bound value filled, and every saved PNG holds 0 red pixels.
- **Controls.** Each case first runs a control on the same page with an unbound value. For a field, the control fills another secret so that the render runs. For an editable element, nothing is filled, since a render empties every editable element. The controls show 1,812 to 20,462 red pixels.
- **Withholds.** `blind-clone` was withheld once in 8, because its fields changed between the snapshot's two calls. No other case was withheld.
- **Against an unscrubbed render.** With the scrub, the value drop and the emptying of editable elements switched off, 41 of the 43 cases fail on red pixels. The other two, a decoy swap and a hidden contenteditable, keep the field off the live page too.
- **Capture time.** On these small pages a capture took 67 to 95 ms at scale 1 and 104 to 107 ms at scale 2 (median of 8, from a measurement script in the ticket's notes).

After the review fixes (#171's Phase 5), the suite runs 55 cases: 51 pages, 4 of them also at scale 2. The new pages are a sandboxed frame, frames whose document the snapshot leaves out holding a `maxlength` prefix, what the archive leaves out (a CSRF input, a frame in `<head>`, `<noscript>`, a `hidden` element the page's style shows), entity- and percent-encoded spellings, a textarea and a slotted field. Every saved PNG holds 0 red pixels and all 400 pixels of a green marker each page carries, so a blank render can't pass. `blind-clone` and `blind-type-flip` are withheld 1 to 3 times in 8 and must save at least one capture; no other case is withheld.

## Consequences
- **What is guaranteed.** In a session where a secret has been filled, a saved screenshot shows no text, attribute or field value in which the run's scan finds a bound value, raw or with HTML's references decoded. It shows no field value sharing 4 characters with one, and no editable element's content. A screenshot that can't meet that is withheld, and nothing is saved. *Amended 2026-12-25:* until #499 this held for the page's own document and its frames' only. A picture that would show a document in another element is withheld now. *Amended 2026-12-25:* until #516 an editable element or a field in a closed shadow root that only the render's parser makes was shown as the archive held it, and so was an editable element that an SVG `<use>` drew from where no slot shows it. The first is withheld now, and the second is emptied. What an editable element held can still be drawn in two ways, though: where the render's parser moved it out of the element, and from a frame's own address (#530).
- **Residuals, named and not fixed:**
  - a value the page draws into an image (a `data:` or same-origin image), a font or anything else pixel-made: #250's OCR. *Amended by ADR-0035:* a screenshot whose text OCR reads as a bound value is withheld; text OCR doesn't read stays a residual. *Amended 2026-12-25:* an SVG shown as an image is such a picture too, though its file holds the value as text (#499);
  - content the page shows only without script (`@media (scripting: none)`), and content a style the archive leaves out had hidden: the render shows it;
  - the render has no canvas, web fonts, adoptedStyleSheets, shadow-root `<style>` or inner scroll. *Amended 2026-10-28:* a select's chosen option is restored (#272);
  - the render lacks what the archive leaves out that a page can still show: an element with a `hidden` attribute that the page's style shows; and it hides a frame on an opaque origin. *Amended 2026-12-25:* that is an `iframe` or a `frame`. A document in any other element withholds the picture (#499).
- **Canvas pixels are absent from every secret-filled screenshot.** This limits #252's visual checks and `pixel_diff` (#254) in those runs: a baseline taken live won't match a render.
- **A filled field renders empty**, and so does every editable element in a secret-filled session. A screenshot shows a filled password field as unfilled. Heal reads the accessibility tree for that.
- **A page can force withholding**: by changing its fields between the two snapshot calls, keeping its main thread busy, growing its archive past `ARCHIVE_CHARS`, or turning on designMode. A withheld screenshot is safe. #251 records the reason.
- **Seams for later tickets:**
  - #251 calls `take_screenshot(session)`, then `record.write_screenshot(f"evidence/{seq}/<name>.png", shot)`, and records the reason when it catches `ScreenshotWithheldError`. *Amended by ADR-0033 (#251):* `evidence.capture_evidence` calls `take_screenshot(session, record_refusal=False)` and writes `evidence/<seq>/screenshot.png` or `heals/<key>/screenshot.png`, and `replay.json` keeps the reason.
  - #250 checks `shot.png` between the two, and before any model input. *Amended by ADR-0035:* the check is inside `take_screenshot`, before a `Screenshot` exists, so #251 adds none.
  - No run path saves a screenshot until #251. *Amended by ADR-0033 (#251):* two paths save one now.
- **Amends ADR-0033**: the capture and the record's binary writer exist.
- **Cost.** A secret-filled capture took about 70-110 ms on the test pages and 0.5 s on Conduit in the prototype, against 14-22 ms live. There is no dependency, paid resource or model call.

## Amendment (2026-10-28): the render restores each select's chosen option (#272)

A render showed each select's default option, because the archive holds no choice. Measured on Chromium 153.0.8010.12: a chosen option drawn in red showed 3,247 red pixels live and 0 in the render.

- **Options are in the match.** The DOM snapshot reports each chosen option (`optionSelected`). The plan lists every `<option>` the archive keeps as a kind, with its select's place among the document's selects and whether that select has `multiple`, and with whether it is chosen. So a scrub or reparse that moves an option, drops its select or changes how many options the select takes is caught like a moved field, and an option a script put into a `<template>` withholds. An option with a `contenteditable` attribute stays that kind and is emptied, and its choice is restored too.
- **Only booleans reach the render.** The walk sets each option's `selected` and nothing else. A select the page left with no option chosen gets `selectedIndex = -1`, since it picks its first option once every option is unchosen. What a select shows is its chosen option's label or text: archive text, scrubbed and scanned like the rest, so the render shows no string it didn't already hold. The `chosen-option` case, whose chosen option's text is the bound value, proves it.
- **The walk runs twice and chooses once.** In a customizable select (`appearance: base-select`), choosing an option copies its content, as new nodes, into the `<selectedcontent>` before the options, which the walk has already passed. So an editable element in the copy would escape the emptying and the text scan. A second walk checks, lists, empties and scans the final DOM, and chooses nothing. As first built it chose again. On a page where a bound value `multiple` makes a customizable select of two chosen options single, each choice then copied anew, and the last copy, the value split by an empty `<b>` in an editable element, escaped both: 3 of 3 captures were saved, each with 2,971 red pixels.
- **The choices are checked last.** After the emptying, each option's chosen state must be the plan's: emptying an editable element that holds an option takes the option out, and its select chooses another.
- **A copy of an editable option withholds.** A customizable select copies its chosen option's content into its `<selectedcontent>` as nodes that aren't editable, even when the option is (Chromium 153), so the emptying can't reach the copy. A capture whose `<selectedcontent>` holds a copy of an editable option's content is withheld, whether the page or the parser chose the option. Before, a select whose first option was editable was saved showing the copy: 5,586 red pixels, where the live page showed 406.
- **Measured.** With one walk, `chosen-option-copied` (the value split by an empty `<b>` in a chosen option's editable element) saved 8 of 8 captures, each with 5,180 red pixels. With two, all 8 hold none. `test_a_render_keeps_each_selects_chosen_option` shows a select the run chose and one the page left blank exactly as the live page does. The suite now runs 58 cases: 54 pages, 4 of them also at scale 2. Withheld now: that page, a list the scrub makes a drop-down, an option whose select the archive's parser drops, a chosen option the page added an editable element to, a chosen option inside an editable element, and a customizable select showing an editable option, chosen by the page or as its first.
- **Still withheld:** a customizable select whose chosen option holds different fields or editable elements from its default fails the first walk's match, as before.

## Amendment (2026-11-20): a live capture DevTools couldn't take is made again, once (#337)

CI withheld live captures now and then as "a DevTools call or the render failed": the first attempts of four runs, in tests the pull requests didn't touch, each passing on a rerun (#337). LAB_NOTES (2026-11-20) has the cause and the measurements, from a script outside the repo that takes one capture per fresh browser session after a navigation, as those tests do, under CPU load.

- **The cause.** The live capture's one `Page.captureScreenshot` is answered `Unable to capture screenshot`. Chromium 153 copies the page's surface once a forced redraw is reported presented, makes 5 more copies at once when the copy comes back empty, then gives up; under load the renderer's frame isn't there yet. At `1a3cb68e`, 13 of 128 live first captures failed so at background QoS, each answered in 0.01-0.29 s, far inside `CAPTURE_SECONDS`. The render path isn't exposed: its calls to the live page copy no surface, and 0 of 136 renders failed under the same loads. The render's own capture, Playwright's `page.screenshot`, sends the same command, so a render answered so is still withheld as before.
- **Options.**
  1. *Remove the cause.* The live path would have to wait for the renderer's next frame, and every way to do that is one this ADR or the launch refuses: a `requestAnimationFrame` in an isolated world runs in the page's worlds; Playwright's `page.screenshot`, which the live path never uses, runs script in the page's utility world; `HeadlessExperimental.beginFrame` needs every page created under DevTools' begin-frame control, which Playwright doesn't do; and Chromium's `CDPScreenshotNewSurface` feature, off by default in 153, copies the newest surface without the forced redraw but stops the browser with a `CHECK` on a hidden page (`PageHandler::CaptureScreenshot`). None was taken.
  2. *Make the capture again at once.* Measured at `1a3cb68e`: the next capture was answered the same in 9 of 13 cases, and 4 of 13 failed three in a row.
  3. *Make it again 0.25 s later.* Measured on `1a3cb68e`'s capture with this amendment's detach added: the second attempt succeeded in 13 of 13. Taken.
- **What is made again, and how.** `take_screenshot` makes a new capture only when an attempt raised Playwright's `Error` with exactly the message `screenshots.UNCAPTURED` (`CDPSession.send: Protocol error (Page.captureScreenshot): Unable to capture screenshot`), which only the live call can raise; the message is compared and kept nowhere. The new attempt is a whole capture: it enters `observing_page` anew, with the session's lock and the origin checks, and reads `secret_filled` under it, so a fill in the pause makes it a render; it opens its own DevTools session; and on the render path it takes a new snapshot, scrub, plan, render context and both render checks. Nothing of the failed attempt is reused. The OCR check runs once, on the image the attempt that took it returned.
- **The count and the pause.** `CAPTURE_ATTEMPTS` is 2, the smallest count the reproduction showed clears the fault, with the pause; `CAPTURE_PAUSE_SECONDS` is 0.25 s, fixed, between the attempts and outside their bounds.
- **The worst case.** Each attempt has its own bounds. Live: 2 × `CAPTURE_SECONDS` + 0.25 s = 10.25 s, and 15.25 s with `OCR_SECONDS` once in a run that binds a secret. Rendered: 2 × 2 × `CAPTURE_SECONDS` + 0.25 s = 20.25 s, and 25.25 s with OCR. Only a live attempt is ever made again, so a capture that ends rendered had at most one live attempt before it; the figures above are the bounds the docs state. A page that never answers again is still withheld within one attempt's `CAPTURE_SECONDS`, as ADR-0033 says, since a timeout is never made again; one that stops answering after an attempt was answered `UNCAPTURED` is withheld within the second attempt's, inside the live worst case.
- **Never made again:** any other `Error`, the tests' `Protocol error (Page.captureScreenshot): refused` and Playwright's own `TimeoutError`, a subclass of it, among them; the bound's `TimeoutError`; `ValidationError`; `PolicyEventError`; `DocumentChangedError`; and every `ScreenshotWithheldError` of a scrub, render or OCR rule. A second attempt that ends any of those ways gives that ending's own result and reason, and one answered `UNCAPTURED` again is withheld as "a DevTools call or the render failed", as before.
- **The failed attempt's session.** An attempt answered `UNCAPTURED` detaches its DevTools session, the last attempt too: the call has answered, and the detach runs inside the attempt's `CAPTURE_SECONDS`, which has cancelled nothing yet, so a page that stops answering then is withheld within the bound. A session whose call failed any other way still ends with its page (LAB_NOTES, 2026-11-14). The live path opens no render context.
- **Why this isn't one of ADR-0033's retries.** ADR-0033 holds that retries aren't proof that masking worked: a page that adapts can make one capture of several come out clean. Here no attempt vouches for another. Every attempt repeats every check, a withholding rule never leads to a second attempt, and the one answer that does is DevTools saying it captured nothing. An image a check refused is never followed by one taken in its place.
- **Not recorded.** No run record, `replay.json` or DATA_MODEL format counts the attempts. TESTING §6's "Any retry is explicit, counted, and reported" is met here by the named constants and these counts, a reading the maintainer accepted (below).
- **After the fix,** the same reproduction with `take_screenshot` in place of `_captured`, in 4 workers of 32 captures, run on this amendment's `screenshots.py` over main at `1a3cb68e1729dc421b79e31f6d42bfd72ebe094a`: of 128 live captures, 20 were answered `UNCAPTURED` at the first attempt, and all 128 were saved.
- **Tests** (`packages/runner/tests/test_screenshot_attempts.py`): the fault once, with the real message, returns a `Screenshot` of the viewport's size that saves, from two DevTools sessions, both detached, no browser context left, and the OCR check read only the image returned; the fault on every attempt is withheld after `CAPTURE_ATTEMPTS` sessions, each detached; a detach after the fault that never answers is withheld within the bound; and a refused call, an unreadable reply, an archive over `ARCHIVE_CHARS`, the bound's timeout and an OCR rule each make one attempt and keep their reasons.
- **Accepted by the maintainer** (2026-11-21, after the job escalated):
  - *TESTING §6:* the named constants and the documented counts meet "Any retry is explicit, counted, and reported". No run record counts the attempts, and no record format changes.
  - *The test #337 asked for:* the deterministic injection of Chromium's real message, above, meets the issue's "a test that reproduces the failure under load". The load reproduction stays evidence only and isn't committed, since a test that rests on CPU load would itself be flaky and CONSTRAINTS.md refuses rerun-until-green.
  - *The margin:* 2 attempts and the 0.25 s pause stay as measured, rather than 3 attempts (15.5 s live and 30.5 s rendered, plus OCR).

## Amendment (2026-12-24): a render that navigates gives no picture (#452)

**The gap.** A render runs no script, but a `<meta http-equiv="refresh">` needs none. It loads the archive's page again, and nothing empties the new document: the render's last steps, `RESTORE` and `DROP`, ran on the old one. The archive's own scrub cuts out a value only where it is whole, so a value split by tags or shown in groups came back, and OCR was the only check left. #369's round 3 security review, at 68459a81, made 12 captures of pages with a refresh after 1 s, each picture delayed by 1.2 s: 11 were taken with the whole value readable, and OCR caught the other. Only a first baseline's render was withheld when it navigated (ADR-0024's #369 amendment). Saved evidence, the verifier's picture and strict replay's `pixel_diff` crop were not.

**What holds.**
- **Every render is watched,** with the text check or without it. A navigation of its page or of any frame in it withholds the picture, with the reason `the render moved on from the document that was scrubbed`. A refresh to a missing page counts, and so does one to a fragment.
- **The watch starts** as soon as the render has loaded, before `RESTORE` is sent. Not earlier, since the load itself navigates the page and its frames. A document that commits before `RESTORE` runs is the one `RESTORE` checks and empties. *Corrected 2026-12-25:* that was a measurement. A document still loading then withholds the picture now (#499's amendment, below).
- **It ends after the picture,** once the render's page has answered one more evaluation. A check before the picture isn't enough: Chromium holds a capture while a navigation is pending, then captures the new document. And neither Playwright nor DevTools promises that a navigation is reported before the picture that shows it is returned. The evaluation's answer comes from the page itself, after the reports of the navigations before it. With no report by then, the picture shows the document that `RESTORE` emptied.
- **A navigation under way when the picture is asked for:**

  | What happens to it | Result |
  |---|---|
  | It commits before or during the capture | Withheld: the picture may show the new document |
  | It commits after the capture and before the watch ends | Withheld, though the picture is clean |
  | It never commits | The capture doesn't answer, and `CAPTURE_SECONDS` withholds it. *Corrected 2026-12-25:* only for a navigation of the page itself that stays pending (#499's amendment, below) |
  | It starts after the capture and hasn't committed when the watch ends | The picture is kept: it shows only the emptied document |

**Options.**
1. *Withhold a render that navigates.* **Chosen.** It fails closed, and it doesn't matter what made the render navigate.
2. *Take the refresh out of the archive.* This keeps the picture, but it rests on recognising every spelling of a refresh, and it stops no other reload.
3. *Refuse the render's navigation requests with `route.abort("aborted")`.* The old document stays, but a refresh to `about:blank` or to a fragment asks for nothing and still navigates.
4. *Call `window.stop()` in `RESTORE`,* which cancels the refresh and keeps the picture. It did so for each kind of refresh the spec writer tried, with scripts that aren't in the repository: of the page and of a frame, each to itself, to a missing page, to `about:blank`, to a fragment and to a `data:` URL. It is a possible later step on top of the watch, never in its place, since a refresh can land before `RESTORE`.
5. *Check the text of every render,* which ADR-0024's #369 amendment turned down, so that strict replay's P4 wouldn't move. That choice stands. Only its rule on a render that moves on now holds for every render, so that rule can now give strict replay a P4.

**What is left.** A page whose refresh lands while its render is open gets no picture: evidence says why, the verifier isn't asked, and a `pixel_diff` is `inconclusive` (P4). A refresh after 0 s already ended so. The picture isn't taken again, since a withholding rule never leads to another attempt (the #337 amendment). A navigation just after a clean picture withholds it too, because from outside the two can't be told apart.

**Tests.** `packages/runner/tests/test_render_refresh.py`, with a real refresh and with OCR reading nothing, so only the watch can withhold. With `screenshots.py` as it is at fd07a1c6, `uv run pytest packages/runner/tests/test_render_refresh.py` fails 14 of its 20 tests, one of them, which checks the text, on the reason's words alone. In four of them the page's own refresh lands in the render, and the picture that was taken shows the value. All 20 pass at this amendment's commit. `test_a_crop_whose_render_refreshes_is_refused`, in `test_pixel_diff.py`, holds strict replay's P4.

**Who decided.** The factory's orchestrator and spec writer, on 2026-12-24. The maintainer hasn't reviewed it.

## Amendment (2026-12-25): a render that would show a document its scrub didn't walk gives no picture (#499)

**The gap.** `RESTORE` followed `contentDocument` for two tag names, `iframe` and `frame`. Other elements hold documents too, and the archive carries those of an `<object>` and an `<embed>`. The render showed them as their files hold them: no editable element emptied, no field's value dropped, no text scanned. So a value that such a document echoed in groups, or split by `<b>` and `<i>`, was in the picture, and OCR was the only check left. No refresh and no race was needed. #452's security review found it, at e18ecdaf. Saved evidence, the verifier's picture and strict replay's `pixel_diff` crop could show it. A first baseline couldn't, since its text is checked (ADR-0024's #369 amendment).

**What holds.**
- **The rule goes by the browser's list of documents,** Playwright's `page.frames`, and not by tag names. It runs in every render, with the text check or without it, right after `RESTORE` and while #452's watch is on.
- **A frame is fine** when `RESTORE` walked its document, when its element isn't drawn, or when the frame around it isn't drawn. Any other withholds the picture, with the reason `the render shows a document that wasn't scrubbed`. A sandboxed `iframe`, which `RESTORE` hides, is fine as before, and so is a frame inside it.
- **It judges what the picture will show,** not what is drawn when it looks. With `animations="disabled"`, Playwright's documentation says of a screenshot that "finite animations are fast-forwarded to completion" and "infinite animations are canceled to initial state" ([`page.screenshot`](https://playwright.dev/python/docs/api/class-page#page-screenshot-option-animations)). The rule does the same first, for the element and everything around it. Without that, an `<object>` that an endless animation hides was fine when the rule looked, and in the picture with its value. On a page with a frame, the text check comes after this too: a value that only a running animation shows no longer withholds, and isn't in the picture, while one that appears only once those animations are settled now does. *Corrected 2026-12-25:* this said "the animations", but they are only those of the element's document and of the shadow roots around it. #516 settles those of every document and shadow root that `RESTORE` walks, on a page with no frame too, and those that start or run on only because another was settled.
- **A document that `RESTORE` didn't walk, and that isn't drawn when the rule looks, is emptied,** innermost first, just before the picture. An SVG's own animations (`<set>`, `<animate>`) go on, so one can still draw the frame by then, and there is nothing in it. A picture whose text is checked has these documents checked too, before they are emptied (ADR-0024's #369 amendment). A style can't do this. The rule as first built hid the element with an inline `visibility: hidden !important`, and a page could undo that: among `!important` rules, a shadow root's sheet beats the style of an element in its slot, and the archive keeps the sheets that a shadow root links. The factory's security review took pictures that showed the value that way.
- **What a page names can't lead it away.** A control named `parentNode` stands in for that property of its form, and an image named `getAnimations` for its document's. So the rule reads each of them by its prototype's own, as `binding.py` does (LAB_NOTES, 2026-10-08), and its climb from the element ends at the document. As first built, an `<img name=host>` beside any `iframe` made the climb endless, which cost the page its picture.
- **A document that is still loading withholds.** `RESTORE` can't check what hasn't come. When the page's document or a frame's isn't `complete`, the capture ends with the reason for a render that doesn't match its snapshot.
- **It fails closed.** An error in the rule withholds the picture as any failed call does, and a frame whose parent isn't listed counts as drawn.

**Options.**
1. *Withhold the picture.* **Chosen.** It is one check, whatever element holds the document. It costs the picture of every page that shows an HTML or SVG document in an `<object>` or `<embed>` after a fill.
2. *Hide the element, and withhold only when that fails.* It keeps the rest of the picture. But a `pixel_diff` of a hidden chart compares a blank with a blank and passes without having looked, and the verifier gets a blank to judge. A check that can't look has to say `inconclusive`.
3. *Walk the two elements as frames are walked.* An `<embed>` has no `contentDocument`, the plan and the match of kinds would grow, and a third element would still get through.
4. *Compare the number of documents that `RESTORE` walked with the browser's.* It can't say which one is missing, so it would also withhold for a frame that isn't drawn.

**What was probed,** on macOS arm64 with Chromium 153.0.8010.12 and Playwright 1.63.0, by scripts that aren't in the repository:

| Case | Result |
|---|---|
| `<object>` or `<embed>` holding HTML, XHTML, XML, SVG or plain text, from any address, with its own `type`, or with none unless that address's path ends as another image's, such as `.png`, in a frame, a `srcdoc`, a shadow root, a slot or another `<object>` | Withheld |
| HTML in either with `type=image/svg+xml` or `text/plain`; an SVG in either with `type=text/html`; HTML, XML or plain text in an `<object>` with no `type` and such an address | A document all the same: withheld |
| HTML in an `<object>` with `type=image/png`, whose document comes after the load | Withheld, by this rule or by #452's watch |
| HTML in an `<embed>` with `type=image/png`; HTML, XML or plain text there with no `type` and such an address; HTML or an SVG in either with a `type` that Chromium doesn't know; an `<object>` put in `<head>` by a script; a PDF, for which the headless shell has no viewer | No document in the render: the picture is kept, and shows none |
| An SVG in either whose `type` is another image's, such as `image/png`, or which has no `type` and an address whose path ends as such an image's, such as `.png`; an SVG in `<input type=image>` | **Shown as an image, and no frame.** See *What is left* |
| An `<embed>` put in `<head>` by a script | Withheld. The live page shows nothing there, and the render's parser moves it into the body, where its frame is empty |
| A PNG in either element with its own `type`, or with none and an address whose path ends as such an image's, such as `.png` | No document: the picture is kept, with the PNG in it |
| A PNG in either element with no `type` and any other address, one that ends in `.svg` too | Chromium makes a document of it: withheld |
| `<fencedframe>` | Withheld. The render's frame was empty, and a page's script couldn't give it a document: `new FencedFrameConfig(…)` answers `Illegal constructor` |
| `<portal>` | Chromium doesn't know it: the picture is kept |
| An `iframe` in a shadow host that no slot shows; a sandboxed one; one in a closed `<details>` or `<dialog>`; one that never got its document, as it is lazy and far down, or its address is refused, missing or never answers | The picture is kept, and doesn't wait for the frame |
| An SVG shown as an image, in `<img>` or a CSS `url()` | **Shown, and no frame.** See *What is left* |

`<fencedframe>` is the one element found, beside `<object>` and `<embed>`, that costs a page a picture it had. Letting through a frame that never loaded anything would keep it, and that of the page with an `<embed>` in its `<head>`. That was turned down, since it gives up one of two guards for an element that shows nothing.

**What is left.**
- **An SVG shown as an image** is drawn as its file holds it, and makes no frame that the rule could see. That is one in an `<img>`, a CSS `url()` or an `<input type=image>`, and one in an `<object>` or an `<embed>` whose `type` is another image's, such as `image/png`, or which has no `type` and an address whose path ends as such an image's, such as `.png`. *Corrected 2026-12-25:* it is the path that counts, here and in the table, so `a.png?v=1` is such an address and `a?f=.png` isn't (#516). The scrub cuts a whole value out of it, but one in groups or split by elements stays, and only OCR can catch it.
- **A page with such a document gets no picture after a fill.** Evidence says why, the verifier isn't asked, and a `pixel_diff` is `inconclusive` (P4). So a baseline of such a page can't be compared after a fill any more.
- **What an SVG's own animation would show only later** isn't in the picture, when it is in a document that `RESTORE` didn't walk: that document was emptied.
- **An endless animation in a shadow root beside the element** can still give a picture with a blank where the rule means to withhold. The rule settles the animations of the document and of the shadow roots around the element, and Playwright those of every shadow root. Nothing leaks, since the document was emptied. *Closed 2026-12-25 by #516,* which settles those of every shadow root that `RESTORE` walks, and once more in the step that looks at the element. Another blank is still possible, as before: when the page shows the element only after that look (#530).
- **Three older ways around `RESTORE`'s own walk** are open, with no `<object>` or `<embed>` in them, and #516 holds them: a closed shadow root that the render's parser makes, a page's names that lead the walk away, and an SVG `<use>` of an element that no slot shows. *Closed 2026-12-25 by #516* (the next amendment).

**Two corrections to the #452 amendment.** Both lines are marked where they stand.
- *"It never commits"* is withheld by `CAPTURE_SECONDS` only for a navigation of the page itself that stays pending. A frame's that stays pending, and any that ends with no commit, such as a download or an answer of 204, keeps the picture, which shows the emptied document.
- *"A document that commits before `RESTORE` runs is the one `RESTORE` checks and empties"* was a measurement. #452's security review found a frame still loading when `RESTORE` ran in 2 of 180 captures, at e18ecdaf, with a script that isn't in the repository. None showed the value. It is a rule now: such a document withholds the picture.

**Tests.** `packages/runner/tests/test_render_documents.py`, with every page in one browser session and with OCR reading nothing, so only the rule can withhold. With `screenshots.py` as it is at d160eaee, `uv run pytest packages/runner/tests/test_render_documents.py` fails 18 of its 29 tests, and in 13 of them the picture that was taken shows the value. The 11 that pass are the pages that keep their picture, such as one with a PNG in an `<object>`, a frame inside a sandboxed one, or a frame beside an image named `host`. All 29 pass at this amendment's commit.

**Who decided.** The factory's orchestrator and spec writer, on 2026-12-25. The builder found that animations defeat the rule as first worded, the factory's security review that a page can undo a style that hides, and both of its reviews that a page's names led the climb away. The maintainer hasn't reviewed it.

## Amendment (2026-12-25): a page can't keep a typed value out of the last checks of its render (#516)

**The gap.** `RESTORE` walks the render, empties its editable elements, sets its fields and reads the text that is left. What the walk missed was drawn as the archive held it. A value there in groups or split by elements was in the picture, and OCR was the only check left. #499's security review found the first three ways, this ticket's spec writer the next two, and its security review the last:
- *A closed shadow root that the render's parser makes.* A script appends a `<template shadowrootmode="closed">`, which does nothing on the live page. The render's parser makes a root of it, which no script can enter. The text of an `<xmp>` or a comment can spell one too, since the archive writes it as it is, and so can an XSLT that the live page never ran.
- *Names.* A `<form name=shadowRoot>` in a document, or a control of that name in a form, stands in for the property. The walk went into it and passed over the rest.
- *An SVG `<use>`,* which draws a copy of an element that no slot shows. The walk follows the slots.
- *A slot in a frame.* The walk asked whether the slot's root was a `ShadowRoot` of the page's own class. A frame's never is, so it read nothing that such a slot shows.
- *An element named `template` that is none of HTML's.* The walk passed over it by name, and MathML's is drawn.
- *A CDATA section,* which only an XML document holds, such as a frame's XHTML. It is drawn as text, but it is a kind of node of its own, and the walk read text nodes alone.

**What holds,** in each document that `RESTORE` walks:
- **A render with a node in a closed shadow root gives no picture,** with the reason `the render holds a closed shadow root, which can't be scrubbed`. The browser's own tree says so: [`shadowRootType`](https://chromedevtools.github.io/devtools-protocol/tot/DOMSnapshot/#type-NodeTreeSnapshot) in a DevTools DOM snapshot, taken after `RESTORE`. It is asked in every render, strict replay's too, so how the page spells such a root doesn't matter.
- **The live page's closed roots are as before,** whether a script made them or the parser did. Blink writes each as `shadowmode`, the render opens it, and the walk enters it.
- **All other text is read, a CDATA section's too, and every element with a `contenteditable` attribute is emptied, drawn or not.** A second pass takes what the flat tree leaves out. Its text is scanned after the flat tree's, so it parts none of that. The match of kinds stays on the flat tree, as the snapshot lists it.
- **No name stands in for what the walk reads.** It reads each property that a page could name by the node's own prototypes.
- **Every animation is settled first,** in each document and shadow root that the walk enters, and not only around a frame. So #499's rule and the text check see the page with its animations settled, as the picture has them, on a page with no frame too. In a render with a frame, the rule settles once more in the step in which it looks, since an animation can start in between: a scroll-state query can start one, and the browser answers that a frame later. Without this, an endless animation that hid an `<object>` at the look left a blank in the picture, which shows the page without that animation. What can still change after the checks look is in *What is left*. The settling goes on until each animation is at its end or cancelled. #499's rule made one pass, as Playwright does, and settling one animation can start another, or lengthen one that had ended. Playwright then put that one at its end, in the picture and after the checks. So on a page with a frame, a value that it showed passed a first baseline's text check. The builder of this ticket found the first case, and its code review the second. The rule goes by where an animation stands, and not by its `playState`: one that is paused with no timeline is never "finished", so waiting for that would withhold an ordinary page, and one on a scroller's timeline can be, though Playwright cancels it. A settling that never ended would be withheld by `CAPTURE_SECONDS`.
- **It fails closed.** A snapshot that can't be taken or read withholds the picture, as any DevTools call does.

**Options.**
1. *Ask the browser's tree, and withhold.* **Chosen.** It costs a picture only where a page's own shadow markup never took effect.
2. *Leave the template inert in the render,* as on the live page. It would keep that picture, but it rests on recognising every spelling.
3. *Enter the closed root through DevTools and check it there.* It would keep the picture too, with every rule of the walk written a second time.
4. *Ask only when the archive holds a `<template` tag.* Most captures would send DevTools what they did. It was tried, and two pages got past it: one with an escaped `srcdoc` in the text of an `<xmp>`, and one with an XSLT.
5. *Withhold for any `<use>`,* which would cost most pages with icons every picture after a fill. Or *read only what a `<use>` points at,* which has to resolve each reference as the browser does.

**What was probed,** on macOS arm64 with Chromium 153.0.8010.12 and Playwright 1.63.0, by scripts that aren't in the repository:

| Case | Result |
|---|---|
| A closed template that a script appends, with split text, an editable element or a field's `value`; with other attributes first, its name or mode in capitals, or in an SVG's namespace; in a frame or a sandboxed one; as the text of an `<xmp>`, a `<noembed>` or a comment; in an escaped `srcdoc` in such text; by an XSLT in an XHTML page | Withheld |
| The same in a `<template>`'s content, on a host that has a root already, or as it stands in an XHTML page | Never a root that is drawn: the picture is kept |
| An empty one | No node to find: the picture is kept, and lacks the host's own children, which are still read |
| A closed root of the live page, by a script or by the parser, in a frame too | The picture is kept, with its content |
| `<use>` of a `<text>`, a `<symbol>` or another `<use>` that no slot shows, or of a slot's own content while it shows others, in a frame or a shadow root too | Withheld when that text spells a value, and otherwise kept |
| `<use>` of a `<foreignObject>`, of a `<template>`'s content, or into another file that nothing else on the page shows; a `<pattern>`, a `<marker>` or an `<feImage>` of what no slot shows | Draws none of it. Text that no slot shows is read all the same |
| `<use>` into a file that a frame or an `<img>` on the page shows too | **Can draw it, unscrubbed or unread.** See *What is left* |
| An animation that is paused, endless, or on a scroller's timeline, or has no timeline | Costs no picture |
| A form, an image or a control named for each property that the walk reads, and a `<frameset>`'s frame named for four of them | Judged by what the page holds |

**What it costs.** One DevTools call and a second pass in every render. Measured on macOS arm64 beside other work, with `screenshots.py` as it is at 160851d8 and at 63cfbad3 on the branch, as medians of 12 captures in each of two runs. The command was `./run.sh <tree> t3.py`, in `scratch/builder/` of this ticket's job folder, which isn't in Git:

| Page | The walk, before and after | The snapshot and its check | The whole capture, before and after |
|---|---|---|---|
| Small | 3 ms, 4 ms | 2 to 4 ms | 69 to 76 ms, 75 to 98 ms |
| A table of 200 rows | 8 ms, 10 ms | 15 to 28 ms | 219 to 227 ms, 232 to 330 ms |
| 300 web components | 5 to 6 ms, 8 ms | 9 to 15 ms | 191 to 198 ms, 208 to 285 ms |
| A table of 700 rows, an archive of 99,493 characters | 16 ms, 24 to 25 ms | 49 to 68 ms | 590 to 601 ms, 651 to 811 ms |

So the change adds 3 to 5 ms to the small page and 57 to 76 ms to the largest. The rest of what moves between the runs is the machine's load. The second settling, at 66537fd6, runs only in a render with a frame, so not on these pages. With one frame more on each, the step that looks took 8 to 9 ms with it and 8 to 10 ms without it, at 7d9e4739. On a page with 1,000 animations and 20 frames it took 177 to 228 ms with it and 46 to 63 ms without it, and 156 to 243 ms at 160851d8, which settled there too (`t4.py`, beside the script above). A call that fails withholds, so strict replay has one more way to a P4. `test_every_other_capture_asks_devtools_what_it_did` has the call in its row for a render that nobody asks to check. That row no longer tells whether such a render's text is checked, so a page with a hidden value in `test_render_walk.py` holds that it isn't.

**What is left.**
- **A page with such markup gets no picture after a fill,** even when it isn't drawn or is in a sandboxed frame. Evidence says why, the verifier isn't asked, and a `pixel_diff` is `inconclusive` (P4).
- **A page's own `<template shadowrootmode="open">`** that did nothing on the live page becomes a root in the render too. It is checked like any other, but the picture then shows what the page never did.
- **The scan reads text in the order of the markup.** A value whose parts are drawn in another order, by CSS's `order` or by a `<use>`, isn't found. Nor is one in groups in ordinary text, or one that CSS's `content` draws in parts. OCR is the check for these, as before.
- **A first baseline's text check reads the flat tree alone** (ADR-0024's #369 amendment). A value in groups that a `<use>` draws from an element that no slot shows passes it. #527 holds that.
- **What an editable element held can still be drawn (#530).** The render's parser moves some of it out of the element, such as a `<div>` that a script put in a `<p contenteditable>`, or text put straight into a `<table contenteditable>`. And a frame's document is also served at its own address, as it was before the walk emptied it, so an SVG `<use>` or `<image>` of that address draws it. A value there in groups is in the picture. A first baseline's text check finds the first and misses the second. A `<use>` of a file that an `<img>` shows too can draw that file's split text, which no check but OCR reads. All of this was so before.
- **A first baseline's picture can show what starts after its text was read (#530).** Playwright hides the caret just before the picture, by writing `caret-color` into the `style` of each field and editable element, and a page's rule can wait for that. Emptying a dropped field can start an animation by a rule on its `value`. An SVG's own animation can change a `class` in between, which was seen only with a pause planted there. This was so before too.
- **A picture can have a blank where it should be withheld (#530),** when the page shows an `<object>` or an `<embed>` only after #499's rule has looked, and its document was emptied. A page's rule can wait for the `caret-color` that Playwright writes just before the picture, or for a scroll-state query that the browser answers a frame later, and an SVG's own animation can change a `class` then. This was so before too. A page whose query shows the element had a blank in 69 of 90 captures at 160851d8 and in 81 of 90 at 66537fd6 (`c11.py`), as the frame came before the look or after it. No value shows, but a `pixel_diff` could compare two blanks.

**Three corrections to the #499 amendment,** marked where they stand: which animations it settled, that an address counts by its path, and the two residuals that are closed here. The first two came from the factory's reviewers and approver.

**Tests.** `packages/runner/tests/test_render_walk.py`, with every page in one browser session and with OCR reading nothing. With `screenshots.py` as it is at 160851d8, `uv run pytest packages/runner/tests/test_render_walk.py` fails 27 of its 36 tests, and in 17 of them the picture that was taken shows the value, in each of three runs. Of the nine that pass, seven are pages that keep their picture, such as those with a closed root of their own, one has a split value around what no slot shows, and one is the page whose animation starts just before the look, which that code settled there. All 36 pass at 66537fd6, the branch's last change to the code.

**Who decided.** The factory's orchestrator and spec writer, on 2026-12-25. The builder decided that the settling goes on, and after the code review's finding, how it tells that an animation is settled. The orchestrator decided that the blank which this change had first added is closed here. The maintainer hasn't reviewed it.
