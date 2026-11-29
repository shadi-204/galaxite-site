-- Owner-reviewed decisions for cross-source work matches.
alter table public.site_work_source_links
  add column if not exists proposed_work_id uuid references public.site_works(id) on delete set null;

create index if not exists site_work_source_links_proposed_idx
  on public.site_work_source_links (link_status, proposed_work_id)
  where proposed_work_id is not null;

create table if not exists public.site_work_match_reviews (
  id uuid primary key default gen_random_uuid(),
  source_link_id uuid not null references public.site_work_source_links(id) on delete cascade,
  candidate_work_id uuid references public.site_works(id) on delete set null,
  decision text not null check (decision in ('confirmed_match','different_works')),
  reviewed_by uuid references auth.users(id) on delete set null,
  reviewed_at timestamptz not null default now()
);

create index if not exists site_work_match_reviews_source_link_idx
  on public.site_work_match_reviews (source_link_id, reviewed_at desc);

alter table public.site_work_match_reviews enable row level security;
drop policy if exists "Admins read work match reviews" on public.site_work_match_reviews;
create policy "Admins read work match reviews"
on public.site_work_match_reviews for select to authenticated
using (public.is_admin());

revoke all on public.site_work_match_reviews from public, anon, authenticated;
grant select on public.site_work_match_reviews to authenticated;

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
  else
    update public.site_work_source_links
    set link_status = 'rejected',
        reviewed_at = now(),
        reviewed_by = auth.uid()
    where id = link_row.id;
  end if;

  return true;
end;
$$;

revoke all on function public.review_site_work_match(uuid, text) from public, anon, authenticated;
grant execute on function public.review_site_work_match(uuid, text) to authenticated;
