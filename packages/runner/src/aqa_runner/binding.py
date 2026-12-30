import json
import secrets
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Literal

from aqa_core.schema import Contract
from playwright.async_api import ElementHandle, Error, Page, Playwright
from playwright.async_api import Locator as PlaywrightLocator

from aqa_runner.keys import ClickingKey

type BindingMiss = Literal["no region", "outside region", "not the part", "not a leaf"]

# The roles whose accessible name a person reads as the control's label. Any
# other role is a container or a landmark, whose name, if it has one, is the
# text inside it, so a name never finds one (ADR-0025).
NAMED_ROLES = frozenset(
    {
        "button",
        "checkbox",
        "combobox",
        "link",
        "menuitem",
        "menuitemcheckbox",
        "menuitemradio",
        "option",
        "radio",
        "searchbox",
        "slider",
        "spinbutton",
        "switch",
        "tab",
        "textbox",
        "treeitem",
    }
)

# The controls a click may reach through their own label: a native radio or
# checkbox, by its type, whatever its role, and a button whose explicit role is
# one of the two, as Radix writes them (ADR-0025's #409 amendment).
_LABELLED = (
    "input[type=radio], input[type=checkbox], button[role=radio], button[role=checkbox]"
)
# What a click on a label mustn't land on: a control other than the label's.
# An element whose explicit role is one of `NAMED_ROLES` is one too. An image
# map counts whole: Chromium's hit test gives its image, never the area that
# takes the click.
_CONTROLS = (
    "a[*|href], area[href], img[usemap], button, input, select, textarea, summary, "
    "label, iframe, embed, object, audio[controls], video[controls]"
)

# The elements each kind of key clicks once they have the focus, by the element's
# own kind, or by an explicit role whose keys its page's script answers (ADR-0025's
# #442 amendment). Enter and a space both click an element with one of these roles.
_ROLES_BOTH_CLICK = (
    "[role~=button i], [role~=menuitem i], [role~=menuitemcheckbox i], "
    "[role~=menuitemradio i], [role~=option i], [role~=tab i], [role~=treeitem i], "
    "[role~=switch i]"
)
_BUTTONS = (
    "button, input[type=button], input[type=submit], input[type=reset], "
    "input[type=image], input[type=file], input[type=color], summary, "
    f"{_ROLES_BOTH_CLICK}"
)
_LINKS = "a[*|href], area[href], [role~=link i]"
_RADIOS = "input[type=radio], [role~=radio i]"
_CLICKED_BY: dict[ClickingKey, str] = {
    "enter": f"{_BUTTONS}, {_LINKS}",
    "space": f"{_BUTTONS}, {_RADIOS}, input[type=checkbox], [role~=checkbox i]",
    "arrow": _RADIOS,
}
# The controls that a click on any part of them presses.
_PRESSED_BY_PARTS = (
    f"button, summary, {_LINKS}, {_ROLES_BOTH_CLICK}, [role~=checkbox i], "
    "[role~=radio i]"
)

# An ID React's `useId` made, in a longer token, as 19.2 and later write it:
# `_r_1_`, or `_R_1lcqH1_` where the server rendered. A hyphen may come first,
# since an `identifierPrefix` such as `my-app-` goes inside the underscores. The
# colons and guillemets of earlier releases are in no plain identifier (ADR-0025's
# #456 amendment). A label's `for` that is a path may hold a colon, but only one in
# a segment and between two parts of it, and those releases put one on each side of
# the ID (its #531 amendment). The generator and `STABLE` both read this pattern.
USE_ID = "[-_][rR]_[0-9a-v]+(?:H[0-9a-v]+)?_"

# `locator_generation.stable` in JavaScript: whether a css locator may use the
# class `s`. This engine tells copies apart by it, and the generator tells a
# list's names from its rows.
STABLE = """((s) => /^[A-Za-z][A-Za-z0-9_-]*$/.test(s) &&
        !/^(css|sc|jsx|emotion|svelte|ng)-/.test(s) && !/$USE_ID/.test(s) &&
        !["active", "checked", "collapsed", "disabled", "expanded", "focus", "hidden",
          "hover", "open", "selected", "show"].includes(s) &&
        !s.split(/[-_]/).some((p) => p.length >= 5 && /[0-9]/.test(p) && /[A-Za-z]/.test(p)))
""".strip().replace("$USE_ID", USE_ID)

