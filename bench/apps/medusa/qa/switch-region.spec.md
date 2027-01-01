---
id: switch-region
goal: A shopper on the sweatshirt's page changes the shipping country to Germany in the menu and stays on the sweatshirt.
preconditions:
  start_url: /dk/products/sweatshirt
  reset: { http: "POST /test-api/reset?fixture=seed" }
steps:
  - Open the menu
  - Open the menu's list of shipping countries
  - Choose Germany as the shipping country
expect:
  - The sweatshirt's page in Germany's store is shown, at the path /de/products/sweatshirt, with any query or none
  - The page's heading reads "Medusa Sweatshirt"
invariants: { inherit: true }
tags: [regions]
---

Benchmark spec (M3).
