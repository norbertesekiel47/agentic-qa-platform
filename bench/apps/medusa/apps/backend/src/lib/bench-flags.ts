// Benchmark feature flags (ADR-0022). Ours, not upstream: see bench/apps/medusa/README.md.
// docker/bench-flags.sh checks BENCH_FLAGS before the server starts. The value is read once:
// switching cases recreates the container.
const active = new Set(process.env.BENCH_FLAGS?.split(","))

/** Whether a planted change is on. Cite the case ID in a comment at each call site. */
export function benchFlag(id: string): boolean {
  return active.has(id)
}