# How much of the page one check for copies reads (`SCRIPT`'s `copies`), since the
# page chooses how much there is. One read is an ancestor the walk steps to, a
# child in a list it goes through, a character of a class attribute it compares,
# or a hundred characters of a tag, which no ordinary tag has (ADR-0025's #464
# amendment).
COPY_READS = 1_000_000
# How many elements a box may hold and still mean its label (`SCRIPT`'s
# `onlyLabel`), since the page chooses how many there are (ADR-0025's #463
# amendment).
BOX_ELEMENTS = 1_000

ENGINE = "aqa-binding"
SCRIPT = (
    """(() => {
    const held = new Map();
    // A form's named controls override DOM properties on the form itself, in
    // every world, so page nodes are read only through prototype natives. Each
    // is looked up on first use, which is in the utility world: the page's main
    // world evaluates this source too, and its globals are the page's to poison.
    const native = (type, name) => {
        let found;
        return (node, ...args) => {
            found ??= Object.getOwnPropertyDescriptor(globalThis[type].prototype, name);
            return found.get ? found.get.call(node) : found.value.apply(node, args);
        };
    };
    const ownerDocument = native("Node", "ownerDocument");
    const isConnected = native("Node", "isConnected"), contains = native("Node", "contains");
    const childNodes = native("Node", "childNodes"), nodeType = native("Node", "nodeType");
    const parentElement = native("Node", "parentElement");
    const shadowRoot = native("Element", "shadowRoot");
    const localName = native("Element", "localName");
    const children = native("Element", "children");
    const classList = native("Element", "classList");
    const childElementCount = native("Element", "childElementCount");
    const inElement = native("Element", "querySelectorAll");
    const checkVisibility = native("Element", "checkVisibility");
    const getBoundingClientRect = native("Element", "getBoundingClientRect");
    const inDocument = native("Document", "querySelectorAll");
    const inShadow = native("DocumentFragment", "querySelectorAll");
    const createRange = native("Document", "createRange");
    const elementFromPoint = native("Document", "elementFromPoint");
    const elementsAt = native("Document", "elementsFromPoint");
    const elementsInTree = native("ShadowRoot", "elementsFromPoint");
    const getClientRects = native("Element", "getClientRects");
    const scrollIntoView = native("Element", "scrollIntoView");
    const getRootNode = native("Node", "getRootNode"), parentNode = native("Node", "parentNode");
    const assignedSlot = native("Element", "assignedSlot"), host = native("ShadowRoot", "host");
    const fits = native("Element", "matches"), getAttribute = native("Element", "getAttribute");
    const closest = native("Element", "closest");
    const getAttributeNS = native("Element", "getAttributeNS");
    const inputLabels = native("HTMLInputElement", "labels");
    const buttonLabels = native("HTMLButtonElement", "labels");
    const labelled = native("HTMLLabelElement", "control");
    const innerText = native("HTMLElement", "innerText");
    const matches = (scope, css, found = []) => {
        const query = scope === document ? inDocument : inShadow;
        for (const e of query(scope, css)) found.push(e);
        for (const e of query(scope, "*")) {
            const tree = shadowRoot(e); if (tree) matches(tree, css, found);
        }
        return found;
    };
    const valid = (r, region, root) => r && isConnected(r) && ownerDocument(r) === document &&
        ownerDocument(root) === document && ![r, ...inElement(r, "*")].some(shadowRoot) &&
        matches(document, region).length === 1 && inDocument(document, region)[0] === r;
    const visible = (e) => {
        const style = getComputedStyle(e);
        if (style.display === "contents") return [...childNodes(e)].some((c) => {
            if (nodeType(c) === 1) return visible(c);
            if (nodeType(c) !== 3) return false;
            const range = createRange(document); range.selectNode(c);
            const box = range.getBoundingClientRect(); return box.width > 0 && box.height > 0;
        });
        if (!checkVisibility(e) || style.visibility !== "visible") return false;
        const box = getBoundingClientRect(e); return box.width > 0 && box.height > 0;
    };
    const stable = $STABLE;
    const classes = (e) => [...classList(e)].filter(stable).sort().join(" ");
    // What `walk` throws when its reads run out.
    const SPENT = Symbol();
    // `e` and its copies, up to nine of them, which is too many; nine children
    // of one parent when there are too many of those; `e` alone when the reads
    // ran out before a copy was found; or none.
    const copies = (e) => {
        const found = new Set([e]);
        let left = $COPY_READS;
        // Counts what is read next, before it is.
        const read = (count) => { left -= count; if (left < 0) throw SPENT; };
        try {
            return walk(e, found, read);
        } catch (why) {
            if (why !== SPENT) throw why;
            return [...found];
        }
    };
    const walk = (e, found, read) => {
        // The tags from `e` up to `child`, and whether one is a custom element's.
        const path = []; let custom = false;
        // The tag of the node the walk goes to. Its characters count too, since
        // comparing or searching a long one costs more than its node does.
        const step = (node) => {
            const tag = localName(node);
            read(1 + Math.floor(tag.length / 100));
            return tag;
        };
        // Its stable classes. The attribute is counted before `classList` is asked
        // for, which can split it into names, and is the one `classList` reads: a
        // `class` in another namespace can answer `getAttribute`.
        const styles = (node) => {
            read((getAttributeNS(node, null, "class") ?? "").length);
            return classes(node);
        };
        // Adds to `found` what the path reaches down from `other`, a sibling of
        // its last step, until that is too many.
        const follow = (other) => {
            let nodes = [other];
            for (let at = path.length - 2; at >= 0 && nodes.length > 0; at--) {
                const below = [];
                for (const node of nodes) for (const c of children(node)) {
                    if (step(c) !== path[at]) continue;
                    below.push(c);
                    if (at === 0 && found.add(c).size > 8) return;
                }
                nodes = below;
            }
        };
        for (let child = e, a = parentElement(e); a && localName(a) !== "body" &&
             localName(a) !== "html"; child = a, a = parentElement(a)) {
            const tag = step(child);
            path.push(tag); custom ||= tag.includes("-");
            if (!custom) continue;
            if (children(a).length > 64) return [].slice.call(children(a), 0, 9);
            let own;
            for (const other of children(a)) {
                if (step(other) !== tag || other === child) continue;
                own ??= styles(child);
                if (styles(other) === own) continue;
                if (child === e) found.add(other); else follow(other);
                if (found.size > 8) return [...found];
            }
        }
        return found.size > 1 ? [...found] : [];
    };
    // The point an action on an element is judged at, the center of its first
    // box, and the elements a pointer meets there, topmost first, through the
    // element's own root; none for an element with no box.
    const pointOf = (e) => {
        const box = [...getClientRects(e)].find((r) => r.width > 0 && r.height > 0);
        return box && [box.left + box.width / 2, box.top + box.height / 2];
    };
    const met = (e) => {
        const at = pointOf(e), root = getRootNode(e);
        return !at ? [] : [...(nodeType(root) === 9 ? elementsAt : elementsInTree)(root, ...at)];
    };
    // `met`, again after an instant scroll into view when the topmost isn't
    // the element or in it.
    const metInView = (e) => {
        const found = met(e);
        if (found.length > 0 && contains(e, found[0])) return found;
        scrollIntoView(e, { block: "center", inline: "center", behavior: "instant" });
        return met(e);
    };
    // One step up from `e`, through slots and shadow hosts.
    const above = (e) => {
        const up = assignedSlot(e) ?? parentNode(e);
        return !up || nodeType(up) === 1 ? up : nodeType(up) === 11 ? host(up) : null;
    };
    const roles = new Set($ROLES);
    const isControl = (e) => fits(e, $CONTROLS) ||
        (getAttribute(e, "role") ?? "").toLowerCase().split(/\\s+/).some((r) => roles.has(r));
    // Whether a click at `at`, whose topmost element in its own tree is `e`,
    // is inside a control other than `own`: from the innermost element there,
    // in the open shadow roots `e` hosts, up through slots and hosts.
    const onAnotherControl = (e, at, own) => {
        for (let tree = shadowRoot(e); tree; tree = shadowRoot(e)) {
            const [inner] = elementsInTree(tree, ...at);
            if (!inner || getRootNode(inner) !== tree) break;
            e = inner;
        }
        for (; e; e = above(e)) if (!own.includes(e) && isControl(e)) return true;
        return false;
    };
    // The labels of `control`, a radio or checkbox: an input or a button.
    const labelsOf = (control) =>
        [...(localName(control) === "input" ? inputLabels : buttonLabels)(control)];
    // The label a click on `control`, a radio or checkbox, goes to, or none
    // (ADR-0025's #409 amendment): it is rendered, but doesn't take a click at
    // its own point, because it isn't drawn there or its label is over it, and
    // its one label takes one, on no other control.
    const labelOf = (control) => {
        if (!checkVisibility(control, { visibilityProperty: true })) return [];
        const labels = labelsOf(control);
        if (labels.length !== 1 || labelled(labels[0]) !== control) return [];
        const [label] = labels, there = metInView(control);
        if (there.length > 0 && contains(control, there[0])) return [];
        const drawn = there.includes(control) && checkVisibility(control, { opacityProperty: true });
        if (drawn && !contains(label, there[0])) return [];
        if (!checkVisibility(label, { visibilityProperty: true, opacityProperty: true })) return [];
        const [hit] = metInView(label);
        if (!hit || !contains(label, hit)) return [];
        return onAnotherControl(hit, pointOf(label), [label, control]) ? [] : [label];
    };
    // Whether `e` is `other`, or holds it, through slots and shadow hosts.
    const holds = (e, other) => {
        for (; other; other = above(other)) if (other === e) return true;
        return false;
    };
    // The control of the label that `e` is, or sits in, or none.
    const controlOf = (e) => {
        while (e && !fits(e, "label")) e = above(e);
        const control = e && labelled(e);
        return control ? [control] : [];
    };
    // Each element `css` matches that `e` is, sits in or holds.
    const near = (e, css) =>
        matches(document, css).filter((c) => holds(c, e) || holds(e, c));
    // The control of each label that `e` is, sits in or holds, but `e` itself.
    const controlsOf = (e) => [...new Set(near(e, "label").map((l) => labelled(l)))]
        .filter((c) => c && c !== e);
    // The innermost control `e` is or sits in, which a click on `e` presses.
    const partOf = (e) => {
        while (e && !fits(e, $PRESSED_BY_PARTS)) e = above(e);
        return e ? [e] : [];
    };
    // What a click on `e` may press: `e`, that control, and each of its labels'.
    const pressedBy = (e) => [e, ...partOf(e), ...controlsOf(e)];
    // What a style sheet writes before or after what `e` holds (`part`): the words of
    // one plain string, spaced as Playwright's snapshot spaces them, any other
    // `content` as it is, or "" when there is none to see.
    const written = (e, part) => {
        const { content, display, visibility } = getComputedStyle(e, part);
        if (display === "none" || visibility !== "visible" ||
            ["none", "normal", '""'].includes(content)) return "";
        const words = content.replace(/^"([^"\\\\]*)"$/, "$1");
        return display === "inline" ? words : ` ${words} `;
    };
    const around = ["::before", "::after"];
    // The words of a text, whatever its white space and its letters' case, which a
    // style sheet can change.
    const wordsOf = (text) => text.replace(/\\s+/g, " ").trim().toLowerCase();
    // The one label that `box` shows, if its words are `read`, or none when `box`
    // shows, or may show, anything else that says something or takes a click
    // (ADR-0025's #463 amendment).
    const onlyLabel = (box, read) => {
        const inside = inElement(box, "*");
        if (inside.length > $BOX_ELEMENTS) return [];
        const labels = [...inside].filter((e) => fits(e, "label") && visible(e));
        if (labels.length !== 1) return [];
        const [label] = labels, others = [box, ...inside].filter((e) => !contains(label, e));
        if (others.some((e) => shadowRoot(e) || fits(e, "slot") ||
            around.some((part) => written(e, part)) ||
            (isControl(e) && visible(e)))) return [];
        const drawn = innerText(label);
        if (wordsOf(innerText(box)) !== wordsOf(drawn)) return [];
        const [before, after] = around.map((part) => written(label, part));
        return wordsOf(read) === wordsOf(before + drawn + after) ? [label] : [];
    };
    const clickedBy = $CLICKED_BY;
    const queryAll = (root, body) => {
        if (body === "copies") return copies(root);
        const colon = body.indexOf(":");
        const verb = body.slice(0, colon);
        if (verb === "nearest") {
            const up = parentElement(root), a = up && closest(up, body.slice(colon + 1));
            return a ? [a] : [];
        }
        const [token, region, part, leaf] = body.slice(colon + 1).split("|");
        if (verb === "hold") { held.set(token, root); return []; }
        if (verb === "drop") { held.delete(token); return []; }
        if (verb === "is") return held.get(token) === root ? [root] : [];
        if (verb === "within") { const a = held.get(token); return a && a !== root &&
            isConnected(a) && ownerDocument(a) === document && contains(a, root) ? [root] : []; }
        if (verb === "regions") return matches(document, token);
        if (verb === "shown") return visible(root) ? [root] : [];
        if (verb === "document") return [document];
        if (verb === "label") return labelOf(root);
        if (verb === "only") return onlyLabel(root, JSON.parse(body.slice(colon + 1)));
        if (verb === "control") return controlOf(root);
        if (verb === "controls") return controlsOf(root);
        if (verb === "clicked")
            return pressedBy(root).some((e) => near(e, clickedBy[token]).length) ? [root] : [];
        if (verb === "presses") {
            const others = pressedBy(held.get(token));
            return pressedBy(root).some((e) => others.some((o) => holds(e, o) || holds(o, e)))
                ? [root] : [];
        }
        if (verb === "point") {
            const found = elementFromPoint(document, Number(token), Number(region));
            return found ? [found] : [];
        }
        const r = held.get(token);
        if (!valid(r, region, root)) return [];
        if (verb === "in") return contains(r, root) ? [root] : [];
        const parts = [...inElement(r, part)];
        if (verb === "parts") return parts;
        if (verb === "absent") return parts.some(visible) ? [] : [r];
        return verb === "bound" && parts.length === 1 && parts[0] === root &&
            (leaf !== "leaf" || childElementCount(root) === 0) ? [root] : [];
    };
    return { query: (root, body) => queryAll(root, body)[0] || null, queryAll };
})()""".replace("$STABLE", STABLE)
    .replace("$COPY_READS", str(COPY_READS))
    .replace("$BOX_ELEMENTS", str(BOX_ELEMENTS))
    .replace("$CONTROLS", json.dumps(_CONTROLS))
    .replace("$ROLES", json.dumps(sorted(NAMED_ROLES)))
    .replace("$CLICKED_BY", json.dumps(_CLICKED_BY))
    .replace("$PRESSED_BY_PARTS", json.dumps(_PRESSED_BY_PARTS))
)

