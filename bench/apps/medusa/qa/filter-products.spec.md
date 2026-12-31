---
id: filter-products
goal: A shopper opens the store from the menu and filters it by the Shirts category to find the T-shirt and its price.
preconditions:
  start_url: /dk
  reset: { http: "POST /test-api/reset?fixture=seed" }
steps:
  - Open the menu
  - Open the store from the menu
  - Filter the products by the Shirts category
expect:
  - The store's list of products shows "Medusa T-Shirt"
  - The product cards of "Medusa Shorts", "Medusa Sweatshirt" and "Medusa Sweatpants" are not visible in the list any more
  - The list shows the T-shirt's price, €10.00 - €12.00
invariants: { inherit: true }
tags: [store]
---

Benchmark spec (M3).
