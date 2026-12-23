---
id: failed-sign-in-model
goal: A reader who has logged out signs in with a wrong password and is told why it failed.
preconditions:
  start_url: /login
  account: { email: reader@conduit.test, password: { secret: TEST_PASSWORD } }
  reset: { http: "POST /test-api/reset?fixture=seed" }
steps:
  - Sign in
  - Log out
  - Sign in again as reader@conduit.test, this time with the wrong password "open sesame"
expect:
  - The sign-in page is still shown
  - The page shows the message "credentials invalid"
  - The header has a "Sign up" link, so the visitor is still signed out
  - text: The "credentials invalid" message is readable, with a contrast ratio of at least 3:1 against what is behind it
    visual: model
invariants: { inherit: true, disable: [console_errors] }
tags: [auth, errors]
---

Benchmark twin of `failed-sign-in`: the same spec, but expectation 3 is judged by a model (`visual: model`), so only `aqa replay --mode verified` runs it (DATA_MODEL.md §6).
