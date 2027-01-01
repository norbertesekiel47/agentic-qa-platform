---
id: retag-article
goal: A signed-in author edits their article's description, adds a tag to it, and finds the article in the new tag's feed.
preconditions:
  start_url: /login
  account: { email: anna@conduit.test, password: { secret: TEST_PASSWORD } }
  reset: { http: "POST /test-api/reset?fixture=seed" }
steps:
  - Sign in
  - Open "Flaky tests are bugs" from the global feed
  - Edit the article
  - Change its description to "Find the race before it finds you." and add the tag "reliability"
  - Save the article
  - Go to the home page
  - Open the "reliability" tag's feed from Popular Tags
expect:
  - The "reliability" tag's feed is the feed shown, at the address /tag/reliability
  - The feed lists "Flaky tests are bugs" with the description "Find the race before it finds you."
  - The article is listed with both its old tag "testing" and its new tag "reliability"
invariants: { inherit: true }
tags: [articles, editor, feed]
---

Benchmark spec (M3). It starts from a reset and adds exactly one tag: Popular Tags shows ten tags and the seed has eight, so without the reset the new tag could be left out.
