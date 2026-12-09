import { schemes } from "@/lib/schemes";

const LOCAL_API_HOSTS = new Set(["localhost", "127.0.0.1", "[::1]"]);

function isAllowedApiOrigin(url: URL): boolean {
  return (
    url.protocol === "https:" ||
    (url.protocol === "http:" && LOCAL_API_HOSTS.has(url.hostname))
  );
}

export function getBackendEndpoint(path: "/api/chat" | "/health/corpus"): URL {
  const configuredUrl = process.env.API_PROXY_URL;
  if (!configuredUrl) {
    throw new Error("API_PROXY_URL is not configured");
  }

  let baseUrl: URL;
  try {
    baseUrl = new URL(configuredUrl);
  } catch {
    throw new Error("API_PROXY_URL must be an absolute URL");
  }

  if (!isAllowedApiOrigin(baseUrl) || baseUrl.username || baseUrl.password) {
    throw new Error("API_PROXY_URL must use a secure, credential-free origin");
  }

  return new URL(path, baseUrl);
}

const SOURCE_ROOTS = [
  "hdfcfund.com",
  "amfiindia.com",
  "sebi.gov.in",
  "groww.in",
];
const GROWW_SCHEME_URLS = new Set<string>(
  schemes.map((scheme) => scheme.sourceUrl),
);

export function isAllowedSourceUrl(value: unknown): value is string {
  if (typeof value !== "string") {
    return false;
  }

  try {
    const url = new URL(value);
    if (
      url.protocol !== "https:" ||
      url.username ||
      url.password ||
      !SOURCE_ROOTS.some(
        (root) => url.hostname === root || url.hostname.endsWith(`.${root}`),
      )
    ) {
      return false;
    }

    if (url.hostname === "groww.in" || url.hostname.endsWith(".groww.in")) {
      return GROWW_SCHEME_URLS.has(value.replace(/\/$/, ""));
    }

    return true;
  } catch {
    return false;
  }
}
