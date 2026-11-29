-- The reader and worker upsert page rows by chapter/page number.
-- Existing data was checked for duplicates before this index was applied.
create unique index if not exists site_chapter_pages_chapter_page_uidx
  on public.site_chapter_pages (chapter_id, page_number);
