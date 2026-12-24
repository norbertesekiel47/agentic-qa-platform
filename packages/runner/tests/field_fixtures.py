"""Fixtures the covered fields' tests share (#458): an address form of our own,
whose postal code field, `<select>` and password field each lie under a floating
label that covers their center and whose `for` names nothing, and one table of
what may lie over such a field, with whether a step that fills or selects acts
on it. Imported by its path, as pytest names the runner's test modules
(TESTING.md §1, Shared egress fixtures)."""

from dataclasses import dataclass
from pathlib import Path
from typing import Final

from aqa_core.compiled import Fill, FillSecret, Select, Target

_FILE = Path(__file__).resolve().parents[3] / "tests/fixtures/pages/fields/address.html"
# In standards mode and UTF-8, as the fixture app serves it.
PAGE: Final = f'<!doctype html><meta charset="utf-8">{_FILE.read_text()}'


# A script a page may hold, after which a number that a script of the runner's
# answers with arrives as None: Playwright's own serializer runs in the page's
# world and asks the page's `Object.is`.
LIE: Final = """<script>{
    const real = Object.is;
    Object.is = (one, other) =>
        (typeof one === "number" && other === undefined) || real(one, other);
}</script>"""


def cover(left: float, top: float, width: float, height: float, css: str = "") -> str:
    """An element that lies `left` and `top` px into a field's box."""
    return (
        f'<div style="position: absolute; left: {left}px; top: {top}px; '
        f'width: {width}px; height: {height}px; {css}"></div>'
    )


@dataclass(frozen=True)
class Field:
    """A field of the page, 144 by 44 px: its name, its markup and its label's,
    and the step that fills it, or selects in it, with a side effect."""

    name: str
    control: str
    label: str
    step: Fill | FillSecret | Select

    @property
    def testid(self) -> str:
        return self.control.split('data-testid="')[1].split('"')[0]

    @property
    def target(self) -> Target:
        """The field, by its test ID and by its name."""
        tag = self.control[1:].split()[0]
        css = f"{tag}[name={self.name}]"
        return Target.model_validate(
            {
                "semantic": self.step.target,
                "locators": [{"testid": self.testid}, {"css": css}],
            }
        )


@dataclass(frozen=True)
class Layout:
    """What lies over a field: how many of the eight points around its covered
    center are free, and whether a step that fills or selects acts on it; what is
    in its box beside it, its label unless given; its box's own style and its
    own; and the markup around BOX, its box."""

    free: int
    acted_on: bool
    over: str | None = None
    box: str = ""
    css: str = ""
    around: str = "BOX"

    def page(self, field: Field, *, control: str = "") -> str:
        """The page with this over `field`, whose markup is `control` if given."""
        whole = f'<div class="field">{field.control}{field.label}</div>'
        assert PAGE.count(whole) == 1
        shown = control or field.control
        if self.css:
            shown = shown.replace(" ", f' style="{self.css}" ', 1)
        over = field.label if self.over is None else self.over
        box = f'<div class="field" style="{self.box}">{shown}{over}</div>'
        return PAGE.replace(whole, self.around.replace("BOX", box))


BASIS: Final = "network: POST /write/address"
POSTAL_CODE: Final = Field(
    "postal_code",
    '<input name="postal_code" placeholder=" " data-testid="postal-code-input">',
    '<label for="postal_code">Postal code*</label>',
    Fill(
        seq=1,
        action="fill",
        target="the address's postal code",
        value="2100",
        side_effect=True,
        side_effect_basis=BASIS,
    ),
)
COUNTRY: Final = Field(
    "country",
    '<select name="country" data-testid="country-select"><option></option>'
    "<option>Denmark</option><option>Sweden</option></select>",
    '<label for="country">Country*</label>',
    Select(
        seq=1,
        action="select",
        target="the address's country",
        option="Denmark",
        side_effect=True,
        side_effect_basis=BASIS,
    ),
)
PASSWORD: Final = Field(
    "password",
    '<input type="password" name="password" placeholder=" " '
    'data-testid="password-input">',
    '<label for="password">Password*</label>',
    FillSecret.model_validate(
        {
            "seq": 1,
            "action": "fill_secret",
            "target": "the account's password",
            "secret": "TEST_PASSWORD",
            "side_effect": True,
            "side_effect_basis": BASIS,
        }
    ),
)
# One field for each step that writes in one: a `fill`, a `select` and a
# `fill_secret`.
FIELDS: Final = (POSTAL_CODE, COUNTRY, PASSWORD)

