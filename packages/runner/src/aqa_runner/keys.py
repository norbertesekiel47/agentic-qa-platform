from typing import Literal

# What kind of key clicks a focused element, by which kinds of element it clicks
# (`binding.clicked_by`; ADR-0025's #442 amendment).
type ClickingKey = Literal["enter", "space", "arrow"]

MODIFIERS = frozenset({"Shift", "Control", "Alt", "Meta", "ControlOrMeta"})
# The keys that click no radio or checkbox, whatever has the focus, beside a
# character typed (ADR-0025's #409 amendment, choice 13).
_CLICK_NOTHING = frozenset(
    {
        "Tab",
        "Shift+Tab",
        "Escape",
        "Backspace",
        "Delete",
        "Home",
        "End",
        "PageUp",
        "PageDown",
        "Control+a",
        "Meta+a",
        "ControlOrMeta+a",
    }
)


def one_key(key: str) -> bool:
    """Whether `key` is what `BrowserSession.press` takes: one key, with only
    modifiers held down before it."""
    *held, pressed = press_keys(key)
    return bool(pressed) and set(held) <= MODIFIERS


def may_click(key: str) -> bool:
    """Whether pressing `key` may click a radio or checkbox: any key, however it
    is spelled, but those that are known not to, and one printable character
    other than a space, typed with no modifier but Shift. `Enter` may, but only a
    button, never an `<input>`, which the caller tells apart."""
    if key in _CLICK_NOTHING:
        return False
    *held, pressed = press_keys(key)
    typed = len(pressed) == 1 and pressed.isprintable() and pressed != " "
    return not (typed and set(held) <= {"Shift"})


_CLICKING: dict[str, ClickingKey] = {
    **dict.fromkeys(("Enter", "NumpadEnter", "\r", "\n"), "enter"),
    **dict.fromkeys(("Space", " "), "space"),
    **dict.fromkeys(("ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"), "arrow"),
    **dict.fromkeys(("Numpad2", "Numpad4", "Numpad6", "Numpad8"), "arrow"),
}


def clicking_key(key: str) -> ClickingKey | None:
    """Which kind of key `key` presses, of those that click a focused element by
    themselves, whatever modifiers it holds down, or None when it is none."""
    return _CLICKING.get(press_keys(key)[-1])


def press_keys(key: str) -> list[str]:
    """`key` split into the keys Playwright's press holds down and then the
    key it presses, as Playwright 1.63's Keyboard.press splits it: a `+`
    ends a key only after one, so `Shift++` is Shift and `+`."""
    keys: list[str] = []
    building = ""
    for char in key:
        if char == "+" and building:
            keys.append(building)
            building = ""
        else:
            building += char
    return [*keys, building]
