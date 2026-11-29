import "jsr:@supabase/functions-js/edge-runtime.d.ts";
import { assertR2Configured, deleteTranslatedPageFromR2, getTranslatedPageMetadata, getTranslatedPageReadUrl, writeTranslatedPageToR2 } from "../_shared/r2-translated-pages.ts";
const SUPABASE_URL = Deno.env.get("SUPABASE_URL") || "";

function namedKey(raw: string | undefined, fallback: string): string {
  if (!raw) return fallback;
  try {
    const keys = JSON.parse(raw);
    return typeof keys?.default === "string" && keys.default
      ? keys.default
      : fallback;
  } catch {
    return fallback;
  }
}

const SERVICE_KEY = namedKey(
  Deno.env.get("SUPABASE_SECRET_KEYS"),
  Deno.env.get("SUPABASE_SERVICE_ROLE_KEY") || "",
);
const PUBLIC_KEY = namedKey(
  Deno.env.get("SUPABASE_PUBLISHABLE_KEYS"),
  Deno.env.get("GALAXITE_PUBLIC_KEY") ||
    "sb_publishable_0_SCF5uAaN3b9oQECQLHeQ_OZwbwfN7",
);
const WORKER_BASE = Deno.env.get("GALAXITE_OCR_WORKER_URL") || "";
const WORKER_TOKEN = Deno.env.get("GALAXITE_OCR_API_TOKEN") || "";
const MAX_SOURCE_BYTES = 18 * 1024 * 1024;
const MAX_OUTPUT_BYTES = 24 * 1024 * 1024;
const MAX_PAGES_PER_MINUTE = 40;
const PIPELINE_VERSION = "arabic-v1";
const ALLOWED_ORIGINS = new Set([
  "https://galaxite-preview.pages.dev",
  "https://galaxitescans.com",
  "https://www.galaxitescans.com",
  "https://shadi-204.github.io",
]);
const PAGE_PATH = "/asura-images/chapters/";

function corsHeaders(origin: string | null): Headers {
  const headers = new Headers({
    "Vary": "Origin",
    "Cache-Control": "private, no-store, no-cache, max-age=0",
    "Pragma": "no-cache",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
  });
  if (origin && ALLOWED_ORIGINS.has(origin)) {
    headers.set("Access-Control-Allow-Origin", origin);
    headers.set("Access-Control-Allow-Headers", "authorization, apikey, content-type, x-client-info");
    headers.set("Access-Control-Allow-Methods", "POST, OPTIONS");
  }
  return headers;
}

function json(status: number, code: string, headers: Headers): Response {
  const responseHeaders = new Headers(headers);
  responseHeaders.set("Content-Type", "application/json; charset=utf-8");
  return new Response(JSON.stringify({ error: code }), { status, headers: responseHeaders });
}

function jsonData(status: number, data: Record<string, unknown>, headers: Headers): Response {
  const responseHeaders = new Headers(headers);
  responseHeaders.set("Content-Type", "application/json; charset=utf-8");
  return new Response(JSON.stringify(data), { status, headers: responseHeaders });
}

async function hashClientIp(ip: string, secret: string): Promise<string> {
  const key = await crypto.subtle.importKey(
    "raw",
    new TextEncoder().encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const digest = await crypto.subtle.sign(
    "HMAC",
    key,
    new TextEncoder().encode(ip),
  );
  return Array.from(new Uint8Array(digest))
    .map((byte) => byte.toString(16).padStart(2, "0"))
    .join("");
}

async function sha256Hex(bytes: Uint8Array): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', asArrayBuffer(bytes));
  return Array.from(new Uint8Array(digest)).map((byte) => byte.toString(16).padStart(2, '0')).join('');
}

function asArrayBuffer(bytes: Uint8Array): ArrayBuffer {
  return bytes.buffer.slice(
    bytes.byteOffset,
    bytes.byteOffset + bytes.byteLength,
  ) as ArrayBuffer;
}

