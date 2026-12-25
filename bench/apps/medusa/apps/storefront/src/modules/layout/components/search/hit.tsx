"use client"

import Image from "next/image"
import type { Hit as HitType } from "instantsearch.js"

import { benchFlag } from "@lib/bench-flags"
import LocalizedClientLink from "@modules/common/components/localized-client-link"
import PlaceholderImage from "@modules/common/icons/placeholder-image"
import { Text } from "@modules/common/components/ui"

export type ProductHit = HitType<{
  title: string | null
  handle: string | null
  thumbnail: string | null
}>

type SearchHitProps = {
  hit: ProductHit
  onNavigate?: () => void
}

const SearchHit = ({ hit, onNavigate }: SearchHitProps) => {
  if (!hit.handle) {
    return null
  }

  // medusa-bug-033 (ADR-0022 flag): the photo is twice as wide in a row that kept its width, so it
  // lies over the start of the name.
  const photoWidth = benchFlag("n5wo") ? "w-28 -mr-14" : "w-14"

  return (
    <li>
      <LocalizedClientLink
        href={`/products/${hit.handle}`}
        onClick={onNavigate}
        className="flex items-center gap-x-4 px-4 py-3 hover:bg-ui-bg-base-hover"
        data-testid="search-hit-link"
      >
        <div
          className={`relative h-16 ${photoWidth} shrink-0 overflow-hidden rounded-rounded bg-ui-bg-subtle`}
        >
          {hit.thumbnail ? (
            <Image
              src={hit.thumbnail}
              alt=""
              fill
              sizes="56px"
              className="object-cover object-center"
              draggable={false}
            />
          ) : (
            <div className="flex h-full w-full items-center justify-center text-ui-fg-muted">
              <PlaceholderImage size={20} />
            </div>
          )}
        </div>
        <Text className="txt-medium text-ui-fg-base line-clamp-2">
          {hit.title}
        </Text>
      </LocalizedClientLink>
    </li>
  )
}

export default SearchHit
