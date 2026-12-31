import registry from "../public/providers.json";
import { registerProviders } from "./providerSupport";
export const providers = registerProviders(registry);
export function datasetCredit(path: string) {
  for (const provider of providers) {
    const service = provider.services.find((s) => s.dataset === path);
    if (service) return { provider, service };
  }
  throw Error("No disclosure registered for " + path);
}
