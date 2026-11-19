interface Env {
  UPSTREAM: string;
}

const SEARCH_PATHS = new Set(["/search/artist", "/search/album"]);
const MAX_AGE = 60 * 60;

export default {
  async fetch(request: Request, env: Env, context: ExecutionContext): Promise<Response> {
    const url = new URL(request.url);
    if (request.method !== "GET" || !SEARCH_PATHS.has(url.pathname)) {
      return new Response("Not found", { status: 404 });
    }
    url.searchParams.sort();
    const key = new Request(url.toString());
    const cache = caches.default;
    const cached = await cache.match(key);
    if (cached) return cached;
    const upstream = await fetch(`${env.UPSTREAM}${url.pathname}${url.search}`, {
      headers: {
        "User-Agent": request.headers.get("User-Agent") ?? "aurral-data-search",
        Accept: "application/json",
      },
    });
    const response = new Response(upstream.body, upstream);
    if (!upstream.ok) {
      response.headers.set("Cache-Control", "no-store");
      return response;
    }
    response.headers.set("Cache-Control", `public, max-age=${MAX_AGE}`);
    context.waitUntil(cache.put(key, response.clone()));
    return response;
  },
};
