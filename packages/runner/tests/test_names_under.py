"""A control that the snapshot prints without its name (#532; ADR-0025's #532
amendment). Playwright leaves a name out when the elements inside the control
already show its words, as in a store's payment choice. The runner reads it from
the lines under the control's ref, and uses it only when the page's role locator
finds the control by it."""

import pytest
from aqa_runner.locator_generation import name_under
from aqa_runner.snapshot_refs import LEFT_OUT


def under(*lines: str, control: str = "- radio [ref=e21] [cursor=pointer]:") -> str:
    """A snapshot whose `control` has `lines` under it, and has another beside it."""
    return "\n".join(
        [
            "- radiogroup [ref=e20]:",
            f"  {control}",
            *(f"    {line}" for line in lines),
            "  - radio [ref=e30] [cursor=pointer]:",
            "    - paragraph [ref=e31]: Manual Payment",
        ]
    )


@pytest.mark.parametrize(
    ("lines", "name"),
    [
        pytest.param(
            [
                "- generic [ref=e22]:",
                "  - radio [checked] [ref=e23]",
                "  - paragraph [ref=e24]: Credit card",
            ],
            "Credit card",
            id="an-elements-text",
        ),
        pytest.param(
            ["- text: Delete", '- strong [ref=e22]: "3"', "- text: files"],
            "Delete 3 files",
            id="every-line-in-order",
        ),
        pytest.param(
            ['- img "Shoe" [ref=e22]:', "  - text: a boot", "- paragraph: Boots"],
            "Shoe Boots",
            id="a-name-and-nothing-under-it",
        ),
        pytest.param(
            ["- /url: /shoes", '- /placeholder: "a: b"', "- paragraph: Boots"],
            "Boots",
            id="no-property",
        ),
        pytest.param(
            [
                "- paragraph [ref=e22]: Pay",
                "- generic [aria-hidden] [ref=e23]:",
                "  - paragraph [ref=e24]: now",
                '- img "later" [aria-hidden] [ref=e25]',
                "- paragraph [ref=e26]: here",
            ],
            "Pay here",
            id="nothing-hidden",
        ),
        pytest.param(
            ["- 'heading \"It''s: \\\"new\\\" [aria-hidden]\" [level=3] [ref=e22]'"],
            'It\'s: "new" [aria-hidden]',
            id="a-quoted-key",
        ),
        pytest.param(
            [r'- paragraph [ref=e22]: "Pay: \"now\" #1"'],
            'Pay: "now" #1',
            id="a-quoted-text",
        ),
        pytest.param(
            ["- text: \ue001 Pay", "- paragraph [ref=e22]", "- text: \u00a0now\u00ad"],
            "Pay now",
            id="normalized",
        ),
        pytest.param(["- text: " + "a" * 100], "a" * 100, id="100-characters"),
    ],
)
def test_the_lines_under_a_control_spell_its_name(lines: list[str], name: str) -> None:
    snapshot = under(*lines)

    assert name_under(snapshot, "e21") == name
    assert name_under(snapshot, "e30") == "Manual Payment"


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param([], id="none"),
        pytest.param(["- radio [checked] [ref=e22]"], id="no-words"),
        pytest.param(["- paragraph [ref=e22]: \ue001"], id="only-a-glyph"),
        pytest.param(["- text: " + "a" * 101], id="101-characters"),
        pytest.param(
            ["- paragraph: Credit", "- img /card/ [ref=e22]"], id="a-name-like-a-regex"
        ),
        pytest.param(
            ["- paragraph: Credit", r'- text: "\x01 card"'], id="a-control-character"
        ),
        pytest.param(["- text: Credit \ud800 card"], id="a-lone-surrogate"),
        pytest.param(['- img "\\ud800" [ref=e22]'], id="a-lone-surrogate-in-a-name"),
        pytest.param(
            ["- paragraph: Credit", f"- iframe {LEFT_OUT}"], id="a-frame-left-out"
        ),
    ],
)
def test_lines_that_dont_spell_a_name_give_none(lines: list[str]) -> None:
    assert name_under(under(*lines), "e21") is None


@pytest.mark.parametrize(
    "control",
    [
        pytest.param('- button "Close it" [ref=e21]:', id="its-line-has-a-name"),
        pytest.param("- button /close it/ [ref=e21]:", id="a-name-like-a-regex"),
        pytest.param("- listitem [ref=e21]:", id="no-control"),
        pytest.param("- button [ref=e40]:", id="another-ref"),
    ],
)
def test_nothing_is_read_under_any_other_line(control: str) -> None:
    assert name_under(under("- paragraph: x", control=control), "e21") is None
