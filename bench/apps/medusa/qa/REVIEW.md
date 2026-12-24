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

## The cart

- **The header has a panel that lists the cart too:** each item's name, variant and price, and a subtotal. It opens by itself for 5 seconds after an add, and stays open for as long as the pointer is on the header's cart link or on the panel. So it can lie over the cart's page, 420 px wide, across the top of the summary. A claim about the cart's items names the page's list, the only table there.
- **A quantity can't be read off its picker.** The rendered text of a `<select>` holds every number it offers.
- **Two things have no accessible name:** the button that removes an item from the list, and the field for the promotion code.
- **The amounts repeat.** With one kind of item, its line, the subtotal and the total can all show the same sum.

### `add-to-cart`
| # | Expectation | Establishing check(s) | Not acceptable |
|---|---|---|---|
| 0 | The cart's own page is shown, at the address /dk/cart | `url_matches` `/dk/cart(\?\|$)` (path) | `text_visible` "Cart": the header and its panel say it on every page |
| 1 | The cart's list of items shows "Medusa T-Shirt" in the variant "XL / White" | `text_in_target` "Medusa T-Shirt Variant: XL / White" on the page's list of items | `text_visible` of the same words: the header's panel shows them on any page. "Medusa T-Shirt" alone: it says nothing of the size and the color |
| 2 | The header's cart link reads "Cart (1)" | `text_in_target` "Cart (1)" on the header's cart link | Expectation 1 again: the list would show the shirt with any quantity. The picker's text: it holds 1 whatever is chosen |

### `update-cart`
| # | Expectation | Establishing check(s) | Not acceptable |
|---|---|---|---|
| 0 | The cart's summary shows a discount of €6.00 | `text_in_target` "Discount - €6.00" on the cart's summary | "BENCH20 (20%)": it says that the code was taken, not what it takes off |
| 1 | The cart's total is €24.00 | `text_in_target` "€24.00" on the total in the cart's summary | `text_visible` "€24.00": the sweatshirt's own line shows it too. Expectation 0 again: a discount can show and not be taken off |
| 2 | The header's cart link reads "Cart (3)" | `text_in_target` "Cart (3)" on the header's cart link. It is what establishes the quantity: the cart holds nothing but the sweatshirts | The picker's text: it holds 3 whatever is chosen |
| 3 | *(visual: deterministic)* The "Go to checkout" button is in view and not covered by anything | `visible_unoccluded` on the button. Nothing scrolls first, and all of it fits the viewport | `text_visible` "Go to checkout": it passes wherever the button is |

### `remove-from-cart`
| # | Expectation | Establishing check(s) | Not acceptable |
|---|---|---|---|
| 0 | The cart's list of items no longer shows "Medusa Sweatshirt" | `not_visible` for the sweatshirt's line, scoped to the page's list of items | Expectation 1 again: the shorts are listed before the removal too. The header's "Cart (1)": it doesn't say which item is left |
| 1 | The cart's list of items still shows "Medusa Shorts" | `text_in_target` "Medusa Shorts" on the page's list of items | Expectation 0 again: an empty cart has no sweatshirt either |

### Evidence for the cart
On the clean app, a Playwright 1.63.0 walk through the three specs (a throwaway script, not committed) evaluated each expectation above with its listed check, and all four invariants. It ran twice: **42 of 42 checks held**, 18 expectation checks and 24 invariant checks. The SHA, the date and the script are in the pull request that added this section.

- **The header's panel** was open over the cart's page in all six walks, once the cart had been opened by the header's link: 420×275 px at (836, 64) with one kind of item in the cart, and 403 px high with two. Changing the quantity doesn't move the pointer, so the panel then covered the control that opens the promotion code's field, until a click on the page's own "Cart" heading. It covered none of the list, the total and the Go to checkout button.
- **The amounts** (`update-cart`): three sweatshirts at €10.00 show a subtotal of €30.00, a discount of "- €6.00" and a total of €24.00. The sweatshirt's own line shows €24.00 too.
- **The Go to checkout button** (`update-cart` 3) is 360×40 px at (896, 612), wholly inside the 1280×800 viewport with no scrolling.

## Countries, search and categories

