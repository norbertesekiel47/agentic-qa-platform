---
id: checkout-address
goal: A guest gives checkout a shipping address and a different billing address, and checkout keeps both.
preconditions:
  start_url: /dk/products/sweatshirt
  reset: { http: "POST /test-api/reset?fixture=seed" }
steps:
  - Add the sweatshirt to the cart
  - Open the cart
  - Go to checkout
  - Type Greta as the shipping first name
  - Type Guest as the shipping last name
  - Type Testvej 1 as the shipping address
  - Type 2100 as the shipping postal code
  - Type Copenhagen as the shipping city
  - Choose Denmark as the shipping country
  - Untick the box that says the billing address is the same
  - Type Bruno as the billing first name
  - Type Buyer as the billing last name
  - Type Musterweg 5 as the billing address
  - Type 10115 as the billing postal code
  - Type Berlin as the billing city
  - Choose Germany as the billing country
  - Type guest@medusa.test as the email
  - Continue to the delivery step
expect:
  - The address summary shows, with the column's label in front, "Shipping Address Greta Guest Testvej 1 2100, Copenhagen DK"
  - The address summary shows, with the column's label in front, "Billing Address Bruno Buyer Musterweg 5 10115, Berlin DE"
invariants: { inherit: true }
tags: [checkout]
---

Benchmark spec (M3). The two addresses differ in every line. The form doesn't require the billing city.
