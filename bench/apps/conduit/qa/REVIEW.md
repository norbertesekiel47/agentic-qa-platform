# Dry compile-rules review: Conduit specs

The dry review (ADR-0023) of the five pilot specs, written for M0, and of the specs M3 adds, whose sections follow *Evidence*. The compiler didn't exist until M1, so these tables record, for every expectation, the check(s) from DATA_MODEL §7 that **establish** it, and the weaker proxy it must not compile to. `aqa explore` must compile every spec here, and its compiled assertions are compared with its table. Any disagreement is a finding about the spec or the compiler.

This file holds no ground truth: which case breaks which expectation lives only in `bench/manifest.v1.json`.

## Rules applied
- Every expectation maps to at least one check that establishes it. There are no proxies, and every expectation below has an establishing check.
- **Subject and claim** (DATA_MODEL §7). What an expectation is about is its target's meaning, so "jake's comment" needs no author check. Everything it says about that target is checked, and a spec doesn't claim what no check can establish.
- **Assertions run after the last step,** so each UI expectation describes the final page. Persistence is shown by the final state: a reload step, or a probe.
- **A count claim needs a probe.** The §7 checks can't count elements on a page, so "exactly N" uses a read-only probe on the app origin.
- Expectations with no establishing check were left out rather than weakened. For example, "the comment box is empty again" needs an input-value check, and §7 has none.

## Specs

### `login`
| # | Expectation | Establishing check(s) | Not acceptable |
|---|---|---|---|
| 0 | The home page is shown after signing in | `url_matches` `^/$` (path) | A "Global Feed" heading: signed-out visitors see it too |
| 1 | A "Your Feed" tab is shown | `text_visible` "Your Feed" (only signed-in users see it) | — |
| 2 | The header has "New Article", "Settings" and "reader" links | `text_in_target` on the header nav, one per link | `text_visible` anywhere on the page |
| 3 | The header no longer has "Sign in" or "Sign up" links | `not_visible` for each, scoped to the header nav | — |
| 4 | *(visual: deterministic)* Those three links are visible and not covered | `visible_unoccluded` for each link (hit test at its center, in viewport, non-zero size) | Expectation 2 again: text in the DOM says nothing about what covers it |

### `read-article`
| # | Expectation | Establishing check(s) | Not acceptable |
|---|---|---|---|
| 0 | Title "Testing without flakes" | `text_in_target` on the banner `h1` | — |
| 1 | Author shown as anna | `text_in_target` on the banner's author link | — |
| 2 | Publication date January 4, 2026 | `text_in_target` on the **banner's** date | **`text_visible` "January 4, 2026"**: reader's comment on this article shows the same date, so that check passes even when the article's own date is wrong |
| 3 | Body includes "Most flaky tests are really flaky data." | `text_in_target` on the article body | — |
| 4 | Tagged "testing" | `text_in_target` on the article's tag list | `text_visible` "testing": the title "Testing without flakes" matches it |
| 5 | reader's comment "Deterministic data helped us most." is shown | `text_in_target` on the comment list | — |
| 6 | Visitors are invited to sign in or sign up to comment | `text_in_target` "Sign in or sign up to add comments on this article" on the signed-out comment prompt | `text_visible` "to add comments on this article": it still passes when the "Sign in" and "sign up" links are gone. `text_visible` "Sign in": the header has that link too |

### `post-comment`
| # | Expectation | Establishing check(s) | Not acceptable |
|---|---|---|---|
| 0 | The comment "Thanks for the warm welcome!" is shown | `text_in_target` on the comment list | — |
| 1 | The new comment shows reader as its author | `text_in_target` on that comment card's author link | `text_visible` "reader": the header shows it too |
| 2 | jake's comment "Glad to be here." is still shown | `text_visible` | — |
| 3 | Saved once: the article now has exactly 2 comments | `probe_equals` `comment_count` = 2 | Expectation 0: the UI inserts the new comment without reloading, so seeing it proves neither that it was saved nor that it was saved only once |

### `favorite-article`
| # | Expectation | Establishing check(s) | Not acceptable |
|---|---|---|---|
| 0 | The favorite button reads "Unfavorite Article" (after the reload step) | `text_in_target` on the banner's favorite button | The same check without the reload: the UI updates the button optimistically before the server confirms |
| 1 | The favorites count shows 1 (after the reload step) | `text_in_target` on the banner's favorites count | Same as expectation 0 |

