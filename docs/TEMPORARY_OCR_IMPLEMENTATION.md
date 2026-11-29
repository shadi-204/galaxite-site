# Galaxite temporary OCR reader implementation

## Product decision

Mode A is selected: process pages on demand and return translated images to the reader without permanently storing original or processed page images. Font selection/custom lettering controls are out of scope for this phase.

## Data and storage boundary

- Existing chapter source URLs/page metadata may remain in the database; this feature must not upload page-image bytes or OCR-rendered image bytes to Supabase Storage.
- The worker may download one page at a time into a private temporary directory or memory for processing. Temporary files must be removed in a finally block and the worker must clean stale job directories on startup.
- Processed image responses are ephemeral. Use `Cache-Control: private, no-store` initially; do not put image bytes in localStorage, IndexedDB, a public CDN, or a persistent bucket.
- Never expose the Supabase service-role key or translation-provider keys to browser JavaScript.
- Do not log source image bytes, full signed URLs, OCR text containing sensitive content, or provider secrets.

## Request flow

1. Reader requests translated mode for a published chapter.
2. Browser calls an authenticated server endpoint with chapter ID and requested page range.
3. Server verifies chapter publication/access and obtains only the registered page URLs.
4. A private worker fetches and validates each source image, enforcing HTTPS, host allowlists, byte limits, MIME checks, page-count limits, and timeouts.
5. OCR detects text regions and returns text, language guess, confidence, and polygon coordinates. Low-confidence regions are flagged.
6. Translation provider translates approved OCR text to Arabic using chapter context/glossary. Provider access is configured server-side through environment secrets and an adapter interface.
7. Text masks are generated and an inpainting provider removes source lettering. If cleanup is uncertain or fails, preserve the original page and flag it rather than producing a damaged image.
8. Arabic text is rendered with a temporary default system font and RTL shaping. Custom font selection and detailed typography controls are deferred.
9. Worker streams the processed page to the reader. It must not upload page bytes to persistent storage.
10. Temporary input/output files are deleted regardless of success or failure.

## Reader UX

- Arabic translated pages are the reader's default and only normal reading view; do not show source-language pages first and do not require a Translate button or mode switch.
- When a reader opens a chapter, start translated-page processing automatically for the pages being loaded (and continue progressively as the reader scrolls).
- While a page is processing, show a clear Arabic loading state/placeholder in its place. Never flash or briefly reveal the English/Korean source page as the normal fallback.
- If a page fails, show a clear Arabic error state with an automatic bounded retry; do not silently show the untranslated source page as if it were translated.
- Preserve page order and reader navigation, and do not claim a chapter is fully translated until every page has a successful result.
- Keep source images available only to the processing pipeline and authorized troubleshooting/review paths, not as the reader's default display.

## Initial implementation milestones

1. Add a server-side processing API and a private worker boundary.
2. Benchmark OCR on the existing 88-page sample using PaddleOCR PP-OCRv5 Korean (Korean + English); Tesseract output must not be used for automatic lettering.
3. Add provider interfaces for translation, inpainting, and Arabic rendering. No provider key or model weight belongs in Git.
4. Integrate automatic translated-page loading into the existing reader; no Translate button or original/translated toggle in the normal reader UX.
5. Add tests for numeric page order, coordinate preservation, low-confidence handling, cleanup on exceptions, no persistent image upload, and reader fallback.

## Acceptance criteria

- No original or processed page image bytes are written to Supabase Storage or another persistent image store by the OCR feature.
- Temporary files are deleted after each page/job and stale temporary files are cleaned after worker restart.
- OCR regions retain original-page coordinates and confidence.
- Low-confidence OCR, failed translation, failed inpainting, or text overflow never auto-publishes or silently damages the page.
- The normal reader exposes translated Arabic pages only; there is no original/translated toggle.
- Existing reader behavior remains unchanged when translated mode is not enabled.

## Current implementation status

- The approved scope and Arabic-only reader behavior are documented.
- A first worker-side foundation now exists in `worker/temporary_ocr_pipeline.py`: it validates one image payload, preserves OCR polygons/confidence, requires translation, inpainting, and lettering providers, rejects low-confidence/empty stages, and removes intermediate files through a temporary-directory context.
- Lightweight unit tests and a dedicated GitHub Actions test workflow were added. Their result must be checked in Actions before calling the tests verified.
- The PaddleOCR adapter and optional Argos adapter are present. Optional local LaMa ONNX inpainting and Pillow/RAQM Arabic lettering providers now exist in `worker/temporary_ocr_providers.py`; they require a separately installed model/font and are not configured on a live worker.
- There is no authenticated chapter-processing API, no trusted page-URL resolver for this pipeline, and no reader integration yet. The existing reader still displays its current source-page flow.
- No 88-page sample archive or page images are present in the repository tree, so an actual OCR benchmark cannot be run from repository contents.
- This is not deployed and must not be described as a working automatic translator. Continue only on `feature/temporary-ocr-reader`; do not merge or publish without explicit approval.


