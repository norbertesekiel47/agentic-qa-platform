import { benchFlag } from "@lib/bench-flags"
import { PRODUCT_INDEX_NAME, priceAttribute } from "@lib/search-client"

export const OPTION_VALUES_ATTRIBUTE = "option_values"
export const CATEGORY_ATTRIBUTE = "category"
// The index calls the product's tags "labels".
export const LABELS_ATTRIBUTE = "labels"

export const getSortOptions = (currencyCode: string) => {
  const minPrice = priceAttribute("min_price", currencyCode)
  // medusa-bug-003 (ADR-0022 flag): the two title sorts have each other's direction.
  const [fromA, fromZ] = benchFlag("z8bz") ? ["desc", "asc"] : ["asc", "desc"]

  return [
    { value: PRODUCT_INDEX_NAME, label: "Relevance" },
    {
      value: `${PRODUCT_INDEX_NAME}/sort/created_at:desc`,
      label: "Latest Arrivals",
    },
    {
      value: `${PRODUCT_INDEX_NAME}/sort/${minPrice}:asc`,
      label: "Price: Low -> High",
    },
    {
      value: `${PRODUCT_INDEX_NAME}/sort/${minPrice}:desc`,
      label: "Price: High -> Low",
    },
    {
      value: `${PRODUCT_INDEX_NAME}/sort/title:${fromA}`,
      label: "Title: A -> Z",
    },
    {
      value: `${PRODUCT_INDEX_NAME}/sort/title:${fromZ}`,
      label: "Title: Z -> A",
    },
  ]
}
