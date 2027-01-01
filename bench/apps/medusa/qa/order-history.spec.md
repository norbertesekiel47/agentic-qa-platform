---
id: order-history
goal: A customer opens a past order and sees what they ordered and its status.
preconditions:
  start_url: /dk/account
  account: { email: customer@medusa.test, password: { secret: MEDUSA_CUSTOMER_PASSWORD } }
  reset: { http: "POST /test-api/reset?fixture=seed" }
steps:
  - Type the account's email
  - Type the account's password
  - Submit the sign-in form
  - Open the account's orders
  - Open the past order's details
expect:
  - 'The page says "Order number: 1"'
  - 'The order''s table of items shows "Medusa Sweatshirt Variant: M 2x"'
  - text: The line that shows the order's status is readable, with a contrast ratio of at least 4.5:1
    visual: deterministic
invariants: { inherit: true }
tags: [account]
---

Benchmark spec (M3). The seeded customer and order are described in `bench/apps/medusa/README.md`.