## Offline translation provider note

Argos Translate is the initial no-API-key provider candidate. The published package
index contains Korean→English and English→Arabic model pairs, so the worker can use
a two-hop offline route for Korean dialogue and a direct English→Arabic route for
English text. The model packages are separate downloads and are not installed by
the lightweight test workflow. If either package is missing, processing fails
closed. This is a practical baseline, not a claim of professional translation
quality.


## Additional fail-closed checks

The page processor now rejects non-finite/out-of-range OCR confidence, polygons
outside the source page coordinate system, malformed polygons, and excessive
region counts. It checks intermediate/output file sizes before loading the bytes
into memory. Pages without confirmed OCR regions remain an error rather than
being passed through unchanged, because that could expose untranslated source
lettering to the Arabic-only reader.


## Optional provider implementation update

- `LaMaONNXInpaintingProvider` now accepts a preloaded ONNX Runtime session, builds per-region square crops, dilates OCR polygons, zeros the masked input pixels, and composites only the mask back onto the source page. It expects the documented 512×512 image/mask tensors and handles the selected model's 0–255 output.
- `PillowArabicLetteringProvider` requires Pillow RAQM and an explicit Arabic font path. It wraps and fits Arabic text using RTL shaping and fails closed when a word or full translation cannot fit.
- The chosen candidate model is the Apache-2.0 `sapienkit/LaMa-ONNX` export. Its model card documents a 208 MB `lama_fp32.onnx` file, the tensor contract, SHA-256, and Places2 CC-BY 4.0 attribution. Model weights are not downloaded by CI or committed to Git.
- Noto Sans Arabic is the suggested temporary system font; the font package is installed only in the CI test runner and must be installed separately on any private worker.
- CI exposed two real test failures during integration: the Arabic fixture was too narrow and the mask test used a bad sample coordinate. Both fixtures were corrected. The earlier 29-test baseline passed, then provider hardening added checks for exact LaMa output dimensions, oversized OCR regions, and invalid lettering boxes. GitHub Actions run `46185858355` on commit `bd13ebdb9945aac01e64886bdd4faafab5eefdd3` completed successfully: syntax checks passed and all 33 worker unit tests passed. A follow-up cleanup removed the Pillow deprecation warnings. GitHub Actions run `46185934107` on the latest docs commit completed successfully: syntax checks passed, all 33 worker unit tests passed, and the test log contains no Pillow `getdata()` deprecation warning. This verifies adapter behavior with fake ONNX sessions, not visual quality with real model weights.
- These are tested provider adapters, not a validated end-to-end image quality result. No real manga pages have been benchmarked with the selected LaMa weights, and OCR polygons alone do not reliably identify the interior of a speech bubble. The providers remain disconnected from the public reader.


## Private byte-only processing API (not deployed)

`worker/temporary_ocr_api.py` adds a small standard-library HTTP boundary for a
separate private worker. It accepts only authenticated image bytes at
`POST /v1/process-page`; it has no URL-fetch, chapter-ID, redirect, or generic
proxy endpoint. It enforces a request-size limit, a bounded concurrency limit,
and `Cache-Control: private, no-store` on success and error responses. It does
not write input or output image bytes to Supabase Storage or a CDN.

The worker loads only local PaddleOCR detection/recognition model directories,
a local LaMa ONNX file, a local BubblePop ONNX file, and a local Arabic font
path supplied through server environment variables. It does not download model
weights at startup. The API
token is read only from `GALAXITE_OCR_API_TOKEN` and must be at least 32
characters; never place it in browser code or Git. The worker is deliberately
single-page-at-a-time on CPU, applies a 30-second request-body read timeout, and
does not log request headers or page content.

The private worker requires these environment values (paths must already
exist on the worker; startup never downloads models):
- `GALAXITE_OCR_API_TOKEN`: random secret of at least 32 characters
- `GALAXITE_LAMA_MODEL`: local LaMa ONNX file
- `GALAXITE_BUBBLE_MODEL`: local BubblePop ONNX file
- `GALAXITE_OCR_DET_MODEL_DIR` and `GALAXITE_OCR_REC_MODEL_DIR`: local PaddleOCR model directories
- `GALAXITE_ARABIC_FONT`: local Noto Sans Arabic font file
- `GALAXITE_OCR_MAX_CONCURRENT=1`: CPU worker concurrency (the service rejects higher values)

