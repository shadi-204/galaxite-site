import { createClient } from "https://esm.sh/@supabase/supabase-js@2";

const cors = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
  "Content-Type": "application/json",
};

const PUBLISHABLE_KEY = "sb_publishable_0_SCF5uAaN3b9oQECQLHeQ_OZwbwfN7";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: cors });

function attrs(tag: string): Record<string, string> {
  const out: Record<string, string> = {};
  const re = /([^\s=/>]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))/g;
  let match: RegExpExecArray | null;
  while ((match = re.exec(tag))) {
    out[match[1].toLowerCase()] = match[2] ?? match[3] ?? match[4] ?? "";
  }
  return out;
}

function extractImageUrls(html: string, pageUrl: string, adapterKey: string): string[] {
  const source = new URL(pageUrl);
  let expectedHost = "";
  let imagePathPattern: RegExp;
  if (adapterKey === "asura_scans") {
    expectedHost = "cdn.asurascans.com";
    imagePathPattern = /^\/asura-images\/chapters\/.+$/i;
  } else if (adapterKey === "teamx_html") {
    expectedHost = "cdn.olympustaff.com";
    const chapter = /^\/series\/[a-z0-9-]+\/(\d+(?:\.\d+)?)\/?$/i.exec(source.pathname);
    if (!chapter) return [];
    const chapterNumber = chapter[1].replace(".", "\\\\.");
    imagePathPattern = new RegExp(
      "^/uploads/manga_[a-z0-9_-]+/" + chapterNumber + "/[^/]+\\\\.(?:avif|webp|png|jpe?g)$",
      "i",
    );
  } else if (adapterKey === "azora") {
    expectedHost = "storage.azorafly.com";
    const chapter = /^\/series\/([^/]+)\/chapter-(\d+(?:\.\d+)?)\/?$/i.exec(source.pathname);
    if (!chapter) return [];
    const slug = chapter[1].replace(/[.*+?^{}()|[\\]\\\\$]/g, "\\\\function extractImageUrls(html: string, pageUrl: string, adapterKey: string): string[] {
  const configs: Record<string, { hosts: string[]; path?: string; labelPattern: RegExp }> = {
    asura_scans: { hosts: ["cdn.asurascans.com"], path: "/asura-images/chapters/", labelPattern: /.*/ },
    teamx_html: { hosts: ["cdn.olympustaff.com"], labelPattern: /(episode|chapter|page|صفحة)/i },
    azora: { hosts: ["storage.azorafly.com"], labelPattern: /(page|chapter|صفحة|الفصل)/i },
  };
  const config = configs[adapterKey];
  if (!config) return [];
  const tags = html.match(/<(?:img|source)\b[^>]*>/gi) || [];
  const found = new Set<string>();
  for (const tag of tags) {
    const a = attrs(tag);
    const label = String(a.alt || "") + " " + String(a.class || "");
    if (!config.labelPattern.test(label)) continue;
    const candidates = [
      a.src, a["data-src"], a["data-original"], a["data-lazy-src"],
      ...(a.srcset || a["data-srcset"] || "").split(",").map((part) => part.trim().split(/\s+/)[0]),
    ];
    for (const raw of candidates) {
      if (!raw) continue;
      try {
        const url = new URL(raw, pageUrl);
        if (
          url.protocol === "https:" && config.hosts.includes(url.hostname) &&
          (!config.path || url.pathname.includes(config.path)) &&
          !url.username && !url.password && !url.port
        ) found.add(url.href);
      } catch { /* Ignore malformed image attributes. */ }
    }
  }
  return [...found].slice(0, 200);
}");
    imagePathPattern = new RegExp(
      "^/upload/series/" + slug + "/[^/]+/page-\\\\d+[^/]*\\\\.(?:avif|webp|png|jpe?g)$",
      "i",
    );
  } else {
    return [];
  }

  const tags = html.match(/<(?:img|source)\\b[^>]*>/gi) || [];
  const found = new Set<string>();
  for (const tag of tags) {
    const a = attrs(tag);
    const candidates = [
      a.src, a["data-src"], a["data-original"], a["data-lazy-src"],
      ...(a.srcset || a["data-srcset"] || "").split(",").map((part) => part.trim().split(/\\s+/)[0]),
    ];
    for (const raw of candidates) {
      if (!raw) continue;
      try {
        const url = new URL(raw, pageUrl);
        if (
          url.protocol === "https:" && url.hostname === expectedHost &&
          imagePathPattern.test(url.pathname) &&
          !url.username && !url.password && !url.port
        ) found.add(url.href);
      } catch { /* Ignore malformed image attributes. */ }
    }
  }
  return [...found].slice(0, 200);
}

