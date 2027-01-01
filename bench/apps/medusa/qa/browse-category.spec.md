---
id: browse-category
goal: A shopper opens the Sweatshirts category from the footer and sees its heading, its product and the price.
preconditions:
  start_url: /dk
  reset: { http: "POST /test-api/reset?fixture=seed" }
steps:
  - Open the Sweatshirts category from the footer
expect:
  - The page's heading reads "Sweatshirts"
  - The category's list of products shows "Medusa Sweatshirt"
  - The sweatshirt's price is €10.00
  - text: The block that holds the category's heading shows it in full, with no letter cut off
    visual: deterministic
invariants: { inherit: true }
tags: [store]
---

Benchmark spec (M3).
