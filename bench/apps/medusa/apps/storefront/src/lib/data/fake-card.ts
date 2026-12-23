"use server"

import { sdk } from "@lib/config"
import { isFakeCard } from "@lib/constants"
import { HttpTypes } from "@medusajs/types"
import { unstable_rethrow } from "next/navigation"
import { placeOrder } from "./cart"
import { getAuthHeaders, getCartId } from "./cookies"

const DECLINED_ERROR =
  "Your payment was declined. Please try again or use a different payment method."

const isDeclined = async (cartId: string) => {
  const { cart } = await sdk.client.fetch<HttpTypes.StoreCartResponse>(
    `/store/carts/${cartId}`,
    {
      method: "GET",
      headers: { ...(await getAuthHeaders()) },
      cache: "no-store",
    }
  )

  const session = cart.payment_collection?.payment_sessions?.find((s) =>
    isFakeCard(s.provider_id)
  )

  return session?.status === "error"
}

/**
 * Places the order, which redirects to its confirmation. A declined card is returned as an
 * error to show, because a server action that throws answers HTTP 500. Any other failure
 * throws, as placeOrder does.
 */
export async function submitFakeCardPayment(): Promise<
  { error: string } | undefined
> {
  const cartId = await getCartId()

  try {
    await placeOrder(cartId)
  } catch (error) {
    unstable_rethrow(error)

    // The cached cart isn't refreshed: with the session shown as failed, the payment step
    // would hide the button that lets the shopper correct the card.
    if (cartId && (await isDeclined(cartId))) {
      return { error: DECLINED_ERROR }
    }

    throw error
  }
}
