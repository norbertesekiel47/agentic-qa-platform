import {
  AuthenticatedMedusaRequest,
  configureStoreSearch,
  defineMiddlewares,
  MedusaNextFunction,
  MedusaRequest,
  MedusaResponse,
} from '@medusajs/framework/http'
import { ContainerRegistrationKeys, MedusaError } from '@medusajs/framework/utils'
import { benchFlag } from '../lib/bench-flags'

type SearchFilters = { category?: string[]; $and?: SearchFilters[] }
type SearchBody = { queries?: { filters?: SearchFilters }[] }
type CartUpdate = { quantity: number }
type OrderLimits = { check: (quantity: number) => Promise<void> }
type FraudScreen = { check: (cartId: string) => Promise<void> }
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
    {
      // medusa-bug-024 (ADR-0022 flag): a customer can have a limit of their own on saved
      // addresses, in their metadata. That is null until someone sets it, so every new address
      // ends in a TypeError and a 500.
      method: ['POST'],
      matcher: '/store/customers/me/addresses',
      middlewares: [
        async (req: MedusaRequest, _res: MedusaResponse, next: MedusaNextFunction) => {
          if (benchFlag('mc23')) {
            const { actor_id } = (req as AuthenticatedMedusaRequest).auth_context
            const query = req.scope.resolve(ContainerRegistrationKeys.QUERY)
            const { data } = await query.graph({
              entity: 'customer',
              fields: ['metadata', 'addresses.id'],
              filters: { id: actor_id },
            })
            const [{ metadata, addresses }] = data
            const { max_addresses } = metadata as { max_addresses: number }
            if (addresses.length >= max_addresses) {
              throw new MedusaError(MedusaError.Types.NOT_ALLOWED, 'Too many addresses')
            }
          }
          next()
        },
      ],
    },
    {
      // medusa-bug-028 (ADR-0022 flag): an order paid by card is sent with the card's last four
      // digits, for its receipt. The provider doesn't store them under that name, so this ends in
      // a TypeError and a 500. An order paid another way, or one that doesn't exist, has no card.
      method: ['GET'],
      matcher: '/store/orders/:id',
      middlewares: [
        async (req: MedusaRequest, res: MedusaResponse, next: MedusaNextFunction) => {
          if (benchFlag('7cqt')) {
            const query = req.scope.resolve(ContainerRegistrationKeys.QUERY)
            const { data } = await query.graph({
              entity: 'order',
              fields: [
                'payment_collections.payments.provider_id',
                'payment_collections.payments.data',
              ],
              filters: { id: req.params.id },
            })
            const payments = data.flatMap((order) =>
              (order.payment_collections ?? []).flatMap((collection) => collection?.payments ?? [])
            )
            const byCard = payments.find(
              (payment) => payment?.provider_id === 'pp_fake-card_fake-card'
            )
            if (byCard) {
              const { card_last4 } = byCard.data as { card_last4: string }
              res.locals.receiptCard = card_last4.padStart(8, '•')
            }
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