# A chain's last part keeping the elements that show, by the engine's own
# check: Playwright's visible filter, like its has and has-not, skips a form
# whose control is named nodeType.
SHOWN = f"{ENGINE}=shown:"

# A chain's first part: the page's document node. Inside a has or has-not
# filter, a query that starts here reads the whole document, the root element
# included, as a query from the page does; one that doesn't starts from the
# filtered element and sees only what is under it.
DOCUMENT = f"{ENGINE}=document:"


def nearest(css: str) -> str:
    """A chain's first part, inside a filter: the nearest element around the
    filtered one, in its own tree, that `css` matches, or nothing."""
    return f"{ENGINE}=nearest:{css}"


class UnregisteredEngineError(RuntimeError):
    """A selector engine a browser session needs isn't registered: whoever
    opened the session skipped `register_identity_engine`, a runner defect
    an explore run ends on as it ends on a browser it can't launch
    (ADR-0024's #53 P15b amendment)."""


async def register_binding_engine(playwright: Playwright) -> None:
    await playwright.selectors.register(ENGINE, script=SCRIPT, content_script=True)


async def _query(subject: ElementHandle | Page, body: str) -> list[ElementHandle]:
    try:
        return await subject.query_selector_all(f"{ENGINE}={body}")
    except Error as error:
        if f'Unknown engine "{ENGINE}"' in str(error):
            raise UnregisteredEngineError(
                "the binding engine isn't registered: call register_identity_engine "
                "before the browser session opens"
            ) from None
        raise