### `publish-article`
| # | Expectation | Establishing check(s) | Not acceptable |
|---|---|---|---|
| 0 | The new article's page shows the title "Benchmarks we trust" | `url_matches` `^/article/benchmarks-we-trust-` (**case-insensitive**) and `text_in_target` on the banner `h1` | A lowercase or exact slug pattern (see findings) |
| 1 | Body reads "Every number cites the commit that produced it." | `text_in_target` on the article body | — |
| 2 | Tagged "testing" and "benchmarks" | `text_in_target` on the article's tag list, for each tag | — |
| 3 | Shown with jake as its author | `text_in_target` on the banner's author link | `text_visible` "jake": the header shows it too |
| 4 | Exactly one article is created: jake now has 6 | `probe_equals` `jake_article_count` = 6 (5 seeded) | `network_seen` `POST /api/articles`: it proves one request happened, not that only one article exists |

## Findings for M1 (locators and patterns)
- **Icon fonts add a character to accessible names.** Header links and several buttons begin with an Ionicons glyph: a private-use character from CSS `::before`, which Chromium includes in the name (`" New Article"`). Exact or anchored name locators match nothing. Match names as substrings, or strip private-use characters first.
- **Slugs keep the title's case and add a random suffix** (`/article/Benchmarks-we-trust-5d7dc78d`). URL checks are case-insensitive and never assert the suffix (README: content created during a run).
- **The article page renders the author meta twice** (banner and footer), and the favorite button twice. Targets must resolve to one element, so bind to the banner.
- **Order is not asserted anywhere.** Upstream breaks ties in creation time arbitrarily (LAB_NOTES, 2026-09-28).

## Evidence
On the clean app, a Playwright 1.63.0 walk-through of every spec (a throwaway script, not committed) evaluated each expectation above with its listed check. It also recorded all four invariants (`console_errors`, `js_exceptions`, `http_5xx`, `broken_images`). **44 of 44 checks held:** 24 expectation checks, including the date trap in `read-article` expectation 2, and 20 invariant checks. The SHA and the date are in the pull request that added this file.

Because the script was never committed, these counts can't be re-run from the repository. The committed, repeatable evidence for the planted changes is `bench/harness/toggle.py`, and at M1 the compiled assertions replace this table. Later, `login` expectations 1 and 2 were reworded to drop words that no check establishes (subject and claim). Their checks didn't change, so this evidence still covers them.