Argos Korean→English and English→Arabic packages must also be installed on the
worker. The GitHub test workflow uses fake ONNX sessions and does not download
any of these models or language packages.

GitHub Actions run `46186248653` passed on commit
`ab7b9cd8b84c563b8289e13fcc5981edcac93e94`: Python syntax checks passed and
all worker tests passed at that checkpoint, including HTTP authentication, byte limits,
no-store responses, unsupported methods/paths, generic error handling, and the
strict lettering-box gate. The same CI workflow now also applies the rate-limit migration to an
ephemeral PostgreSQL 17 service, checks the atomic 2-allow/3rd-deny behavior
and service-role-only grants, and runs Deno typechecking for the Supabase
gateway. Run `46187676918` on commit
`c11ca796cf555decbec937246ff15f29240f157e` passed all 45 Python tests,
the PostgreSQL migration/privilege checks, and the Edge Function typecheck.
This run includes the bounded streaming JSON request reader and the public
gateway's explicit denial of premium chapters until subscription checks exist.

**Bubble-box stage added, real-page QA still pending:** the worker now has a
BubblePop ONNX adapter (Apache-2.0, about 1.82 MiB) that segments speech-bubble
interiors, matches OCR regions to a bubble, and derives a rectangle fully inside
that mask. Multiple OCR lines assigned to one bubble are combined into one
Arabic text block. A region that does not match a bubble is rejected; there is
no fallback to the old expanded-OCR-box heuristic. The model weights have not
been downloaded and the adapter has only synthetic-session tests so far. It
must be benchmarked visually on real Galaxite pages before the worker is enabled.

This endpoint is not exposed directly to the public reader. The separate
Supabase gateway described below performs chapter authorization, trusted page
URL resolution, host allowlisting, bounded image fetching, and private-token
forwarding. Do not let a browser submit arbitrary URLs or chapter identifiers
directly to the worker.


## Supabase page gateway (not deployed)

`supabase/functions/translate-chapter-page/index.ts` is the trusted gateway
for the private worker. The browser sends only a chapter UUID and page number.
The Edge Function checks that both the chapter and its work are published,
blocks `is_premium=true` chapters until subscription identity checks are
implemented, loads the registered page URL from `site_chapter_pages`, and
accepts only HTTPS images from the exact Asura chapter-image CDN host/path. It rejects
redirects, unsupported MIME types, and oversized source/output bodies.

The function forwards the fetched image bytes to the private worker with the
server-only bearer token, then streams the returned WebP bytes to the reader.
The worker wait is capped at 115 seconds to stay below Supabase Free's current
150-second Edge Function wall-clock/idle limits.
It does not write image bytes to Storage, a database, or a CDN, and both gateway
and worker responses use no-store cache headers. The browser never receives the
worker URL or secret.

A database-backed rate limiter stores only a keyed HMAC-SHA-256 digest of the caller IP (using the server-only service key)
and allows at most 40 page requests per minute per digest. Its table has RLS
enabled and explicit privileges are granted only to `service_role`; the RPC
uses invoker privileges and is executable only by `service_role`. Apply
`20261128195000_temporary_ocr_gateway_rate_limits.sql` before deploying the
function. The function-specific `verify_jwt = false` setting is intentional
because published chapters are publicly readable; the function performs its
own public-key, publication, host-allowlist, and rate-limit checks. Do not
remove those checks.

Required Edge Function secrets/configuration:
- `GALAXITE_OCR_WORKER_URL`: HTTPS base URL of the private worker
- `GALAXITE_OCR_API_TOKEN`: same random 32+ character secret configured on the worker
- `SUPABASE_SECRET_KEYS` (preferred) or legacy `SUPABASE_SERVICE_ROLE_KEY`: server-side database key; new `sb_secret` keys are sent on `apikey` only
- `SUPABASE_PUBLISHABLE_KEYS` (preferred) or `GALAXITE_PUBLIC_KEY`: public project key checked by the gateway

The gateway and migration are committed only to the development branch. They
have not been deployed, and the reader has not been modified to call them.


## Real model smoke-test checkpoint (2026-11-29)

