# Dry compile-rules review: Medusa specs

The dry review (ADR-0023) of Medusa's specs, one section for each group of flows. For every expectation, its table records the check(s) from DATA_MODEL §7 that **establish** it, and the weaker proxy it must not compile to. `aqa explore` must compile every spec here, and its compiled assertions are compared with its table. Any disagreement is a finding about the spec or the compiler.

This file holds no ground truth: which case breaks which expectation lives only in `bench/manifest.v1.json`.

## Rules applied
- Every expectation maps to at least one check that establishes it. There are no proxies, and a claim that no check can establish was left out rather than weakened.
- **Subject and claim** (DATA_MODEL §7). What an expectation is about is its target's meaning. Everything it says about that target is checked.
- **Assertions run after the last step,** so each UI expectation describes the final page.
- **A count claim needs a probe.** The §7 checks can't count elements on a page.
- **A page check is on the path,** with its query where one is given. A path starts with the country code, `/dk`.
- **Checks are walked at the runner's default viewport,** 1280×800.

## What to know about Medusa's pages
- **A price shows more than once on a product's page.** Each related product's card has one too, so a claim about the product's own price names the form that adds it to the cart.
- **The product's name shows once there,** in the heading. Below 1024 px a bar at the bottom repeats the name, the price and the chosen options.
- **Opening some addresses changes the store.** `/buy/<variant>:<quantity>` makes a cart, and `/dk/cart/resume/<cart id>` swaps it. No spec opens either.
- **The address fields and the card field have no accessible name,** so nothing can find them by one.
- **The seeded IDs never change** (`seed/fixture.sql`), so a spec may state one. An ID made during a run is random, and no spec states one.

## The catalog

### `filter-products`
| # | Expectation | Establishing check(s) | Not acceptable |
|---|---|---|---|
| 0 | The store's list of products shows "Medusa T-Shirt" | `text_in_target` on the list of products | `url_matches` for the filter in the address: it says what was asked for, not what is listed |
| 1 | The list no longer shows "Medusa Shorts", "Medusa Sweatshirt" or "Medusa Sweatpants" | `not_visible` for each product's card, scoped to the list of products | Expectation 0 again: the T-shirt is listed before any filtering too. The chip that names the filter: it shows the choice, not its result |
| 2 | The list shows the T-shirt's price, €10.00 - €12.00 | `text_in_target` "€10.00 - €12.00" on the list of products: no other product has a range | "€10.00" alone: every product's price has it |

### `sort-products`
| # | Expectation | Establishing check(s) | Not acceptable |
|---|---|---|---|
| 0 | The store's list shows the products in this order, "Medusa Shorts", "Medusa Sweatpants", "Medusa Sweatshirt", "Medusa T-Shirt" | `text_in_target` on the list of products, with the pattern `Medusa Shorts.*Medusa Sweatpants.*Medusa Sweatshirt.*Medusa T-Shirt` | One check per name: they pass in any order. `url_matches` for the sort in the address: it says what was asked for, not how the list is sorted. "Medusa Shorts" first: it is first before any sorting too |

### `product-details`
| # | Expectation | Establishing check(s) | Not acceptable |
|---|---|---|---|
| 0 | The sweatpants' own page is shown, at the address /dk/products/sweatpants | `url_matches` `/dk/products/sweatpants(\?\|$)` (path) | `text_visible` "Medusa Sweatpants": the store's list shows it too |
| 1 | The page's heading reads "Medusa Sweatpants" | `text_in_target` on the product's heading, `div#product-info h1` | "sweatpants" alone: the description says it |
| 2 | The page shows the description "Reimagine the feeling of classic sweatpants. […]" | `text_visible`, the whole text: nothing else on the page says it | Part of the sentence: another product's description shares most of its words |
| 3 | The product's price is €10.00 | `text_in_target` "€10.00" on the price in the form that adds the product to the cart | `text_visible` "€10.00": each related product's card shows it |
| 4 | The sizes S, M, L and XL are offered | `text_in_target` on the form's group of sizes, one per size | "XL" alone: it says nothing of the other three |
| 5 | *(visual: deterministic)* The product's first photo fills its frame from top to bottom, with the sweatpants in their natural proportions | `pixel_diff` on the first photo's frame, which holds nothing else | `visible_unoccluded` on the photo: it passes however the photo is drawn. The invariant for broken images: a photo that loads can still be drawn wrong |

### `choose-variant`
| # | Expectation | Establishing check(s) | Not acceptable |
|---|---|---|---|
| 0 | The product's price is €12.00 | `text_in_target` "€12.00" on the price in the form that adds the product to the cart | Expectation 1 again: the address names the variant, not what it costs. `text_visible` "€10.00": the related products' cards show it whatever was chosen |
| 1 | The page's address names the white T-shirt in XL, with v_id=variant_01MAFYWR7Q1J7NQ1X844AMKQ4M | `url_matches` `[?&]v_id=variant_01MAFYWR7Q1J7NQ1X844AMKQ4M(&\|$)` (query) | Expectation 0 again: the black T-shirt in XL costs the same |

