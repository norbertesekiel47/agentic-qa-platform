---
id: page-through-articles
goal: A visitor who is not signed in turns to page 2 of the global feed and finds its two oldest articles.
preconditions:
  start_url: /
  reset: { http: "POST /test-api/reset?fixture=seed" }
steps:
  - Turn to page 2 of the global feed
expect:
  - Page 2 of the Global Feed is shown, at the address /?page=2
  - The feed lists the two oldest articles, "How to train your dragon 2" and, as a title that isn't followed by a 2, "How to train your dragon"
  - text: The page numbers "1" and "2" are visible and not covered by any other element
    visual: deterministic
invariants: { inherit: true }
tags: [articles, feed]
---

Benchmark spec (M3).
