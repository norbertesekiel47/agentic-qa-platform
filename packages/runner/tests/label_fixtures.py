"""Fixtures the label clicks' tests share (#409): a page of our own whose
radios and checkboxes, native ones and buttons with the role, are visually
hidden, each under a visible label, and its options, whose markup a test
changes to compose a case. Imported by its path, as pytest names the runner's
test modules (TESTING.md §1, Shared egress fixtures)."""

from dataclasses import dataclass
from pathlib import Path
from typing import Final

_FILE = Path(__file__).resolve().parents[3] / "tests/fixtures/pages/labels/options.html"
# In standards mode and UTF-8, as the fixture app serves it.
PAGE: Final = f'<!doctype html><meta charset="utf-8">{_FILE.read_text()}'


@dataclass(frozen=True)
class Option:
    """An option of the page that sits right before its label: its control's
    id, role and name, and the markup of the control and of the label."""

    id: str
    role: str
    name: str
    control: str
    label: str

    def page(
        self, *, control: str = "", label: str = "", around: str = "OPTION"
    ) -> str:
        """The page with this option's control, its label, or both, replaced,
        put where `around` holds OPTION."""
        whole = self.control + self.label
        assert PAGE.count(whole) == 1
        changed = around.replace(
            "OPTION", (control or self.control) + (label or self.label)
        )
        return PAGE.replace(whole, changed)

    def locators(self) -> list[dict[str, str]]:
        """What names the control: its role and name, its label and its id."""
        return [
            {"role": self.role, "name": self.name},
            {"label": self.name},
            {"css": f"#{self.id}"},
        ]


def _input(kind: str, group: str, own: str, name: str) -> Option:
    return Option(
        own,
        kind,
        name,
        f'<input class="visually-hidden" type="{kind}"{group} id="{own}" value="{name}">',
        f'<label class="choice" for="{own}">{name}</label>',
    )


def _button(role: str, own: str, name: str) -> Option:
    return Option(
        own,
        role,
        name,
        f'<button class="visually-hidden" type="button" role="{role}" '
        f'aria-checked="false" id="{own}" value="{name}"></button>',
        f'<label class="choice" for="{own}">{name}</label>',
    )


EXPRESS: Final = _input("radio", ' name="delivery"', "express", "Express delivery")
GIFT: Final = _input("checkbox", "", "gift", "Gift wrap")
BY_CARD: Final = _button("radio", "by-card", "Pay by card")
UPDATES: Final = _button("checkbox", "updates", "Send me updates")
# A native radio and a button with the role: the two kinds of control a click
# may reach through a label.
KINDS: Final = (EXPRESS, BY_CARD)


def attributed(markup: str, attributes: str) -> str:
    """`markup` with `attributes` added to its first tag."""
    return markup.replace(">", f" {attributes}>", 1)


def styled(markup: str, css: str) -> str:
    """`markup` with its first tag's own style `css`."""
    return attributed(markup, f'style="{css}"')
