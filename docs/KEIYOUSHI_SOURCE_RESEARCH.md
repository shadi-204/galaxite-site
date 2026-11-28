# Keiyoushi Arabic Extension Research for Galaxite

Research date: 2026-11-29

## Scope and safety

This document records a code-level review of the public Keiyoushi `extensions-source` repository. It is a technical reference for designing Galaxite source adapters; it does **not** authorize copying or republishing any site's chapters, images, or other protected content.

- Upstream source: https://github.com/keiyoushi/extensions-source
- Upstream app-extension repository: https://github.com/keiyoushi/extensions
- Upstream repository license: Apache-2.0. If code is adapted, preserve required license/NOTICE and attribution.
- The extensions are Kotlin/Android source implementations. They are not directly executable in Galaxite's Python worker or browser reader. Galaxite needs native adapters that implement its own source contract.
- Keep each source disabled unless its authorization status is explicitly `authorized`. Do not bypass login, paywalls, Cloudflare/Turnstile, proof-of-work, anti-bot controls, or other access restrictions.
- This research does not enable ingestion, publish content, deploy Supabase migrations, or fetch/store chapter images.

## What the repository provides

The current upstream tree contains **62 Arabic-language extension modules** under `src/ar/*`. A module normally describes one source and contains its source implementation, metadata, filters, chapter listing, and page-image extraction. Some modules share reusable multisource implementations under `lib-multisrc`.

Arabic module identifiers found in the current tree:

`alkhariqun`, `anyonemanga`, `arabmanhwa`, `arabshentai`, `arabtaku`, `arabtoons`, `arbxcomix`, `areamanga`, `arhentai`, `ariatoon`, `azora`, `comicsgate`, `comicverse`, `despairmanga`, `detectiveconanar`, `dilar`, `duskoryvile`, `empirewebtoon`, `eshadow`, `goonscans`, `hentailek`, `hentaislayer`, `hijala`, `hizomanga`, `kawiimanga`, `lavascans`, `lonertranslations`, `manga3asq`, `mangaailand`, `mangaar`, `mangabab`, `mangacloud`, `mangadar`, `mangahub`, `mangalek`, `mangalink`, `mangalionz`, `mangaorigin`, `mangaspark`, `mangastarz`, `mangaswat`, `mangatales`, `mangatek`, `mangatik`, `mangatime`, `mangatuk`, `manhatok`, `murim`, `nijitranslations`, `oduto`, `onma`, `paradisebl`, `peachbl`, `procomic`, `reuomanga`, `rocksmanga`, `stellarsaber`, `teamx`, `xsanomanga`, `yokai`, `yonabar`, `yurimoonsub`.

The presence of an extension is evidence that an implementation exists, not evidence of permission, availability, or compatibility with Galaxite.

## Reviewed sources

### Azora

- Extension: `src/ar/azora`
- Configured base URL: `https://azorafly.com`
- Implementation: `Azora.kt` extends the shared `Iken` multisource.
- The shared implementation calls an API host derived from the base URL (normally `api.azorafly.com`) and uses endpoints including `/api/query`, `/api/post`, and `/api/genres`.
- The shared implementation supports search, popular/latest sorting, filters, manga details, chapter metadata, and page retrieval.
- Adapter opportunity: implement a small Azora API client in Python after verifying the current public response schema. Reuse the API concepts, not Android-specific classes.
- Status in Galaxite: registered as `azora`, disabled, authorization pending unless separately confirmed by the owner.

### Team-X

- Extension: `src/ar/teamx`
- Configured base URL: `https://olympustaff.com`
- Implementation: `TeamX.kt`, with HTML parsing for catalogue, series details, chapter lists, and page URLs.
- This is a useful comparison against Galaxite's existing Team-X source metadata. Confirm the current site structure and the exact permitted use before enabling imports.
- Status in Galaxite: existing source registration; ingestion remains subject to the source's explicit authorization and current adapter support.

### MangaSwat / Swat

