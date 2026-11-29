-- Keep the existing UNIQUE constraint on (chapter_id, page_number).
-- Remove redundant copies created during the initial source-ingestion rollout.
drop index if exists public.site_chapter_pages_chapter_idx;
drop index if exists public.site_chapter_pages_chapter_page_idx;
drop index if exists public.site_chapter_pages_chapter_page_uidx;

-- Index foreign keys used by the multi-source review workflow.
create index if not exists site_work_aliases_source_id_idx
  on public.site_work_aliases (source_id);
create index if not exists site_work_source_links_proposed_work_id_idx
  on public.site_work_source_links (proposed_work_id);
create index if not exists site_work_source_links_reviewed_by_idx
  on public.site_work_source_links (reviewed_by);
create index if not exists site_work_match_reviews_candidate_work_id_idx
  on public.site_work_match_reviews (candidate_work_id);
create index if not exists site_work_match_reviews_reviewed_by_idx
  on public.site_work_match_reviews (reviewed_by);
