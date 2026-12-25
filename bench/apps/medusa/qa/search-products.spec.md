---
id: search-products
goal: A shopper opens the search drawer and types the sweatshirt's name to find it in the results.
preconditions:
  start_url: /dk
  reset: { http: "POST /test-api/reset?fixture=seed" }
steps:
  - Open the product search from the header
  - Type "Medusa Sweatshirt" in the search field
expect:
  - The search drawer's list of results shows "Medusa Sweatshirt"
  - text: The sweatshirt's result shows its photo beside its name, and nothing covers the name
    visual: deterministic
invariants: { inherit: true }
tags: [search]
---

Benchmark spec (M3).
