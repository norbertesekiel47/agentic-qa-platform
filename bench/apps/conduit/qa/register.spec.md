---
id: register
goal: A visitor signs up for a new account and lands on the home page signed in.
preconditions:
  start_url: /
  account: { email: casey@conduit.test, password: { secret: TEST_PASSWORD } }
  reset: { http: "POST /test-api/reset?fixture=seed" }
steps:
  - Open "Sign up" from the header
  - Enter the username "casey" and the account's email and password
  - Create the account
expect:
  - The home page is shown after signing up
  - A "Your Feed" tab is shown
  - The header has a "casey" link
  - The header no longer has "Sign in" or "Sign up" links
invariants: { inherit: true }
tags: [auth]
---

Benchmark spec (M3). The seed holds no casey: `account` is the one this spec creates, with the seeded accounts' password.
