interface RateLimit {
  limit(options: { key: string }): Promise<{ success: boolean }>;
}

interface Env {
  ARTISTS_DB: D1Database;
  ALBUMS_DB: D1Database;
  TRACKS_DB: D1Database;
  SEARCH_RATE_LIMITER?: RateLimit;
}

type ArtistRow = {
  id: string;
  name: string;
  name_key: string;
  sort_name: string;
  type: string | null;
  disambiguation: string;
  genres: string;
  aliases: string;
  image: string | null;
  listeners: number;
};

type AlbumRow = {
  id: string;
  title: string;
  title_key: string;
  artist_id: string | null;
  artist_name: string;
  type: string;
  secondary_types: string;
  release_date: string | null;
  cover: string | null;
  listeners: number;
};

type TrackRow = {
  id: string;
  title: string;
  title_key: string;
  artist_id: string | null;
  artist_name: string;
  album_id: string | null;
  album_title: string;
  cover: string | null;
  duration_ms: number | null;
  listeners: number;
};

type IdRow = {
  key: string;
  recording: string;
  album: string;
  artist: string;
};

type SearchArtist = {
  id: string;
  name: string;
  sortName: string;
  type: string | null;
  disambiguation: string;
  genres: string[];
  aliases: string[];
  image: string | null;
  listeners: number;
};

type SearchAlbum = {
  id: string;
  title: string;
  artistId: string | null;
  artistName: string;
  type: string;
  secondaryTypes: string[];
  releaseDate: string | null;
  cover: string | null;
  listeners: number;
};

type SearchTrack = {
  recordingId: string;
  title: string;
  artistId: string | null;
  artistName: string;
  albumId: string | null;
  albumTitle: string;
  cover: string | null;
  durationMs: number | null;
  listeners: number;
};

const MAX_AGE = 60 * 60;
const DEFAULT_LIMIT = 24;
const MAX_LIMIT = 50;
const FTS_WINDOW = 120;
const EXACT_WINDOW = 25;
const MAX_TOKENS = 8;
const MAX_ID_KEYS = 100;
const ID_KEY = /^(?:isrc:[A-Z0-9]{12}|deezer-(?:album|artist):\d{1,20})$/;

function stripDiacritics(text: string): string {
  return text.toLowerCase().normalize("NFKD").replace(/\p{Mn}+/gu, "");
}

function foldKey(text: string): string {
  const raw = text.trim();
  if (!raw) return "";
  const folded = stripDiacritics(raw)
    .replace(/&/g, " and ")
    .replace(/[^\p{L}\p{N}]+/gu, "");
  return folded || raw.toLowerCase();
}

function withoutLeadingThe(key: string): string {
  return key.startsWith("the") && key.length > 3 ? key.slice(3) : key;
}

function extractTokens(text: string): string[] {
  const normalized = stripDiacritics(text);
  const matches = normalized.match(/[\p{L}\p{N}]+/gu) ?? [];
  return matches.slice(0, MAX_TOKENS);
}

