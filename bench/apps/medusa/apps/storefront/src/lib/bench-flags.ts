// Benchmark feature flags (ADR-0022). Ours, not upstream: see bench/apps/medusa/README.md.
// docker/bench-flags.sh checks BENCH_FLAGS before the server starts. The root layout writes the
// list into each page it renders as <script id="app-flags" type="application/json">, where the
// browser reads it. So a client component gets the same answer in its server render and in the
// browser. Both sides read when they are called: a value read at import could be the build's.

export function benchFlagList(): string[] {
  if (typeof window === "undefined") {
    const list = process.env.BENCH_FLAGS
    return list ? list.split(",") : []
  }
  return JSON.parse(document.getElementById("app-flags")?.textContent ?? "[]")
}

/** Whether a planted change is on. Cite the case ID in a comment at each call site. */
export function benchFlag(id: string): boolean {
  return benchFlagList().includes(id)
}