GitHub Actions run [46196302148](https://github.com/shadi-204/galaxite-site/actions/runs/46196302148) completed successfully on development commit `3712563e69ea37eb345c9b7db21e63e89e4dd0e2`. The run downloaded LaMa and BubblePop into the ephemeral GitHub runner, verified the LaMa SHA-256, installed the Argos Korean→English and English→Arabic packages, initialized PaddleOCR, and completed CPU inference with both ONNX models. Argos passed direct English→Arabic and two-hop Korean→English→Arabic checks. PaddleOCR detected 3 text regions on a generated synthetic English test image. The model files were removed at the end of the job; no manga page, model weight, or processed image was committed or uploaded as an artifact.

This is a real-weight/runtime smoke test, not an end-to-end manga translation or visual-quality benchmark. In particular, it does not yet prove that BubblePop finds every bubble in Galaxite artwork, that LaMa restores real page backgrounds cleanly, or that Arabic text fits each bubble. The 45-test worker/gateway suite also passed in run `46196302126`.

A follow-up explicitly marked development-branch CI run `46196701399` is currently executing the same model smoke test alongside the unit/security suite. Its result must be checked before treating the latest commit as verified.


## Real-model synthetic page integration test (2026-11-29)

GitHub Actions run [46196972207](https://github.com/shadi-204/galaxite-site/actions/runs/46196972207) passed the full real-weight single-page pipeline on an ephemeral Linux CPU runner. The test generated a comic-style speech balloon in a temporary directory, ran PaddleOCR, Argos English-to-Arabic translation, LaMa ONNX inpainting, BubblePop speech-bubble matching, and Pillow/RAQM Arabic lettering, then validated WebP output with unchanged dimensions. BubblePop matched one bubble and the Arabic lettering stage passed. The synthetic page and processed output were not uploaded as artifacts and were deleted with the temporary directory. LaMa and BubblePop model files were removed at the end of the job.

This verifies that the selected components can complete one synthetic page together. It is not a visual-quality benchmark on licensed Galaxite pages, does not prove every real bubble shape is detected, and does not establish long-chapter throughput.

## Arabic-only reader integration (development branch, not deployed)

- The reader now asks the catalog only for ordered page numbers and requests each translated WebP page from the Supabase page gateway.
- Original page URLs are not inserted into the reader DOM or returned to the browser by the new page-number method.
- Pages load progressively near the viewport. Requests are serialized to match the CPU worker's single-page concurrency.
- The normal reader shows Arabic loading/error states only. It never falls back to the original image. Each page receives one automatic retry and one user-triggered retry.
- Translated image bytes are held in memory as Blob URLs only. Requests are sent with no-store semantics; Blob URLs are revoked and pending requests aborted when leaving the chapter.
- Page numbering must be a complete 1..N sequence within the gateway's 200-page limit. An incomplete or invalid sequence fails the chapter rather than silently omitting a page.

This is front-end code integration only. The private worker, Supabase function, secrets, and rate-limit migration have not been deployed or configured live. Until those services are deployed and tested on a real licensed page, the public website is not an active automatic Arabic translator.


### Source-image URL privacy and Storage compatibility

The reader's page-discovery request now uses `metadataOnly: true` with the existing chapter-image refresh function. In this mode, that function returns only ordered page numbers, not original CDN URLs or signed Storage URLs. Existing non-reader uses retain their prior URL response when they do not request metadata-only mode.

The translation gateway can fetch either an allowlisted Asura CDN image URL or an existing private object in the `galaxite-chapters` Storage bucket using its server-side project key. It validates the object path and reads the image only for in-memory processing; it does not write the original or translated page bytes to Storage.


## Updated storage decision — 2026-11-29

The earlier temporary-only Mode A decision is superseded for the next implementation
phase. The approved product direction is now persistent **on-demand translated-page
storage**: translate only pages requested by readers, store only successful Arabic
WebP outputs in a private Cloudflare R2 bucket, and reuse those outputs for later
readers. Do not bulk-process the 40,000+ chapter catalogue.

Supabase Postgres stores cache metadata and processing leases only; it does not
store translated image bytes. Original chapter images remain in their existing
source/storage location. The reader must continue to fail closed and must never
show an untranslated original page as a successful fallback.

The cache metadata migration and architecture are documented in
`supabase/migrations/20261129010000_persistent_translated_page_cache.sql` and
`docs/PERSISTENT_TRANSLATION_STORAGE_DESIGN.md`. This is repository preparation:
the migration is not applied to the live database, no R2 bucket/credentials have
been created, and the current gateway still returns temporary output until the
R2 adapter, cache-hit/miss flow, tests, and deployment approval are complete.
