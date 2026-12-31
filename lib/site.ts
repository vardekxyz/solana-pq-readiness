export const officialOrigin = "https://solpq.xyz";
const configured = new URL(process.env.NEXT_PUBLIC_SITE_URL || officialOrigin);
if (
  !["http:", "https:"].includes(configured.protocol) ||
  configured.username ||
  configured.password ||
  configured.pathname !== "/" ||
  configured.search ||
  configured.hash
) {
  throw new Error(
    "NEXT_PUBLIC_SITE_URL must be a public origin without a path, credentials or parameters",
  );
}
export const origin = configured.origin;
export const projectRepo = "vardekxyz/solana-pq-readiness";
export const originalProjectRepo = "0xNyk/solana-pq-readiness";
export const source = "https://github.com/" + projectRepo;
export function reportPath(repo: string) {
  return "/repositories/" + repo.toLowerCase() + "/";
}

export function guideLink(
  repo: string,
  section: "local-check" | "ci-check" | "agent-setup" | `check-${string}`,
  constellation = false,
) {
  const params = new URLSearchParams({ repo });
  if (constellation) params.set("index", "constellation");
  return `/developers/?${params}#${section}`;
}