async def _passes(subject: ElementHandle | PlaywrightLocator, body: str) -> bool:
    """Whether `body` holds for the element, or for any element the locator
    matches, read with the locator's own query in one utility-world count."""
    if isinstance(subject, PlaywrightLocator):
        return await subject.locator(f"{ENGINE}={body}").count() > 0
    found = await _query(subject, body)
    for handle in found:
        await handle.dispose()
    return bool(found)


async def same_element(first: ElementHandle, other: ElementHandle) -> bool:
    """Whether `other` is `first`'s node: the engine holds `first` under a
    fresh token and answers `is:` for `other`, in the utility world. The
    hold is dropped on every exit; a cancellation stays raised."""
    token = secrets.token_hex(16)
    try:
        await _query(first, f"hold:{token}")
        return await _passes(other, f"is:{token}")
    finally:
        await _forget(first, token, sys.exception())


async def is_among(found: PlaywrightLocator, element: ElementHandle) -> bool:
    """Whether `element` is one of those `found` matches: the engine holds it
    under a fresh token and answers `is:` for each match, in the utility
    world. The hold is dropped on every exit; a cancellation stays raised."""
    token = secrets.token_hex(16)
    try:
        await _query(element, f"hold:{token}")
        return await _passes(found, f"is:{token}")
    finally:
        await _forget(element, token, sys.exception())


