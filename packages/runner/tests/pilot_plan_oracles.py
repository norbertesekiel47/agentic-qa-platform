"""Finite, reviewed establishing checks for the five Conduit pilot plans."""

import hashlib
import json
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from aqa_core.coverage_plan import CoveragePlan, PlannedCheck
from aqa_core.spec import SpecFrontmatter, canonical_hash


@dataclass(frozen=True)
class Row:
    required: tuple[PlannedCheck, ...]
    forbidden: tuple[str, ...] = ()
    # Reviewed second keys: other complete check sets that establish the same
    # row (see the review notes beside ROWS). Nothing else is widened.
    alternatives: tuple[tuple[PlannedCheck, ...], ...] = ()


def scoped(target: str, literal: str) -> PlannedCheck:
    return PlannedCheck(check="text_in_target", target_meaning=target, text=literal)


ROOT_PATTERN = r"^https?://[^/?#]+/$"
PUBLISH_PATTERN = r"(?i)^https?://[^/?#]+/article/benchmarks-we-trust-"
RELOAD = "Reload the article after favoriting and before checking the button and count"
HEADER_LINKS = {
    "new article": "header new-article link",
    "settings": "header settings link",
    "reader": "header current-user profile link",
}


def row(
    *checks: PlannedCheck,
    forbidden: tuple[str, ...] = (),
    alternatives: tuple[tuple[PlannedCheck, ...], ...] = (),
) -> Row:
    return Row(checks, forbidden, alternatives)


# Second keys, maintainer-approved 2026-10-05, each reviewed:
# - login/0: REVIEW's check is `url_matches` on the page's path `^/$`. The
#   first key needs a trailing slash and no query or fragment. This one
#   accepts the same root path with or without the slash and with any query or
#   fragment; it still refuses every URL whose path is not empty or "/" (for
#   example /login or /article/x), so it admits no REVIEW "Not acceptable"
#   proxy (REVIEW lists none for this row, and "Global Feed heading" is not a
#   URL check).
# - post-comment/2: REVIEW's check is `text_visible` for jake's comment. The
#   second key is `text_in_target` on the comment list, the target row 0 uses.
#   It is stricter (the text must sit in the list, not anywhere), still
#   establishes "is still shown", and REVIEW lists no proxy for the row.
# - login/0, third key `^https?://[^/]+/?(#/?)?$`: a strict subset of the
#   second key (root path, with an optional empty or "/" fragment, no query).
#   It admits no URL whose path is not the root, so no proxy.
# - login/1: REVIEW's check is `text_visible` "Your Feed". The alternative is
#   `text_in_target` on the feed tabs: scoped, hence stricter (the text must sit
#   in the tabs, not anywhere), by the same reasoning as post-comment/2. The
#   target role is "feed tabs", which names no label.
# - read-article/6: REVIEW's check is the whole prompt sentence. The first
#   accepted pattern is PROMPT_WITH_JOINER, which needs both links' words with "or" or
#   "and" between them. The maintainer also accepts PROMPT_WITHOUT_JOINER, which
#   needs both links' words with nothing required between them, so it accepts
#   "Sign in Sign up" too. Both are scoped to the signed-out comment prompt and
#   both leave "to add comments" unchecked. Neither passes REVIEW's rejected
#   proxies ("to add comments on this article" alone, or "Sign in" alone).
# - read-article/6, third key `(?i)sign in.*sign up.*comment`, accepted by the
#   maintainer 2026-10-05: it matches the rendered prompt and refuses "Sign in
#   Sign up", "Sign in" alone and "to add comments on this article" alone, so
#   it admits no REVIEW proxy; it needs both links' words, in order, then
#   "comment". Scoped to the signed-out comment prompt.
# - read-article/6, fourth key `(?i)sign in.*or.*sign up.*comments`, accepted
#   by the maintainer 2026-10-22 (#55's round): strictly stronger than
#   PROMPT_WITH_COMMENT, accepted 2026-10-05. Every text it matches matches
#   that key too, and it also needs "or" between the links' words and
#   "comments" after them, so it passes no prompt the oracle didn't already
#   pass. Like the other keys it leaves "to add" unchecked, and it refuses
#   REVIEW's rejected proxies ("to add comments on this article" alone, or
#   "Sign in" alone). Its "or" also matches inside "for", as
#   PROMPT_WITH_JOINER's comment says. Scoped to the signed-out comment prompt.
# - login/0, fourth key `^https?://[^/]+/?(#/?)?(\?.*)?$`, accepted by the
#   maintainer 2026-12-08 (#327's round): it matches only the root path
#   followed by nothing, "#", "#/" or a query, so it is a strict subset of the
#   second key, and like the third it admits no URL whose path is not the
#   root, so no proxy.
# - read-article/5, second key, accepted by the maintainer 2026-12-08 (#327's
#   round): REVIEW's `text_in_target` of the comment on the comment list, and
#   `text_in_target` "reader" on the same list. It keeps REVIEW's establishing
#   check and adds a stricter one, the comment's author the expectation names,
#   so it passes nothing that check alone wouldn't. The one-check key stays.
LOGIN_ROOT_KEY = r"^https?://[^/]+/?(?:[?#].*)?$"
LOGIN_ROOT_FRAGMENT_KEY = r"^https?://[^/]+/?(#/?)?$"
LOGIN_ROOT_FRAGMENT_QUERY_KEY = r"^https?://[^/]+/?(#/?)?(\?.*)?$"
PROMPT = "signed-out comment prompt"
# `(or|and)` has no word boundaries, so "Sign in for sign up" also matches.
PROMPT_WITH_JOINER = r"(?i)sign in.*(or|and).*sign up|sign up.*(or|and).*sign in"
PROMPT_WITHOUT_JOINER = r"(?i)sign in.*sign up|sign up.*sign in"
PROMPT_WITH_COMMENT = r"(?i)sign in.*sign up.*comment"
PROMPT_WITH_OR_COMMENTS = r"(?i)sign in.*or.*sign up.*comments"


