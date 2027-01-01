# aqa-platform-cli

The `aqa` command of [Agentic QA](https://github.com/norbertesekiel47/agentic-qa-platform). It explores a plain-English end-to-end test once in a real browser, compiles it into a script, and replays the script with no model calls. This is alpha software.

## Install

From Release 0.1 on, `aqa` installs from PyPI:

```bash
python3.14 -m venv .venv && . .venv/bin/activate
pip install aqa-platform-cli
playwright install --with-deps --only-shell chromium
```

You get the `aqa` command on macOS or Linux with Python 3.14 or later, and our direct dependencies at the versions we test.

You don't get:

- **The browser.** It is a separate download, the third command above.
- **A Linux host that lets Chromium's sandbox start.** `aqa` never runs a browser without it, and some hosts block it, Ubuntu 23.10 and later among them: see [ADR-0026](https://github.com/norbertesekiel47/agentic-qa-platform/blob/main/ADRs/0026-local-ci-browser-boundary.md).
- **Our indirect dependencies at the versions we test.** pip chooses those afresh at each install, so neither our lock file nor our ban on the `litellm` package applies to them. No release of ours requires `litellm` directly.

## Use

The commands are in [API.md §7](https://github.com/norbertesekiel47/agentic-qa-platform/blob/main/API.md#7-cli-aqa), and [the repository's README](https://github.com/norbertesekiel47/agentic-qa-platform#readme) says what works today.
