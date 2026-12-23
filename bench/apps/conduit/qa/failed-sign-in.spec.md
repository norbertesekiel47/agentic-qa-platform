---
id: failed-sign-in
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
    visual: deterministic
invariants: { inherit: true, disable: [console_errors] }
tags: [auth, errors]
---

Benchmark spec (M3).

- `console_errors` is off because the browser logs the refused sign-in's 401 as an error.
- The wrong password is written out because it opens no account.
- Why 3:1: it is the lowest contrast that ISO 9241-3 and ANSI/HFES 100-1988 recommend for ordinary text and normal vision, as the W3C's [Understanding SC 1.4.3](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html) says. WCAG AA asks 4.5:1 of text this size, since bold text counts as large only from 14 pt, about 18.7 px. The app's error text, 16 px bold, is just under 4.5:1.
