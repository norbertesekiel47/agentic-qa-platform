---
id: declined-card
goal: A guest pays with a card that is declined, is told so, and stays on the review step with no order made.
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
  - Type 4000 0000 0000 0002 as the card number
  - Continue to the review step
  - Place the order
expect:
  - The page says "Your payment was declined. Please try again or use a different payment method."
  - The review step is still open, at the address /dk/checkout?step=review
  - No order exists for guest@medusa.test
  - text: The button that places the order is readable, with a contrast ratio of at least 4.5:1
    visual: deterministic
invariants: { inherit: true }
tags: [checkout]
---

Benchmark spec (M3). The card number is a public test number that the app's fake card declines.
