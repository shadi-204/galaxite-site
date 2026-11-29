/* Original-source reader. OCR and AI translation are intentionally bypassed. */
(() => {
  function isAllowedOriginalImageUrl(raw) {
    try {
      const url = new URL(raw);
      if (url.protocol !== "https:" || url.username || url.password || url.port || url.hash) return false;
      if (url.hostname === "cdn.asurascans.com") return url.pathname.startsWith("/asura-images/chapters/");
      if (url.hostname === "cdn.olympustaff.com") return true;
      if (url.hostname === "storage.azorafly.com") return true;
      const projectUrl = new URL(window.AUTH_CONFIG?.supabase?.url || "");
      return url.hostname === projectUrl.hostname &&
        /^\/storage\/v1\/object\/(?:sign|authenticated)\/galaxite-chapters\//.test(url.pathname);
    } catch {
      return false;
    }
  }

  function showState(host, title, detail, retry) {
    const box = document.createElement("div");
    box.className = "reader-empty gx-reader-state";
    box.setAttribute("role", "status");
    const heading = document.createElement("b");
    heading.textContent = title;
    box.appendChild(heading);
    if (detail) {
      const paragraph = document.createElement("p");
      paragraph.textContent = detail;
      box.appendChild(paragraph);
    }
    if (retry) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "cta alt";
      button.textContent = "حاول مرة أخرى";
      button.addEventListener("click", retry, { once: true });
      box.appendChild(button);
    }
    host.replaceChildren(box);
  }

  window.GALAXITE_INIT_TRANSLATED_READER = function (work, chapterNumber, pageBox, sourceLinkId = "", language = "ar") {
    let disposed = false;
    let retryUsed = false;
    const chapterNum = Number(chapterNumber);
    const chapterRow = Array.isArray(work?.publishedChapters)
      ? work.publishedChapters.find((item) =>
          Number(item.chapter_number !== undefined ? item.chapter_number : item.number) === chapterNum
        )
      : null;
    const chapterId = chapterRow?.id ? String(chapterRow.id) : "";
    const catalog = window.GALAXITE_DB_CATALOG;

    function cleanup() {
      disposed = true;
    }

    async function start() {
      if (disposed) return;
      const languageLabel = language === "ar" ? "العربية" : "English";
      showState(pageBox, "جاري تحميل صفحات " + languageLabel + "...", "يتم عرض الصور الأصلية من المصدر دون OCR أو ترجمة آلية.");
      try {
        if (!chapterId || typeof catalog?.getSourceChapterPages !== "function") {
          throw new Error("original_source_reader_unavailable");
        }
        const urls = await catalog.getSourceChapterPages(chapterId, sourceLinkId, language);
        if (disposed) return;
        if (!Array.isArray(urls) || !urls.length) throw new Error("original_pages_unavailable");
        const fragment = document.createDocumentFragment();
        for (let index = 0; index < urls.length; index += 1) {
          const raw = urls[index];
          if (!isAllowedOriginalImageUrl(raw)) continue;
          const image = document.createElement("img");
          image.className = "gx-original-page";
          image.alt = (language === "ar" ? "صفحة " : "Page ") + (index + 1);
          image.decoding = "async";
          image.loading = index < 2 ? "eager" : "lazy";
          image.referrerPolicy = "no-referrer";
          image.src = raw;
          image.addEventListener("error", () => {
            image.classList.add("gx-original-page-error");
            image.alt = "تعذر تحميل الصفحة " + (index + 1);
          }, { once: true });
          fragment.appendChild(image);
        }
        if (!fragment.childNodes.length) throw new Error("no_allowed_original_pages");
        if (!disposed) pageBox.replaceChildren(fragment);
      } catch (error) {
        console.warn("Original chapter pages unavailable.", error);
        if (!disposed) {
          showState(
            pageBox,
            "تعذر تحميل صفحات الفصل.",
            "النسخة الأصلية لهذه اللغة غير متاحة حاليًا. جرّب مرة أخرى لاحقًا.",
            retryUsed ? null : () => {
              if (disposed || retryUsed) return;
              retryUsed = true;
              start();
            }
          );
        }
      }
    }

    if (!pageBox || !catalog) {
      showState(pageBox, "القارئ غير جاهز.", "تعذر تحميل بيانات الفصل.");
      return cleanup;
    }
    start();
    return cleanup;
  };
})();
