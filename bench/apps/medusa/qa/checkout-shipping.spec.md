---
id: checkout-shipping
goal: A guest gives an address, chooses Express Shipping and reaches the payment step.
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
  - Type guest@medusa.test as the email
  - Continue to the delivery step
  - Choose Express Shipping
  - Continue to the payment step
expect:
  - The page's address is /dk/checkout?step=payment, the payment step's
  - The delivery step shows the chosen method as "Method Express Shipping"
invariants: { inherit: true }
tags: [checkout]
---

Benchmark spec (M3). Both shipping options cost €10.00.
