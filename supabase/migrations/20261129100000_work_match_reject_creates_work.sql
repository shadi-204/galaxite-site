-- Owner decision "different works" immediately creates a separate unpublished Galaxite work.
-- This avoids leaving rejected suggestions detached until a later scraper poll.
create or replace function public.review_site_work_match(
  p_source_link_id uuid,
  p_decision text
)
returns boolean
language plpgsql
security definer
set search_path = public, auth
as $$
declare
  link_row public.site_work_source_links%rowtype;
  new_work_id uuid;
begin
  if not public.is_owner() then
    raise exception 'owner permission required' using errcode = '42501';
  end if;
  if p_decision not in ('confirm', 'reject') then
    raise exception 'invalid review decision' using errcode = '22023';
  end if;

  select * into link_row
  from public.site_work_source_links
  where id = p_source_link_id
  for update;

  if not found or link_row.link_status <> 'pending_review' or link_row.proposed_work_id is null then
    raise exception 'match suggestion is no longer pending' using errcode = 'P0002';
  end if;

  insert into public.site_work_match_reviews
    (source_link_id, candidate_work_id, decision, reviewed_by)
  values (
    link_row.id,
    link_row.proposed_work_id,
    case when p_decision = 'confirm' then 'confirmed_match' else 'different_works' end,
    auth.uid()
  );

  if p_decision = 'confirm' then
    update public.site_work_source_links
    set work_id = link_row.proposed_work_id,
        link_status = 'confirmed',
        reviewed_at = now(),
        reviewed_by = auth.uid(),
        match_confidence = 1
    where id = link_row.id;

    insert into public.site_work_aliases
      (work_id, source_id, alias, normalized_alias, alias_kind)
    values (
      link_row.proposed_work_id,
      link_row.source_id,
      link_row.source_title,
      lower(regexp_replace(trim(link_row.source_title), '\s+', ' ', 'g')),
      'source'
    )
    on conflict (work_id, source_id, normalized_alias) do nothing;

    -- Chapters already fetched from this source can now appear as Arabic
    -- variants, but only on a canonical work that is already published.
    update public.site_chapters c
    set is_published = true
    from public.site_chapter_source_links cl
    join public.site_works w on w.id = c.work_id
    where cl.chapter_id = c.id
      and cl.source_id = link_row.source_id
      and cl.content_language = 'ar'
      and cl.access_status = 'public'
      and c.work_id = link_row.proposed_work_id
      and w.is_published = true
      and exists (
        select 1 from public.site_chapter_pages p where p.chapter_id = c.id
      );
  else
    insert into public.site_works
      (title, type, genres, status, description, cover_url, chapter_count, rating, sort_order, is_published)
    values (
      link_row.source_title,
      coalesce(nullif(link_row.source_metadata->>'type', ''), 'مانهوا'),
      array(
        select jsonb_array_elements_text(
          case when jsonb_typeof(link_row.source_metadata->'genres') = 'array'
            then link_row.source_metadata->'genres'
            else '[]'::jsonb
          end
        )
      ),
      coalesce(nullif(link_row.source_metadata->>'status', ''), 'مستمر'),
      coalesce(link_row.source_metadata->>'description', ''),
      nullif(link_row.source_metadata->>'cover_url', ''),
      0,
      0,
      0,
      false
    )
    returning id into new_work_id;

    update public.site_work_source_links
    set work_id = new_work_id,
        proposed_work_id = null,
        link_status = 'confirmed',
        reviewed_at = now(),
        reviewed_by = auth.uid(),
        match_confidence = 0,
        match_evidence = coalesce(match_evidence, '{}'::jsonb) ||
          jsonb_build_object(
            'owner_decision', 'different_works',
            'new_work_created', true,
            'new_work_id', new_work_id
          )
    where id = link_row.id;

    insert into public.site_work_aliases
      (work_id, source_id, alias, normalized_alias, alias_kind)
    values (
      new_work_id,
      link_row.source_id,
      link_row.source_title,
      lower(regexp_replace(trim(link_row.source_title), '\s+', ' ', 'g')),
      'arabic'
    )
    on conflict (work_id, source_id, normalized_alias) do nothing;
  end if;

  return true;
end;
$$;

revoke all on function public.review_site_work_match(uuid, text) from public, anon, authenticated;
grant execute on function public.review_site_work_match(uuid, text) to authenticated;
