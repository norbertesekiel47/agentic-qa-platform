// Benchmark test-only endpoint (ADR-0022). Ours, not upstream: see bench/apps/medusa/README.md.
// POST /test-api/reset?fixture=seed restores the pristine database in place: drop the
// live database, which closes every connection to it, and copy it again from the
// template beside it. Medusa's pool reconnects on its next query. Resets run one at a
// time. A request in flight during a reset may fail, so callers reset between
// attempts, never during one.
import { MedusaRequest, MedusaResponse } from "@medusajs/framework/http"
import { Client } from "@medusajs/framework/pg"
import { MedusaError } from "@medusajs/framework/utils"

let queue: Promise<void> = Promise.resolve()

async function restore(): Promise<void> {
  const url = new URL(process.env.DATABASE_URL!)
  const live = url.pathname.slice(1)
  // A database can't be dropped over a connection to itself.
  url.pathname = "/postgres"
  const client = new Client({ connectionString: url.toString() })
  await client.connect()
  try {
    // IF EXISTS: a reset that stopped after the drop can be repeated.
    await client.query(`DROP DATABASE IF EXISTS "${live}" WITH (FORCE)`)
    await client.query(`CREATE DATABASE "${live}" TEMPLATE "${live}_pristine"`)
  } finally {
    await client.end()
  }
}

export async function POST(req: MedusaRequest, res: MedusaResponse) {
  if (req.query.fixture !== "seed") {
    throw new MedusaError(MedusaError.Types.NOT_FOUND, "unknown fixture")
  }
  const run = queue.then(restore)
  queue = run.catch(() => undefined)
  await run
  res.sendStatus(204)
}
