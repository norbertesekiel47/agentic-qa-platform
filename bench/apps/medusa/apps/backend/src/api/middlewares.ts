import {
  configureStoreSearch,
  defineMiddlewares,
  MedusaNextFunction,
  MedusaRequest,
  MedusaResponse,
} from '@medusajs/framework/http'
import { benchFlag } from '../lib/bench-flags'

type SearchFilters = { category?: string[]; $and?: SearchFilters[] }
type SearchBody = { queries?: { filters?: SearchFilters }[] }
type FraudScreen = { check: (cartId: string) => Promise<void> }

// The product index declares filterable `status` and `sales_channel_ids`, so
// the route narrows it to published products in the key's sales channels.
export default defineMiddlewares({
  routes: [
    {
      method: ['POST'],
      matcher: '/store/search',
      middlewares: [
        configureStoreSearch({
          allowed_indexes: {
            product: true,
          },
        }),
      ],
    },
    {
      // medusa-bug-002 (ADR-0022 flag): a category filter's names are trimmed before the search,
      // and read as a plain list. The store sends them under an operator, as { $eq: 'Shirts' },
      // so every search by category ends in a TypeError and a 500.
      method: ['POST'],
      matcher: '/store/search',
      middlewares: [
        (req: MedusaRequest, _res: MedusaResponse, next: MedusaNextFunction) => {
          const queries = benchFlag('omry')
            ? (req.body as SearchBody).queries ?? []
            : []
          for (const { filters } of queries) {
            // Beside another filter, the category's is inside $and.
            for (const filter of [filters, ...(filters?.$and ?? [])]) {
              if (filter?.category) {
                filter.category = filter.category.map((name) => name.trim())
              }
            }
          }
          next()
        },
      ],
    },
    {
      // medusa-bug-018 (ADR-0022 flag): a cart is screened for fraud before it becomes an order.
      // Nothing registers the service that does it, so every order answers 500, before the card
      // is tried.
      method: ['POST'],
      matcher: '/store/carts/:id/complete',
      middlewares: [
        async (
          req: MedusaRequest,
          _res: MedusaResponse,
          next: MedusaNextFunction
        ) => {
          if (benchFlag('i66m')) {
            const fraud = req.scope.resolve<FraudScreen>('fraudScreen')
            await fraud.check(req.params.id)
          }
          next()
        },
      ],
    },
  ],
})
