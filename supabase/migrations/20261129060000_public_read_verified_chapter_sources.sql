-- Allow the public reader to discover only verified language variants attached
-- to published works, from enabled and explicitly authorized sources.

alter table public.site_content_sources enable row level security;
alter table public.site_chapter_source_links enable row level security;

drop policy if exists "Public can read active content sources" on public.site_content_sources;
create policy "Public can read active content sources"
on public.site_content_sources
for select
to anon, authenticated
using (
  enabled = true
  and authorization_status = 'authorized'
);

grant select on public.site_content_sources to anon, authenticated;

drop policy if exists "Public can read published chapter source variants" on public.site_chapter_source_links;
create policy "Public can read published chapter source variants"
on public.site_chapter_source_links
for select
to anon, authenticated
using (
  content_language in ('ar', 'en')
  and access_status in ('unknown', 'public')
  and exists (
    select 1
    from public.site_chapters as chapter
    join public.site_works as work on work.id = chapter.work_id
    join public.site_content_sources as source on source.id = site_chapter_source_links.source_id
    where chapter.id = site_chapter_source_links.chapter_id
      and chapter.is_published = true
      and work.is_published = true
      and source.enabled = true
      and source.authorization_status = 'authorized'
  )
);

grant select on public.site_chapter_source_links to anon, authenticated;