function buildFtsMatch(text: string, column?: string): string | null {
  const tokens = extractTokens(text);
  const parts: string[] = [];
  if (tokens.length > 0) {
    const terms = tokens.map((token, index) => {
      const escaped = token.replace(/"/g, '""');
      const prefix = index === tokens.length - 1 && token.length >= 2 ? "*" : "";
      return `"${escaped}"${prefix}`;
    });
    const clause = terms.join(" ");
    parts.push(column ? `${column} : (${clause})` : `(${clause})`);
  }
  const key = foldKey(text);
  if (key && tokens.length > 1 && text.trim().split(/\s+/).length === 1) {
    const escaped = key.replace(/"/g, '""');
    const foldedTerm = `folded : "${escaped}"*`;
    parts.push(foldedTerm);
  }
  if (parts.length === 0) return null;
  return parts.length === 1 ? parts[0]! : parts.join(" OR ");
}

function parseJsonArray(raw: string): string[] {
  if (!raw || raw === "[]") return [];
  try {
    const parsed: unknown = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.filter((item): item is string => typeof item === "string") : [];
  } catch {
    return [];
  }
}

function parseLimit(raw: string | null, fallback = DEFAULT_LIMIT): number {
  const parsed = Number.parseInt(raw ?? "", 10);
  if (!Number.isFinite(parsed) || parsed <= 0) return fallback;
  return Math.min(parsed, MAX_LIMIT);
}

function popScore(listeners: number): number {
  return Math.log10(Math.max(0, listeners) + 1) * 1.5;
}

function allTokensIn(tokens: string[], text: string): boolean {
  if (tokens.length === 0) return false;
  const haystack = stripDiacritics(text);
  return tokens.every((token) => haystack.includes(token));
}

function scoreArtist(row: ArtistRow, aliases: string[], queryKey: string, tokens: string[]): number {
  const nameKey = row.name_key;
  const queryNoThe = withoutLeadingThe(queryKey);
  const nameNoThe = withoutLeadingThe(nameKey);
  let tier = 0.5;
  if (nameKey === queryKey || (queryNoThe.length >= 3 && nameNoThe === queryNoThe)) {
    tier = 6.0;
  } else if (aliases.some((alias) => foldKey(alias) === queryKey)) {
    tier = 4.5;
  } else if (
    (queryKey.length >= 2 && (nameKey.startsWith(queryKey) || nameNoThe.startsWith(queryNoThe))) ||
    allTokensIn(tokens, row.name)
  ) {
    tier = 3.5;
  } else if (allTokensIn(tokens, `${row.name} ${aliases.join(" ")}`)) {
    tier = 1.5;
  }
  return tier + popScore(row.listeners);
}

function scoreAlbum(
  row: AlbumRow,
  queryKey: string,
  tokens: string[],
  artistTokens: string[],
  secondaryTypes: string[],
): number {
  let tier = 0.5;
  if (row.title_key === queryKey) {
    tier = 4.5;
  } else if (
    (queryKey.length >= 2 && row.title_key.startsWith(queryKey)) ||
    allTokensIn(tokens, row.title)
  ) {
    tier = 3.5;
  } else if (allTokensIn(tokens, `${row.title} ${row.artist_name}`)) {
    tier = 2.5;
  }
  if (artistTokens.length > 0 && allTokensIn(artistTokens, row.artist_name)) {
    tier += 2.5;
  }
  const studioBonus = secondaryTypes.length === 0 ? 0.3 : 0;
  return tier + studioBonus + popScore(row.listeners);
}

function scoreTrack(row: TrackRow, queryKey: string, tokens: string[], artistTokens: string[]): number {
  let tier = 0.5;
  if (row.title_key === queryKey) {
    tier = 4.5;
  } else if (
    (queryKey.length >= 2 && row.title_key.startsWith(queryKey)) ||
    allTokensIn(tokens, row.title)
  ) {
    tier = 3.5;
  } else if (allTokensIn(tokens, `${row.title} ${row.artist_name}`)) {
    tier = 2.5;
  }
  if (artistTokens.length > 0 && allTokensIn(artistTokens, row.artist_name)) {
    tier += 2.5;
  }
  return tier + popScore(row.listeners);
}

function sessionDb(db: D1Database) {
  return typeof db.withSession === "function" ? db.withSession("first-unconstrained") : db;
}

async function searchArtists(db: D1Database, query: string, limit: number): Promise<SearchArtist[]> {
  const queryKey = foldKey(query);
  if (!queryKey) return [];
  const fts = buildFtsMatch(query);
  const readDb = sessionDb(db);
  const statements = [
    readDb
      .prepare(
        `SELECT id, name, name_key, sort_name, type, disambiguation, genres, aliases, image, listeners
         FROM artists WHERE name_key = ? ORDER BY rowid ASC LIMIT ?`,
      )
      .bind(queryKey, EXACT_WINDOW),
  ];
  const withThe = !queryKey.startsWith("the") ? `the${queryKey}` : null;
  if (withThe) {
    statements.push(
      readDb
        .prepare(
          `SELECT id, name, name_key, sort_name, type, disambiguation, genres, aliases, image, listeners
           FROM artists WHERE name_key = ? ORDER BY rowid ASC LIMIT ?`,
        )
        .bind(withThe, 10),
    );
  }
  if (fts) {
    statements.push(
      readDb
        .prepare(
          `SELECT a.id, a.name, a.name_key, a.sort_name, a.type, a.disambiguation, a.genres, a.aliases, a.image, a.listeners
           FROM artists_fts f JOIN artists a ON a.rowid = f.rowid
           WHERE artists_fts MATCH ? ORDER BY f.rowid ASC LIMIT ?`,
        )
        .bind(fts, FTS_WINDOW),
    );
  }
  const batches = await readDb.batch<ArtistRow>(statements);
  const seen = new Map<string, ArtistRow>();
  for (const batch of batches) {
    for (const row of batch.results) {
      if (!seen.has(row.id)) seen.set(row.id, row);
    }
  }
  const tokens = extractTokens(query);
  return [...seen.values()]
    .map((row) => {
      const aliases = parseJsonArray(row.aliases);
      return {
        score: scoreArtist(row, aliases, queryKey, tokens),
        item: {
          id: row.id,
          name: row.name,
          sortName: row.sort_name,
          type: row.type,
          disambiguation: row.disambiguation,
          genres: parseJsonArray(row.genres),
          aliases,
          image: row.image,
          listeners: row.listeners,
        } satisfies SearchArtist,
      };
    })
    .sort((left, right) => right.score - left.score || right.item.listeners - left.item.listeners)
    .slice(0, limit)
    .map((entry) => entry.item);
}

async function searchAlbums(
  db: D1Database,
  query: string,
  limit: number,
  artist = "",
): Promise<SearchAlbum[]> {
  const queryKey = foldKey(query);
  if (!queryKey) return [];
  const readDb = sessionDb(db);
  const statements = [
    readDb
      .prepare(
        `SELECT id, title, title_key, artist_id, artist_name, type, secondary_types, release_date, cover, listeners
         FROM albums WHERE title_key = ? ORDER BY rowid ASC LIMIT ?`,
      )
      .bind(queryKey, EXACT_WINDOW),
  ];
  const titleFts = buildFtsMatch(query, artist ? "title" : undefined);
  const artistFts = artist ? buildFtsMatch(artist, "artist_name") : null;
  if (titleFts && artistFts) {
    statements.push(
      readDb
        .prepare(
          `SELECT a.id, a.title, a.title_key, a.artist_id, a.artist_name, a.type, a.secondary_types, a.release_date, a.cover, a.listeners
           FROM albums_fts f JOIN albums a ON a.rowid = f.rowid
           WHERE albums_fts MATCH ? ORDER BY f.rowid ASC LIMIT ?`,
        )
        .bind(`(${titleFts}) AND (${artistFts})`, FTS_WINDOW),
    );
  }
  const generalFts = buildFtsMatch(query);
  if (generalFts) {
    statements.push(
      readDb
        .prepare(
          `SELECT a.id, a.title, a.title_key, a.artist_id, a.artist_name, a.type, a.secondary_types, a.release_date, a.cover, a.listeners
           FROM albums_fts f JOIN albums a ON a.rowid = f.rowid
           WHERE albums_fts MATCH ? ORDER BY f.rowid ASC LIMIT ?`,
        )
        .bind(generalFts, FTS_WINDOW),
    );
  }
  const batches = await readDb.batch<AlbumRow>(statements);
  const seen = new Map<string, AlbumRow>();
  for (const batch of batches) {
    for (const row of batch.results) {
      if (!seen.has(row.id)) seen.set(row.id, row);
    }
  }
  const tokens = extractTokens(query);
  const artistTokens = artist ? extractTokens(artist) : [];
  return [...seen.values()]
    .map((row) => {
      const secondaryTypes = parseJsonArray(row.secondary_types);
      return {
        score: scoreAlbum(row, queryKey, tokens, artistTokens, secondaryTypes),
        item: {
          id: row.id,
          title: row.title,
          artistId: row.artist_id,
          artistName: row.artist_name,
          type: row.type,
          secondaryTypes,
          releaseDate: row.release_date,
          cover: row.cover,
          listeners: row.listeners,
        } satisfies SearchAlbum,
      };
    })
    .sort((left, right) => right.score - left.score || right.item.listeners - left.item.listeners)
    .slice(0, limit)
    .map((entry) => entry.item);
}

async function searchTracks(
  db: D1Database,
  query: string,
  limit: number,
  artist = "",
): Promise<SearchTrack[]> {
  const queryKey = foldKey(query);
  if (!queryKey) return [];
  const fts = buildFtsMatch(query);
  const readDb = sessionDb(db);
  const statements = [
    readDb
      .prepare(
        `SELECT id, title, title_key, artist_id, artist_name, album_id, album_title, cover, duration_ms, listeners
         FROM tracks WHERE title_key = ? ORDER BY rowid ASC LIMIT ?`,
      )
      .bind(queryKey, EXACT_WINDOW),
  ];
  const titleFts = artist ? buildFtsMatch(query, "title") : null;
  const artistFts = artist ? buildFtsMatch(artist, "artist_name") : null;
  if (titleFts && artistFts) {
    statements.push(
      readDb
        .prepare(
          `SELECT t.id, t.title, t.title_key, t.artist_id, t.artist_name, t.album_id, t.album_title, t.cover, t.duration_ms, t.listeners
           FROM tracks_fts f JOIN tracks t ON t.rowid = f.rowid
           WHERE tracks_fts MATCH ? ORDER BY f.rowid ASC LIMIT ?`,
        )
        .bind(`(${titleFts}) AND (${artistFts})`, FTS_WINDOW),
    );
  }
  if (fts) {
    statements.push(
      readDb
        .prepare(
          `SELECT t.id, t.title, t.title_key, t.artist_id, t.artist_name, t.album_id, t.album_title, t.cover, t.duration_ms, t.listeners
           FROM tracks_fts f JOIN tracks t ON t.rowid = f.rowid
           WHERE tracks_fts MATCH ? ORDER BY f.rowid ASC LIMIT ?`,
        )
        .bind(fts, FTS_WINDOW),
    );
  }
  const batches = await readDb.batch<TrackRow>(statements);
  const seen = new Map<string, TrackRow>();
  for (const batch of batches) {
    for (const row of batch.results) {
      if (!seen.has(row.id)) seen.set(row.id, row);
    }
  }
  const tokens = extractTokens(query);
  const artistTokens = artist ? extractTokens(artist) : [];
  return [...seen.values()]
    .map((row) => ({
      score: scoreTrack(row, queryKey, tokens, artistTokens),
      item: {
        recordingId: row.id,
        title: row.title,
        artistId: row.artist_id,
        artistName: row.artist_name,
        albumId: row.album_id,
        albumTitle: row.album_title,
        cover: row.cover,
        durationMs: row.duration_ms,
        listeners: row.listeners,
      } satisfies SearchTrack,
    }))
    .sort((left, right) => right.score - left.score || right.item.listeners - left.item.listeners)
    .slice(0, limit)
    .map((entry) => entry.item);
}

function toLegacyArtist(artist: SearchArtist) {
  return {
    id: artist.id,
    name: artist.name,
    sortName: artist.sortName,
    type: artist.type,
    disambiguation: artist.disambiguation,
    genres: artist.genres,
    aliases: artist.aliases,
    images: artist.image ? [{ kind: "Poster", url: artist.image }] : [],
    listeners: artist.listeners,
  };
}

function toLegacyAlbum(album: SearchAlbum) {
  return {
    id: album.id,
    title: album.title,
    artistId: album.artistId,
    artists: album.artistId || album.artistName ? [{ id: album.artistId ?? "", name: album.artistName }] : [],
    type: album.type,
    secondaryTypes: album.secondaryTypes,
    releaseDate: album.releaseDate,
    cover: album.cover,
    images: album.cover ? [{ kind: "Cover", url: album.cover }] : [],
    listeners: album.listeners,
  };
}

function jsonResponse(body: unknown, cacheControl = `public, max-age=${MAX_AGE}, stale-while-revalidate=${MAX_AGE}`): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": cacheControl,
    },
  });
}