async def element_at(page: Page, x: int, y: int) -> ElementHandle | None:
    """The element `elementFromPoint` gives at (`x`, `y`), in CSS pixels of
    the viewport, in the main frame's document, or None when none is there:
    read in the utility world, through a native the engine captured, so the
    page's scripts can't answer. It dispatches nothing."""
    return next(iter(await _query(page, f"point:{x}|{y}")), None)


async def label_for_click(control: ElementHandle) -> ElementHandle | None:
    """The label a click on `control` is made on instead, or None when it
    isn't (ADR-0025's #409 amendment): `control` is a radio or checkbox that
    is rendered and doesn't take a click at its own point, because it isn't
    drawn there or its own label is over it, and that label, its only one, is
    visible and takes a click at the center of its first box, on no other
    control. It is one read in the utility world, through natives the engine
    captured, so the page's scripts can't answer or choose the element; it can
    scroll `control` and the label into view. Whether `control` is enabled is
    the caller's to ask. The engine is asked only about a radio or checkbox:
    the kind is read by Playwright's own css engine, in that world too."""
    kind = await control.query_selector(f"css=:scope:is({_LABELLED})")
    if kind is None:
        return None
    await kind.dispose()
    return next(iter(await _query(control, "label:")), None)


async def only_label(box: ElementHandle, read: str) -> ElementHandle | None:
    """The one label that `box` shows, at any depth, whose words are `read`, what
    the snapshot says of `box`, or None when `box` shows another, or anything
    else a person could read or click there: text that isn't the label's, a
    style sheet's included, a control, or what an open shadow root or a slot
    brings in (ADR-0025's #463 amendment). What isn't drawn doesn't count, unless
    the snapshot has words for it, which are in `read` then. The words' white
    space and their letters' case aren't compared. A box of more than
    `BOX_ELEMENTS` elements has none. One read in the utility world, through
    natives the engine captured, so the page's scripts can't answer."""
    # As JSON, no quote or `>>` in the page's words can end the selector.
    return next(iter(await _query(box, f"only:{json.dumps(read)}")), None)