# A field's nine cells, three by three, by column and row: its center, the four
# in its corners and the four at its sides.
CENTER: Final = (1, 1)
CORNERS: Final = ((0, 0), (2, 0), (0, 2), (2, 2))
SIDES: Final = ((1, 0), (0, 1), (2, 1), (1, 2))


def dots(*cells: tuple[int, int]) -> str:
    """A 6 by 6 px dot over the middle of each of `cells`."""
    return "".join(
        cover(144 * (2 * column + 1) / 6 - 3, 44 * (2 * row + 1) / 6 - 3, 6, 6)
        for column, row in cells
    )


ACROSS: Final = cover(0, 12, 144, 20)
BUTTON: Final = cover(104, 0, 40, 44)
_STYLE: Final = PAGE[PAGE.index("<style>") : PAGE.index("</style>")] + "</style>"
_IN_A_SHADOW_ROOT: Final = (
    f'<div id="host"></div><template id="inside">{_STYLE}BOX</template><script>'
    'host.attachShadow({mode: "open"}).append(inside.content);</script>'
)
_OVERLAY: Final = '<div style="position: fixed; inset: 0"></div>'
_BANNER: Final = "position: fixed; left: 0; top: 0; width: 100%; height: 600px"

# Each covers the field's center, 72 px and 22 px into its 144 by 44 px box but
# where it says otherwise. A point less than 1 px above a cover or left of it is
# the cover's in Chromium, so each keeps 2 px or more away from a point it
# leaves free.
LAYOUTS: Final[dict[str, Layout]] = {
    "its floating label": Layout(7, True),
    "a label at its exact center": Layout(8, True, cover(27, 12, 90, 20)),
    "a label as wide as it": Layout(6, True, ACROSS),
    "a tooltip over a corner": Layout(5, True, cover(0, 0, 87, 27)),
    # The limit.
    "a label across it and a button at its right": Layout(4, True, ACROSS + BUTTON),
    "those and a badge at its top left": Layout(
        3, False, ACROSS + BUTTON + cover(0, 0, 40, 11)
    ),
    "a bar over its top": Layout(3, False, cover(0, 0, 144, 26)),
    "a panel over its left": Layout(3, False, cover(0, 0, 80, 44)),
    "low, a label at its center": Layout(
        6, True, cover(27, 2, 90, 20), box="height: 24px"
    ),
    "low, a wider label at its center": Layout(
        0, False, cover(17, 2, 110, 20), box="height: 24px"
    ),
    "four dots": Layout(4, True, dots(CENTER, *CORNERS)),
    "the other four dots": Layout(4, True, dots(CENTER, *SIDES)),
    "five dots": Layout(3, False, dots(CENTER, *CORNERS, SIDES[0])),
    "the other five dots": Layout(3, False, dots(CENTER, *SIDES, CORNERS[3])),
    # Covers a person can't reach the field past.
    "a full overlay": Layout(0, False, around=f"BOX{_OVERLAY}"),
    "a dialog's backdrop": Layout(
        0,
        False,
        around='BOX<dialog id="modal">Sign in first</dialog>'
        "<script>modal.showModal()</script>",
    ),
    "a cookie banner": Layout(
        0, False, around=f'BOX<div style="{_BANNER}">Cookies</div>'
    ),
    "a cookie banner in a frame": Layout(
        0, False, around=f'BOX<iframe srcdoc="Cookies" style="{_BANNER}"></iframe>'
    ),
    "a transparent cover": Layout(0, False, cover(0, 0, 144, 44, "opacity: 0")),
    "its own label over all of it": Layout(
        0,
        False,
        '<label for="none" style="inset: 0; width: auto; height: auto"></label>',
    ),
    # Its shape and its place on the page.
    "a pill": Layout(7, True, css="border-radius: 999px"),
    "a circle": Layout(
        8, True, cover(17, 17, 10, 10), box="width: 44px", css="border-radius: 50%"
    ),
    "scrolled out of its container": Layout(
        7,
        True,
        around='<div style="height: 100px; overflow: auto">'
        '<div style="height: 600px"></div>BOX</div>',
    ),
    "clipped to its left third": Layout(
        3, False, "", around='<div style="width: 48px; overflow: clip">BOX</div>'
    ),
    "a panel from the right of a right-to-left page": Layout(
        3,
        False,
        '<div style="position: absolute; right: 0; top: 0; width: 80px; '
        'height: 44px"></div>',
        around='<div dir="rtl">BOX</div>',
    ),
    "in an open shadow root": Layout(7, True, around=_IN_A_SHADOW_ROOT),
    "in an open shadow root under an overlay": Layout(
        0, False, around=_IN_A_SHADOW_ROOT + _OVERLAY
    ),
}