- **The header and the footer are inside the page's main part.** The footer lists every category by name on each page, so a claim about a category's name says which element holds it.
- **The search drawer is outside that part,** in an element that HeadlessUI adds to the page. When it finds nothing, it repeats what was typed, as in `No products found for "Medusa Sweatshirt"`. So the name in the drawer is no result: the name in its list is.
- **The menu's countries are in the page only while the pointer is on their row.** A click on "Shipping to:" leaves it there. A choice closes the menu and opens the same page under the new country's code.
- **All seven countries are in one region,** with the same prices in euros. So once the menu is closed, only the address tells one country's page from another's.

### `switch-region`
| # | Expectation | Establishing check(s) | Not acceptable |
|---|---|---|---|
| 0 | The sweatshirt's page in Germany's store is shown, at the address /de/products/sweatshirt | `url_matches` `/de/products/sweatshirt(\?\|$)` (path) | Expectation 1 again: the heading is the same in every country. The menu's "Shipping to: Germany": the flow doesn't open the menu again |
| 1 | The page's heading reads "Medusa Sweatshirt" | `text_in_target` "Medusa Sweatshirt" on the product's heading, `div#product-info h1` | Expectation 0 again: a page can fail at the right address |

### `search-products`
| # | Expectation | Establishing check(s) | Not acceptable |
|---|---|---|---|
| 0 | The search drawer's list of results shows "Medusa Sweatshirt" | `text_in_target` "Medusa Sweatshirt" on the drawer's list of results, `ul.py-2`. That is the list whatever was searched for, so the text is what names the product | `text_visible` of the name, or the name anywhere in the drawer: when it finds nothing, the drawer repeats what was typed. The search page's own list: the flow doesn't open that page |
| 1 | *(visual: deterministic)* The sweatshirt's result shows its photo beside its name, and nothing covers the name | `pixel_diff` on the sweatshirt's result, `ul.py-2 > li`. That is its result only while the search finds one product, as this one does: the element says nothing of which product it shows | `visible_unoccluded` on the name: it tests one point, its center. The invariant for broken images: the photo loads either way |

### `browse-category`
| # | Expectation | Establishing check(s) | Not acceptable |
|---|---|---|---|
| 0 | The page's heading reads "Sweatshirts" | `text_in_target` "Sweatshirts" on the page's main heading, `h1`. Every page has one there, so the text is what names the category | `text_visible` "Sweatshirts": the footer says it on every page |
| 1 | The category's list of products shows "Medusa Sweatshirt" | `text_in_target` "Medusa Sweatshirt" on the category's list of products | The address: it names the category, not what is in it |
| 2 | The sweatshirt's price is €10.00 | `text_visible` "€10.00": the page shows one price | Expectation 1 again: a card shows its name whatever it costs |
| 3 | *(visual: deterministic)* The category's heading is drawn in full, with no letter cut off | `pixel_diff` on the block that holds the heading, `div.flex-row.mb-8.text-2xl-semi`. That is the block on any category's page, and not the heading itself: its size doesn't depend on the heading's | Expectation 0 again: text that is cut off is still in the page. `visible_unoccluded`: the center of a cut heading is in view |

### Evidence for countries, search and categories
On the clean app, a Playwright 1.63.0 walk through the three specs (a throwaway script, not committed) evaluated each expectation above with its listed check, and all four invariants. It ran twice: **40 of 40 checks held**, 16 expectation checks and 24 invariant checks. The SHA, the date and the script are in the pull request that added this section.

- **The country list** (`switch-region`): no country was in the page before the click on "Shipping to: Denmark", and seven were after it, each named by the country alone. Right after the choice the address is still the old one. Once the page has settled it is /de/products/sweatshirt, with the size that the page's own script adds, the menu is closed, and the heading is the same.
- **The drawer** (`search-products`) sends its search 250 ms after the last input and says "Searching…" until the answer is there, about 0.3 s after the typing. So the page has to be given a second before it is read. "Medusa Sweatshirt" finds one product. "sweat" finds two, and "medusa" all four.
- **What repeats** on the category's page (`browse-category`): "Sweatshirts" shows twice, in the heading and in the footer. "€10.00" and "Medusa Sweatshirt" show once.
- **Each of the four rows in `config.yaml` finds one visible element.** The two looks lie wholly inside the 1280×800 viewport with no scrolling: the result is 447×89 px at (833, 112), and the heading's block 956×48 px at (300, 88). Their pixels were the same in both walks, and the pointer was on neither. Those two checks have no baseline image yet.