ROWS = {
    "login": (
        row(
            PlannedCheck(check="url_matches", pattern=ROOT_PATTERN),
            forbidden=("Global Feed heading",),
            alternatives=(
                (PlannedCheck(check="url_matches", pattern=LOGIN_ROOT_KEY),),
                (PlannedCheck(check="url_matches", pattern=LOGIN_ROOT_FRAGMENT_KEY),),
                (
                    PlannedCheck(
                        check="url_matches", pattern=LOGIN_ROOT_FRAGMENT_QUERY_KEY
                    ),
                ),
            ),
        ),
        row(
            PlannedCheck(check="text_visible", text="Your Feed"),
            alternatives=((scoped("feed tabs", "Your Feed"),),),
        ),
        row(
            *tuple(
                scoped("header nav", label)
                for label in ("New Article", "Settings", "reader")
            ),
            forbidden=("global header-label text",),
        ),
        row(
            *tuple(
                PlannedCheck(check="not_visible", target_meaning=role)
                for role in ("header sign-in link", "header sign-up link")
            )
        ),
        row(
            *tuple(
                PlannedCheck(check="visible_unoccluded", target_meaning=role)
                for role in HEADER_LINKS.values()
            ),
            forbidden=("header text without hit tests",),
        ),
    ),
    "post-comment": (
        row(scoped("article comment list", "Thanks for the warm welcome!")),
        row(
            scoped("new comment card author link", "reader"),
            forbidden=("global reader text",),
        ),
        row(
            PlannedCheck(check="text_visible", text="Glad to be here."),
            alternatives=((scoped("article comment list", "Glad to be here."),),),
        ),
        row(
            PlannedCheck(check="probe_equals", probe="comment_count", value=2),
            forbidden=("optimistic comment UI",),
        ),
    ),
    "favorite-article": (
        row(
            scoped("article banner favorite button", "Unfavorite Article"),
            forbidden=("button without reload",),
        ),
        row(
            scoped("article banner favorites count", "1"),
            forbidden=("count without reload",),
        ),
    ),
    "publish-article": (
        row(
            PlannedCheck(check="url_matches", pattern=PUBLISH_PATTERN),
            scoped("article banner title heading", "Benchmarks we trust"),
            forbidden=("case-sensitive slug", "exact generated slug"),
        ),
        row(scoped("article body", "Every number cites the commit that produced it.")),
        row(
            scoped("article tag list", "testing"),
            scoped("article tag list", "benchmarks"),
        ),
        row(
            scoped("article banner author link", "jake"),
            forbidden=("global jake text",),
        ),
        row(
            PlannedCheck(check="probe_equals", probe="jake_article_count", value=6),
            forbidden=("one POST request",),
        ),
    ),
    "read-article": (
        row(scoped("article banner title heading", "Testing without flakes")),
        row(scoped("article banner author link", "anna")),
        row(
            scoped("article banner publication date", "January 4, 2026"),
            forbidden=("global publication date",),
        ),
        row(scoped("article body", "Most flaky tests are really flaky data.")),
        row(scoped("article tag list", "testing"), forbidden=("global tag text",)),
        row(
            scoped("article comment list", "Deterministic data helped us most."),
            alternatives=(
                (
                    scoped(
                        "article comment list", "Deterministic data helped us most."
                    ),
                    scoped("article comment list", "reader"),
                ),
            ),
        ),
        row(
            scoped(
                "signed-out comment prompt",
                "Sign in or sign up to add comments on this article",
            ),
            forbidden=("partial comment prompt", "global Sign in text"),
            alternatives=tuple(
                (
                    PlannedCheck(
                        check="text_in_target", target_meaning=PROMPT, pattern=pattern
                    ),
                )
                for pattern in (
                    PROMPT_WITH_JOINER,
                    PROMPT_WITHOUT_JOINER,
                    PROMPT_WITH_COMMENT,
                    PROMPT_WITH_OR_COMMENTS,
                )
            ),
        ),
    ),
}