async def labelled_control(element: ElementHandle) -> ElementHandle | None:
    """The control of the label that `element` is, or sits in, the innermost
    one, or None when there is none (ADR-0025's #409 amendment): one read in
    the utility world, through natives the engine captured, so the page's
    scripts can't answer."""
    return next(iter(await _query(element, "control:")), None)


async def is_button(control: ElementHandle) -> bool:
    """Whether `control` is a `<button>`, as Playwright's css engine reads it,
    in the utility world."""
    button = await control.query_selector("css=:scope:is(button)")
    if button is None:
        return False
    await button.dispose()
    return True


async def label_controls(element: ElementHandle) -> list[ElementHandle]:
    """The control of each label that `element` is, sits in or holds, through
    slots and shadow hosts, but `element` itself (ADR-0025's #442 amendment): one
    read in the utility world, through natives the engine captured. The caller
    owns the handles and disposes of them."""
    return await _query(element, "controls:")


async def clicked_by(element: ElementHandle, key: ClickingKey) -> bool:
    """Whether a key of the kind `key` may click what a click on `element` may
    press (`may_press`; ADR-0025's #442 amendment): one of these is, sits in or
    holds an element of a kind such a key clicks once it has the focus. One read in
    the utility world, through natives the engine captured."""
    return await _passes(element, f"clicked:{key}")


