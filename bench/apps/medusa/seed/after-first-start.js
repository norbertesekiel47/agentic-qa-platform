// Benchmark additions made on the running backend: the fake card on the region, the
// promotion code, and the customer with one address and one past order. Ours, not
// upstream: see README.md, "Seeded data". make-fixture.sh runs it with `medusa exec`
// inside the backend's container.
const { randomUUID } = require("node:crypto")
const { ContainerRegistrationKeys } = require("@medusajs/framework/utils")
const {
  createPromotionsWorkflow,
  updateRegionsWorkflow,
} = require("@medusajs/medusa/core-flows")

const EMAIL = "customer@medusa.test"
const ADDRESS = {
  first_name: "Astrid",
  last_name: "Holm",
  address_1: "Testvej 12",
  postal_code: "2100",
  city: "Copenhagen",
  country_code: "dk",
}

async function call(method, path, body, token) {
  const response = await fetch(`http://127.0.0.1:9000${path}`, {
    method,
    headers: {
      "content-type": "application/json",
      "x-publishable-api-key": "pk_medusa-bench-public-fixture",
      ...(token && { authorization: `Bearer ${token}` }),
    },
    body: body && JSON.stringify(body),
  })
  if (!response.ok) {
    throw new Error(`${method} ${path}: ${response.status} ${await response.text()}`)
  }
  return response.json()
}

async function createCustomer() {
  // The dump drops this password's hash, and the Postgres image sets the real one.
  const credentials = { email: EMAIL, password: randomUUID() }
  const registered = await call("POST", "/auth/customer/emailpass/register", credentials)
  const { first_name, last_name } = ADDRESS
  await call("POST", "/store/customers", { email: EMAIL, first_name, last_name }, registered.token)
  const { token } = await call("POST", "/auth/customer/emailpass", credentials)
  await call("POST", "/store/customers/me/addresses", ADDRESS, token)
  return token
}

async function placeOrder(region, token) {
  const { products } = await call("GET", "/store/products?handle=sweatshirt&fields=*variants")
  const variant = products[0].variants.find(({ title }) => title === "M")
  const { cart } = await call(
    "POST",
    "/store/carts",
    {
      region_id: region.id,
      email: EMAIL,
      shipping_address: ADDRESS,
      billing_address: ADDRESS,
      items: [{ variant_id: variant.id, quantity: 2 }],
    },
    token
  )
  const { shipping_options } = await call("GET", `/store/shipping-options?cart_id=${cart.id}`)
  const standard = shipping_options.find(({ name }) => name === "Standard Shipping")
  await call("POST", `/store/carts/${cart.id}/shipping-methods`, { option_id: standard.id }, token)
  const { payment_collection } = await call(
    "POST",
    "/store/payment-collections",
    { cart_id: cart.id },
    token
  )
  await call(
    "POST",
    `/store/payment-collections/${payment_collection.id}/payment-sessions`,
    { provider_id: "pp_fake-card_fake-card", data: { card_number: "4242 4242 4242 4242" } },
    token
  )
  const completed = await call("POST", `/store/carts/${cart.id}/complete`, {}, token)
  if (completed.type !== "order") {
    throw new Error(`no order: ${JSON.stringify(completed)}`)
  }
  return completed.order
}

exports.default = async function afterFirstStart({ container }) {
  const query = container.resolve(ContainerRegistrationKeys.QUERY)
  const { data: regions } = await query.graph({ entity: "region", fields: ["id"] })
  const [region] = regions
  await updateRegionsWorkflow(container).run({
    input: {
      selector: { id: region.id },
      update: { payment_providers: ["pp_system_default", "pp_fake-card_fake-card"] },
    },
  })
  await createPromotionsWorkflow(container).run({
    input: {
      promotionsData: [
        {
          code: "BENCH20",
          type: "standard",
          status: "active",
          is_automatic: false,
          application_method: {
            type: "percentage",
            value: 20,
            target_type: "items",
            allocation: "across",
          },
        },
      ],
    },
  })
  const order = await placeOrder(region, await createCustomer())
  console.log(`order ${order.display_id}: ${order.total} ${order.currency_code}`)
}