Deno.serve(async (req: Request) => {
  if (req.method === "OPTIONS") return new Response("ok", { headers: cors });
  if (req.method !== "POST") return json({ error: "Method not allowed." }, 405);
  if (req.headers.get("apikey") !== PUBLISHABLE_KEY) return json({ error: "Invalid project key." }, 401);

  try {
    const { chapterId, metadataOnly = false } = await req.json();
    if (typeof chapterId !== "string" || !/^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(chapterId)) {
      return json({ error: "Invalid chapter ID." }, 400);
    }

    const supabaseUrl = Deno.env.get("SUPABASE_URL");
    const serviceKey = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY");
    if (!supabaseUrl || !serviceKey) return json({ error: "Server configuration is incomplete." }, 500);
    const db = createClient(supabaseUrl, serviceKey, { auth: { persistSession: false } });

    const { data: chapter, error: chapterError } = await db
      .from("site_chapters")
      .select("id,work_id,source_url,is_published")
      .eq("id", chapterId)
      .maybeSingle();
    if (chapterError) throw chapterError;
    if (!chapter?.is_published) {
      return json({ error: "Chapter is unavailable or has no public source URL." }, 404);
    }

    const { data: work, error: workError } = await db
      .from("site_works").select("is_published").eq("id", chapter.work_id).maybeSingle();
    if (workError) throw workError;
    if (!work?.is_published) return json({ error: "Work is not published." }, 404);

    const { data: existing, error: pagesError } = await db
      .from("site_chapter_pages")
      .select("page_number,image_url,storage_path")
      .eq("chapter_id", chapterId)
      .order("page_number", { ascending: true });
    if (pagesError) throw pagesError;

    const { data: sourceLinks, error: linksError } = await db
      .from("site_chapter_source_links")
      .select("id,source_id,source_url,content_language,access_status,external_chapter_id,source_metadata")
      .eq("chapter_id", chapterId);
    if (linksError) throw linksError;

    const links: any[] = Array.isArray(sourceLinks) ? [...sourceLinks] : [];
    if (!links.length && chapter.source_url) {
      links.push({
        id: null,
        source_id: null,
        source_url: chapter.source_url,
        content_language: "en",
        access_status: "unknown",
        external_chapter_id: chapterId,
        legacy_asura: true,
      });
    }

    const sourceIds = [...new Set(links.map((link: any) => link.source_id).filter(Boolean))];
    let sourceRows: any[] = [];
    if (sourceIds.length) {
      const { data, error } = await db
        .from("site_content_sources")
        .select("id,adapter_key,enabled,authorization_status")
        .in("id", sourceIds);
      if (error) throw error;
      sourceRows = Array.isArray(data) ? data : [];
    }
    const sourceById = new Map(sourceRows.map((source: any) => [String(source.id), source]));
    const activeArabicLinks = links.filter((link: any) => {
      const source = sourceById.get(String(link.source_id));
      return link.content_language === "ar" &&
        link.access_status !== "locked" &&
        link.source_metadata?.access_hint !== "locked" &&
        source?.enabled === true &&
        source?.authorization_status === "authorized" &&
        ["teamx_html", "azora"].includes(String(source.adapter_key || ""));
    });

    let cachedMatchesArabic = false;
    let cachedSourceAllowed = false;
    if (existing?.length) {
      const firstPage = existing[0];
      if (firstPage.image_url) {
        let cachedHost = "";
        try { cachedHost = new URL(firstPage.image_url).hostname; } catch { /* Treat malformed cache as stale. */ }
        if (cachedHost === "cdn.asurascans.com") {
          const { data: asuraSource, error: asuraError } = await db
            .from("site_content_sources")
            .select("enabled,authorization_status")
            .eq("source_key", "asura_scans")
            .maybeSingle();
          if (asuraError) throw asuraError;
          cachedSourceAllowed = asuraSource?.enabled === true &&
            asuraSource?.authorization_status === "authorized";
        } else if (cachedHost === "cdn.olympustaff.com" || cachedHost === "storage.azorafly.com") {
          cachedMatchesArabic = activeArabicLinks.some((link: any) => {
            const adapter = sourceById.get(String(link.source_id))?.adapter_key;
            return (adapter === "teamx_html" && cachedHost === "cdn.olympustaff.com") ||
              (adapter === "azora" && cachedHost === "storage.azorafly.com");
          });
          cachedSourceAllowed = cachedMatchesArabic;
        }
      } else if (firstPage.storage_path) {
        const { data: processing, error: processingError } = await db
          .from("site_chapter_processing_jobs")
          .select("source_id")
          .eq("chapter_id", chapterId)
          .maybeSingle();
        if (processingError) throw processingError;
        if (processing && processing.source_id) {
          let processingSource = sourceById.get(String(processing.source_id));
          if (!processingSource) {
            const { data, error } = await db
              .from("site_content_sources")
              .select("id,adapter_key,enabled,authorization_status")
              .eq("id", processing.source_id)
              .maybeSingle();
            if (error) throw error;
            processingSource = data;
          }
          cachedSourceAllowed = processingSource?.enabled === true &&
            processingSource?.authorization_status === "authorized";
          cachedMatchesArabic = cachedSourceAllowed &&
            activeArabicLinks.some((link: any) => String(link.source_id) === String(processing.source_id));
        }
      }
    }

    if (existing?.length && (cachedMatchesArabic || (!activeArabicLinks.length && cachedSourceAllowed))) {
      if (metadataOnly === true) {
        const pageNumbers = existing
          .map((page) => Number(page.page_number))
          .sort((a, b) => a - b);
        return json({ pageNumbers, cached: true });
      }
      const urls: string[] = [];
      for (const page of existing) {
        if (page.image_url) urls.push(page.image_url);
        else if (page.storage_path) {
          const { data } = await db.storage.from("galaxite-chapters").createSignedUrl(page.storage_path, 3600);
          if (data?.signedUrl) urls.push(data.signedUrl);
        }
      }
      if (urls.length) return json({ urls, cached: true });
    }

    const { data: claimed, error: claimError } = await db.rpc("claim_site_chapter_refresh", { p_chapter_id: chapterId });
    if (claimError) throw claimError;
    if (!claimed) return json({ pending: true, message: "Chapter image refresh is already in progress." }, 202);

    links.sort((a: any, b: any) => (a.content_language === "ar" ? 0 : 1) - (b.content_language === "ar" ? 0 : 1));

    const adapterConfig: Record<string, { host: string; chapterPath: RegExp }> = {
      asura_scans: { host: "asurascans.com", chapterPath: /^\/comics\/[^/]+\/chapter\/\d+(?:\.\d+)?\/?$/i },
      teamx_html: { host: "olympustaff.com", chapterPath: /^\/series\/[a-z0-9-]+\/\d+(?:\.\d+)?\/?$/i },
      azora: { host: "azorafly.com", chapterPath: /^\/series\/[a-z0-9-]+\/chapter-\d+(?:\.\d+)?\/?$/i },
    };

    let resolvedUrls: string[] = [];
    for (const link of links) {
      let sourceConfig: any = null;
      if (link.legacy_asura) {
        const { data, error } = await db.from("site_content_sources")
          .select("source_key,enabled,authorization_status,adapter_key")
          .eq("source_key", "asura_scans").maybeSingle();
        if (error) throw error;
        sourceConfig = data;
      } else {
        sourceConfig = sourceById.get(String(link.source_id)) || null;
      }
      if (!sourceConfig?.enabled || sourceConfig.authorization_status !== "authorized") continue;
      const adapter = String(sourceConfig.adapter_key || "");
      const config = adapterConfig[adapter];
      if (!config) continue;
      if (link.access_status === "locked" || link.source_metadata?.access_hint === "locked") continue;

      let source: URL;
      try { source = new URL(String(link.source_url || "")); } catch { continue; }
      if (
        source.protocol !== "https:" || source.hostname !== config.host ||
        !config.chapterPath.test(source.pathname) ||
        source.username || source.password || source.port
      ) continue;

      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 18000);
      let html = "";
      let upstreamStatus = 0;
      let currentSourceUrl = source;
      try {
        let response: Response | null = null;
        for (let redirectCount = 0; redirectCount <= 3; redirectCount += 1) {
          response = await fetch(currentSourceUrl.toString(), {
            headers: { "Accept": "text/html", "User-Agent": "GalaxitePublicReader/1.0" },
            redirect: "manual",
            signal: controller.signal,
          });
          upstreamStatus = response.status;
          if (response.status < 300 || response.status >= 400) break;
          const location = response.headers.get("location");
          if (!location || redirectCount === 3) break;
          let nextSourceUrl: URL;
          try { nextSourceUrl = new URL(location, currentSourceUrl); }
          catch { break; }
          if (
            nextSourceUrl.protocol !== "https:" ||
            nextSourceUrl.hostname !== config.host ||
            !config.chapterPath.test(nextSourceUrl.pathname) ||
            nextSourceUrl.username || nextSourceUrl.password || nextSourceUrl.port
          ) break;
          currentSourceUrl = nextSourceUrl;
        }
        if (!response || !response.ok || response.status >= 300 || response.redirected) continue;
        const contentLength = Number(response.headers.get("content-length") || 0);
        if (contentLength > 8 * 1024 * 1024) continue;
        html = await response.text();
        if (html.length > 8 * 1024 * 1024) continue;
      } finally {
        clearTimeout(timeout);
      }

      const urls = extractImageUrls(html, currentSourceUrl.href, adapter);
      const visibleText = html.replace(/<[^>]*>/g, " ");
      const locked = /فصل\s+مقفل|كوميك\s+مدفوع|فصل\s+مدفوع|مدفوع\s+بالكامل|يرجى\s+تسجيل\s+الدخول\s+لفتح|locked\s+chapter|paid\s+chapter/i.test(visibleText);
      const azoraPaid = adapter === "azora"
        && /(?:فصل\s+مدفوع|مدفوع\s+بالكامل|\bمدفوع\b|فصل\s+مقفل|\bpaid\s+chapter\b)/i.test(visibleText)
        && !/(?:غير\s+مدفوع|مجاني|\bfree\b)/i.test(visibleText);
      const accessStatus = azoraPaid ? "locked" : (urls.length ? "public" : (locked ? "locked" : "unavailable"));
      if (link.id) {
        const { error } = await db.from("site_chapter_source_links")
          .update({
            access_status: accessStatus,
            content_language: link.content_language || (adapter === "asura_scans" ? "en" : "ar"),
            last_verified_at: new Date().toISOString(),
            source_metadata: { adapter, page_count: urls.length, upstream_status: upstreamStatus },
          })
          .eq("id", link.id);
        if (error) throw error;
      }
      if (!urls.length) continue;

      const { error: stalePageError } = await db.from("site_chapter_pages")
        .delete()
        .eq("chapter_id", chapterId)
        .gt("page_number", urls.length);
      if (stalePageError) throw stalePageError;

      const rows = urls.map((image_url, index) => ({
        chapter_id: chapterId, page_number: index + 1, image_url,
      }));
      const { error: insertError } = await db.from("site_chapter_pages")
        .upsert(rows, { onConflict: "chapter_id,page_number" });
      if (insertError) throw insertError;
      resolvedUrls = urls;
      break;
    }

    if (!resolvedUrls.length) {
      return json({ error: "No publicly available source pages were found." }, 422);
    }
    if (metadataOnly === true) {
      return json({ pageNumbers: resolvedUrls.map((_, index) => index + 1), cached: false });
    }
    return json({ urls: resolvedUrls, cached: false });
  } catch (error) {
    console.error("refresh-chapter-images failed:", error);
    return json({ error: "Could not refresh chapter image links." }, 500);
  }
});