async def may_press(element: ElementHandle, other: ElementHandle) -> bool:
    """Whether clicks on `element` and on `other`, each an element of any kind,
    may press one thing (ADR-0025's #409 and #442 amendments). A click on an
    element may press the element, the innermost control it is or sits in, such as
    the button around an icon, and its `label_controls`. Two clicks may press one
    thing when any of the first one's is, holds or sits in any of the second one's,
    through slots and shadow hosts. A label is asked for its control,
    never a control for its labels: that getter is an input's or a button's own,
    and throws on an element of any other kind. The engine holds `other` and
    answers `presses:` for `element`, in the utility world, through natives it
    captured. The hold is dropped on every exit."""
    token = secrets.token_hex(16)
    try:
        await _query(other, f"hold:{token}")
        return await _passes(element, f"presses:{token}")
    finally:
        await _forget(other, token, sys.exception())


async def within(ancestor: ElementHandle, element: ElementHandle) -> bool:
    """Whether `element` is still inside `ancestor`, and `ancestor` still on
    the page, in `element`'s document: the engine holds `ancestor` and
    answers `within:` for `element`, in the utility world, through natives
    it captured. The hold is dropped on every exit."""
    token = secrets.token_hex(16)
    try:
        await _query(ancestor, f"hold:{token}")
        return await _passes(element, f"within:{token}")
    finally:
        await _forget(ancestor, token, sys.exception())


async def _forget(
    element: ElementHandle, token: str, earlier: BaseException | None
) -> None:
    try:
        await _query(element, f"drop:{token}")
    except BaseException as error:
        if isinstance(earlier, Exception | None):
            raise
        raise earlier from error


@dataclass(frozen=True)
class HeldRegion:
    """The original region and token; all predicates run in the utility
    world. A predicate given a locator holds when any element it matches
    passes."""

    element: ElementHandle
    root: PlaywrightLocator
    contract: Contract
    token: str

    async def contains(self, element: ElementHandle | PlaywrightLocator) -> bool:
        return await _passes(element, f"in:{self.token}|{self.contract.region}")

    async def bound(
        self, element: ElementHandle | PlaywrightLocator, *, leaf: bool | None = None
    ) -> bool:
        required = self.contract.leaf if leaf is None else leaf
        return await _passes(
            element, _body(self, "bound") + ("|leaf" if required else "|any")
        )

    async def absent(self) -> bool:
        return await _passes(self.element, _body(self, "absent"))

    @property
    def inside(self) -> str:
        """A chain's last part keeping the elements in the region, while the
        held element is still the region (`in:`), in the utility world."""
        return f"{ENGINE}=in:{self.token}|{self.contract.region}"

    @property
    def bound_part(self) -> str:
        """A chain's last part keeping the region's part (`bound:`)."""
        leaf = "leaf" if self.contract.leaf else "any"
        return f"{ENGINE}={_body(self, 'bound')}|{leaf}"

    async def miss(self, element: ElementHandle | PlaywrightLocator) -> BindingMiss:
        if not await self.contains(self.element):
            return "no region"
        if not await self.contains(element):
            return "outside region"
        if self.contract.leaf and await self.bound(element, leaf=False):
            return "not a leaf"
        return "not the part"


