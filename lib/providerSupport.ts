export type Agreement = {
  id: string;
  startedOn?: string;
  endsAt?: string;
  ended?: boolean;
};
export function supportPhase(
  agreement: Agreement | undefined,
  now: number | null,
) {
  if (
    agreement?.startedOn &&
    now !== null &&
    now < Date.parse(agreement.startedOn)
  )
    return "pending";
  if (agreement?.ended) return "ended";
  if (!agreement?.endsAt) return agreement?.startedOn ? "open" : "undated";
  if (now === null) return "dated";
  return now >= Date.parse(agreement.endsAt) ? "ended" : "current";
}
export function featuredCredit(
  service: { archived?: boolean; term?: Agreement },
  now: number | null,
) {
  const phase = supportPhase(service.term, now);
  return !service.archived && (phase === "current" || phase === "open");
}
// Everything in the registry ships as a public download, including unused fields.
function publicFields(value: object, allowed: string[]) {
  if (Object.keys(value).some((key) => !allowed.includes(key)))
    throw Error("Unexpected field in public provider registry");
}

function agreementIndex(agreements: Agreement[]) {
  const index = new Map<string, Agreement>();
  for (const term of agreements) {
    publicFields(term, ["id", "startedOn", "endsAt", "ended"]);
    if (
      !term.id ||
      index.has(term.id) ||
      (term.ended !== undefined && typeof term.ended !== "boolean")
    )
      throw Error("Invalid or duplicate agreement");
    if (term.startedOn !== undefined) {
      const start = Date.parse(term.startedOn);
      if (
        !Number.isFinite(start) ||
        new Date(start).toISOString().slice(0, 10) !== term.startedOn
      )
        throw Error("Invalid agreement start date for " + term.id);
    }
    if (term.endsAt !== undefined) {
      const time = Date.parse(term.endsAt);
      if (
        term.ended ||
        (term.startedOn !== undefined && time <= Date.parse(term.startedOn)) ||
        !Number.isFinite(time) ||
        new Date(time).toISOString().replace(".000Z", "Z") !== term.endsAt ||
        !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/.test(term.endsAt)
      )
        throw Error("Use a UTC end time or an undated end for " + term.id);
    }
    index.set(term.id, term);
  }
  return index;
}
type Service = {
  id: string;
  name: string;
  coverage: string;
  dataset: string;
  source: string;
  href: string;
  credit?: string;
  creditUrl?: string;
  support: string;
  archived?: boolean;
  agreement?: string;
};
type Provider = {
  id: string;
  name: string;
  url: string;
  logo: string;
  services: Service[];
  agreements?: Agreement[];
};

export function describeSupport(name: string, kind: string) {
  switch (kind) {
    case "complimentary":
      return {
        label: "Infrastructure support",
        heading: "Infrastructure supported by " + name,
        short: "Complimentary infrastructure access",
        statement:
          name +
          " provided complimentary infrastructure access for this research.",
      };
    case "self-funded":
      return {
        label: "Independently funded",
        heading: "Independently funded by SolPQ",
        short: "Access paid for by SolPQ",
        statement: "SolPQ paid for access to " + name + " infrastructure.",
      };
    case "sponsored":
      return {
        label: "Research sponsor",
        heading: "Research sponsored by " + name,
        short: "Research sponsored by " + name,
        statement: name + " provided funding for this research.",
      };
    case "community":
      return {
        label: "Community contributor",
        heading: "Community contribution from " + name,
        short: "Community contribution",
        statement:
          name + " contributed data or infrastructure to this research.",
      };
    default:
      throw Error("Unknown support category for " + name);
  }
}

export function registerProviders(registry: { providers: Provider[] }) {
  publicFields(registry, ["providers"]);
  const datasets = new Set<string>(),
    ids = new Set<string>();
  return registry.providers.map((provider) => {
    publicFields(provider, [
      "id",
      "name",
      "url",
      "logo",
      "services",
      "agreements",
    ]);
    if (
      !provider.id ||
      ids.has(provider.id) ||
      !provider.name.trim() ||
      !provider.services.length
    )
      throw Error("Invalid or duplicate provider " + provider.id);
    ids.add(provider.id);
    const services = new Set<string>();
    const agreements = agreementIndex(provider.agreements ?? []);
    return {
      ...provider,
      services: provider.services.map((service) => {
        publicFields(service, [
          "id",
          "name",
          "coverage",
          "dataset",
          "source",
          "href",
          "credit",
          "creditUrl",
          "support",
          "archived",
          "agreement",
        ]);
        if (
          !service.id ||
          services.has(service.id) ||
          !/^\/[a-z0-9_-]+\.json$/.test(service.dataset) ||
          datasets.has(service.dataset)
        )
          throw Error(
            "Invalid or duplicate provider dataset " + service.dataset,
          );
        datasets.add(service.dataset);
        services.add(service.id);
        const term =
          service.agreement === undefined
            ? undefined
            : agreements.get(service.agreement);
        if (service.agreement !== undefined && !term)
          throw Error("Unknown agreement for " + service.dataset);
        const description = describeSupport(provider.name, service.support);
        const disclosure =
          description.statement +
          " SolPQ independently developed the methodology, ran the benchmarks and analyzed the results.";
        const attribution =
          (service.credit || service.source) + ". " + disclosure;
        return {
          ...service,
          term,
          ...description,
          metadata: {
            attribution,
            support: {
              providerId: provider.id,
              serviceId: service.id,
              category: service.support,
              label: description.label,
              statement: description.statement,
              disclosure,
            },
          },
        };
      }),
    };
  });
}

/** One logo per provider, even when several studies share its agreement. */
export function researchSupporters(
  providers: ReturnType<typeof registerProviders>,
  now: number | null,
) {
  return providers.flatMap(({ id, name, url, logo, services }) => {
    const labels = new Set(
      services
        .filter(
          (service) =>
            service.support !== "self-funded" && featuredCredit(service, now),
        )
        .map((service) => service.short),
    );
    return labels.size ? [{ id, name, url, logo, labels: [...labels] }] : [];
  });
}
