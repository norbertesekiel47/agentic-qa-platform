---
id: update-cart
goal: A shopper adds a sweatshirt, changes its quantity to three in the cart and applies the promotion code BENCH20, which takes 20% off.
preconditions:
  start_url: /dk/products/sweatshirt
  reset: { http: "POST /test-api/reset?fixture=seed" }
steps:
  - Add the sweatshirt to the cart
  - Open the cart
  - Change the sweatshirt's quantity to 3
  - Open the field for a promotion code
  - Type the promotion code BENCH20
  - Apply the code
expect:
  - The cart's summary shows a discount of €6.00
  - The cart's total is €24.00
  - The header's cart link reads "Cart (3)"
  - text: The "Go to checkout" button is in view and not covered by anything
    visual: deterministic
invariants: { inherit: true }
tags: [cart]
---

Benchmark spec (M3). Three sweatshirts at €10.00 come to €30.00 before the discount.
