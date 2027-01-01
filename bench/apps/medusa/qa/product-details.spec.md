---
id: product-details
goal: A shopper opens the sweatpants from the store to see what they look like, what they cost and which sizes there are.
preconditions:
  start_url: /dk/store
  reset: { http: "POST /test-api/reset?fixture=seed" }
steps:
  - Open "Medusa Sweatpants" from the store's list of products
expect:
  - The sweatpants' own page is shown, at the path /dk/products/sweatpants, with any query or none
  - The page's heading reads "Medusa Sweatpants"
  - The page shows the description "Reimagine the feeling of classic sweatpants. With our cotton sweatpants, everyday essentials no longer have to be ordinary."
  - The product's price is €10.00
  - The sizes S, M, L and XL are offered
  - text: The frame of the product's first photo is filled from top to bottom, with the sweatpants in their natural proportions
    visual: deterministic
invariants: { inherit: true }
tags: [products]
---

Benchmark spec (M3).
