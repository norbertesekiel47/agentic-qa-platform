---
id: delete-article
goal: A signed-in reader deletes their own article and lands on the home page, which no longer lists it.
preconditions:
  start_url: /login
  account: { email: reader@conduit.test, password: { secret: TEST_PASSWORD } }
  reset: { http: "POST /test-api/reset?fixture=seed" }
  probes:
    reader_article_count: "GET /test-api/articles/count?author=reader"
steps:
  - Sign in
  - Open "Notes on reading lists" from the global feed
  - Delete the article
expect:
  - The home page is shown after deleting the article
  - The home page no longer lists "Notes on reading lists"
  - The article is deleted on the server, so reader now has exactly 1 article
invariants: { inherit: true }
tags: [articles]
---

Benchmark spec (M3).
