# Multi-source work identity and Arabic source routing

## Current implementation

A Galaxite work has one stable internal ID. Each external catalogue gets a
separate `site_work_source_links` row with its own external ID, URL, title,
metadata, and review state. Source titles are retained as aliases; the worker
does not replace one source's title with another source's title.

Each chapter can have multiple `site_chapter_source_links` rows. These record
the source URL, source-specific chapter ID, language, access status, and last
verification time. Supported adapters on this branch:

- `asura_scans`: English source pages on Asura's configured public image CDN.
- `teamx_html`: Arabic catalogue and public reader pages from Team-X.
- `azora`: Arabic catalogue and public reader pages from Azora.

The source rows are deliberately created disabled and pending authorization.
No source is activated by this code change.

## Discovery and matching

- A previously Owner-confirmed/curated alias can link to its canonical work.
- An exact normalized title is only a candidate; it is held for Owner review
  unless strong independent same-language metadata corroborates identity.
- Fuzzy title similarity plus independent metadata evidence creates a
  `pending_review` source link. It does not merge the works.
- Asura, Team-X, and Azora use the same matching path; none may create a
  second canonical work before checking the identity index.
- Rejected decisions remain separate. Pending suggestions are re-evaluated when
  source metadata is refreshed, so stale false positives can be cleared safely.
- A source-only work is created as unpublished. A chapter is also unpublished.
- Source metadata and chapter metadata may be imported without making the work
  visible to public readers.
- Every discovered chapter gets a source-link row; only a bounded number of
  newest chapters per work are pre-fetched by default.

## Public chapter access

The Team-X and Azora adapters parse only visible public image elements from
their chapter pages. Image hosts are allowlisted per adapter. If no public page
images are visible, the chapter source is marked `locked` or `unavailable`.
The worker does not log in, buy chapters, reuse cookies, or bypass paywalls.

For an already published Galaxite chapter, the reader gateway checks the
chapter's source links and the source's `enabled` and `authorization_status`
fields. It prefers an available Arabic source when no page cache exists. The
`translate-chapter-page` gateway serves verified Arabic Team-X/Azora image
bytes directly, without consuming OCR/translation resources. English Asura
pages continue through the temporary OCR route. Premium chapters remain
blocked by the existing reader gateway.

## Rollout and checks

1. Apply the source identity migrations to the test database.
2. Verify the registered Team-X and Azora base URLs and adapter keys.
3. Keep sources disabled until the operator confirms written permission and
   verifies the source configuration.
4. Enable one source at a time in the admin/source table.
5. Run one bounded ingestion batch and inspect `site_ingestion_jobs`,
   `site_work_source_links`, and `site_chapter_source_links`.
6. Confirm exact-title and fuzzy matches in the Owner review screen. Automatically
   imported Arabic/English display aliases are not trusted identity keys until
   curated or approved; do not merge by cover art or title similarity alone.
7. Publish one work and one public chapter manually, then verify the reader
   resolves the Arabic source without calling OCR.
8. Verify a locked Azora chapter is skipped and an alternate public Team-X
   source is selected when one exists.

## Remaining validation

The parsers and worker paths have unit tests, but a live Supabase integration
run and real browser read-through are still required. Azora's pagination
behavior and any dynamic/lazy-loaded chapter markup must be verified against
the live source before enabling a full catalogue backfill. No chapter or work
should be auto-published based solely on discovery.
