# ADR-0021: Vendored benchmark apps (`bench/apps/`): a narrow gate carve-out

- Status: Accepted
- Date: 2026-09-28

## Context
ADR-0020 vendors third-party apps under `bench/apps/`, and M0 plants bugs in them on purpose. Our gates are written for our own code.

Measured against the untouched upstream Conduit code, they report:
- **`policy_guard.py`:** 6 findings. There are 4 tautological assertions, 1 `@ts-expect-error`-style suppression, and 1 test JWT in the frontend's `jwt.service.spec.ts`.
- **gitleaks:** 5 findings. There are 3 generic-key matches in the backend `Makefile`, plus the same test JWT flagged twice.

fallow would also judge the planted bugs, which include deliberately dead code. Vendoring as-is turns CI red, and the end-of-turn scan would send agents to "fix" upstream code.

## Options
1. **Exempt `bench/apps/` from every gate.** Simple, but it loses secret scanning where a real key could be pasted by accident.
2. **Allowlist each finding in every gate.** Precise, but it fights the benchmark: planted bugs *are* findings, and each one would need an entry.
3. **Split by purpose.** policy_guard and fallow police the quality of *our* code, so they skip `bench/apps/`. gitleaks guards against *leaks*, which matter in any code, so it keeps scanning `bench/apps/`. Each reviewed upstream finding gets one commit-free entry in `.gitleaksignore`.

## Decision
Option 3:
- `policy_guard.py` adds `bench/apps` to `EXEMPT_DIRS`. That covers per-edit checks, the end-of-turn scan and CI's `--scan`.
- `.fallowrc.json` sets `ignorePatterns: ["bench/apps/**"]`.
- gitleaks entries use the `file:rule:line` form, without the commit. They are added in the pull request that vendors the files, one entry per finding reviewed as a non-secret.
- Only `bench/apps/` is exempt. The benchmark harness, manifests and results under `bench/` are ours and fully policed.

## Evidence (gitleaks 8.30.1, fallow 3.30.0; 2026-09-28)
- **A commit-free `.gitleaksignore` entry suppresses exactly its finding in a `gitleaks git` history scan, and still does after every commit SHA is rewritten.** This matters because commit-scoped entries would break on each rebase merge.
- **A new, realistic GitHub token elsewhere in `bench/apps/` is still reported.** gitleaks deliberately skips low-entropy strings, so a fake such as a repeated `A1b2` is *not* reported.
- **fallow ignores `bench/apps/**`.** With the config, fallow no longer reports a planted unused export there, while a control unused export in `src/` is still reported.

## Consequences
- Secrets in vendored code are caught only by gitleaks (CI's `secrets` job, and local runs). policy_guard no longer looks there.
- **An upstream update that moves a reviewed finding changes its line number, so CI fails until someone re-reviews it.** That is intended.
- policy_guard's per-edit shell check matches content, not paths. So writing suppression markers into `bench/apps/` through a shell heredoc is still refused; use the Edit/Write tools there.
- ADR-0018's "`bench/**`" becomes `bench/apps/**` (amended).

## Amendment (2026-12-22): the carve-out covers `bench/apps/medusa/` (#379)

ADR-0020's second app is now under `bench/apps/`, so this decision covers it as written, with no change to a gate or to `.gitleaksignore`. What the gates say about it:

- **`policy_guard.py --scan`** on a copy of the import outside `bench/apps/` (the 37 files from `medusajs/dtc-starter` @ `91f831e`) reports no finding, and none with our additions. With a planted `@ts-ignore` in the same copy it reports that line and exits 1. So the carve-out hides no policy_guard finding here today. It is for the bugs that #384 to #388 plant.
- **fallow 3.30.0** does have findings, which `.fallowrc.json`'s `bench/apps/**` pattern hides. On a standalone copy of `bench/apps/medusa` at eda50875, with no packages installed, `fallow dead-code` reports 50 issues: 19 unused files, 16 unused dependencies, 8 unused exports, 4 unlisted dependencies and 3 unused overrides. `fallow health` reports 4 functions above its complexity thresholds, all in upstream's files, and `fallow dupes` reports no clone. Not every issue is real: Medusa loads some files by path, so fallow counts `medusa-config.ts` as unused.
- **gitleaks 8.30.1** reports no finding in the import, the committed dump or the rest of the branch's commits, so Medusa adds no `.gitleaksignore` entry.
- **gitleaks skips `pnpm-lock.yaml`:** its default configuration ignores that file name, and it scans 0 bytes of it. Scanned under another name, the same 689 KB also give no finding. Someone who updates the lockfile has to look for a leaked token, such as one in a registry URL, by hand.

## Amendment (2026-12-23): Medusa's storefront brings findings the carve-out hides (#417)

`bench/apps/medusa/apps/storefront/` is under this decision as written, with no change to a gate or to `.gitleaksignore`. The 2026-12-22 amendment says that the carve-out hides no policy_guard finding. With the storefront it hides six, all in upstream's own lines:

- **`policy_guard.py --scan`** on a copy of the import outside `bench/apps/` (the 281 files of `apps/storefront/` from `medusajs/dtc-starter` @ `91f831e`) exits 1 and reports four `eslint-disable` comments and two `@ts-ignore`:
  - `eslint-disable`: `add-address.tsx:38` and `edit-address-modal.tsx:47` in `account/components/address-card/`, `checkout/components/payment-button/adyen-payment-button.tsx:141`, and `layout/components/cart-dropdown/index.tsx:101`, all under `src/modules/`.
  - `@ts-ignore`: `src/modules/layout/components/language-select/index.tsx`, lines 135 and 169.
- **With our changes** the same scan reports the same six. One moves down a line, because `language-select/index.tsx` gains a `cdnUrl`. We add none.
- **They stay.** They are how upstream ships the app, and removing them would change six more lines of third-party code for no gain. That is what this carve-out is for.
- **gitleaks 8.30.1** reports no finding in the import, in the flags, or in the publishable key as a build argument, so `.gitleaksignore` doesn't change.