function normalizedCacheKey(url: URL, query: string, limit: number, artist: string): Request {
  const key = new URL(url.origin + url.pathname);
  key.searchParams.set("q", query.trim().replace(/\s+/g, " ").toLowerCase());
  key.searchParams.set("limit", String(limit));
  if (artist.trim()) {
    key.searchParams.set("artist", artist.trim().replace(/\s+/g, " ").toLowerCase());
  }
  return new Request(key.toString());
}

const toUuid = (hex: string) =>
  hex ? hex.replace(/^(.{8})(.{4})(.{4})(.{4})(.{12})$/, "$1-$2-$3-$4-$5") : null;

async function lookupIds(db: D1Database, keys: string[]) {
  const { results } = await sessionDb(db)
    .prepare(
      `SELECT key, lower(hex(recording)) AS recording, lower(hex(album)) AS album, lower(hex(artist)) AS artist
       FROM ids WHERE key IN (${keys.map(() => "?").join(", ")})`,
    )
    .bind(...keys)
    .all<IdRow>();
  return Object.fromEntries(
    results.map((row) => [
      row.key,
      { recordingId: toUuid(row.recording), albumId: toUuid(row.album), artistId: toUuid(row.artist) },
    ]),
  );
}

async function underLimit(request: Request, env: Env, scope: string): Promise<boolean> {
  if (!env.SEARCH_RATE_LIMITER) return true;
  const ip = request.headers.get("cf-connecting-ip") ?? "unknown";
  const { success } = await env.SEARCH_RATE_LIMITER.limit({ key: `${scope}:${ip}` });
  return success;
}

