// Benchmark probe (ADR-0022). Ours, not upstream: see bench/apps/medusa/README.md.
// GET /test-api/orders/count?email=<address> → {"count": n}, the orders placed with that
// email. Read-only.
import { MedusaRequest, MedusaResponse } from "@medusajs/framework/http"
import { ContainerRegistrationKeys, MedusaError } from "@medusajs/framework/utils"

export async function GET(req: MedusaRequest, res: MedusaResponse) {
  const { email } = req.query
  // The query parser makes an object of `email[$ne]=x`, and the filter below would obey it.
  if (typeof email !== "string" || email === "") {
    throw new MedusaError(
      MedusaError.Types.INVALID_DATA,
      "email must be one non-empty string"
    )
  }
  const { metadata } = await req.scope
    .resolve(ContainerRegistrationKeys.QUERY)
    .graph({
      entity: "order",
      fields: ["id"],
      filters: { email },
      // The answer has `metadata` only with a page to read. Its count covers every match.
      pagination: { take: 1, skip: 0 },
    })
  res.json({ count: metadata!.count })
}
