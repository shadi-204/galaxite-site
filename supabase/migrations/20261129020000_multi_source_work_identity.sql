-- Multi-source work identity and chapter source mapping.
-- This migration only defines metadata; it does not enable or publish any source.

create table if not exists public.site_work_aliases (
  id uuid primary key default gen_random_uuid(),
  work_id uuid not null references public.site_works(id) on delete cascade,
  source_id uuid references public.site_content_sources(id) on delete set null,
  alias text not null check (length(trim(alias)) between 1 and 300),
  normalized_alias text not null check (length(trim(normalized_alias)) between 1 and 300),
  alias_kind text not null default 'alternate'
    check (alias_kind in ('primary','source','alternate','arabic','english','romanized')),
  created_at timestamptz not null default now(),
  unique (work_id, source_id, normalized_alias)
);

create index if not exists site_work_aliases_normalized_idx
  on public.site_work_aliases (normalized_alias);
create index if not exists site_work_aliases_work_idx
  on public.site_work_aliases (work_id);

create table if not exists public.site_work_source_links (
  id uuid primary key default gen_random_uuid(),
  source_id uuid not null references public.site_content_sources(id) on delete restrict,
  external_work_id text not null check (length(trim(external_work_id)) between 1 and 500),
  work_id uuid references public.site_works(id) on delete set null,
  source_url text not null,
  source_title text not null check (length(trim(source_title)) between 1 and 300),
  source_metadata jsonb not null default '{}'::jsonb,
  link_status text not null default 'pending_review'
    check (link_status in ('pending_review','confirmed','rejected','unmatched')),
  match_confidence numeric(5,4) check (match_confidence is null or match_confidence between 0 and 1),
  match_evidence jsonb not null default '{}'::jsonb,
  first_seen_at timestamptz not null default now(),
  last_seen_at timestamptz not null default now(),
  reviewed_at timestamptz,
  reviewed_by uuid references auth.users(id) on delete set null,
  unique (source_id, external_work_id)
);

create index if not exists site_work_source_links_review_idx
  on public.site_work_source_links (link_status, last_seen_at desc);
create index if not exists site_work_source_links_work_idx
  on public.site_work_source_links (work_id);

create table if not exists public.site_chapter_source_links (
  id uuid primary key default gen_random_uuid(),
  chapter_id uuid not null references public.site_chapters(id) on delete cascade,
  source_id uuid not null references public.site_content_sources(id) on delete restrict,
  external_chapter_id text not null check (length(trim(external_chapter_id)) between 1 and 500),
  source_url text not null,
  content_language text not null default 'unknown'
    check (content_language in ('ar','en','ko','ja','zh','unknown')),
  access_status text not null default 'unknown'
    check (access_status in ('unknown','public','locked','unavailable')),
  source_chapter_number numeric(10,3),
  source_metadata jsonb not null default '{}'::jsonb,
  last_verified_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (chapter_id, source_id),
  unique (source_id, external_chapter_id)
);

create index if not exists site_chapter_source_links_lookup_idx
  on public.site_chapter_source_links (chapter_id, content_language, access_status);

alter table public.site_work_aliases enable row level security;
alter table public.site_work_source_links enable row level security;
alter table public.site_chapter_source_links enable row level security;

drop policy if exists "Admins manage work aliases" on public.site_work_aliases;
create policy "Admins manage work aliases"
on public.site_work_aliases for all to authenticated
using (public.is_admin()) with check (public.is_admin());

drop policy if exists "Admins manage work source links" on public.site_work_source_links;
create policy "Admins manage work source links"
on public.site_work_source_links for all to authenticated
using (public.is_admin()) with check (public.is_admin());

drop policy if exists "Admins manage chapter source links" on public.site_chapter_source_links;
create policy "Admins manage chapter source links"
on public.site_chapter_source_links for all to authenticated
using (public.is_admin()) with check (public.is_admin());

grant select, insert, update, delete on public.site_work_aliases to authenticated;
grant select, insert, update, delete on public.site_work_source_links to authenticated;
grant select, insert, update, delete on public.site_chapter_source_links to authenticated;

insert into public.site_content_sources
  (source_key, display_name, base_url, adapter_key, enabled, authorization_status)
values
  ('teamx', 'Team-X', 'https://olympustaff.com', 'teamx_html', false, 'pending')
on conflict (source_key) do update
set base_url = excluded.base_url,
    adapter_key = excluded.adapter_key,
    updated_at = now();
