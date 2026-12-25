import { benchFlag } from "@lib/bench-flags"
import { convertToLocale } from "@lib/util/money"
import { Text, clx } from "@modules/common/components/ui"
import { VariantPrice } from "types/global"

export default async function PreviewPrice({ price }: { price: VariantPrice }) {
  if (!price) {
    return null
  }

  // medusa-bug-035 (ADR-0022 flag): the amount is turned into tenths, an old price list's
  // unit, and written as whole euros: €100.00 for €10.00.
  const amount = benchFlag("97nv")
    ? convertToLocale({
        amount: price.calculated_price_number * 10,
        currency_code: price.currency_code,
      })
    : price.calculated_price

  return (
    <>
      {price.price_type === "sale" && (
        <Text
          className="line-through text-ui-fg-muted"
          data-testid="original-price"
        >
          {price.original_price}
        </Text>
      )}
      <Text
        className={clx("text-ui-fg-muted", {
          "text-ui-fg-interactive": price.price_type === "sale",
        })}
        data-testid="price"
      >
        {amount}
      </Text>
    </>
  )
}
