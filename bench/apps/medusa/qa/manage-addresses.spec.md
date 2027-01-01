---
id: manage-addresses
goal: A customer corrects the city of a saved address and saves a second address.
preconditions:
  start_url: /dk/account
  account: { email: customer@medusa.test, password: { secret: MEDUSA_CUSTOMER_PASSWORD } }
  reset: { http: "POST /test-api/reset?fixture=seed" }
steps:
  - Type the account's email
  - Type the account's password
  - Submit the sign-in form
  - Open the account's addresses
  - Open the saved address for editing
  - Change the city to Aarhus
  - Save the address
  - Open the form for another address
  - Type Maja as the first name
  - Type Lindgren as the last name
  - Type Storgatan 5 as the address
  - Type 11455 as the postal code
  - Type Stockholm as the city
  - Choose Sweden as the country
  - Save the address, with no phone number
expect:
  - The address book shows the saved address with its new city, "Astrid Holm Testvej 12 2100, Aarhus DK"
  - The address book's text matches the pattern \A(?![\s\S]*Copenhagen), so no address in it is in Copenhagen any more
  - The address book shows the second address, "Maja Lindgren Storgatan 5 11455, Stockholm SE"
invariants: { inherit: true }
tags: [account]
---

Benchmark spec (M3). The seeded customer and address are described in `bench/apps/medusa/README.md`.
