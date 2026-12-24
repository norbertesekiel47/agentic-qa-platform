import { benchFlag } from "@lib/bench-flags"
import { HttpTypes } from "@medusajs/types"
import { clx } from "@modules/common/components/ui"
import React from "react"

type OptionSelectProps = {
  option: HttpTypes.StoreProductOption
  current: string | undefined
  updateOption: (title: string, value: string) => void
  title: string
  name: string
  disabled: boolean
  "data-testid"?: string
}

const OptionSelect: React.FC<OptionSelectProps> = ({
  option,
  current,
  updateOption,
  title,
  name,
  "data-testid": dataTestId,
  disabled,
}) => {
  const filteredOptions = (option.values ?? []).map((v) => v.value)
  // medusa-benign-003 (ADR-0022 flag): each color is a round swatch. Its name isn't shown, and
  // says what it names: Color Black.
  const asSwatches = benchFlag("o5x1") && title === "Color"

  return (
    <fieldset className="flex flex-col gap-y-3" disabled={disabled}>
      <legend className="text-sm mb-3">Select {title}</legend>
      <div
        className={
          asSwatches
            ? "flex flex-wrap gap-3"
            : "flex flex-wrap justify-between gap-2"
        }
        data-testid={dataTestId}
      >
        {filteredOptions.map((v) => {
          const id = `${name}-${v}`.replace(/[^A-Za-z0-9_-]/g, "-")
          return (
            <div key={v} className={asSwatches ? undefined : "flex-1"}>
              <input
                type="radio"
                id={id}
                name={name}
                value={v}
                checked={v === current}
                onChange={() => updateOption(option.id, v)}
                className="peer sr-only"
              />
              <label
                htmlFor={id}
                className={clx(
                  asSwatches
                    ? "block h-10 w-10 cursor-pointer rounded-circle border border-ui-border-base peer-focus-visible:ring-2 peer-focus-visible:ring-offset-1 peer-disabled:cursor-not-allowed"
                    : "flex items-center justify-center cursor-pointer border-ui-border-base bg-ui-bg-subtle border text-small-regular h-10 rounded-rounded p-2 peer-focus-visible:ring-2 peer-focus-visible:ring-offset-1 peer-disabled:cursor-not-allowed",
                  {
                    "border-ui-border-interactive": v === current,
                    "hover:shadow-elevation-card-rest transition-shadow ease-in-out duration-150":
                      v !== current,
                    "ring-2 ring-offset-2 ring-ui-border-interactive":
                      asSwatches && v === current,
                  }
                )}
                style={asSwatches ? { backgroundColor: v } : undefined}
                data-testid="option-button"
              >
                {asSwatches ? <span className="sr-only">Color {v}</span> : v}
              </label>
            </div>
          )
        })}
      </div>
    </fieldset>
  )
}

export default OptionSelect