REVIEW_FINGERPRINTS = {
    "login": (
        "05c6f2c3800610f7b89decaed65eee7a1045455b453a338acc0ba3334367c44c",
        "6647a731af9ed3d9784249a47074fb8226f248aa7abb5ad7346c912e1a46fb42",
        "bb3b5b2c075b77d56bb7263c601f267518909079fc9b5eb7ef0ea34a50adba5e",
        "ac4e1220d11437fd4278de3cd68b67bad5dae72d24f0fde2207a8e653ef9bc62",
        "7796683e1c8b4b890c0495b4067cfe174e3fdbc14c465a89310aa4faed032a2d",
    ),
    "read-article": (
        "c27624b271108def2c2918c39b38b3de3b2078b02983d176b2dc27dfa3b24889",
        "576e8cde6c6d17d81a3db42c6792a9d606987bd4808ee73859c152417aec7305",
        "ca3574399af691f0b4290184c46d4cc42dc6870c0ed65dbaf1477442abe7879a",
        "a4a14822f15776e8622cf31eeda74269a490e5df4d8c986d2fc2b4e2690001a4",
        "5a0c5bdff56028b4197d284449024676cc1c99615242417afa5177660205f8c8",
        "9fcf071d4ef1dbdb1d703cdd13da7f399750b3388b214b489d9ea7598553a0c2",
        "ef88c1a35f9d46b76d9a277b78986cd122621aa948b861382d8b3c1f4b8a38d6",
    ),
    "post-comment": (
        "1f2c20843acb78d6d70daae3d62d412e3c2526c162961cafcb9d168ae00a0bbf",
        "3f0c2fa8622cab0919f8a4f92640e7d330b3376fa72bd9b0e12feb478b9adf14",
        "47ab556e1bab3786f19227e5d9d415f5460a9bfaa92124bb5f7ea35776ce145c",
        "287bf479ac3931b0acd21414b935463a11f118fbdeac1dae689d10675ef503d8",
    ),
    "favorite-article": (
        "020a816a335fbce5974717250a81f3a8b2ecd8c1cfe89dd1e03adff95685c465",
        "ed40b0eb994fb200ec0a012cb2d50ba1a1d4639238de78c53e7b196cf8c2eb71",
    ),
    "publish-article": (
        "d73f934c50600c418380ef4dee747fec10c8e1deb88412eefc1f40ff49455b5e",
        "cda486b91b7aff06245eafe32334cea773f50e731a2e1599539ed3387e9ad46c",
        "2f3e33a72b9358decaeefff5362533104731d4520fecc903c96b1c149610b2eb",
        "e7a286ead54892e791f0980c25a92b4f9da78d8d8eb4d0d653d9b64143b61c64",
        "df2e33577b02c1c03b464de84408d00480dbebc1d5e978fa6f101fcbb84e942f",
    ),
}
SPEC_FINGERPRINTS = {
    "favorite-article": "sha256:d12b0347122cd823a80a4c92d0e6ac41ae60d5ec6cb4c45bf006cae21294d02d",
    "login": "sha256:44a1d01eab43baa1e05a5ec788c8d85cfad7c0e4fb5cf49579d788183401cfbf",
    "post-comment": "sha256:a9c45a1cfdcf5f2aad72388253214f3a83e4e27efed11befcb9fd74108e13867",
    "publish-article": "sha256:0723762bc1b6a3724691a445bb154498a41f5929c2dfb53a3dfcec0552b1ce3d",
    "read-article": "sha256:2ea2ac88b1eb1bcccf0250dc3494e980cca32383ed0465e8237331195b206b3a",
}


