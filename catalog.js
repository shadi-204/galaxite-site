/* Fast Galaxite catalog: cached work cards first, chapter metadata on demand. */
(() => {
  const WORKS_CACHE_KEY = "galaxite:catalog:works:v4";
  const CHAPTER_CACHE_KEY = "galaxite:catalog:chapters:v6";
  const PAGE_URL_CACHE_KEY = "galaxite:reader:page-urls:v1";
  const PAGE_URL_CACHE_TTL = 45 * 60 * 1000;
  const WORKS_CACHE_TTL = 6 * 60 * 60 * 1000;
  const CHAPTER_CACHE_TTL = 15 * 60 * 1000;
  const MAX_CHAPTER_CACHE_WORKS = 18;

  let latestRows = [];
  let refreshPromise = null;
  const chapterCache = new Map();
  const chapterPromises = new Map();

  const readJson = (key, fallback) => {
    try {
      const raw = localStorage.getItem(key);
      return raw ? JSON.parse(raw) : fallback;
    } catch {
      return fallback;
    }
  };
  const writeJson = (key, value) => {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch {}
  };
  const getClient = async () => {
    if (window.GALAXITE_SUPABASE_CLIENT) return window.GALAXITE_SUPABASE_CLIENT;
    if (typeof window.GALAXITE_GET_SUPABASE_CLIENT === "function") {
      return await window.GALAXITE_GET_SUPABASE_CLIENT();
    }
    return null;
  };
  const state = (status, message = "") => {
    window.GALAXITE_CATALOG_STATE = { status, message };
    window.dispatchEvent(new Event("galaxite:catalog-state"));
  };
  const catalogUpdated = () => window.dispatchEvent(new Event("galaxite:catalog-updated"));

  function normalizeGenres(value) {
    let items = Array.isArray(value) ? value : [];
    if (!Array.isArray(value) && typeof value === "string") {
      const raw = value.trim();
      if (!raw) return [];
      try {
        const parsed = JSON.parse(raw);
        items = Array.isArray(parsed) ? parsed : raw.split(/[،,|]/);
      } catch {
        items = raw.split(/[،,|]/);
      }
    }
    return items.map((item) => {
      if (typeof item === "string") return item;
      if (item && typeof item === "object") return item.name || item.title || item.label || "";
      return "";
    }).map((item) => String(item).replace(/\s+/g, " ").trim()).filter(Boolean);
  }

  function normalizeWorks(rows) {
    return (Array.isArray(rows) ? rows : []).map((w) => ({
      id: w.id,
      title: w.title || "",
      type: w.type || "مانهوا",
      genres: normalizeGenres(w.genres),
      rating: Number(w.rating || 0),
      status: w.status || "مستمر",
      desc: w.description || w.desc || "",
      chapters: Number(w.chapter_count || w.chapters || 0),
      cover: w.cover_url || w.cover || "",
      sort_order: Number(w.sort_order || 0),
      source_updated_at: w.source_updated_at || null
    }));
  }

  function publishWorks(rows, preserveLoadedChapters = true) {
    const oldById = new Map(latestRows.map((work) => [String(work.id), work]));
    const next = normalizeWorks(rows).map((work) => {
      const old = oldById.get(String(work.id));
      if (preserveLoadedChapters && Array.isArray(old?.publishedChapters)) {
        work.publishedChapters = old.publishedChapters;
      }
      return work;
    });
    latestRows = next;
    window.GALAXITE_SET_WORKS?.(next);
    window.GALAXITE_ENGAGEMENT?.hydrateWorkRatings?.(next);
    return next;
  }

  function seedCachedWorks() {
    const cached = readJson(WORKS_CACHE_KEY, null);
    if (!cached || !Array.isArray(cached.rows) || !cached.rows.length) return false;
    publishWorks(cached.rows, false);
    state("ready");
    return true;
  }

  function seedChapterCache() {
    const cached = readJson(CHAPTER_CACHE_KEY, []);
    if (!Array.isArray(cached)) return;
    for (const item of cached) {
      if (!item?.id || !Array.isArray(item.rows)) continue;
      chapterCache.set(String(item.id), {
        rows: item.rows,
        savedAt: Number(item.savedAt || 0)
      });
    }
  }

  function persistChapterCache() {
    const items = [...chapterCache.entries()]
      .sort((a, b) => b[1].savedAt - a[1].savedAt)
      .slice(0, MAX_CHAPTER_CACHE_WORKS)
      .map(([id, value]) => ({ id, rows: value.rows, savedAt: value.savedAt }));
    writeJson(CHAPTER_CACHE_KEY, items);
  }

  function attachChapters(workId, rows) {
    const work = latestRows.find((item) => String(item.id) === String(workId));
    if (work) work.publishedChapters = rows;
    return rows;
  }

  async function fetchWorkChapters(workId) {
    const db = await getClient();
    if (!db) throw new Error("Supabase client unavailable.");

    const pageSize = 1000;
    let offset = 0;
    const rows = [];
    while (true) {
      const result = await db.from("site_chapters")
        .select("id,work_id,chapter_number,title,display_title,source_published_at,is_premium,created_at,source_url")
        .eq("work_id", String(workId))
        .eq("is_published", true)
        .order("chapter_number", { ascending: false })
        .range(offset, offset + pageSize - 1);
      if (result.error) throw result.error;
      const batch = Array.isArray(result.data) ? result.data : [];
      rows.push(...batch.map((chapter) => ({
        id: chapter.id,
        chapter_number: Number(chapter.chapter_number),
        title: chapter.title || "",
        display_title: chapter.display_title || null,
        source_published_at: chapter.source_published_at || null,
        is_premium: Boolean(chapter.is_premium),
        created_at: chapter.created_at || null,
        source_url: chapter.source_url || null
      })));

      // Attach separately verified source variants so readers can choose
      // Arabic first and English second without mixing their page URLs.
      if (rows.length) {
        try {
          const chapterIds = rows.map((chapter) => String(chapter.id));
          const links = [];
          for (let index = 0; index < chapterIds.length; index += 250) {
            const batchIds = chapterIds.slice(index, index + 250);
            const { data: sourceLinks, error: linksError } = await db.from("site_chapter_source_links")
              .select("id,chapter_id,source_id,source_url,content_language,access_status,source_metadata")
              .in("chapter_id", batchIds);
            if (linksError) throw linksError;
            if (Array.isArray(sourceLinks)) links.push(...sourceLinks);
          }
          const sourceIds = [...new Set(links.map((link) => link.source_id).filter(Boolean))];
          let sources = [];
          if (sourceIds.length) {
            const { data, error } = await db.from("site_content_sources")
              .select("id,adapter_key,enabled,authorization_status")
              .in("id", sourceIds);
            if (error) throw error;
            sources = Array.isArray(data) ? data : [];
          }
          const sourceById = new Map(sources.map((source) => [String(source.id), source]));
          const byChapter = new Map();
          for (const link of links) {
            const source = sourceById.get(String(link.source_id));
            const language = String(link.content_language || "").toLowerCase();
            if (!["ar", "en"].includes(language) ||
                link.access_status === "locked" ||
                link.source_metadata?.access_hint === "locked" ||
                source?.enabled !== true ||
                source?.authorization_status !== "authorized") continue;
            const variant = {
              sourceLinkId: String(link.id),
              language,
              sourceUrl: link.source_url || "",
              adapter: String(source.adapter_key || "")
            };
            const list = byChapter.get(String(link.chapter_id)) || [];
            list.push(variant);
            byChapter.set(String(link.chapter_id), list);
          }
          for (const chapter of rows) {
            let variants = byChapter.get(String(chapter.id)) || [];
            // Older Asura chapters may predate source-link rows, while Arabic
            // variants may already exist for the same canonical chapter.
            if (chapter.source_url && !variants.some((variant) => variant.language === "en")) {
              variants.push({ sourceLinkId: "", language: "en", sourceUrl: chapter.source_url, adapter: "asura_scans" });
            }
            variants.sort((a, b) => (a.language === "ar" ? 0 : 1) - (b.language === "ar" ? 0 : 1));
            chapter.sourceVariants = variants;
          }
        } catch (sourceError) {
          console.warn("Chapter source variants unavailable; keeping chapter metadata.", sourceError);
          for (const chapter of rows) {
            chapter.sourceVariants = chapter.source_url
              ? [{ sourceLinkId: "", language: "en", sourceUrl: chapter.source_url, adapter: "asura_scans" }]
              : [];
          }
        }
      }
      if (batch.length < pageSize) break;
      offset += pageSize;
    }

    chapterCache.delete(String(workId));
    chapterCache.set(String(workId), { rows, savedAt: Date.now() });
    persistChapterCache();
    attachChapters(workId, rows);
    window.dispatchEvent(new CustomEvent("galaxite:work-chapters-updated", {
      detail: { workId: String(workId) }
    }));
    return rows;
  }

  function getCachedWorkChapters(workId) {
    const cached = chapterCache.get(String(workId));
    if (!cached) return null;
    chapterCache.delete(String(workId));
    chapterCache.set(String(workId), cached);
    attachChapters(workId, cached.rows);
    return cached.rows;
  }

  function getWorkChapters(workId) {
    const key = String(workId);
    const cached = chapterCache.get(key);
    if (cached) {
      attachChapters(key, cached.rows);
      // Serve cached chapters immediately. Refresh old entries without blocking
      // the page the visitor is currently reading.
      if (Date.now() - cached.savedAt > CHAPTER_CACHE_TTL) {
        refreshWorkChapters(key).catch((error) => console.warn("Chapter metadata refresh failed.", error));
      }
      return Promise.resolve(cached.rows);
    }
    if (chapterPromises.has(key)) return chapterPromises.get(key);
    const promise = fetchWorkChapters(key).finally(() => chapterPromises.delete(key));
    chapterPromises.set(key, promise);
    return promise;
  }

  function refreshWorkChapters(workId) {
    const key = String(workId);
    if (chapterPromises.has(key)) return chapterPromises.get(key);
    const promise = fetchWorkChapters(key).finally(() => chapterPromises.delete(key));
    chapterPromises.set(key, promise);
    return promise;
  }

  async function refresh() {
    if (refreshPromise) return refreshPromise;
    refreshPromise = (async () => {
      try {
        const db = await getClient();
        if (!db) throw new Error("Supabase client unavailable.");
        const pageSize = 1000;
        let offset = 0;
        const workRows = [];
        while (true) {
          const result = await db.from("site_works")
            .select("id,title,type,genres,rating,status,description,chapter_count,cover_url,sort_order,source_updated_at")
            .eq("is_published", true)
            .order("sort_order", { ascending: true })
            .range(offset, offset + pageSize - 1);
          if (result.error) throw result.error;
          const batch = Array.isArray(result.data) ? result.data : [];
          workRows.push(...batch);
          if (batch.length < pageSize) break;
          offset += pageSize;
        }

        const rows = publishWorks(workRows);
        writeJson(WORKS_CACHE_KEY, { rows, savedAt: Date.now() });
        state("ready");
        catalogUpdated();
        return rows;
      } catch (error) {
        console.error("Galaxite catalog refresh failed.", error);
        if (latestRows.length) {
          // A temporary outage must not blank a catalog already on screen.
          state("ready");
          return latestRows;
        }
        state("error", "تعذر الاتصال بقاعدة البيانات.");
        return [];
      } finally {
        refreshPromise = null;
      }
    })();
    return refreshPromise;
  }

  async function getLatestChapters(limit = 60) {
    try {
      const db = await getClient();
      if (!db) return [];
      const { data, error } = await db.from("site_chapters")
        .select("work_id,chapter_number,title,display_title,source_published_at")
        .eq("is_published", true)
        .not("source_published_at", "is", null)
        .order("source_published_at", { ascending: false, nullsFirst: false })
        .limit(limit);
      if (error) throw error;
      return Array.isArray(data) ? data : [];
    } catch (error) {
      console.warn("Latest chapter metadata unavailable.", error);
      return [];
    }
  }

  async function getWorkLatestChapters(workId, limit = 2) {
    try {
      const db = await getClient();
      if (!db) return [];
      const safeLimit = Math.max(2, Math.min(3, Number(limit) || 2));
      const { data, error } = await db.from("site_chapters")
        .select("work_id,chapter_number,title,display_title,source_published_at")
        .eq("work_id", String(workId))
        .eq("is_published", true)
        .not("source_published_at", "is", null)
        .order("source_published_at", { ascending: false, nullsFirst: false })
        .limit(safeLimit);
      if (error) throw error;
      return Array.isArray(data) ? data : [];
    } catch (error) {
      console.warn("Work latest chapter metadata unavailable.", error);
      return [];
    }
  }

  function readPageUrlCache(key) {
    const all = readJson(PAGE_URL_CACHE_KEY, {});
    const entry = all && typeof all === "object" ? all[key] : null;
    if (!entry || !Array.isArray(entry.urls) || Date.now() - Number(entry.savedAt || 0) > PAGE_URL_CACHE_TTL) return null;
    return entry.urls;
  }

  function savePageUrlCache(key, urls) {
    const all = readJson(PAGE_URL_CACHE_KEY, {});
    const next = all && typeof all === "object" ? all : {};
    next[key] = { savedAt: Date.now(), urls };
    const keep = Object.entries(next)
      .sort((a, b) => Number(b[1]?.savedAt || 0) - Number(a[1]?.savedAt || 0))
      .slice(0, 12);
    writeJson(PAGE_URL_CACHE_KEY, Object.fromEntries(keep));
  }

  async function getChapterPages(workId, chapterNumber, chapterId = null, forceRefresh = false) {
    try {
      const cacheKey = String(chapterId || (String(workId) + ":" + String(chapterNumber)));
      if (!forceRefresh) {
        const cachedUrls = readPageUrlCache(cacheKey);
        if (cachedUrls?.length) return cachedUrls;
      }

      const db = await getClient();
      if (!db) return [];
      let resolvedChapterId = chapterId;
      if (!resolvedChapterId) {
        const { data: chapter, error } = await db.from("site_chapters")
          .select("id,is_published")
          .eq("work_id", String(workId))
          .eq("chapter_number", Number(chapterNumber))
          .maybeSingle();
        if (error || !chapter?.is_published) return [];
        resolvedChapterId = chapter.id;
      }

      let urls = [];
      if (db.functions?.invoke) {
        // This existing project endpoint checks publication/source permissions,
        // reuses saved links, locks concurrent refreshes, and scrapes missing links.
        for (let attempt = 0; attempt < 8; attempt += 1) {
          const result = await db.functions.invoke("refresh-chapter-images", {
            body: { chapterId: resolvedChapterId }
          });
          if (!result.error && Array.isArray(result.data?.urls)) {
            urls = result.data.urls.filter((url) => typeof url === "string" && url.startsWith("https://"));
            break;
          }
          if (!result.error && result.data?.pending && attempt < 7) {
            await new Promise((resolve) => setTimeout(resolve, 900));
            continue;
          }
          if (result.error) console.warn("Asura chapter refresh unavailable; using saved page URLs.", result.error);
          break;
        }
      }

      if (!urls.length) {
        const { data, error } = await db.from("site_chapter_pages")
          .select("page_number,storage_path,image_url")
          .eq("chapter_id", String(resolvedChapterId))
          .order("page_number", { ascending: true });
        const pages = !error && Array.isArray(data) ? data : [];
        const resolved = await Promise.all(pages.map(async (page) => {
          if (page.image_url) return { page: page.page_number, url: page.image_url };
          if (!page.storage_path) return null;
          const { data: signed, error: signError } = await db.storage.from("galaxite-chapters")
            .createSignedUrl(page.storage_path, 3600);
          return signError ? null : { page: page.page_number, url: signed?.signedUrl || "" };
        }));
        urls = resolved.filter((item) => item?.url)
          .sort((a, b) => a.page - b.page)
          .map((item) => item.url);
      }
      if (urls.length) savePageUrlCache(cacheKey, urls);
      return urls;
    } catch (error) {
      console.warn("Chapter pages unavailable.", error);
      return [];
    }
  }

  async function getChapterPageNumbers(workId, chapterNumber, chapterId = null) {
    const db = await getClient();
    if (!db) throw new Error("catalog_unavailable");

    let resolvedChapterId = chapterId;
    if (!resolvedChapterId) {
      const { data: chapter, error } = await db.from("site_chapters")
        .select("id,is_published")
        .eq("work_id", String(workId))
        .eq("chapter_number", Number(chapterNumber))
        .maybeSingle();
      if (error || !chapter?.is_published) throw new Error("published_chapter_not_found");
      resolvedChapterId = chapter.id;
    }

    const validatePageNumbers = (values) => {
      const numbers = (Array.isArray(values) ? values : [])
        .map((value) => Number(value))
        .sort((a, b) => a - b);
      if (
        numbers.length > 200 ||
        numbers.some((number, index) => !Number.isSafeInteger(number) || number !== index + 1)
      ) {
        throw new Error("chapter_page_order_invalid");
      }
      return numbers;
    };

    const readNumbers = async () => {
      const { data, error } = await db.from("site_chapter_pages")
        .select("page_number")
        .eq("chapter_id", String(resolvedChapterId))
        .order("page_number", { ascending: true });
      if (error) return null;
      return validatePageNumbers((Array.isArray(data) ? data : []).map((row) => row.page_number));
    };

    // Ask the Edge Function first so it can prefer a newly enabled Arabic
    // source over an older cached Asura page list.
    if (db.functions?.invoke) {
      for (let attempt = 0; attempt < 24; attempt += 1) {
        const result = await db.functions.invoke("refresh-chapter-images", {
          body: { chapterId: String(resolvedChapterId), metadataOnly: true }
        });
        if (!result.error && Array.isArray(result.data?.pageNumbers) && result.data.pageNumbers.length) {
          return validatePageNumbers(result.data.pageNumbers);
        }
        if (result.error) {
          const status = Number(
            result.error?.context?.status ||
            result.error?.status ||
            0
          );
          // A definitive "no public source" response must not fall back to
          // stale page rows that may belong to a disabled source.
          if (status === 403 || status === 422) {
            throw new Error("chapter_source_unavailable");
          }
          break;
        }
        if (result.data?.pending && attempt < 23) {
          await new Promise((resolve) => setTimeout(resolve, 900));
          continue;
        }
        break;
      }
    }

    const cachedNumbers = await readNumbers();
    if (!cachedNumbers || !cachedNumbers.length) throw new Error("chapter_pages_not_found");
    return cachedNumbers;
  }

  async function getSourceChapterPages(chapterId, sourceLinkId = "", language = "ar") {
    if (typeof chapterId !== "string" || !chapterId) throw new Error("chapter_id_missing");
    const db = await getClient();
    if (!db?.functions?.invoke) throw new Error("source_reader_unavailable");
    const body = { chapterId, originalOnly: true, contentLanguage: language };
    if (sourceLinkId) body.sourceLinkId = String(sourceLinkId);
    const result = await db.functions.invoke("refresh-chapter-images", { body });
    if (result.error) throw result.error;
    const urls = Array.isArray(result.data?.urls)
      ? result.data.urls.filter((url) => typeof url === "string" && url.startsWith("https://"))
      : [];
    if (!urls.length) throw new Error("source_pages_unavailable");
    return urls;
  }

  async function getTranslatedChapterPage(chapterId, pageNumber, signal) {
    const config = window.AUTH_CONFIG?.supabase;
    if (!config?.url || !config?.anonKey) throw new Error("translation_not_configured");
    if (typeof chapterId !== "string" || !chapterId) throw new Error("chapter_id_missing");
    const number = Number(pageNumber);
    if (!Number.isSafeInteger(number) || number < 1 || number > 200) {
      throw new Error("invalid_page_number");
    }

    const endpoint = config.url.replace(new RegExp("/+$"), "") + "/functions/v1/translate-chapter-page";
    const response = await fetch(endpoint, {
      method: "POST",
      mode: "cors",
      credentials: "omit",
      cache: "no-store",
      referrerPolicy: "no-referrer",
      signal,
      headers: {
        "apikey": config.anonKey,
        "Content-Type": "application/json",
        "Accept": "application/json",
      },
      body: JSON.stringify({ chapterId, pageNumber: number }),
    });
    if (!response.ok) {
      let code = "translation_page_unavailable";
      try {
        const payload = await response.json();
        if (typeof payload?.error === "string") code = payload.error;
      } catch { /* The status remains the fallback signal. */ }
      const error = new Error(code);
      error.code = code;
      error.status = response.status;
      const retryAfterSeconds = Number(response.headers.get("Retry-After"));
      error.retryAfterMs = Number.isFinite(retryAfterSeconds)
        ? Math.max(0, Math.min(15000, retryAfterSeconds * 1000))
        : 0;
      throw error;
    }

    const responseType = (response.headers.get("content-type") || "")
      .split(";")[0].trim().toLowerCase();
    if (["image/png", "image/jpeg", "image/webp", "image/avif"].includes(responseType)) {
      const originalArabicBlob = await response.blob();
      if (originalArabicBlob.size < 1 || originalArabicBlob.size > 18 * 1024 * 1024) {
        throw new Error("translation_response_invalid");
      }
      return originalArabicBlob;
    }

    let payload;
    try {
      payload = await response.json();
    } catch {
      throw new Error("translation_response_invalid");
    }
    let signedUrl;
    try {
      signedUrl = new URL(payload?.imageUrl);
    } catch {
      throw new Error("translation_url_invalid");
    }
    if (
      signedUrl.protocol !== "https:" ||
      !(/^[a-f0-9]{32}\.r2\.cloudflarestorage\.com$/i).test(signedUrl.hostname) ||
      signedUrl.username || signedUrl.password || signedUrl.port || signedUrl.hash ||
      !/^\/[a-z0-9][a-z0-9-]{1,61}[a-z0-9]\/translated\/v1\//.test(signedUrl.pathname) ||
      !signedUrl.searchParams.has("X-Amz-Signature") ||
      !signedUrl.searchParams.has("X-Amz-Credential") ||
      signedUrl.searchParams.get("X-Amz-Expires") !== "300"
    ) throw new Error("translation_url_invalid");

    const imageResponse = await fetch(signedUrl.toString(), {
      method: "GET",
      mode: "cors",
      credentials: "omit",
      cache: "no-store",
      referrerPolicy: "no-referrer",
      signal,
    });
    if (!imageResponse.ok) throw new Error("translation_image_unavailable");
    const blob = await imageResponse.blob();
    if (blob.type.toLowerCase().split(";")[0].trim() !== "image/webp" ||
        blob.size < 1 || blob.size > 24 * 1024 * 1024) {
      throw new Error("translation_response_invalid");
    }
    return blob;
  }

  window.GALAXITE_DB_CATALOG = {
    refresh, getLatestChapters, getWorkLatestChapters, getChapterPages, getSourceChapterPages,
    getChapterPageNumbers, getTranslatedChapterPage,
    getCachedWorkChapters, getWorkChapters, refreshWorkChapters
  };

  const hasCachedWorks = seedCachedWorks();
  seedChapterCache();
  if (!hasCachedWorks) state("loading");
  refresh();
})();
