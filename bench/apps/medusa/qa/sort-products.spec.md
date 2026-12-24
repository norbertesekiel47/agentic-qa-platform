---
id: sort-products
goal: A shopper sorts the store's products by title from A to Z.
preconditions:
  start_url: /dk/store
  reset: { http: "POST /test-api/reset?fixture=seed" }
steps:
  - Sort the products by title, from A to Z
expect:
  - The store's list shows the products in this order, "Medusa Shorts", "Medusa Sweatpants", "Medusa Sweatshirt", "Medusa T-Shirt"
invariants: { inherit: true }
tags: [store]
---

Benchmark spec (M3). Before any sorting the list starts with the shorts too, but the T-shirt is second.
