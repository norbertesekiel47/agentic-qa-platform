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
type CartUpdate = { quantity: number }
type OrderLimits = { check: (quantity: number) => Promise<void> }
type CategoryRanking = { productIds: (category: unknown) => Promise<string[]> }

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
      // medusa-bug-009 (ADR-0022 flag): an item's new quantity is held against the store's limit
      // for one order. Nothing registers the service that knows it, so every change answers 500.
      method: ['POST'],
      matcher: '/store/carts/:id/line-items/:line_id',
      middlewares: [
        async (
          req: MedusaRequest,
          _res: MedusaResponse,
          next: MedusaNextFunction
        ) => {
          if (benchFlag('1zvt')) {
            const limits = req.scope.resolve<OrderLimits>('orderLimits')
            await limits.check((req.body as CartUpdate).quantity)
          }
          next()
        },
      ],
    },
    {
      // medusa-bug-029 (ADR-0022 flag): a category in its default order is to start with the
      // products that the shop ranked by hand. Nothing registers the service that knows them, so
      // every list of a category's products in that order answers 500.
      method: ['GET'],
      matcher: '/store/products',
      middlewares: [
        async (
          req: MedusaRequest,
          res: MedusaResponse,
          next: MedusaNextFunction
        ) => {
          const { category_id, order } = req.query
          if (benchFlag('v1jn') && category_id && order === 'created_at') {
            const ranking = req.scope.resolve<CategoryRanking>('categoryRanking')
            res.locals.rankedIds = await ranking.productIds(category_id)
          }
          next()
        },
      ],
    },
  ],
})