async function readRequestLimited(request: Request, limit: number): Promise<Uint8Array> {
  const rawLength = request.headers.get("content-length");
  if (rawLength !== null) {
    const length = Number(rawLength);
    if (!Number.isSafeInteger(length) || length < 1 || length > limit) {
      throw new Error("request_size_rejected");
    }
  }
  if (!request.body) throw new Error("request_body_missing");
  const reader = request.body.getReader();
  const chunks: Uint8Array[] = [];
  let total = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      total += value.byteLength;
      if (total > limit) {
        await reader.cancel();
        throw new Error("request_size_rejected");
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }
  if (!total) throw new Error("request_body_empty");
  const result = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    result.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return result;
}

async function readLimited(response: Response, limit: number): Promise<Uint8Array> {
  const rawLength = response.headers.get("content-length");
  if (rawLength) {
    const length = Number(rawLength);
    if (!Number.isFinite(length) || length < 1 || length > limit) {
      throw new Error("upstream_size_rejected");
    }
  }
  if (!response.body) throw new Error("upstream_body_missing");
  const reader = response.body.getReader();
  const chunks: Uint8Array[] = [];
  let total = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      total += value.byteLength;
      if (total > limit) {
        await reader.cancel();
        throw new Error("upstream_size_rejected");
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }
  if (!total) throw new Error("upstream_body_empty");
  const result = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    result.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return result;
}

async function databaseRequest(path: string, init: RequestInit = {}): Promise<any> {
  if (!SUPABASE_URL || !SERVICE_KEY) throw new Error("database_not_configured");
  const headers = new Headers(init.headers);
  headers.set("apikey", SERVICE_KEY);
  // New sb_secret keys authenticate through apikey only; legacy service_role
  // JWT keys also need Authorization to select the elevated Postgres role.
  if (!SERVICE_KEY.startsWith("sb_secret_")) {
    headers.set("Authorization", `Bearer ${SERVICE_KEY}`);
  }
  headers.set("Content-Type", "application/json");
  const response = await fetch(`${SUPABASE_URL.replace(/\/+$/, "")}/rest/v1/${path}`, {
    ...init,
    headers,
  });
  const raw = await response.text();
  if (!response.ok) throw new Error(`database_request_failed_${response.status}`);
  return raw ? JSON.parse(raw) : null;
}

function encodeStorageObjectPath(raw: string): string {
  if (
    !raw || raw.length > 1024 || raw.startsWith("/") ||
    raw.includes(String.fromCharCode(92))
  ) throw new Error("storage_path_invalid");
  const segments = raw.split("/");
  if (segments.some((segment) =>
    !segment || segment === "." || segment === ".." ||
    Array.from(segment).some((character) => {
      const code = character.charCodeAt(0);
      return code < 32 || code === 127;
    })
  )) throw new Error("storage_path_invalid");
  return segments.map((segment) => encodeURIComponent(segment)).join("/");
}

function workerEndpoint(): string {
  if (!WORKER_BASE || !WORKER_TOKEN || WORKER_TOKEN.length < 32) {
    throw new Error("worker_not_configured");
  }
  const base = new URL(WORKER_BASE);
  if (
    base.protocol !== "https:" ||
    base.username ||
    base.password ||
    base.search ||
    base.hash
  ) throw new Error("worker_url_invalid");
  return base.toString().replace(/\/+$/, "") + "/v1/process-page";
}

