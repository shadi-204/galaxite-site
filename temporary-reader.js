/* Source-aware reader: prefer Arabic pages, but preserve the existing source reader as a fallback. */
(() => {
  function isAllowedOriginalImageUrl(raw) {
    try {
      const url = new URL(raw);
      if (url.protocol !== "https:" || url.username || url.password || url.port || url.hash) return false;
      if (url.hostname === "cdn.asurascans.com") return url.pathname.startsWith("/asura-images/chapters/");
      if (url.hostname === "cdn.olympustaff.com" || url.hostname === "storage.azorafly.com") return true;
      const projectUrl = new URL(window.AUTH_CONFIG?.supabase?.url || "");
      return url.hostname === projectUrl.hostname &&
        /^\/storage\/v1\/object\/(?:sign|authenticated)\/galaxite-chapters\//.test(url.pathname);
    } catch {
      return false;
    }
  }

  function showState(host, title, detail, retryLabel, retryAction) {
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
    if (retryLabel && typeof retryAction === "function") {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "cta alt";
      button.textContent = retryLabel;
      button.addEventListener("click", retryAction, { once: true });
      box.appendChild(button);
    }
    host.replaceChildren(box);
  }

  window.GALAXITE_INIT_TRANSLATED_READER = function (work, chapterNumber, pageBox) {
    let disposed = false;
    let observer = null;
    let running = false;
    let fallbackFrame = 0;
    let metadataRetryUsed = false;
    let originalFallbackNoticeShown = false;
    const queue = [];
    const pageElements = new Map();
    const pageStates = new Map();
    const controllers = new Set();
    const timers = new Set();
    const blobUrls = new Set();
    const manualRetryUsed = new Set();
    const chapterNum = Number(chapterNumber);
    const chapterRow = Array.isArray(work && work.publishedChapters)
      ? work.publishedChapters.find((item) =>
          Number(item.chapter_number !== undefined ? item.chapter_number : item.number) === chapterNum
        )
      : null;
    const chapterId = chapterRow && chapterRow.id ? String(chapterRow.id) : "";
    const catalog = window.GALAXITE_DB_CATALOG;

    function cleanup() {
      if (disposed) return;
      disposed = true;
      if (observer) observer.disconnect();
      observer = null;
      controllers.forEach((controller) => controller.abort());
      controllers.clear();
      timers.forEach((timer) => clearTimeout(timer));
      timers.clear();
      blobUrls.forEach((url) => URL.revokeObjectURL(url));
      blobUrls.clear();
      if (fallbackFrame) cancelAnimationFrame(fallbackFrame);
      window.removeEventListener("scroll", scanNearbyPages);
      window.removeEventListener("resize", scanNearbyPages);
      queue.length = 0;
    }

    function showMetadataError() {
      showState(
        pageBox,
        "تعذر تحميل صفحات الفصل.",
        "لم نتمكن من تجهيز بيانات الصفحات للترجمة العربية.",
        metadataRetryUsed ? "" : "حاول مرة أخرى",
        () => {
          if (disposed || metadataRetryUsed) return;
          metadataRetryUsed = true;
          start();
        }
      );
    }

    function showOriginalFallbackNotice() {
      if (originalFallbackNoticeShown || disposed) return;
      originalFallbackNoticeShown = true;
      const notice = document.createElement("div");
      notice.className = "gx-reader-state";
      notice.setAttribute("role", "status");
      notice.textContent = "الترجمة العربية غير جاهزة لهذا الفصل حاليًا؛ نعرض النسخة الأصلية مؤقتًا.";
      pageBox.prepend(notice);
    }

    function showLoading(element, pageNumber) {
      const box = document.createElement("div");
      box.className = "gx-page-loading";
      box.setAttribute("role", "status");
      box.textContent = "جاري تجهيز الصفحة " + pageNumber + " بالعربية...";
      element.replaceChildren(box);
    }

    function showPageError(element, pageNumber) {
      const box = document.createElement("div");
      box.className = "gx-page-error";
      box.setAttribute("role", "status");
      const heading = document.createElement("b");
      heading.textContent = "تعذر تحميل الصفحة " + pageNumber + ".";
      const paragraph = document.createElement("p");
      paragraph.textContent = manualRetryUsed.has(pageNumber)
        ? "النسخة العربية والنسخة الأصلية غير متاحتين حاليًا. حاول فتح الفصل لاحقًا."
        : "تعذر تحميل النسخة العربية أو الأصلية. يمكنك إعادة المحاولة مرة واحدة.";
      box.append(heading, paragraph);

      if (!manualRetryUsed.has(pageNumber)) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "cta alt";
        button.textContent = "إعادة المحاولة";
        button.addEventListener("click", () => {
          if (disposed || manualRetryUsed.has(pageNumber)) return;
          manualRetryUsed.add(pageNumber);
          enqueuePage(pageNumber, true);
        }, { once: true });
        box.appendChild(button);
      }
      element.replaceChildren(box);
    }

    function enqueuePage(pageNumber, manualRetry) {
      if (disposed) return;
      const current = pageStates.get(pageNumber);
      if (current === "loaded" || current === "queued" || current === "loading") return;
      if (current === "failed" && !manualRetry) return;
      pageStates.set(pageNumber, "queued");
      queue.push({ pageNumber, manualRetry: Boolean(manualRetry) });
      pumpQueue();
    }

    async function loadPage(task) {
      const pageNumber = task.pageNumber;
      const element = pageElements.get(pageNumber);
      if (!element || !element.isConnected || disposed) return;
      pageStates.set(pageNumber, "loading");
      showLoading(element, pageNumber);

      const maxAttempts = task.manualRetry ? 1 : 2;
      let succeeded = false;
      for (let attempt = 0; attempt < maxAttempts && !disposed; attempt += 1) {
        const controller = new AbortController();
        controllers.add(controller);
        const timer = setTimeout(() => controller.abort(), 140000);
        timers.add(timer);
        let objectUrl = "";
        try {
          let imageUrl = "";
          try {
            const blob = await catalog.getTranslatedChapterPage(
              chapterId,
              pageNumber,
              controller.signal
            );
            objectUrl = URL.createObjectURL(blob);
            blobUrls.add(objectUrl);
            imageUrl = objectUrl;
          } catch (translationError) {
            if (
              translationError?.status !== 503 ||
              typeof catalog.getChapterPages !== "function"
            ) throw translationError;
            const originalUrls = await catalog.getChapterPages(
              work.id || "",
              chapterNum,
              chapterId,
              true
            );
            const originalUrl = Array.isArray(originalUrls) ? originalUrls[pageNumber - 1] : "";
            if (!isAllowedOriginalImageUrl(originalUrl)) throw translationError;
            imageUrl = originalUrl;
            showOriginalFallbackNotice();
          }
          if (disposed) return;
          const image = document.createElement("img");
          image.alt = "صفحة " + pageNumber;
          image.decoding = "async";
          image.loading = pageNumber <= 2 ? "eager" : "lazy";
          await new Promise((resolve, reject) => {
            image.onload = resolve;
            image.onerror = () => reject(new Error("chapter_image_decode_failed"));
            image.src = imageUrl;
          });

          if (disposed || !element.isConnected) {
            if (objectUrl) {
              URL.revokeObjectURL(objectUrl);
              blobUrls.delete(objectUrl);
            }
            return;
          }
          element.replaceChildren(image);
          pageStates.set(pageNumber, "loaded");
          succeeded = true;
          break;
        } catch (error) {
          if (objectUrl) {
            URL.revokeObjectURL(objectUrl);
            blobUrls.delete(objectUrl);
          }
          if (disposed) return;
          if (attempt + 1 < maxAttempts) {
            const retryDelay = Number(error && error.retryAfterMs);
            await new Promise((resolve) => setTimeout(
              resolve,
              Number.isFinite(retryDelay) && retryDelay > 0 ? retryDelay : 900
            ));
          }
        } finally {
          clearTimeout(timer);
          timers.delete(timer);
          controllers.delete(controller);
        }
      }

      if (!succeeded && !disposed && element.isConnected) {
        pageStates.set(pageNumber, "failed");
        showPageError(element, pageNumber);
      }
    }

    async function pumpQueue() {
      if (running || disposed) return;
      running = true;
      try {
        while (queue.length && !disposed) {
          const task = queue.shift();
          await loadPage(task);
        }
      } finally {
        running = false;
        if (queue.length && !disposed) pumpQueue();
      }
    }

    function scanNearbyPages() {
      if (disposed || fallbackFrame || !pageBox.isConnected) return;
      fallbackFrame = requestAnimationFrame(() => {
        fallbackFrame = 0;
        const limit = window.innerHeight + 1400;
        pageElements.forEach((element, pageNumber) => {
          if (pageStates.get(pageNumber) !== "idle") return;
          const rect = element.getBoundingClientRect();
          if (rect.top < limit && rect.bottom > -1400) enqueuePage(pageNumber, false);
        });
      });
    }

    async function start() {
      if (disposed) return;
      showState(
        pageBox,
        "جاري تجهيز الفصل بالعربية...",
        "سنحاول تحميل النسخة العربية أولًا، وإذا تعذرت سنعرض النسخة الأصلية مؤقتًا."
      );
      try {
        const pageNumbers = await catalog.getChapterPageNumbers(
          work.id || "",
          chapterNum,
          chapterId
        );
        if (disposed) return;
        if (!Array.isArray(pageNumbers) || !pageNumbers.length) {
          throw new Error("chapter_pages_not_found");
        }

        pageElements.clear();
        pageStates.clear();
        originalFallbackNoticeShown = false;
        pageBox.replaceChildren();
        pageNumbers.forEach((pageNumber) => {
          const shell = document.createElement("section");
          shell.className = "gx-translated-page";
          shell.dataset.pageNumber = String(pageNumber);
          shell.setAttribute("aria-label", "صفحة " + pageNumber);
          pageElements.set(pageNumber, shell);
          pageStates.set(pageNumber, "idle");
          pageBox.appendChild(shell);
        });

        if ("IntersectionObserver" in window) {
          observer = new IntersectionObserver((entries) => {
            entries.forEach((entry) => {
              if (!entry.isIntersecting || disposed || !observer) return;
              observer.unobserve(entry.target);
              enqueuePage(Number(entry.target.dataset.pageNumber), false);
            });
          }, { root: null, rootMargin: "1400px 0px", threshold: 0 });
          pageElements.forEach((element) => observer.observe(element));
        } else {
          window.addEventListener("scroll", scanNearbyPages, { passive: true });
          window.addEventListener("resize", scanNearbyPages, { passive: true });
          scanNearbyPages();
        }

        // Begin the first page immediately; preload the next one into the
        // single-worker queue so CPU processing remains serialized.
        enqueuePage(pageNumbers[0], false);
        if (pageNumbers.length > 1) enqueuePage(pageNumbers[1], false);
      } catch {
        if (!disposed) showMetadataError();
      }
    }

    if (!pageBox || !chapterId ||
        !catalog ||
        typeof catalog.getChapterPageNumbers !== "function" ||
        typeof catalog.getTranslatedChapterPage !== "function") {
      showState(
        pageBox,
        "تعذر تشغيل الترجمة العربية لهذا الفصل.",
        "بيانات الفصل أو خدمة الترجمة غير مكتملة حاليًا."
      );
      return cleanup;
    }

    start();
    return cleanup;
  };
})();
