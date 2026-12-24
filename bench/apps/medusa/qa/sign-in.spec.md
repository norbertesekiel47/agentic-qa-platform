---
id: sign-in
goal: A returning customer signs in and sees their account overview.
preconditions:
  start_url: /dk/account
  account: { email: customer@medusa.test, password: { secret: MEDUSA_CUSTOMER_PASSWORD } }
  reset: { http: "POST /test-api/reset?fixture=seed" }
steps:
  - Type the account's email
  - Type the account's password
  - Submit the sign-in form
expect:
  - The page greets the customer with "Hello Astrid"
  - 'The page says "Signed in as: customer@medusa.test"'
invariants: { inherit: true }
tags: [account]
---

Benchmark spec (M3). The seeded customer is described in `bench/apps/medusa/README.md`.