def _body(held: HeldRegion, verb: str) -> str:
    return f"{verb}:{held.token}|{held.contract.region}|{held.contract.part}"


@asynccontextmanager
async def held_region(
    page: Page, contract: Contract
) -> AsyncIterator[HeldRegion | None]:
    root = page.locator(f"css={contract.region}")
    regions = await root.element_handles()
    if len(regions) != 1:
        for element in regions:
            await element.dispose()
        yield None
        return
    [element] = regions
    token = secrets.token_hex(16)
    try:
        await _query(element, f"hold:{token}")
        yield HeldRegion(element, root, contract, token)
    except Exception as error:
        await _release(element, token, error)
        raise
    except BaseException as error:
        # A cancellation stays the raised exception, so asyncio still sees one.
        try:
            await _release(element, token, None)
        except BaseException as failure:
            raise error from failure
        raise
    await _release(element, token, None)


async def _release(element: ElementHandle, token: str, cause: Exception | None) -> None:
    try:
        await _query(element, f"drop:{token}")
    except BaseException as error:
        error.__cause__ = cause
        await _dispose(element, error)
        raise
    await _dispose(element, cause)


async def _dispose(element: ElementHandle, earlier: BaseException | None) -> None:
    try:
        await element.dispose()
    except BaseException as error:
        if isinstance(earlier, Exception | None):
            raise error from earlier
        # A cancelled drop stays raised with its own cause; this failure is its context.
        raise earlier from earlier.__cause__


@dataclass(frozen=True)
class Bind:
    """Admit the offered handle, without selecting or returning another."""


@dataclass(frozen=True)
class Refused:
    """A fixed refusal, independent of page text."""

    reason: Literal[
        "region_absent",
        "region_ambiguous",
        "outside_region",
        "part_absent",
        "part_ambiguous",
        "not_the_part",
        "not_leaf",
        "unlisted_copies",
        "too_many",
        "too_much_to_check",
    ]


async def binding_verdict(
    page: Page, element: ElementHandle, contract: Contract | None
) -> Bind | Refused:
    """Admit exactly this offered element through trusted predicates."""
    if contract is None:
        copies = await _query(element, "copies")
        try:
            return _copies_verdict(len(copies))
        finally:
            for copy in copies:
                await copy.dispose()
    async with held_region(page, contract) as held:
        if held is None:
            regions = await _query(element, f"regions:{contract.region}")
            try:
                return Refused("region_absent" if not regions else "region_ambiguous")
            finally:
                for region in regions:
                    await region.dispose()
        if await held.bound(element):
            return Bind()
        return await _refusal(held, element)


def _copies_verdict(answer: int) -> Bind | Refused:
    """The verdict on an element with no contract, by how many elements the
    engine's `copies` answered with."""
    if answer == 0:
        return Bind()
    if answer == 1:
        return Refused("too_much_to_check")
    return Refused("unlisted_copies" if answer <= 8 else "too_many")


async def _refusal(held: HeldRegion, element: ElementHandle) -> Refused:
    if not await held.contains(held.element):
        return Refused("region_ambiguous")
    if not await held.contains(element):
        return Refused("outside_region")
    parts = await _query(held.element, _body(held, "parts"))
    try:
        if len(parts) != 1:
            return Refused("part_absent" if not parts else "part_ambiguous")
        return Refused(
            "not_leaf" if await held.bound(element, leaf=False) else "not_the_part"
        )
    finally:
        for part in parts:
            await part.dispose()
