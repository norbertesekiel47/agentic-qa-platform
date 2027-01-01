---
id: follow-author
goal: A signed-in reader follows an article's author and finds the author's articles in Your Feed.
preconditions:
  start_url: /login
  account: { email: reader@conduit.test, password: { secret: TEST_PASSWORD } }
  reset: { http: "POST /test-api/reset?fixture=seed" }
steps:
  - Sign in
  - Open "Writing accessible forms" from the global feed
  - Follow the article's author with the button in the article's header
  - Go to the home page
  - Open "Your Feed"
expect:
  - Your Feed is the feed shown, at the address /?feed=following
  - Your Feed lists anna's articles "Flaky tests are bugs" and "Welcome to Conduit"
invariants: { inherit: true }
tags: [profile, feed]
---

Benchmark spec (M3).
