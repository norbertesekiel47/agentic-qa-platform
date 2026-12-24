---
id: choose-variant
goal: A shopper chooses the T-shirt in white and in size XL, and sees what that size costs.
preconditions:
  start_url: /dk/products/t-shirt
  reset: { http: "POST /test-api/reset?fixture=seed" }
steps:
  - Pick the white T-shirt
  - Pick size XL
expect:
  - The product's price is €12.00
  - The page's address names the white T-shirt in XL, with v_id=variant_01MAFYWR7Q1J7NQ1X844AMKQ4M
invariants: { inherit: true }
tags: [products]
---

Benchmark spec (M3). The price follows the size alone, so only the address shows that the color was
chosen too. The variant's ID comes from the committed dump, `seed/fixture.sql`, and never changes
between runs. Black and S are chosen when the page opens.