### Evidence for the catalog
On the clean app, a Playwright 1.63.0 walk through the four specs (a throwaway script, not committed) evaluated each expectation above with its listed check, and all four invariants. It ran twice: **56 of 56 checks held**, 24 expectation checks and 32 invariant checks. The SHA, the date and the script are in the pull request that added this file.

- **The photo** (`product-details` 5): its frame is 504×591 px at (388, 88), wholly inside the 1280×800 viewport with no scrolling, and its pixels were identical in both walks. That check has no baseline image yet.
- **The filter** (`filter-products`): one click sends one `POST /store/search` with two queries. The first carries the category, and the list shows its answer.
- **What repeats** on the sweatpants' page: at 1280 px the name shows once and the price four times, once in the form and once on each of three related products' cards. At 800 px the bottom bar shows both once more.

## The account

- **The sign-in form and the account's overview share one address,** `/dk/account`. So the address can't show that anyone has signed in.
- **The password is a test secret,** `MEDUSA_CUSTOMER_PASSWORD` in `config.yaml`. Its value is in no spec and not in this file.
- **The overview has its menu and its greeting in the page twice,** once for a phone. Only one copy shows at any width.
- **Every saved address is a card with the same classes and test IDs,** and with the same two buttons. Only a card's own text tells it from the next. So a claim about an address names the whole address book, and its check's text is one address, from its name to its country.
- **Edit address and Add address are two dialogs with the same test IDs.** The page holds a dialog only while it's open, outside `main`, and the address book behind it can still be read. So a check on the address book doesn't say whether a dialog has closed.
- **An order's page has one address, whether it shows the order or says that there is none.** The address holds the order's ID.
- **An order's status and its payment's stand side by side with the same classes.** A contract's part can't name one of them alone, so the subject is the line that holds both.

### `sign-in`
| # | Expectation | Establishing check(s) | Not acceptable |
|---|---|---|---|
| 0 | The page greets the customer with "Hello Astrid" | `text_visible` "Hello Astrid" | `url_matches` `/dk/account`: the sign-in form has the same address |
| 1 | The page says "Signed in as: customer@medusa.test" | `text_visible` "Signed in as: customer@medusa.test" | Expectation 0 again: a first name doesn't say which account it is. The email alone: it is also what was typed into the form |

### `manage-addresses`
| # | Expectation | Establishing check(s) | Not acceptable |
|---|---|---|---|
| 0 | The address book shows the saved address with its new city, Astrid Holm, Testvej 12, 2100, Aarhus, DK | `text_in_target` "Astrid Holm Testvej 12 2100, Aarhus DK" on the address book | "Aarhus" alone: it doesn't say whose address changed. The dialog having closed: it says that a save ended, not what was saved |
| 1 | The address book no longer shows an address in Copenhagen | `text_in_target` on the address book, with the pattern `\A(?![\s\S]*Copenhagen)` | Expectation 0 again: a copy could show the new city beside the old address. `not_visible`: the address's card stays, and only its text changes |
| 2 | The address book shows the second address, Maja Lindgren, Storgatan 5, 11455, Stockholm, SE | `text_in_target` "Maja Lindgren Storgatan 5 11455, Stockholm SE" on the address book | "Stockholm" alone: it says nothing of the rest. The dialog having closed, as above |

### `order-history`
| # | Expectation | Establishing check(s) | Not acceptable |
|---|---|---|---|
| 0 | The page says "Order number: 1" | `text_visible` "Order number: 1" | The page's address: it holds the order's ID even when the page says that the order doesn't exist |
| 1 | The order lists the Medusa Sweatshirt in size M, with a quantity of 2 | `text_in_target` "Medusa Sweatshirt Variant: M 2x" on the table of the order's items | The order list's "2 items", or the count beside its photo: they are on another page. The amount, €20.00: it doesn't say how many |
| 2 | *(visual: deterministic)* The order's status is readable, with a contrast ratio of at least 4.5:1 | `contrast_min` 4.5 on the line that shows the order's status. It takes the lower contrast of the two statuses there, so a payment status that is too faint would fail it too | `text_visible` "Not fulfilled", or `visible_unoccluded` on it: both pass whatever its color |

### Evidence for the account
On the clean app, a Playwright 1.63.0 walk through the three specs (a throwaway script, not committed) evaluated each expectation above with its listed check, and all four invariants. It ran twice: **40 of 40 checks held**, 16 expectation checks and 24 invariant checks. The SHA, the date and the script are in the pull request that added this file.

- **The dialogs** (`manage-addresses`): while either is open, there is one city field, one country list and one Save button in the page, and no dialog in `main`. A dialog was gone within 0.4 s of its save being answered.
- **The address book** (`manage-addresses`): the saved address stays first, and the second comes after it.
- **The contracts' subjects:** the address book, the table of the order's items and the status line are one element each.
- **The order's status** (`order-history` 2): the line measures 7.73:1, with the pointer where the last click left it and with the pointer in the page's corner. The order's status measured alone gives the same ratio.
- **Accessible names:** no field of the Add address dialog has one. In the sign-in form only the email has one, from its title: "Enter a valid email address."
- **What outlives a reset:** a browser that is still signed in shows the address book from before the reset, also when the page is loaded again. A new sign-in shows the seeded one.
