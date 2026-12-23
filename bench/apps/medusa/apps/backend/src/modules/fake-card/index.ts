// Benchmark fake card provider (ADR-0020). Ours, not upstream: see bench/apps/medusa/README.md.
import { ModuleProvider, Modules } from "@medusajs/framework/utils"
import FakeCardProviderService from "./service"

export default ModuleProvider(Modules.PAYMENT, {
  services: [FakeCardProviderService],
})
