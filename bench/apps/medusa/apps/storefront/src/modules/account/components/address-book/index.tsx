import React from "react"

import { benchFlag } from "@lib/bench-flags"
import AddAddress from "../address-card/add-address"
import EditAddress from "../address-card/edit-address-modal"
import { HttpTypes } from "@medusajs/types"

type AddressBookProps = {
  customer: HttpTypes.StoreCustomer
  region: HttpTypes.StoreRegion
}

const AddressBook: React.FC<AddressBookProps> = ({ customer, region }) => {
  const { addresses } = customer
  // medusa-benign-009 (ADR-0022 flag): the control that adds an address is above the addresses.
  const addAbove = benchFlag("8t1n")
  return (
    <div className="w-full">
      {addAbove && (
        <div className="mt-4">
          <AddAddress region={region} addresses={addresses} />
        </div>
      )}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 flex-1 mt-4">
        {!addAbove && <AddAddress region={region} addresses={addresses} />}
        {addresses.map((address) => {
          return (
            <EditAddress region={region} address={address} key={address.id} />
          )
        })}
      </div>
    </div>
  )
}

export default AddressBook
