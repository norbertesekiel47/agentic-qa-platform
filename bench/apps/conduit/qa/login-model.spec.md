---
id: login-model
goal: A returning reader signs in and sees the navigation for signed-in users.
preconditions:
  start_url: /login
  account: { email: reader@conduit.test, password: { secret: TEST_PASSWORD } }
  reset: { http: "POST /test-api/reset?fixture=seed" }
steps:
  - Sign in with the account's email and password
expect:
  - The home page is shown after signing in
  - A "Your Feed" tab is shown
  - The header has "New Article", "Settings" and "reader" links
  - The header no longer has "Sign in" or "Sign up" links
  - text: The header's "New Article", "Settings" and "reader" links are visible and not covered by any other element
    visual: model
invariants: { inherit: true }
tags: [auth, navigation]
---

Benchmark twin of `login`: the same spec, but expectation 4 is judged by a model (`visual: model`), so only `aqa replay --mode verified` runs it (DATA_MODEL.md §6).