- Extension: `src/ar/mangaswat`
- Extension base host is the site's app host `appswat.com`; API root in code is `https://appswat.com/v2/api/v2/`.
- The extension uses JSON API endpoints for series listing/search, series details, genres, chapter pagination, and chapter page metadata.
- Chapter image records are sorted by their explicit `order` field. The code rewrites image hosts to the app host.
- This is materially better than scraping the Next.js page HTML: Galaxite can implement a typed API adapter if access and authorization are confirmed.
- The supplied public website URL `https://meshmanga.com/series/1702472` should be treated as the human-facing site URL, not assumed to be the API host.
- Status in Galaxite: registered as `swat`, disabled, authorization pending.

### MangaTek

- Extension: `src/ar/mangatek`
- Configured base URL: `https://mangatek.com`.
- Catalogue/search pages are parsed from HTML. Details and chapter metadata are extracted from Astro component props embedded in the HTML.
- Chapter records distinguish AI-generated chapters using an `isAI` field.
- The reader implementation includes additional page-fetching, image-decoy filtering, overlay metadata, cryptographic proof/fingerprint logic, and Turnstile-related challenge handling. A speech-bubble painter interceptor is also installed.
- This is not a simple static image source. Some reader content is dynamically unlocked and may involve anti-bot checks. Galaxite must not reproduce challenge bypasses or impersonate a browser fingerprint to access restricted material.
- Recommended Galaxite role initially: catalogue/discovery metadata only, subject to authorization and normal public access. Do not run MangaTek's AI output through Galaxite OCR/translation again without checking whether it is already translated and what its provenance/rights are.
- Status in Galaxite: registered as `mangatek`, disabled, authorization pending.

## Recommended Galaxite architecture

1. Keep a native Python adapter interface in `worker/`; do not attempt to load Android APKs or Kotlin extension code in the website.
2. Each adapter must expose normalized operations for search/listing, work details, chapter metadata, and (only when authorized) chapter page manifests.
3. Keep source-native IDs and URLs in `site_work_source_links` / `site_chapter_source_links`; never use a source title as the canonical identity.
4. Route every possible cross-source match through the existing conservative matching engine. Exact title/confirmed alias can link; uncertain cases stay in Work Matching Review. Never auto-merge on cover or genre alone.
5. Import metadata first. Fetch chapter page manifests and image bytes only for sources whose authorization explicitly covers that use.
6. Treat MangaTek AI chapters as a separate provenance class. Do not double-translate them; preserve an AI/source label and avoid presenting them as Galaxite-generated.
7. Enforce per-source rate limits, response-size limits, strict HTTPS/host allowlists, redirect validation, timeouts, and no private-network destinations.
8. Add fixture-based tests for every parser/API response and fail closed when expected fields or page order are missing.
9. Keep all source registrations disabled by default. Enabling a source must be an explicit owner action after authorization review.

## Next implementation order

1. Confirm whether Azora and Swat have permission for Galaxite to display their chapter images/content, not merely link to their sites.
2. Verify the current Azora API schema and Team-X API/HTML schema against live public catalogue pages.
3. Implement and test metadata-only adapters first (no chapter image downloads).
4. Implement page-manifest support only for explicitly authorized sources.
5. Add source health checks and a dashboard view for last successful sync, rate limits, and source errors.
6. Keep MangaTek reader/challenge behavior out of scope unless the site owner provides an official public API or explicit integration path.

## Upstream references

- https://github.com/keiyoushi/extensions-source/tree/main/src/ar
- https://github.com/keiyoushi/extensions-source/tree/main/src/ar/azora
- https://github.com/keiyoushi/extensions-source/tree/main/src/ar/teamx
- https://github.com/keiyoushi/extensions-source/tree/main/src/ar/mangaswat
- https://github.com/keiyoushi/extensions-source/tree/main/src/ar/mangatek
- https://github.com/keiyoushi/extensions-source/tree/main/lib-multisrc/iken
- https://github.com/keiyoushi/extensions-source/blob/main/LICENSE
