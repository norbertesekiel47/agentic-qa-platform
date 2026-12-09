"""`redaction.one_line`, how a record keeps text the model or the page chose
(#334): scanned, on one line, each non-printable character escaped as
`error_text` escapes a reason's, then scanned again and cut. Every expected
value is a literal written before the function existed; none is computed by a
production call."""

import pytest
from aqa_runner.redaction import NO_SECRETS, REASON_CHARS, Redactor, one_line

from packages.runner.tests.result_redaction_fixtures import fake_secret

PADDING = "p" * 190


def bound(value: str) -> Redactor:
    return Redactor([fake_secret("FAKE_ESCAPE", value, "https://app.test")])


def test_a_bidi_override_and_a_c1_control_are_escaped() -> None:
    kept = one_line("the badge \u202eis green\x9b", NO_SECRETS)

    assert kept == r"the badge \u202eis green\x9b"
    assert {"\u202e", "\x9b"}.isdisjoint(kept)


def test_whitespace_folds_to_single_spaces_and_is_not_escaped() -> None:
    kept = one_line("one\u0085two\u2028three\tfour\n\nfive ", NO_SECRETS)

    assert kept == "one two three four five"


@pytest.mark.parametrize(
    ("value", "said"),
    [
        pytest.param(r"fake\x9btail", "said fake\x9btail", id="c1"),
        pytest.param(r"fake\u202etail", "said fake\u202etail", id="bidi"),
    ],
)
def test_a_value_only_the_escape_spells_is_redacted(value: str, said: str) -> None:
    assert one_line(said, bound(value)) == "said [SECRET:FAKE_ESCAPE]"


def test_a_value_the_fold_makes_whole_is_redacted_before_the_escape() -> None:
    # The text writes the value's space as U+0085, which stands in for
    # whitespace a value holds (#355), so the first scan finds it, as the scan
    # of the folded text does. The value holds U+13430, whose escape no scan
    # reads as the character, so a scan of the escaped text alone wouldn't.
    kept = one_line("said ab\U00013430\x85cd", bound("ab\U00013430 cd"))

    assert kept == "said [SECRET:FAKE_ESCAPE]"


def test_a_value_a_c1_control_splits_is_redacted_before_the_escape() -> None:
    kept = one_line("said pass\x9bword", bound("password"))

    assert kept == "said [SECRET:FAKE_ESCAPE]"


@pytest.mark.parametrize(
    "said",
    [
        pytest.param("said pass\x01word", id="c0"),
        pytest.param("said pass\x7fword", id="delete"),
    ],
)
def test_a_value_a_c0_control_or_delete_splits_is_redacted_before_the_escape(
    said: str,
) -> None:
    assert one_line(said, bound("password")) == "said [SECRET:FAKE_ESCAPE]"


def test_a_c0_control_never_stands_in_for_whitespace_the_value_holds() -> None:
    kept = one_line("said fake\x01secret", bound("fake secret"))

    assert kept == r"said fake\x01secret"


def test_a_value_a_next_line_splits_is_redacted_before_the_fold() -> None:
    # U+0085 is a C1 control, and whitespace to str.split: the value holds no
    # whitespace, so the folded `fake secret` alone would be kept.
    kept = one_line("said fake\x85secret", bound("fakesecret"))

    assert kept == "said [SECRET:FAKE_ESCAPE]"


def test_a_c1_control_never_stands_in_for_whitespace_the_value_holds() -> None:
    kept = one_line("said fake\x9bsecret", bound("fake secret"))

    assert kept == r"said fake\x9bsecret"


def test_the_escaped_text_is_scanned_before_the_cut() -> None:
    kept = one_line(f"{PADDING}fake\x9btail", bound(r"fake\x9btail"))

    assert kept == f"{PADDING}[SECRET:FA"
    assert len(kept) == REASON_CHARS
    assert r"fake\x9" not in kept


def test_a_long_escaped_text_is_cut_at_the_reason_bound() -> None:
    kept = one_line("\u202e" * 100, NO_SECRETS)

    assert kept == r"\u202e" * 33 + r"\u"
    assert len(kept) == REASON_CHARS
