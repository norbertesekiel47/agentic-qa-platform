---
id: guest-checkout
goal: A guest buys a sweatshirt with a card that is accepted, and gets one order.
preconditions:
  start_url: /dk/products/sweatshirt
  reset: { http: "POST /test-api/reset?fixture=seed" }
  probes:
    guest_orders_count: "GET /test-api/orders/count?email=guest@medusa.test"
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
  - Choose the credit card
  - Type 4242 4242 4242 4242 as the card number
  - Continue to the review step
  - Place the order
expect:
  - The order's confirmation page is shown, at an address of the form /dk/order/<order ID>/confirmed
  - The page says "Your order was placed successfully."
  - Exactly one order exists for guest@medusa.test
invariants: { inherit: true }
tags: [checkout]
---

Benchmark spec (M3). The card number is a public test number for the app's fake card.