const tooManyRequests = () =>
  new Response(JSON.stringify({ error: "Too many requests" }), {
    status: 429,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Retry-After": "60",
    },
  });

async function idsResponse(request: Request, env: Env, context: ExecutionContext, url: URL): Promise<Response> {
  const keys = [...new Set((url.searchParams.get("keys") ?? "").split(","))]
    .filter((key) => ID_KEY.test(key))
    .sort()
    .slice(0, MAX_ID_KEYS);
  if (keys.length === 0) return jsonResponse({ ids: {} }, "no-store");
  const cacheKey = new Request(`${url.origin}${url.pathname}?keys=${keys.join(",")}`);
  const cached = await caches.default.match(cacheKey);
  if (cached) return cached;
  if (!(await underLimit(request, env, "ids"))) return tooManyRequests();
  const response = jsonResponse({ ids: await lookupIds(env.TRACKS_DB, keys) });
  context.waitUntil(caches.default.put(cacheKey, response.clone()));
  return response;
}

export default {
  async fetch(request: Request, env: Env, context: ExecutionContext): Promise<Response> {
    if (request.method !== "GET") {
      return new Response("Method not allowed", { status: 405 });
    }
    const url = new URL(request.url);
    const path = url.pathname.replace(/\/+$/, "");
    if (path === "/v1/ids") return idsResponse(request, env, context, url);
    const rawQuery = (url.searchParams.get("q") ?? url.searchParams.get("query") ?? "").trim();
    const artist = (url.searchParams.get("artist") ?? "").trim();
    const limit = parseLimit(url.searchParams.get("limit"));

    if (
      path !== "/v1/search" &&
      path !== "/v1/search/artist" &&
      path !== "/v1/search/album" &&
      path !== "/v1/search/track" &&
      path !== "/search/artist" &&
      path !== "/search/album"
    ) {
      return new Response("Not found", { status: 404 });
    }

    if (!rawQuery) {
      if (path === "/v1/search") return jsonResponse({ artists: [], albums: [], tracks: [] }, "no-store");
      if (path === "/v1/search/artist") return jsonResponse({ artists: [] }, "no-store");
      if (path === "/v1/search/album") return jsonResponse({ albums: [] }, "no-store");
      if (path === "/v1/search/track") return jsonResponse({ tracks: [] }, "no-store");
      return jsonResponse([], "no-store");
    }

    const cache = caches.default;
    const cacheKey = normalizedCacheKey(url, rawQuery, limit, artist);
    const cached = await cache.match(cacheKey);
    if (cached) return cached;

    if (!(await underLimit(request, env, "search"))) return tooManyRequests();

    let response: Response;
    if (path === "/v1/search") {
      const [artists, albums, tracks] = await Promise.all([
        searchArtists(env.ARTISTS_DB, rawQuery, limit),
        searchAlbums(env.ALBUMS_DB, rawQuery, limit),
        searchTracks(env.TRACKS_DB, rawQuery, limit),
      ]);
      response = jsonResponse({ artists, albums, tracks });
    } else if (path === "/v1/search/artist") {
      const artists = await searchArtists(env.ARTISTS_DB, rawQuery, limit);
      response = jsonResponse({ artists });
    } else if (path === "/v1/search/album") {
      const albums = await searchAlbums(env.ALBUMS_DB, rawQuery, limit, artist);
      response = jsonResponse({ albums });
    } else if (path === "/v1/search/track") {
      const tracks = await searchTracks(env.TRACKS_DB, rawQuery, limit, artist);
      response = jsonResponse({ tracks });
    } else if (path === "/search/artist") {
      const artists = await searchArtists(env.ARTISTS_DB, rawQuery, limit);
      response = jsonResponse(artists.map(toLegacyArtist));
    } else {
      const albums = await searchAlbums(env.ALBUMS_DB, rawQuery, limit, artist);
      response = jsonResponse(albums.map(toLegacyAlbum));
    }

    context.waitUntil(cache.put(cacheKey, response.clone()));
    return response;
  },
};
