# Galaxite persistent translated-page storage design

## Decision

Replace the temporary-only output model with an on-demand persistent cache. The
40,000+ existing chapters are not bulk-translated or copied in advance. A page is
processed only when a reader requests it for the first time. A successful Arabic
WebP is written to a private Cloudflare R2 bucket and reused by later readers.

Telegram is not a production image origin. It is not designed to provide the
object-storage, cache-control, lifecycle, observability, and delivery guarantees
needed by the reader.

## Responsibilities

- Supabase Postgres: chapter/page metadata and translation-cache state only.
  It does not store image bytes.
- Private Cloudflare R2 bucket: translated WebP objects only. Original chapter
  assets remain in their existing source/storage location.
- OCR worker: performs one-page processing. It is independently replaceable:
  a metered cloud worker can be used initially and a monthly VPS/GPU server later.
- Reader/CDN: serves only ready translated images. Never silently falls back to
  original-language pages.

## Request lifecycle

1. Validate publication and chapter access as the existing gateway does.
2. Look up (chapter_id, page_number, pipeline_version) in the translation cache.
3. If ready, serve the stored object and touch its last-access timestamp.
4. If absent/stale, atomically claim a short processing lease in Postgres.
5. The lease owner fetches the source page, calls the private OCR worker, validates
   WebP type/size, and uploads the successful output to R2.
6. Only after the R2 upload succeeds, mark the row ready with object key, size,
   SHA-256 and pipeline version.
7. If processing fails, mark the lease failed; do not cache a partial image. If
   another request owns a live lease, return a bounded processing response so the
   reader can retry rather than launch duplicate OCR.

## Cache identity and invalidation

Object keys are deterministic and versioned, for example:
translated/v1/<chapter-uuid>/<page-number>/<pipeline-version>.webp

A pipeline version changes when OCR, translation, inpainting, or lettering behavior
changes. The old object is not presented as the new version. Chapter/page source
changes must also invalidate the corresponding cache row/object. Keys are generated
by trusted code, never from user-provided path segments.

## Storage growth and eviction

- Do not pretranslate the catalogue.
- Keep successful translations in R2 so popular pages are processed once.
- Track last_accessed_at, object byte size and page count.
- Apply a configurable storage budget and LRU eviction only to translated objects.
- Never delete source chapter images as part of translation-cache cleanup.
- Start with a conservative budget chosen after measuring real output sizes and
  traffic. A suggested 20GB is a planning target, not a free quota or fixed
  requirement.
- Eviction must remove the R2 object and then its metadata, with retryable cleanup
  jobs so database/object state cannot silently drift.
- Add retention for stale failed/expired processing rows separately.

## Security and cost controls

- R2 bucket remains private; browser credentials and R2 access keys never ship to
  JavaScript.
- Use a server-side S3-compatible client with least-privilege credentials limited
  to the one bucket. Prefer short-lived signed delivery URLs or a controlled image
  delivery endpoint/custom domain with explicit CORS.
- Add daily/monthly processing quotas, per-IP/user rate limits, max page size,
  bounded concurrency and a global circuit breaker before enabling public traffic.
- Cache hits must not call OCR or consume processing quota.
- Track R2 storage, Class A/B operations, cache hit rate, egress/delivery, worker
  CPU/RAM time and failed pages. Do not assume that R2 makes all delivery costs zero.
- Do not activate R2, create a bucket, or configure billing until the owner approves.

## Deployment stages

1. Commit metadata migration and storage contract/tests on
   feature/temporary-ocr-reader only.
2. Implement and test the private R2 adapter and gateway cache-hit/miss flow.
3. Add a controlled R2 bucket, credentials, CORS/custom domain and lifecycle rules
   only after explicit approval.
4. Test with a small number of licensed pages and concurrent duplicate requests.
5. Run real-page visual QA and load/cost tests before public enablement.
6. Later move OCR to a fixed-monthly VPS/GPU without changing the R2 object contract.

## Current status

This document and the companion metadata migration are repository-side
preparation only. They do not create Cloudflare resources, apply a Supabase
migration, deploy an Edge Function/worker, or change the live website. The current
OCR gateway remains temporary-output until the R2 adapter and full cache flow pass
CI and are explicitly deployed.