# Reviewed aliases (accepted 2026-10-05 after an independent review): the exact phrase
# a recorded plan used for a target, folded as `phrase` folds it, and the role
# in ROWS it means. Each phrase names the same element as its role, carries no
# label, and selects no copy that REVIEW's "Not acceptable" column rejects. The
# duplicated-element rows (the author meta, the favorite button and its count,
# the byline) take a page-level meaning (REVIEW.md:62): which of the two
# rendered copies it resolves to is #53's binding, to the banner copy.
# The title phrase was accepted 2026-10-07 after an independent review (#161):
# an article page renders one heading, the banner h1 (the editor's title is an
# input on another page), so it names that h1 and carries no title or label.
# The newest comment's author phrase was accepted 2026-10-07 after an
# independent review (#161): the name link of the newest comment card (its
# image link holds no text, and the article's author meta lies outside every
# card), named by when it was posted and what it is for. The frontend puts a
# posted comment first, but the phrase relies on posting time, not position.
# The tag-list phrase "the list of tags of the article on the article page"
# was accepted 2026-10-07 after an independent review (#161): an article page
# renders one tag list, the article's own, and the phrase carries no tag text.
# The favorite toggle phrase and the favorite plan's condition "checked after
# reloading the article page" were accepted 2026-10-21 after an independent
# review (#55): "toggle" names the button's function and asserts no value, and
# the condition's `kind: reload` still requires the reload that ends the path.
# The last ten phrases, login's six and read-article's four, were accepted
# 2026-10-22 after an independent review (#55's round): each names its role's
# element by what it does or where it sits, and asserts no text. The sign-in
# and registration pairing rests on meaning, not wording: both login/3 checks
# are `not_visible` with no text, so the oracle can't tell the swapped pairing
# apart, and the header binds "Sign in" to /login and "Sign up" to /register
# (bench/apps/conduit/frontend/src/app/core/layout/header.component.html,
# lines 14 and 18).
# The last two phrases, post-comment's and publish-article's, were accepted
# 2026-10-22 after an independent review (#55's round). The comment-author
# phrase names the same element as the reviewed "most recently posted"
# phrase (the newest comment card's name link). The byline phrase is
# page-level as the policy above allows, bound to the banner copy by #53.
# Neither carries the link's text.
# The last ten phrases, login's four, read-article's four, post-comment's and
# publish-article's, were accepted by the maintainer 2026-12-08 (#327's
# round), each as recorded: each names its role's element by what it does or
# where it sits, carries no label, and selects no copy REVIEW rejects. The
# signed-out prompt's phrase says who it is for ("visitors who are not signed
# in"), not the prompt's text.
# The last phrase, read-article/5's, was accepted by the maintainer 2026-12-08
# (#327's round), as recorded: it names the comment list by where it sits, as
# "the list of comments under the article" does, and holds neither checked
# text.
ALIASES = {
    "the article title heading at the top of the article page": "article banner title heading",
    "the author name on the most recently posted comment under the article": "new comment card author link",
    "the author name in the article header's byline": "article banner author link",
    "the publication date in the article header's byline": "article banner publication date",
    "the article body content": "article body",
    "the article body content area on the article page": "article body",
    "the list of tags for the article": "article tag list",
    "the list of tags on the article page": "article tag list",
    "the list of tags of the article on the article page": "article tag list",
    "the prompt in the comments area where the comment form would be": PROMPT,
    "the favorite button for the article": "article banner favorite button",
    "the favorite toggle button for the article": "article banner favorite button",
    "the favorites count on the article's favorite button": "article banner favorites count",
    "the author name in the article's byline on the article page": "article banner author link",
    "the list of comments under the article": "article comment list",
    "the feed tab list on the home page above the article list": "feed tabs",
    "the header navigation bar at the top of the page": "header nav",
    "the link in the header navigation bar that leads to the sign-in page": "header sign-in link",
    "the link in the header navigation bar that leads to the registration page": "header sign-up link",
    "the header navigation link that leads to the new article editor": "header new-article link",
    "the header navigation link that leads to the user's settings page": "header settings link",
    "the header navigation link that leads to the signed-in user's profile page": "header current-user profile link",
    "the list of feed tabs on the home page": "feed tabs",
    "the header link that opens the editor for writing a post": "header new-article link",
    "the header link to the account preferences page": "header settings link",
    "the header link to the signed-in user's profile": "header current-user profile link",
    "the header link to the sign-in page": "header sign-in link",
    "the header link to the registration page": "header sign-up link",
    "the author name link in the article banner's meta section": "article banner author link",
    "the publication date in the article banner's meta section": "article banner publication date",
    "the article body content area": "article body",
    "the list of tags belonging to the article": "article tag list",
    "the author name on the newly posted comment under the article": "new comment card author link",
    "the author name link in the article's byline on the article page": "article banner author link",
    "the row of feed tabs above the article list on the home page": "feed tabs",
    "the header link to the article editor": "header new-article link",
    "the header link to the page for editing the user's account options": "header settings link",
    "the header link to the login page": "header sign-in link",
    "the author name in the article header meta area": "article banner author link",
    "the publication date in the article header meta area": "article banner publication date",
    "the list of tags of the article": "article tag list",
    "the prompt in the comments area for visitors who are not signed in": PROMPT,
    "the author name on the newly added comment, the one just posted, in the comment list under the article": "new comment card author link",
    "the article body content on the article page": "article body",
    "the comments list under the article body": "article comment list",
}
# The favorite plan's reload condition, as recorded (an alias of RELOAD).
RELOAD_RECORDED = (
    "checked after reloading the article page, so the favorite has persisted"
)