Deno.serve(async (request: Request) => {
  const origin = request.headers.get("origin");
  const headers = corsHeaders(origin);

  if (request.method === "OPTIONS") {
    if (origin && !ALLOWED_ORIGINS.has(origin)) return json(403, "origin_not_allowed", headers);
    return new Response(null, { status: 204, headers });
  }
  if (origin && !ALLOWED_ORIGINS.has(origin)) return json(403, "origin_not_allowed", headers);
  if (request.method !== "POST") return json(405, "method_not_allowed", headers);
  if (!PUBLIC_KEY || request.headers.get("apikey") !== PUBLIC_KEY) {
    return json(401, "invalid_project_key", headers);
  }
  let requestBytes: Uint8Array;
  try {
    requestBytes = await readRequestLimited(request, 2048);
  } catch {
    return json(413, "request_too_large", headers);
  }

  let activeLease: { chapterId: string; pageNumber: number; token: string } | null = null;
  let uploadedObjectKey: string | null = null;
  const releaseActiveLease = async () => {
    if (!activeLease) return;
    const lease = activeLease;
    activeLease = null;
    try {
      await databaseRequest("rpc/fail_site_translated_page", {
        method: "POST",
        body: JSON.stringify({
          p_chapter_id: lease.chapterId,
          p_page_number: lease.pageNumber,
          p_lease_token: lease.token,
        }),
      });
    } catch { /* Lease expiry remains the recovery path. */ }
  };
  try {
    let body: any;
    try {
      body = JSON.parse(new TextDecoder().decode(requestBytes));
    } catch {
      return json(400, "invalid_request_body", headers);
    }
    const chapterId = typeof body?.chapterId === "string" ? body.chapterId : "";
    const pageNumber = Number(body?.pageNumber);
    if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(chapterId)) {
      return json(400, "invalid_chapter_id", headers);
    }
    if (!Number.isSafeInteger(pageNumber) || pageNumber < 1 || pageNumber > 200) {
      return json(400, "invalid_page_number", headers);
    }
    if (!SUPABASE_URL || !SERVICE_KEY) return json(503, "database_not_configured", headers);

    const ip = request.headers.get("cf-connecting-ip") || "unknown";
    const ipHash = await hashClientIp(ip, SERVICE_KEY);
    const rateAllowed = await databaseRequest("rpc/consume_site_ocr_rate_limit", {
      method: "POST",
      body: JSON.stringify({ p_ip_hash: ipHash, p_limit: MAX_PAGES_PER_MINUTE }),
    });
    if (rateAllowed !== true) return json(429, "rate_limited", headers);

    const chapterRows = await databaseRequest(
`site_chapters?select=id,work_id,is_published,is_premium&id=eq.${encodeURIComponent(chapterId)}&limit=1`,
    );
    const chapter = Array.isArray(chapterRows) ? chapterRows[0] : null;
    if (!chapter?.is_published) return json(404, "published_chapter_not_found", headers);
    // Until subscription identity is wired into this gateway, never translate
    // premium chapters through the public published-content path.
    if (chapter.is_premium === true) return json(403, "chapter_access_required", headers);

    const workRows = await databaseRequest(
      `site_works?select=id,is_published&id=eq.${encodeURIComponent(chapter.work_id)}&limit=1`,
    );
    const work = Array.isArray(workRows) ? workRows[0] : null;
    if (!work?.is_published) return json(404, "published_work_not_found", headers);

    const pageRows = await databaseRequest(
      `site_chapter_pages?select=page_number,image_url,storage_path&chapter_id=eq.${encodeURIComponent(chapterId)}&page_number=eq.${pageNumber}&limit=1`,
    );
    const page = Array.isArray(pageRows) ? pageRows[0] : null;
    if (!page || (!page.image_url && !page.storage_path)) {
      return json(404, "chapter_page_not_found", headers);
    }

    // Team-X and Azora chapters are already Arabic. Serve their verified
    // public page bytes directly through this gateway; do not spend OCR/R2
    // resources translating Arabic dialogue again.
    const sourceLinks = await databaseRequest(
      "site_chapter_source_links?select=source_id,source_url,content_language,access_status,source_metadata&chapter_id=eq."
        + encodeURIComponent(chapterId) + "&content_language=eq.ar&access_status=eq.public"
    );
    const arabicLinks = Array.isArray(sourceLinks) ? sourceLinks : [];
    for (const link of arabicLinks) {
      if (link.source_metadata?.access_hint === "locked") continue;
      const sourceRows = await databaseRequest(
        "site_content_sources?select=adapter_key,enabled,authorization_status&id=eq."
          + encodeURIComponent(link.source_id) + "&limit=1"
      );
      const source = Array.isArray(sourceRows) ? sourceRows[0] : null;
      if (!source?.enabled || source.authorization_status !== "authorized") continue;

      const allowedImageHosts: Record<string, string> = {
        teamx_html: "cdn.olympustaff.com",
        azora: "storage.azorafly.com",
      };
      const adapter = String(source.adapter_key || "");
      const expectedHost = allowedImageHosts[adapter];
      if (!expectedHost) continue;
      const allowedRefererHosts: Record<string, string> = {
        teamx_html: "olympustaff.com",
        azora: "azorafly.com",
      };
      let sourceReferer = "";
      try {
        const refererUrl = new URL(String(link.source_url || ""));
        if (
          refererUrl.protocol === "https:" &&
          refererUrl.hostname === allowedRefererHosts[adapter] &&
          !refererUrl.username && !refererUrl.password && !refererUrl.port
        ) sourceReferer = refererUrl.toString();
      } catch { /* Referer is optional; the image host is still strictly checked. */ }

      const sourceController = new AbortController();
      const sourceTimeout = setTimeout(() => sourceController.abort(), 20000);
      try {
        let sourceResponse: Response | null = null;
        if (page.image_url) {
          let sourceUrl: URL;
          try { sourceUrl = new URL(page.image_url); }
          catch { continue; }
          if (
            sourceUrl.protocol !== "https:" ||
            sourceUrl.hostname !== expectedHost ||
            sourceUrl.username || sourceUrl.password || sourceUrl.port
          ) continue;
          let currentImageUrl = sourceUrl;
          for (let redirectCount = 0; redirectCount <= 3; redirectCount += 1) {
            sourceResponse = await fetch(currentImageUrl.toString(), {
              method: "GET",
              redirect: "manual",
              signal: sourceController.signal,
              headers: {
                "Accept": "image/avif,image/webp,image/png,image/jpeg",
                "User-Agent": "Mozilla/5.0 (compatible; GalaxiteReader/1.0)",
                ...(sourceReferer ? { "Referer": sourceReferer } : {}),
              },
            });
            if (sourceResponse.status < 300 || sourceResponse.status >= 400) break;
            const location = sourceResponse.headers.get("location");
            if (!location || redirectCount === 3) break;
            let nextImageUrl: URL;
            try { nextImageUrl = new URL(location, currentImageUrl); }
            catch { break; }
            if (
              nextImageUrl.protocol !== "https:" ||
              nextImageUrl.hostname !== expectedHost ||
              nextImageUrl.username || nextImageUrl.password || nextImageUrl.port
            ) break;
            currentImageUrl = nextImageUrl;
          }
        } else {
          const processingRows = await databaseRequest(
            "site_chapter_processing_jobs?select=source_id&chapter_id=eq."
              + encodeURIComponent(chapterId) + "&limit=1"
          );
          const processing = Array.isArray(processingRows) ? processingRows[0] : null;
          if (!processing || String(processing.source_id || "") !== String(link.source_id)) continue;
          const objectPath = encodeStorageObjectPath(String(page.storage_path));
          if (!String(page.storage_path).startsWith(chapterId + "/")) {
            return json(403, "storage_path_not_allowed", headers);
          }
          const storageBase = new URL(SUPABASE_URL);
          if (storageBase.protocol !== "https:" || storageBase.username || storageBase.password) {
            throw new Error("storage_base_invalid");
          }
          const storageUrl = new URL(
            "/storage/v1/object/authenticated/galaxite-chapters/" + objectPath,
            storageBase,
          ).toString();
          const storageHeaders = new Headers({ "Accept": "image/avif,image/webp,image/png,image/jpeg", "apikey": SERVICE_KEY });
          if (!SERVICE_KEY.startsWith("sb_secret_")) storageHeaders.set("Authorization", "Bearer " + SERVICE_KEY);
          sourceResponse = await fetch(storageUrl, {
            method: "GET",
            redirect: "manual",
            signal: sourceController.signal,
            headers: storageHeaders,
          });
        }
        if (!sourceResponse || sourceResponse.status !== 200 || sourceResponse.redirected) continue;
        const sourceType = (sourceResponse.headers.get("content-type") || "")
          .split(";", 1)[0].trim().toLowerCase();
        if (!["image/png", "image/jpeg", "image/webp", "image/avif"].includes(sourceType)) continue;
        const sourceBytes = await readLimited(sourceResponse, MAX_SOURCE_BYTES);
        const directHeaders = new Headers(headers);
        directHeaders.set("Content-Type", sourceType);
        directHeaders.set("Content-Length", String(sourceBytes.byteLength));
        return new Response(asArrayBuffer(sourceBytes), { status: 200, headers: directHeaders });
      } finally {
        clearTimeout(sourceTimeout);
      }
    }

    // Do not consume OCR resources until private R2 is configured.
    assertR2Configured();
    const claimRows = await databaseRequest("rpc/claim_site_translated_page", {
      method: 'POST',
      body: JSON.stringify({ p_chapter_id: chapterId, p_page_number: pageNumber, p_pipeline_version: PIPELINE_VERSION, p_lease_seconds: 180 }),
    });
    const claim = Array.isArray(claimRows) ? claimRows[0] : claimRows;
    if (!claim || typeof claim.claimed !== "boolean") throw new Error("translation_cache_claim_invalid");

    if (!claim.claimed) {
      if (claim.status === "ready" && typeof claim.object_key === "string") {
        const metadataRows = await databaseRequest(
          "site_translated_pages?select=content_type,byte_size,sha256&chapter_id=eq." + encodeURIComponent(chapterId) + "&page_number=eq." + pageNumber + "&status=eq.ready&pipeline_version=eq." + encodeURIComponent(PIPELINE_VERSION) + "&limit=1"
        );
        const invalidateCachedEntry = async () => {
          await databaseRequest("rpc/invalidate_site_translated_page", {
            method: "POST",
            body: JSON.stringify({
              p_chapter_id: chapterId,
              p_page_number: pageNumber,
              p_pipeline_version: PIPELINE_VERSION,
            }),
          });
        };
        const metadata = Array.isArray(metadataRows) ? metadataRows[0] : null;
        if (!metadata || metadata.content_type !== "image/webp") {
          await invalidateCachedEntry();
          throw new Error("translation_cache_metadata_missing");
        }
        const objectMetadata = await getTranslatedPageMetadata(claim.object_key);
        if (!objectMetadata) {
          await invalidateCachedEntry();
          throw new Error("translation_cache_object_missing");
        }
        if (
          objectMetadata.contentType !== metadata.content_type ||
          objectMetadata.contentLength !== Number(metadata.byte_size) ||
          objectMetadata.sha256 !== metadata.sha256
        ) {
          await invalidateCachedEntry();
          try { await deleteTranslatedPageFromR2(claim.object_key); } catch { /* A later cache cleanup can remove it. */ }
          throw new Error("translation_cache_object_invalid");
        }
        const imageUrl = await getTranslatedPageReadUrl(claim.object_key, 300);
        await databaseRequest("rpc/touch_site_translated_page", { method: "POST", body: JSON.stringify({ p_chapter_id: chapterId, p_page_number: pageNumber }) });
        return jsonData(200, { imageUrl }, headers);
      }
      const retryHeaders = new Headers(headers);
      retryHeaders.set('Retry-After', '4');
      return json(429, "translation_already_processing", retryHeaders);
    }

    if (typeof claim.lease_token !== "string") throw new Error("translation_cache_lease_missing");
    activeLease = { chapterId, pageNumber, token: claim.lease_token };
    const endpoint = workerEndpoint();
    const sourceController = new AbortController();
    const sourceTimeout = setTimeout(() => sourceController.abort(), 20_000);
    let sourceBytes: Uint8Array;
    let sourceType: string;
    try {
      let sourceResponse: Response;
      if (page.image_url) {
        let sourceUrl: URL;
        try {
          sourceUrl = new URL(page.image_url);
        } catch {
          await releaseActiveLease();
          return json(400, "page_url_invalid", headers);
        }
        if (
          sourceUrl.protocol !== "https:" ||
          sourceUrl.hostname !== "cdn.asurascans.com" ||
          (sourceUrl.port !== "" && sourceUrl.port !== "443") ||
          !sourceUrl.pathname.startsWith(PAGE_PATH) ||
          sourceUrl.username ||
          sourceUrl.password
        ) {
          await releaseActiveLease();
          return json(403, "page_host_not_allowed", headers);
        }

        sourceResponse = await fetch(sourceUrl.toString(), {
          method: "GET",
          redirect: "manual",
          signal: sourceController.signal,
          headers: { "Accept": "image/avif,image/webp,image/png,image/jpeg" },
        });
      } else {
        // Private Storage assets are read only by this trusted server gateway.
        // The original object is never sent directly to the browser.
        const objectPath = encodeStorageObjectPath(String(page.storage_path));
        const storageBase = new URL(SUPABASE_URL);
        if (storageBase.protocol !== "https:" || storageBase.username || storageBase.password) {
          throw new Error("storage_base_invalid");
        }
        const storageUrl = new URL(
          "/storage/v1/object/authenticated/galaxite-chapters/" + objectPath,
          storageBase,
        ).toString();
        const storageHeaders = new Headers({
          "Accept": "image/webp,image/png,image/jpeg",
          "apikey": SERVICE_KEY,
        });
        if (!SERVICE_KEY.startsWith("sb_secret_")) {
          storageHeaders.set("Authorization", `Bearer ${SERVICE_KEY}`);
        }
        sourceResponse = await fetch(storageUrl, {
          method: "GET",
          redirect: "manual",
          signal: sourceController.signal,
          headers: storageHeaders,
        });
      }

      if (sourceResponse.status !== 200 || sourceResponse.redirected) {
        await releaseActiveLease();
        return json(502, "source_image_unavailable", headers);
      }
      sourceType = (sourceResponse.headers.get("content-type") || "")
        .split(";", 1)[0].trim().toLowerCase();
      if (!["image/png", "image/jpeg", "image/webp"].includes(sourceType)) {
        await releaseActiveLease();
        return json(415, "source_media_type_rejected", headers);
      }
      sourceBytes = await readLimited(sourceResponse, MAX_SOURCE_BYTES);
    } finally {
      clearTimeout(sourceTimeout);
    }

    const workerController = new AbortController();
    const workerTimeout = setTimeout(() => workerController.abort(), 115_000);
    let outputBytes: Uint8Array;
    try {
      const workerResponse = await fetch(endpoint, {
        method: "POST",
        redirect: "manual",
        signal: workerController.signal,
        headers: {
          "Authorization": `Bearer ${WORKER_TOKEN}`,
          "Content-Type": sourceType,
          "Accept": "image/webp",
        },
        body: asArrayBuffer(sourceBytes),
      });
      if (workerResponse.status !== 200 || workerResponse.redirected) {
        await releaseActiveLease();
        return json(workerResponse.status === 429 ? 429 : 422, "page_translation_unavailable", headers);
      }
      const outputType = (workerResponse.headers.get("content-type") || "")
        .split(";", 1)[0].trim().toLowerCase();
      if (outputType !== "image/webp") {
        await releaseActiveLease();
        return json(502, "worker_response_invalid", headers);
      }
      outputBytes = await readLimited(workerResponse, MAX_OUTPUT_BYTES);
    } finally {
      clearTimeout(workerTimeout);
    }
    // Each lease gets a unique object key so an expired worker cannot overwrite
    // or delete the newer worker's object if its lease is reclaimed.
    const objectKey = 'translated/v1/' + chapterId + '/page-' + pageNumber + '/' + PIPELINE_VERSION + '-' + activeLease.token + '.webp';
    const outputSha256 = await sha256Hex(outputBytes);
    await writeTranslatedPageToR2(objectKey, outputBytes, outputSha256);
    uploadedObjectKey = objectKey;
    const completed = await databaseRequest("rpc/complete_site_translated_page", {
      method: 'POST',
      body: JSON.stringify({ p_chapter_id: chapterId, p_page_number: pageNumber, p_lease_token: activeLease.token, p_object_key: objectKey, p_byte_size: outputBytes.byteLength, p_sha256: outputSha256 }),
    });
    if (completed !== true) throw new Error("translation_cache_lease_completion_failed");
    activeLease = null;
    uploadedObjectKey = null;
    const imageUrl = await getTranslatedPageReadUrl(objectKey, 300);
    return jsonData(200, { imageUrl }, headers);
  } catch (error) {
    await releaseActiveLease();
    if (uploadedObjectKey) {
      try { await deleteTranslatedPageFromR2(uploadedObjectKey); } catch { /* Orphan cleanup can retry later. */ }
    }
    console.error("translate-chapter-page failed:", error instanceof Error ? error.message : "unknown");
    return json(503, "translation_temporarily_unavailable", headers);
  }
});
