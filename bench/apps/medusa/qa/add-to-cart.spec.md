---
id: add-to-cart
goal: A shopper chooses the T-shirt in white and in size XL, adds it to the cart, and finds that shirt in the cart.
preconditions:
  start_url: /dk/products/t-shirt
  reset: { http: "POST /test-api/reset?fixture=seed" }
steps:
  - Pick the white T-shirt
  - Pick size XL
  - Add it to the cart
  - Open the cart from the header
expect:
  - The cart's own page is shown, at the address /dk/cart
  - The cart's list of items shows "Medusa T-Shirt" in the variant "XL / White"
  - The header's cart link reads "Cart (1)"
invariants: { inherit: true }
tags: [cart]
---

Benchmark spec (M3). Black and S are chosen when the page opens. The item's photo in the cart is the
black shirt's whatever the color, so no expectation is about it.