def phrase(value: str) -> str:
    return " ".join(value.split()).casefold()


def check_key(check: PlannedCheck) -> str:
    fields = check.model_dump(mode="json")
    if check.target_meaning is not None:
        meaning = phrase(check.target_meaning)
        fields["target_meaning"] = ALIASES.get(meaning, meaning)
    if check.text is not None:
        fields["text"] = check.text.casefold()
    if check.check == "text_in_target" and fields["target_meaning"] == HEADER_LINKS.get(
        fields["text"]
    ):
        fields["target_meaning"] = "header nav"
    return json.dumps(fields, sort_keys=True)


def plan_problems(spec_id: str, plan: CoveragePlan) -> tuple[str, ...]:
    if spec_id not in ROWS:
        return (f"{spec_id}: unknown pilot",)
    rows = ROWS[spec_id]
    if tuple(item.expect_index for item in plan.expectations) != tuple(
        range(len(rows))
    ):
        return (f"{spec_id}: expectation indexes differ",)
    problems = [
        f"{spec_id}/{index}: establishing checks differ"
        for index, (row, expectation) in enumerate(
            zip(rows, plan.expectations, strict=True)
        )
        if expectation.unsupported is not None
        or Counter(map(check_key, expectation.checks))
        not in [
            Counter(map(check_key, keys)) for keys in (row.required, *row.alternatives)
        ]
    ]
    conditions = tuple(
        (phrase(condition.condition), condition.kind) for condition in plan.requires
    )
    if spec_id == "favorite-article" and conditions not in (
        ((phrase(RELOAD), "reload"),),
        ((phrase(RELOAD_RECORDED), "reload"),),
        ((phrase("checked after reloading the article page"), "reload"),),
    ):
        problems.extend(
            f"{spec_id}/{index}: reload condition differs" for index in range(len(rows))
        )
    elif spec_id != "favorite-article" and conditions:
        problems.append(f"{spec_id}: unreviewed conditions")
    return tuple(problems)


def review_rows(review: str) -> dict[str, list[tuple[int, str]]] | None:
    sections: dict[str, list[tuple[int, str]]] = {}
    current: str | None = None
    for line in review.splitlines():
        if line.startswith("#"):
            current = None
        if heading := re.fullmatch(r"### `([^`]+)`", line):
            current = heading[1]
            if current in sections:
                return None
            sections[current] = []
        elif indexed := re.match(r"[ \t]*\|?[ \t]*(\d+)[ \t]*\|", line):
            if current is None:
                return None
            sections[current].append(
                (int(indexed[1]), hashlib.sha256(line.encode()).hexdigest())
            )
    return sections


def source_problems(review: str, specs: Sequence[SpecFrontmatter]) -> tuple[str, ...]:
    # Only the pilots have fingerprints. Later batches add sections and specs of
    # their own to the same files, which this doesn't judge.
    rows = review_rows(review)
    if rows is None or {
        name: found for name, found in rows.items() if name in REVIEW_FINGERPRINTS
    } != {
        name: list(enumerate(hashes)) for name, hashes in REVIEW_FINGERPRINTS.items()
    }:
        return ("REVIEW rows differ",)
    actual = Counter(
        (
            spec.id,
            len(spec.expect),
            canonical_hash([e.model_dump(mode="json") for e in spec.expect]),
        )
        for spec in specs
        if spec.id in SPEC_FINGERPRINTS
    )
    expected = Counter(
        (name, len(ROWS[name]), fingerprint)
        for name, fingerprint in SPEC_FINGERPRINTS.items()
    )
    if actual != expected:
        return ("spec expectations differ",)
    return ()
