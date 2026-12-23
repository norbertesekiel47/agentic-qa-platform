---
id: update-settings-model
goal: A signed-in reader changes their username and bio in Settings and lands on their updated profile.
preconditions:
  start_url: /login
  account: { email: reader@conduit.test, password: { secret: TEST_PASSWORD } }
  reset: { http: "POST /test-api/reset?fixture=seed" }
steps:
  - Sign in
  - Open "Settings" from the header
  - Change the username to "bookworm" and the bio to "Reads a lot, writes a little."
  - Save the settings
expect:
  - bookworm's profile page is shown
  - The profile shows the username "bookworm"
  - The profile shows the bio "Reads a lot, writes a little."
  - The header has a "bookworm" link
  - text: The user's picture at the top of the profile page is round and centered
    visual: model
invariants: { inherit: true }
tags: [settings, profile]
---

Benchmark twin of `update-settings`: the same spec, but expectation 4 is judged by a model (`visual: model`), so only `aqa replay --mode verified` runs it (DATA_MODEL.md §6).
