# Multi-source work identity (phase 1)

## Scope
This phase prepares the data model and conservative matching engine for Asura,
Team-X, and future authorized sources. It does not enable live ingestion, publish
works, change reader routing, or deploy database migrations.

## Source identity
A Galaxite work has one stable internal ID. Each external source gets a separate
row in `site_work_source_links` containing its own external ID, URL, title,
metadata, and review state. Every source title is retained verbatim as an alias
in `site_work_aliases`; Galaxite never overwrites a source's title with another
source's title.

A chapter can have multiple source records in `site_chapter_source_links`.
The record explicitly stores language and access state (`public`, `locked`,
`unavailable`, or `unknown`). This is required to keep an Arabic Team-X
chapter separate from an English Asura chapter. A locked source is never
unlocked or fetched by bypassing its access controls.

## Matching safety
- Normalize punctuation, whitespace, Unicode variants, and Arabic diacritics.
- Never translate a title and treat the translation as proof of identity.
- Exact normalized titles and previously confirmed source aliases can be linked.
- Fuzzy names, genres, same-language descriptions, and perceptual cover hashes
  can produce a review candidate, never an automatic merge.
- Arabic descriptions are not compared lexically against English descriptions.
- Missing authors/creators are not treated as negative evidence.
- A changed or AI-enhanced cover is only a supporting signal. It is not proof.
- If evidence is weak, retain a separate work and request manual review.

## Team-X adapter boundary
The Team-X site currently exposes a public series catalogue and series pages.
The first adapter pass must only read public pages and chapter metadata. It must
not authenticate, purchase, bypass VIP/paid chapters, or assume that a listed
chapter is readable. Each chapter must be verified as public before its page
images can be considered. Locked/unknown chapters remain unavailable to the
Arabic reader source selector; an English source can still be used for the
temporary AI route when that English source is independently authorized and
public.

## Rollout
1. Apply the migration in a test database and verify RLS.
2. Implement and test the Team-X HTML parser against saved public-page fixtures.
3. Import Team-X catalogue entries as unpublished candidates.
4. Review source-to-work matches before linking or publishing.
5. Add reader source priority only after chapter-source mapping and access checks
   are tested end-to-end.