`read-article` row 5 later dropped its author check (#31):
- "reader's comment" is the expectation's subject, so replays don't re-check it, just as `post-comment` row 2 doesn't re-check jake.
- Its target moved from the card holding the text to the comment list, the same target `post-comment` row 0 uses. Finding the card by the text the check verifies would be circular (ADR-0025).
- The walk-through's check (a card with that text that also contained "reader") implies the new one, so this evidence still covers it.

`read-article` expectation 6 got its current check after a review showed that the old one (`text_visible` "to add comments on this article") still passes when the "Sign in" and "sign up" links are gone. A walk through that spec's steps (Playwright 1.63.0) found the prompt's whole sentence, with both links inside it, on the clean app and under each of the 7 flags: **8 of 8**. The SHA, the date and the script are in the pull request that changed this check.

## Specs added in M3: account flows
The rules above hold for these too. The page patterns are on the path, with its query where one is given.

### `register`
| # | Expectation | Establishing check(s) | Not acceptable |
|---|---|---|---|
| 0 | The home page is shown after signing up | `url_matches` `^/$` (path) | A "Global Feed" heading: signed-out visitors see it too |
| 1 | A "Your Feed" tab is shown | `text_visible` "Your Feed" (only signed-in users see it) | — |
| 2 | The header has a "casey" link | `text_in_target` on the header nav | `text_visible` "casey" anywhere on the page: a profile page's heading passes it with no such link in the header |
| 3 | The header no longer has "Sign in" or "Sign up" links | `not_visible` for each, scoped to the header nav | Expectation 2 again: a new link doesn't show that the old ones are gone |

### `update-settings`
| # | Expectation | Establishing check(s) | Not acceptable |
|---|---|---|---|
| 0 | bookworm's profile page is shown | `url_matches` `^/profile/bookworm$` (path) | `text_visible` "bookworm": the header shows the new name on any page |
| 1 | The profile shows the username "bookworm" | `text_in_target` on the profile's heading, above the bio | `text_visible` "bookworm" anywhere on the page: the header shows it too |
| 2 | The profile shows the bio "Reads a lot, writes a little." | `text_in_target` on the profile's bio, which the page reads back from the server | The text still in the settings form: it proves the bio was typed, not that it was saved |
| 3 | The header has a "bookworm" link | `text_in_target` on the header nav | `text_visible` "bookworm" anywhere on the page: the profile's heading shows it too |
| 4 | *(visual: deterministic)* The user's picture at the top of the profile page is round and centered | `pixel_diff` on the picture's block, `div.user-picture`, which holds nothing else | `visible_unoccluded` on the picture: it passes however the picture is drawn. `pixel_diff` on the whole profile header: the username, the bio and the button change it too |

### `follow-author`
| # | Expectation | Establishing check(s) | Not acceptable |
|---|---|---|---|
| 0 | Your Feed is the feed shown, at the address /?feed=following | `url_matches` `^/\?feed=following$` (path and query) | `text_visible` "Your Feed": the tab is there whichever feed is shown |
| 1 | Your Feed lists anna's articles "Flaky tests are bugs" and "Welcome to Conduit" | `text_in_target` on the article list, one per title, with Your Feed shown (expectation 0) | The same titles in the Global Feed: it lists them whoever the reader follows. A button that reads "Unfollow": it shows the answer to the click, not what was saved |

### `login-model`
| # | Expectation | Establishing check(s) | Not acceptable |
|---|---|---|---|
| 0 | The home page is shown after signing in | `url_matches` `^/$` (path) | A "Global Feed" heading: signed-out visitors see it too |
| 1 | A "Your Feed" tab is shown | `text_visible` "Your Feed" (only signed-in users see it) | — |
| 2 | The header has "New Article", "Settings" and "reader" links | `text_in_target` on the header nav, one per link | `text_visible` anywhere on the page |
| 3 | The header no longer has "Sign in" or "Sign up" links | `not_visible` for each, scoped to the header nav | — |
| 4 | *(visual: model)* Those three links are visible and not covered | `model_verify` on the header nav's list of links | Expectation 2 again: text in the DOM says nothing about what covers it |

### `update-settings-model`
| # | Expectation | Establishing check(s) | Not acceptable |
|---|---|---|---|
| 0 | bookworm's profile page is shown | `url_matches` `^/profile/bookworm$` (path) | `text_visible` "bookworm": the header shows the new name on any page |
| 1 | The profile shows the username "bookworm" | `text_in_target` on the profile's heading, above the bio | `text_visible` "bookworm" anywhere on the page: the header shows it too |
| 2 | The profile shows the bio "Reads a lot, writes a little." | `text_in_target` on the profile's bio, which the page reads back from the server | The text still in the settings form: it proves the bio was typed, not that it was saved |
| 3 | The header has a "bookworm" link | `text_in_target` on the header nav | `text_visible` "bookworm" anywhere on the page: the profile's heading shows it too |
| 4 | *(visual: model)* The user's picture at the top of the profile page is round and centered | `model_verify` on the picture's block | `visible_unoccluded` on the picture: it passes however the picture is drawn |

### Evidence for the account flows
On the clean app, a Playwright 1.63.0 walk through `register`, `update-settings` and `follow-author` (a throwaway script, not committed) evaluated each expectation above with its listed check, and all four invariants. It ran twice: **46 of 46 checks held**, 22 expectation checks and 24 invariant checks. For `update-settings` expectation 4, the picture's block was wholly inside the viewport, showed a round picture in its center, and had identical pixels in both walks. That check has no baseline image yet. The SHA, the date and the script are in the pull request that added these sections.

The twins take their originals' steps, so this walk and the pilots' cover their expectations 0 to 3. No `model_verify` check has run on their expectation 4.

## Specs added in M3: feeds and articles
The rules above hold for these too, and the page patterns are on the path, with its query where one is given.

### `page-through-articles`
| # | Expectation | Establishing check(s) | Not acceptable |
|---|---|---|---|
| 0 | Page 2 of the Global Feed is shown, at the address /?page=2 | `url_matches` `^/\?page=2$` (path and query) | `text_visible` "2": the page number is there on page 1 too |
| 1 | The feed lists the two oldest articles, "How to train your dragon 2" and, as a title that isn't followed by a 2, "How to train your dragon" | `text_in_target` on the article list, twice: the text "How to train your dragon 2", and the pattern `How to train your dragon(?! 2)` | The text "How to train your dragon" alone: the other title starts with it, so one article passes for both |
| 2 | *(visual: deterministic)* The page numbers "1" and "2" are visible and not covered | `visible_unoccluded` for each page number (its whole box in view without scrolling, hit test at its center) | Expectation 0 again: the address says nothing about what covers the numbers. The Favorite button that also reads "1": the target is the page number |

### `retag-article`
| # | Expectation | Establishing check(s) | Not acceptable |
|---|---|---|---|
| 0 | The "reliability" tag's feed is the feed shown, at the address /tag/reliability | `url_matches` `^/tag/reliability$` (path) | `text_visible` "reliability": Popular Tags and the article's card show it in the Global Feed too |
| 1 | The feed lists "Flaky tests are bugs" with the description "Find the race before it finds you." | `text_in_target` on the article list, one for the title and one for the description, with the tag's feed shown (expectation 0) | The description on the article's own page: it isn't the feed. The same text in the Global Feed, which lists the article whatever its tags |
| 2 | The article is listed with both its old tag "testing" and its new tag "reliability" | `text_in_target` on the article list, one per tag, with the tag's feed shown (expectation 0) | `text_visible` for either: Popular Tags lists both words. The same tags in the Global Feed, where another article has "testing" too |

### `delete-article`
| # | Expectation | Establishing check(s) | Not acceptable |
|---|---|---|---|
| 0 | The home page is shown after deleting the article | `url_matches` `^/$` (path) | A "Global Feed" heading or tab alone: a tag's feed shows the tab too |
| 1 | The home page no longer lists "Notes on reading lists" | `not_visible` for the article's entry, scoped to the article list | The same check with no scope: it passes on any other page. A list that is still loading: it shows no article yet |
| 2 | The article is deleted on the server: reader has exactly 1 article | `probe_equals` `reader_article_count` = 1 (2 seeded) | Expectation 1 again, or `network_seen` of the delete request: neither shows what the server kept |

### Evidence for the feeds and articles
On the clean app, a Playwright 1.63.0 walk through `page-through-articles`, `retag-article` and `delete-article` (a throwaway script, not committed) evaluated each expectation above with its listed check, and all four invariants. It ran twice: **42 of 42 checks held**, 18 expectation checks and 24 invariant checks. For `page-through-articles` expectation 2, both page numbers' boxes were wholly inside the 1280×800 viewport with no scrolling, at y 701 to 743. The SHA, the date and the script are in the pull request that added these sections.

## Specs added in M3: comments and a refused sign-in
The rules above hold for these too, and the page patterns are on the path.

### `delete-comment`
| # | Expectation | Establishing check(s) | Not acceptable |
|---|---|---|---|
| 0 | reader's comment "Deterministic data helped us most." is no longer shown under the article | `not_visible` for the comment, scoped to the comment list, `div.comment-list`, which stays on the page with no height once it is empty | The same check with no scope: it passes on any other page |
| 1 | The comment is deleted on the server: the article has exactly 0 comments | `probe_equals` `comment_count` = 0 (1 seeded) | Expectation 0 again: the page drops the comment without reading the list back |

### `failed-sign-in`
| # | Expectation | Establishing check(s) | Not acceptable |
|---|---|---|---|
| 0 | The sign-in page is still shown | `url_matches` `^/login$` (path) | `text_visible` "Sign in": the header shows it on every page to a signed-out visitor |
| 1 | The page shows the message "credentials invalid" | `text_visible` "credentials invalid": nothing else on the page says it | "credentials" alone: it names the field, not what is wrong. `network_seen` of the 401: it shows the refusal, not that the visitor was told |
| 2 | The header has a "Sign up" link, so the visitor is still signed out | `text_in_target` "Sign up" on the header nav | `text_visible` "Sign in": the heading and the button show it too |
| 3 | *(visual: deterministic)* The "credentials invalid" message is readable, at 3:1 or more | `contrast_min` 3 on the error message | Expectation 1 again: text on the page can be unreadable. `visible_unoccluded`: it passes whatever the color |

### `failed-sign-in-model`
| # | Expectation | Establishing check(s) | Not acceptable |
|---|---|---|---|
| 0 | The sign-in page is still shown | `url_matches` `^/login$` (path) | `text_visible` "Sign in": the header shows it on every page to a signed-out visitor |
| 1 | The page shows the message "credentials invalid" | `text_visible` "credentials invalid": nothing else on the page says it | "credentials" alone: it names the field, not what is wrong. `network_seen` of the 401: it shows the refusal, not that the visitor was told |
| 2 | The header has a "Sign up" link, so the visitor is still signed out | `text_in_target` "Sign up" on the header nav | `text_visible` "Sign in": the heading and the button show it too |
| 3 | *(visual: model)* The "credentials invalid" message is readable, at 3:1 or more | `model_verify` on the error message | Expectation 1 again: text on the page can be unreadable |

### Evidence for the comments and the refused sign-in
On the clean app, a Playwright 1.63.0 walk through `delete-comment` and `failed-sign-in` (a throwaway script, not committed) evaluated each expectation above with its listed check, and every invariant the spec runs under. It ran twice: **26 of 26 checks held**, 12 expectation checks and 14 invariant checks. `failed-sign-in` runs without `console_errors`, and the one error the browser logged in it was the refused sign-in's 401. For its expectation 3, the runner's own contrast code measured the message at 4.446:1, `rgb(184, 92, 92)` on white, 16 px bold. "Testing without flakes" showed reader one delete control. The SHA, the date and the script are in the pull request that added these sections.

The twin takes its spec's steps, so this walk covers its expectations 0 to 2. No `model_verify` check has run on its expectation 3.
