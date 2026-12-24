---
id: remove-from-cart
goal: A shopper adds a sweatshirt and shorts to the cart, then removes the sweatshirt and keeps the shorts.
preconditions:
  start_url: /dk/products/sweatshirt
  reset: { http: "POST /test-api/reset?fixture=seed" }
steps:
  - Add the sweatshirt to the cart
  - Open the shorts' page, /dk/products/shorts
  - Add the shorts to the cart
  - Open the cart
  - Remove the sweatshirt from the cart
expect:
  - The cart's list of items no longer shows "Medusa Sweatshirt"
  - The cart's list of items still shows "Medusa Shorts"
invariants: { inherit: true }
tags: [cart]
---

Benchmark spec (M3).
