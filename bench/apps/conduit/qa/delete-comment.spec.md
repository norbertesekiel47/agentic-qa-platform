---
id: delete-comment
goal: A signed-in reader deletes their own comment on an article.
preconditions:
  start_url: /login
  account: { email: reader@conduit.test, password: { secret: TEST_PASSWORD } }
  reset: { http: "POST /test-api/reset?fixture=seed" }
  probes:
    comment_count: "GET /test-api/comments/count?article=testing-without-flakes"
steps:
  - Sign in
  - Open "Testing without flakes" from the global feed
  - Delete reader's comment "Deterministic data helped us most."
expect:
  - reader's comment "Deterministic data helped us most." is no longer shown under the article
  - The comment is deleted on the server, so the article now has exactly 0 comments
invariants: { inherit: true }
tags: [comments]
---

Benchmark spec (M3).
