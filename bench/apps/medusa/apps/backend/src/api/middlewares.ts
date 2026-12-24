import {
  configureStoreSearch,
  defineMiddlewares,
  MedusaNextFunction,
  MedusaRequest,
  MedusaResponse,
} from '@medusajs/framework/http'
import { benchFlag } from '../lib/bench-flags'

type CartUpdate = { quantity: number }
type OrderLimits = { check: (quantity: number) => Promise<void> }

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
  ],
})
