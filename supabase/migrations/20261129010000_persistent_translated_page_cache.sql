-- Persistent on-demand cache metadata for successful Arabic page translations.
-- Image bytes live in a private Cloudflare R2 bucket; this table stores metadata only.
-- Committing this file does not apply it to the live Supabase project.

create table if not exists public.site_translated_pages (
  chapter_id uuid not null references public.site_chapters(id) on delete cascade,
  page_number integer not null check (page_number between 1 and 200),
  status text not null default 'processing' check (status in ('processing', 'ready', 'failed')),
  pipeline_version text not null,
  object_key text,
  content_type text,
  byte_size bigint,
  sha256 text,
  lease_token uuid,
  lease_expires_at timestamptz,
  last_accessed_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (chapter_id, page_number),
  constraint site_translated_pages_ready_metadata check (
    status <> 'ready' or (
      object_key is not null and content_type = 'image/webp'
      and byte_size is not null
      and byte_size between 1 and 25165824
      and sha256 is not null
      and length(sha256) = 64
      and sha256 !~ '[^0-9a-f]'
      and lease_token is null and lease_expires_at is null
    )
  )
);

create unique index if not exists site_translated_pages_object_key_uidx
  on public.site_translated_pages (object_key) where object_key is not null;
create index if not exists site_translated_pages_lru_idx
  on public.site_translated_pages (last_accessed_at asc nulls first) where status = 'ready';
create index if not exists site_translated_pages_lease_idx
  on public.site_translated_pages (lease_expires_at) where status = 'processing';

alter table public.site_translated_pages enable row level security;
revoke all on public.site_translated_pages from public, anon, authenticated;
grant select, insert, update, delete on public.site_translated_pages to service_role;

create or replace function public.claim_site_translated_page(
  p_chapter_id uuid, p_page_number integer, p_pipeline_version text,
  p_lease_seconds integer default 180
)
returns table (claimed boolean, status text, object_key text, lease_token uuid)
language plpgsql security invoker set search_path = public
as $function$
declare
  v_row public.site_translated_pages%rowtype;
  v_token uuid := gen_random_uuid();
begin
  if p_chapter_id is null or p_page_number is null or p_page_number < 1 or p_page_number > 200
    or p_pipeline_version is null or length(p_pipeline_version) < 1 or length(p_pipeline_version) > 100
    or p_lease_seconds is null or p_lease_seconds < 30 or p_lease_seconds > 600 then
    raise exception 'Invalid translated-page claim' using errcode = '22023';
  end if;

  insert into public.site_translated_pages as current_page (
    chapter_id, page_number, status, pipeline_version, lease_token, lease_expires_at, updated_at
  ) values (
    p_chapter_id, p_page_number, 'processing', p_pipeline_version,
    v_token, now() + make_interval(secs => p_lease_seconds), now()
  )
  on conflict (chapter_id, page_number) do update
    set status = 'processing', pipeline_version = excluded.pipeline_version,
        object_key = null, content_type = null, byte_size = null, sha256 = null,
        lease_token = excluded.lease_token, lease_expires_at = excluded.lease_expires_at,
        updated_at = excluded.updated_at
    where current_page.pipeline_version <> excluded.pipeline_version
      or (current_page.status <> 'ready'
        and (current_page.status = 'failed'
          or current_page.lease_expires_at is null
          or current_page.lease_expires_at < now()))
  returning * into v_row;

  if found then
    return query select true, v_row.status, v_row.object_key, v_row.lease_token;
    return;
  end if;

  select * into v_row from public.site_translated_pages
  where chapter_id = p_chapter_id and page_number = p_page_number;
  if not found then
    raise exception 'Translated-page claim conflict; retry' using errcode = '40001';
  end if;
  return query select false, v_row.status, v_row.object_key, null::uuid;
end;
$function$;

create or replace function public.complete_site_translated_page(
  p_chapter_id uuid, p_page_number integer, p_lease_token uuid,
  p_object_key text, p_byte_size bigint, p_sha256 text
)
returns boolean language plpgsql security invoker set search_path = public
as $function$
begin
  if p_object_key is null or length(p_object_key) > 1024
    or p_object_key like '/%' or p_object_key like '%..%'
    or p_byte_size is null or p_byte_size < 1 or p_byte_size > 25165824
    or p_sha256 is null or p_sha256 !~ '^[0-9a-f]{64}$' then
    raise exception 'Invalid translated-page completion metadata' using errcode = '22023';
  end if;

  update public.site_translated_pages
  set status = 'ready', object_key = p_object_key, content_type = 'image/webp',
      byte_size = p_byte_size, sha256 = p_sha256, lease_token = null,
      lease_expires_at = null, last_accessed_at = now(), updated_at = now()
  where chapter_id = p_chapter_id and page_number = p_page_number
    and status = 'processing' and lease_token = p_lease_token
    and lease_expires_at > now();
  return found;
end;
$function$;

create or replace function public.fail_site_translated_page(
  p_chapter_id uuid, p_page_number integer, p_lease_token uuid
)
returns boolean language plpgsql security invoker set search_path = public
as $function$
begin
  update public.site_translated_pages
  set status = 'failed', lease_token = null, lease_expires_at = null, updated_at = now()
  where chapter_id = p_chapter_id and page_number = p_page_number
    and status = 'processing' and lease_token = p_lease_token;
  return found;
end;
$function$;

create or replace function public.touch_site_translated_page(
  p_chapter_id uuid, p_page_number integer
)
returns boolean language plpgsql security invoker set search_path = public
as $function$
begin
  update public.site_translated_pages
  set last_accessed_at = now(), updated_at = now()
  where chapter_id = p_chapter_id and page_number = p_page_number and status = 'ready';
  return found;
end;
$function$;

revoke all on function public.claim_site_translated_page(uuid, integer, text, integer) from public, anon, authenticated;
revoke all on function public.complete_site_translated_page(uuid, integer, uuid, text, bigint, text) from public, anon, authenticated;
revoke all on function public.fail_site_translated_page(uuid, integer, uuid) from public, anon, authenticated;
revoke all on function public.touch_site_translated_page(uuid, integer) from public, anon, authenticated;
grant execute on function public.claim_site_translated_page(uuid, integer, text, integer) to service_role;
grant execute on function public.complete_site_translated_page(uuid, integer, uuid, text, bigint, text) to service_role;
grant execute on function public.fail_site_translated_page(uuid, integer, uuid) to service_role;
grant execute on function public.touch_site_translated_page(uuid, integer) to service_role;

      and lease_token is null and lease_expires_at is null
    )
  )
);

create unique index if not exists site_translated_pages_object_key_uidx
  on public.site_translated_pages (object_key) where object_key is not null;
create index if not exists site_translated_pages_lru_idx
  on public.site_translated_pages (last_accessed_at asc nulls first) where status = 'ready';
create index if not exists site_translated_pages_lease_idx
  on public.site_translated_pages (lease_expires_at) where status = 'processing';

alter table public.site_translated_pages enable row level security;
revoke all on public.site_translated_pages from public, anon, authenticated;
grant select, insert, update, delete on public.site_translated_pages to service_role;

create or replace function public.claim_site_translated_page(
  p_chapter_id uuid, p_page_number integer, p_pipeline_version text,
  p_lease_seconds integer default 180
)
returns table (claimed boolean, status text, object_key text, lease_token uuid)
language plpgsql security invoker set search_path = public
as $function$
declare
  v_row public.site_translated_pages%rowtype;
  v_token uuid := gen_random_uuid();
begin
  if p_chapter_id is null or p_page_number is null or p_page_number < 1 or p_page_number > 200
    or p_pipeline_version is null or length(p_pipeline_version) < 1 or length(p_pipeline_version) > 100
    or p_lease_seconds is null or p_lease_seconds < 30 or p_lease_seconds > 600 then
    raise exception 'Invalid translated-page claim' using errcode = '22023';
  end if;

  insert into public.site_translated_pages as current_page (
    chapter_id, page_number, status, pipeline_version, lease_token, lease_expires_at, updated_at
  ) values (
    p_chapter_id, p_page_number, 'processing', p_pipeline_version,
    v_token, now() + make_interval(secs => p_lease_seconds), now()
  )
  on conflict (chapter_id, page_number) do update
    set status = 'processing', pipeline_version = excluded.pipeline_version,
        object_key = null, content_type = null, byte_size = null, sha256 = null,
        lease_token = excluded.lease_token, lease_expires_at = excluded.lease_expires_at,
        updated_at = excluded.updated_at
    where current_page.pipeline_version <> excluded.pipeline_version
      or (current_page.status <> 'ready'
        and (current_page.status = 'failed'
          or current_page.lease_expires_at is null
          or current_page.lease_expires_at < now()))
  returning * into v_row;

  if found then
    return query select true, v_row.status, v_row.object_key, v_row.lease_token;
    return;
  end if;

  select * into v_row from public.site_translated_pages
  where chapter_id = p_chapter_id and page_number = p_page_number;
  if not found then
    raise exception 'Translated-page claim conflict; retry' using errcode = '40001';
  end if;
  return query select false, v_row.status, v_row.object_key, null::uuid;
end;
$function$;

create or replace function public.complete_site_translated_page(
  p_chapter_id uuid, p_page_number integer, p_lease_token uuid,
  p_object_key text, p_byte_size bigint, p_sha256 text
)
returns boolean language plpgsql security invoker set search_path = public
as $function$
begin
  if p_object_key is null or length(p_object_key) > 1024
    or p_object_key like '/%' or p_object_key like '%..%'
    or p_byte_size is null or p_byte_size < 1 or p_byte_size > 25165824
    or p_sha256 is null or p_sha256 !~ '^[0-9a-f]{64}$' then
    raise exception 'Invalid translated-page completion metadata' using errcode = '22023';
  end if;

  update public.site_translated_pages
  set status = 'ready', object_key = p_object_key, content_type = 'image/webp',
      byte_size = p_byte_size, sha256 = p_sha256, lease_token = null,
      lease_expires_at = null, last_accessed_at = now(), updated_at = now()
  where chapter_id = p_chapter_id and page_number = p_page_number
    and status = 'processing' and lease_token = p_lease_token
    and lease_expires_at > now();
  return found;
end;
$function$;

create or replace function public.fail_site_translated_page(
  p_chapter_id uuid, p_page_number integer, p_lease_token uuid
)
returns boolean language plpgsql security invoker set search_path = public
as $function$
begin
  update public.site_translated_pages
  set status = 'failed', lease_token = null, lease_expires_at = null, updated_at = now()
  where chapter_id = p_chapter_id and page_number = p_page_number
    and status = 'processing' and lease_token = p_lease_token;
  return found;
end;
$function$;

create or replace function public.touch_site_translated_page(
  p_chapter_id uuid, p_page_number integer
)
returns boolean language plpgsql security invoker set search_path = public
as $function$
begin
  update public.site_translated_pages
  set last_accessed_at = now(), updated_at = now()
  where chapter_id = p_chapter_id and page_number = p_page_number and status = 'ready';
  return found;
end;
$function$;

revoke all on function public.claim_site_translated_page(uuid, integer, text, integer) from public, anon, authenticated;
revoke all on function public.complete_site_translated_page(uuid, integer, uuid, text, bigint, text) from public, anon, authenticated;
revoke all on function public.fail_site_translated_page(uuid, integer, uuid) from public, anon, authenticated;
revoke all on function public.touch_site_translated_page(uuid, integer) from public, anon, authenticated;
grant execute on function public.claim_site_translated_page(uuid, integer, text, integer) to service_role;
grant execute on function public.complete_site_translated_page(uuid, integer, uuid, text, bigint, text) to service_role;
grant execute on function public.fail_site_translated_page(uuid, integer, uuid) to service_role;
grant execute on function public.touch_site_translated_page(uuid, integer) to service_role;

      and lease_token is null and lease_expires_at is null
    )
  )
);

create unique index if not exists site_translated_pages_object_key_uidx
  on public.site_translated_pages (object_key) where object_key is not null;
create index if not exists site_translated_pages_lru_idx
  on public.site_translated_pages (last_accessed_at asc nulls first) where status = 'ready';
create index if not exists site_translated_pages_lease_idx
  on public.site_translated_pages (lease_expires_at) where status = 'processing';

alter table public.site_translated_pages enable row level security;
revoke all on public.site_translated_pages from public, anon, authenticated;
grant select, insert, update, delete on public.site_translated_pages to service_role;

create or replace function public.claim_site_translated_page(
  p_chapter_id uuid, p_page_number integer, p_pipeline_version text,
  p_lease_seconds integer default 180
)
returns table (claimed boolean, status text, object_key text, lease_token uuid)
language plpgsql security invoker set search_path = public
as $function$
declare
  v_row public.site_translated_pages%rowtype;
  v_token uuid := gen_random_uuid();
begin
  if p_chapter_id is null or p_page_number is null or p_page_number < 1 or p_page_number > 200
    or p_pipeline_version is null or length(p_pipeline_version) < 1 or length(p_pipeline_version) > 100
    or p_lease_seconds is null or p_lease_seconds < 30 or p_lease_seconds > 600 then
    raise exception 'Invalid translated-page claim' using errcode = '22023';
  end if;

  insert into public.site_translated_pages as current_page (
    chapter_id, page_number, status, pipeline_version, lease_token, lease_expires_at, updated_at
  ) values (
    p_chapter_id, p_page_number, 'processing', p_pipeline_version,
    v_token, now() + make_interval(secs => p_lease_seconds), now()
  )
  on conflict (chapter_id, page_number) do update
    set status = 'processing', pipeline_version = excluded.pipeline_version,
        object_key = null, content_type = null, byte_size = null, sha256 = null,
        lease_token = excluded.lease_token, lease_expires_at = excluded.lease_expires_at,
        updated_at = excluded.updated_at
    where current_page.pipeline_version <> excluded.pipeline_version
      or (current_page.status <> 'ready'
        and (current_page.status = 'failed'
          or current_page.lease_expires_at is null
          or current_page.lease_expires_at < now()))
  returning * into v_row;

  if found then
    return query select true, v_row.status, v_row.object_key, v_row.lease_token;
    return;
  end if;

  select * into v_row from public.site_translated_pages
  where chapter_id = p_chapter_id and page_number = p_page_number;
  if not found then
    raise exception 'Translated-page claim conflict; retry' using errcode = '40001';
  end if;
  return query select false, v_row.status, v_row.object_key, null::uuid;
end;
$function$;

create or replace function public.complete_site_translated_page(
  p_chapter_id uuid, p_page_number integer, p_lease_token uuid,
  p_object_key text, p_byte_size bigint, p_sha256 text
)
returns boolean language plpgsql security invoker set search_path = public
as $function$
begin
  if p_object_key is null or length(p_object_key) > 1024
    or p_object_key like '/%' or p_object_key like '%..%'
    or p_byte_size is null or p_byte_size < 1 or p_byte_size > 25165824
    or p_sha256 is null or p_sha256 !~ '^[0-9a-f]{64}$' then
    raise exception 'Invalid translated-page completion metadata' using errcode = '22023';
  end if;

  update public.site_translated_pages
  set status = 'ready', object_key = p_object_key, content_type = 'image/webp',
      byte_size = p_byte_size, sha256 = p_sha256, lease_token = null,
      lease_expires_at = null, last_accessed_at = now(), updated_at = now()
  where chapter_id = p_chapter_id and page_number = p_page_number
    and status = 'processing' and lease_token = p_lease_token
    and lease_expires_at > now();
  return found;
end;
$function$;

create or replace function public.fail_site_translated_page(
  p_chapter_id uuid, p_page_number integer, p_lease_token uuid
)
returns boolean language plpgsql security invoker set search_path = public
as $function$
begin
  update public.site_translated_pages
  set status = 'failed', lease_token = null, lease_expires_at = null, updated_at = now()
  where chapter_id = p_chapter_id and page_number = p_page_number
    and status = 'processing' and lease_token = p_lease_token;
  return found;
end;
$function$;

create or replace function public.touch_site_translated_page(
  p_chapter_id uuid, p_page_number integer
)
returns boolean language plpgsql security invoker set search_path = public
as $function$
begin
  update public.site_translated_pages
  set last_accessed_at = now(), updated_at = now()
  where chapter_id = p_chapter_id and page_number = p_page_number and status = 'ready';
  return found;
end;
$function$;

revoke all on function public.claim_site_translated_page(uuid, integer, text, integer) from public, anon, authenticated;
revoke all on function public.complete_site_translated_page(uuid, integer, uuid, text, bigint, text) from public, anon, authenticated;
revoke all on function public.fail_site_translated_page(uuid, integer, uuid) from public, anon, authenticated;
revoke all on function public.touch_site_translated_page(uuid, integer) from public, anon, authenticated;
grant execute on function public.claim_site_translated_page(uuid, integer, text, integer) to service_role;
grant execute on function public.complete_site_translated_page(uuid, integer, uuid, text, bigint, text) to service_role;
grant execute on function public.fail_site_translated_page(uuid, integer, uuid) to service_role;
grant execute on function public.touch_site_translated_page(uuid, integer) to service_role;

      and lease_token is null and lease_expires_at is null
    )
  )
);

create unique index if not exists site_translated_pages_object_key_uidx
  on public.site_translated_pages (object_key) where object_key is not null;
create index if not exists site_translated_pages_lru_idx
  on public.site_translated_pages (last_accessed_at asc nulls first) where status = 'ready';
create index if not exists site_translated_pages_lease_idx
  on public.site_translated_pages (lease_expires_at) where status = 'processing';

alter table public.site_translated_pages enable row level security;
revoke all on public.site_translated_pages from public, anon, authenticated;
grant select, insert, update, delete on public.site_translated_pages to service_role;

create or replace function public.claim_site_translated_page(
  p_chapter_id uuid, p_page_number integer, p_pipeline_version text,
  p_lease_seconds integer default 180
)
returns table (claimed boolean, status text, object_key text, lease_token uuid)
language plpgsql security invoker set search_path = public
as $function$
declare
  v_row public.site_translated_pages%rowtype;
  v_token uuid := gen_random_uuid();
begin
  if p_chapter_id is null or p_page_number is null or p_page_number < 1 or p_page_number > 200
    or p_pipeline_version is null or length(p_pipeline_version) < 1 or length(p_pipeline_version) > 100
    or p_lease_seconds is null or p_lease_seconds < 30 or p_lease_seconds > 600 then
    raise exception 'Invalid translated-page claim' using errcode = '22023';
  end if;

  insert into public.site_translated_pages as current_page (
    chapter_id, page_number, status, pipeline_version, lease_token, lease_expires_at, updated_at
  ) values (
    p_chapter_id, p_page_number, 'processing', p_pipeline_version,
    v_token, now() + make_interval(secs => p_lease_seconds), now()
  )
  on conflict (chapter_id, page_number) do update
    set status = 'processing', pipeline_version = excluded.pipeline_version,
        object_key = null, content_type = null, byte_size = null, sha256 = null,
        lease_token = excluded.lease_token, lease_expires_at = excluded.lease_expires_at,
        updated_at = excluded.updated_at
    where current_page.pipeline_version <> excluded.pipeline_version
      or (current_page.status <> 'ready'
        and (current_page.status = 'failed'
          or current_page.lease_expires_at is null
          or current_page.lease_expires_at < now()))
  returning * into v_row;

  if found then
    return query select true, v_row.status, v_row.object_key, v_row.lease_token;
    return;
  end if;

  select * into v_row from public.site_translated_pages
  where chapter_id = p_chapter_id and page_number = p_page_number;
  if not found then
    raise exception 'Translated-page claim conflict; retry' using errcode = '40001';
  end if;
  return query select false, v_row.status, v_row.object_key, null::uuid;
end;
$function$;

create or replace function public.complete_site_translated_page(
  p_chapter_id uuid, p_page_number integer, p_lease_token uuid,
  p_object_key text, p_byte_size bigint, p_sha256 text
)
returns boolean language plpgsql security invoker set search_path = public
as $function$
begin
  if p_object_key is null or length(p_object_key) > 1024
    or p_object_key like '/%' or p_object_key like '%..%'
    or p_byte_size is null or p_byte_size < 1 or p_byte_size > 25165824
    or p_sha256 is null or p_sha256 !~ '^[0-9a-f]{64}$' then
    raise exception 'Invalid translated-page completion metadata' using errcode = '22023';
  end if;

  update public.site_translated_pages
  set status = 'ready', object_key = p_object_key, content_type = 'image/webp',
      byte_size = p_byte_size, sha256 = p_sha256, lease_token = null,
      lease_expires_at = null, last_accessed_at = now(), updated_at = now()
  where chapter_id = p_chapter_id and page_number = p_page_number
    and status = 'processing' and lease_token = p_lease_token
    and lease_expires_at > now();
  return found;
end;
$function$;

create or replace function public.fail_site_translated_page(
  p_chapter_id uuid, p_page_number integer, p_lease_token uuid
)
returns boolean language plpgsql security invoker set search_path = public
as $function$
begin
  update public.site_translated_pages
  set status = 'failed', lease_token = null, lease_expires_at = null, updated_at = now()
  where chapter_id = p_chapter_id and page_number = p_page_number
    and status = 'processing' and lease_token = p_lease_token;
  return found;
end;
$function$;

create or replace function public.touch_site_translated_page(
  p_chapter_id uuid, p_page_number integer
)
returns boolean language plpgsql security invoker set search_path = public
as $function$
begin
  update public.site_translated_pages
  set last_accessed_at = now(), updated_at = now()
  where chapter_id = p_chapter_id and page_number = p_page_number and status = 'ready';
  return found;
end;
$function$;

revoke all on function public.claim_site_translated_page(uuid, integer, text, integer) from public, anon, authenticated;
revoke all on function public.complete_site_translated_page(uuid, integer, uuid, text, bigint, text) from public, anon, authenticated;
revoke all on function public.fail_site_translated_page(uuid, integer, uuid) from public, anon, authenticated;
revoke all on function public.touch_site_translated_page(uuid, integer) from public, anon, authenticated;
grant execute on function public.claim_site_translated_page(uuid, integer, text, integer) to service_role;
grant execute on function public.complete_site_translated_page(uuid, integer, uuid, text, bigint, text) to service_role;
grant execute on function public.fail_site_translated_page(uuid, integer, uuid) to service_role;
grant execute on function public.touch_site_translated_page(uuid, integer) to service_role;

      and lease_token is null and lease_expires_at is null
    )
  )
);

create unique index if not exists site_translated_pages_object_key_uidx
  on public.site_translated_pages (object_key) where object_key is not null;
create index if not exists site_translated_pages_lru_idx
  on public.site_translated_pages (last_accessed_at asc nulls first) where status = 'ready';
create index if not exists site_translated_pages_lease_idx
  on public.site_translated_pages (lease_expires_at) where status = 'processing';

alter table public.site_translated_pages enable row level security;
revoke all on public.site_translated_pages from public, anon, authenticated;
grant select, insert, update, delete on public.site_translated_pages to service_role;

create or replace function public.claim_site_translated_page(
  p_chapter_id uuid, p_page_number integer, p_pipeline_version text,
  p_lease_seconds integer default 180
)
returns table (claimed boolean, status text, object_key text, lease_token uuid)
language plpgsql security invoker set search_path = public
as $function$
declare
  v_row public.site_translated_pages%rowtype;
  v_token uuid := gen_random_uuid();
begin
  if p_chapter_id is null or p_page_number is null or p_page_number < 1 or p_page_number > 200
    or p_pipeline_version is null or length(p_pipeline_version) < 1 or length(p_pipeline_version) > 100
    or p_lease_seconds is null or p_lease_seconds < 30 or p_lease_seconds > 600 then
    raise exception 'Invalid translated-page claim' using errcode = '22023';
  end if;

  insert into public.site_translated_pages as current_page (
    chapter_id, page_number, status, pipeline_version, lease_token, lease_expires_at, updated_at
  ) values (
    p_chapter_id, p_page_number, 'processing', p_pipeline_version,
    v_token, now() + make_interval(secs => p_lease_seconds), now()
  )
  on conflict (chapter_id, page_number) do update
    set status = 'processing', pipeline_version = excluded.pipeline_version,
        object_key = null, content_type = null, byte_size = null, sha256 = null,
        lease_token = excluded.lease_token, lease_expires_at = excluded.lease_expires_at,
        updated_at = excluded.updated_at
    where current_page.pipeline_version <> excluded.pipeline_version
      or (current_page.status <> 'ready'
        and (current_page.status = 'failed'
          or current_page.lease_expires_at is null
          or current_page.lease_expires_at < now()))
  returning * into v_row;

  if found then
    return query select true, v_row.status, v_row.object_key, v_row.lease_token;
    return;
  end if;

  select * into v_row from public.site_translated_pages
  where chapter_id = p_chapter_id and page_number = p_page_number;
  if not found then
    raise exception 'Translated-page claim conflict; retry' using errcode = '40001';
  end if;
  return query select false, v_row.status, v_row.object_key, null::uuid;
end;
$function$;

create or replace function public.complete_site_translated_page(
  p_chapter_id uuid, p_page_number integer, p_lease_token uuid,
  p_object_key text, p_byte_size bigint, p_sha256 text
)
returns boolean language plpgsql security invoker set search_path = public
as $function$
begin
  if p_object_key is null or length(p_object_key) > 1024
    or p_object_key like '/%' or p_object_key like '%..%'
    or p_byte_size is null or p_byte_size < 1 or p_byte_size > 25165824
    or p_sha256 is null or p_sha256 !~ '^[0-9a-f]{64}$' then
    raise exception 'Invalid translated-page completion metadata' using errcode = '22023';
  end if;

  update public.site_translated_pages
  set status = 'ready', object_key = p_object_key, content_type = 'image/webp',
      byte_size = p_byte_size, sha256 = p_sha256, lease_token = null,
      lease_expires_at = null, last_accessed_at = now(), updated_at = now()
  where chapter_id = p_chapter_id and page_number = p_page_number
    and status = 'processing' and lease_token = p_lease_token
    and lease_expires_at > now();
  return found;
end;
$function$;

create or replace function public.fail_site_translated_page(
  p_chapter_id uuid, p_page_number integer, p_lease_token uuid
)
returns boolean language plpgsql security invoker set search_path = public
as $function$
begin
  update public.site_translated_pages
  set status = 'failed', lease_token = null, lease_expires_at = null, updated_at = now()
  where chapter_id = p_chapter_id and page_number = p_page_number
    and status = 'processing' and lease_token = p_lease_token;
  return found;
end;
$function$;

create or replace function public.touch_site_translated_page(
  p_chapter_id uuid, p_page_number integer
)
returns boolean language plpgsql security invoker set search_path = public
as $function$
begin
  update public.site_translated_pages
  set last_accessed_at = now(), updated_at = now()
  where chapter_id = p_chapter_id and page_number = p_page_number and status = 'ready';
  return found;
end;
$function$;

revoke all on function public.claim_site_translated_page(uuid, integer, text, integer) from public, anon, authenticated;
revoke all on function public.complete_site_translated_page(uuid, integer, uuid, text, bigint, text) from public, anon, authenticated;
revoke all on function public.fail_site_translated_page(uuid, integer, uuid) from public, anon, authenticated;
revoke all on function public.touch_site_translated_page(uuid, integer) from public, anon, authenticated;
grant execute on function public.claim_site_translated_page(uuid, integer, text, integer) to service_role;
grant execute on function public.complete_site_translated_page(uuid, integer, uuid, text, bigint, text) to service_role;
grant execute on function public.fail_site_translated_page(uuid, integer, uuid) to service_role;
grant execute on function public.touch_site_translated_page(uuid, integer) to service_role;

      and lease_token is null and lease_expires_at is null
    )
  )
);

create unique index if not exists site_translated_pages_object_key_uidx
  on public.site_translated_pages (object_key) where object_key is not null;
create index if not exists site_translated_pages_lru_idx
  on public.site_translated_pages (last_accessed_at asc nulls first) where status = 'ready';
create index if not exists site_translated_pages_lease_idx
  on public.site_translated_pages (lease_expires_at) where status = 'processing';

alter table public.site_translated_pages enable row level security;
revoke all on public.site_translated_pages from public, anon, authenticated;
grant select, insert, update, delete on public.site_translated_pages to service_role;

create or replace function public.claim_site_translated_page(
  p_chapter_id uuid, p_page_number integer, p_pipeline_version text,
  p_lease_seconds integer default 180
)
returns table (claimed boolean, status text, object_key text, lease_token uuid)
language plpgsql security invoker set search_path = public
as $function$
declare
  v_row public.site_translated_pages%rowtype;
  v_token uuid := gen_random_uuid();
begin
  if p_chapter_id is null or p_page_number is null or p_page_number < 1 or p_page_number > 200
    or p_pipeline_version is null or length(p_pipeline_version) < 1 or length(p_pipeline_version) > 100
    or p_lease_seconds is null or p_lease_seconds < 30 or p_lease_seconds > 600 then
    raise exception 'Invalid translated-page claim' using errcode = '22023';
  end if;

  insert into public.site_translated_pages as current_page (
    chapter_id, page_number, status, pipeline_version, lease_token, lease_expires_at, updated_at
  ) values (
    p_chapter_id, p_page_number, 'processing', p_pipeline_version,
    v_token, now() + make_interval(secs => p_lease_seconds), now()
  )
  on conflict (chapter_id, page_number) do update
    set status = 'processing', pipeline_version = excluded.pipeline_version,
        object_key = null, content_type = null, byte_size = null, sha256 = null,
        lease_token = excluded.lease_token, lease_expires_at = excluded.lease_expires_at,
        updated_at = excluded.updated_at
    where current_page.pipeline_version <> excluded.pipeline_version
      or (current_page.status <> 'ready'
        and (current_page.status = 'failed'
          or current_page.lease_expires_at is null
          or current_page.lease_expires_at < now()))
  returning * into v_row;

  if found then
    return query select true, v_row.status, v_row.object_key, v_row.lease_token;
    return;
  end if;

  select * into v_row from public.site_translated_pages
  where chapter_id = p_chapter_id and page_number = p_page_number;
  if not found then
    raise exception 'Translated-page claim conflict; retry' using errcode = '40001';
  end if;
  return query select false, v_row.status, v_row.object_key, null::uuid;
end;
$function$;

create or replace function public.complete_site_translated_page(
  p_chapter_id uuid, p_page_number integer, p_lease_token uuid,
  p_object_key text, p_byte_size bigint, p_sha256 text
)
returns boolean language plpgsql security invoker set search_path = public
as $function$
begin
  if p_object_key is null or length(p_object_key) > 1024
    or p_object_key like '/%' or p_object_key like '%..%'
    or p_byte_size is null or p_byte_size < 1 or p_byte_size > 25165824
    or p_sha256 is null or p_sha256 !~ '^[0-9a-f]{64}$' then
    raise exception 'Invalid translated-page completion metadata' using errcode = '22023';
  end if;

  update public.site_translated_pages
  set status = 'ready', object_key = p_object_key, content_type = 'image/webp',
      byte_size = p_byte_size, sha256 = p_sha256, lease_token = null,
      lease_expires_at = null, last_accessed_at = now(), updated_at = now()
  where chapter_id = p_chapter_id and page_number = p_page_number
    and status = 'processing' and lease_token = p_lease_token
    and lease_expires_at > now();
  return found;
end;
$function$;

create or replace function public.fail_site_translated_page(
  p_chapter_id uuid, p_page_number integer, p_lease_token uuid
)
returns boolean language plpgsql security invoker set search_path = public
as $function$
begin
  update public.site_translated_pages
  set status = 'failed', lease_token = null, lease_expires_at = null, updated_at = now()
  where chapter_id = p_chapter_id and page_number = p_page_number
    and status = 'processing' and lease_token = p_lease_token;
  return found;
end;
$function$;

create or replace function public.touch_site_translated_page(
  p_chapter_id uuid, p_page_number integer
)
returns boolean language plpgsql security invoker set search_path = public
as $function$
begin
  update public.site_translated_pages
  set last_accessed_at = now(), updated_at = now()
  where chapter_id = p_chapter_id and page_number = p_page_number and status = 'ready';
  return found;
end;
$function$;

revoke all on function public.claim_site_translated_page(uuid, integer, text, integer) from public, anon, authenticated;
revoke all on function public.complete_site_translated_page(uuid, integer, uuid, text, bigint, text) from public, anon, authenticated;
revoke all on function public.fail_site_translated_page(uuid, integer, uuid) from public, anon, authenticated;
revoke all on function public.touch_site_translated_page(uuid, integer) from public, anon, authenticated;
grant execute on function public.claim_site_translated_page(uuid, integer, text, integer) to service_role;
grant execute on function public.complete_site_translated_page(uuid, integer, uuid, text, bigint, text) to service_role;
grant execute on function public.fail_site_translated_page(uuid, integer, uuid) to service_role;
grant execute on function public.touch_site_translated_page(uuid, integer) to service_role;

      and lease_token is null and lease_expires_at is null
    )
  )
);

create unique index if not exists site_translated_pages_object_key_uidx
  on public.site_translated_pages (object_key) where object_key is not null;
create index if not exists site_translated_pages_lru_idx
  on public.site_translated_pages (last_accessed_at asc nulls first) where status = 'ready';
create index if not exists site_translated_pages_lease_idx
  on public.site_translated_pages (lease_expires_at) where status = 'processing';

alter table public.site_translated_pages enable row level security;
revoke all on public.site_translated_pages from public, anon, authenticated;
grant select, insert, update, delete on public.site_translated_pages to service_role;

create or replace function public.claim_site_translated_page(
  p_chapter_id uuid, p_page_number integer, p_pipeline_version text,
  p_lease_seconds integer default 180
)
returns table (claimed boolean, status text, object_key text, lease_token uuid)
language plpgsql security invoker set search_path = public
as $function$
declare
  v_row public.site_translated_pages%rowtype;
  v_token uuid := gen_random_uuid();
begin
  if p_chapter_id is null or p_page_number is null or p_page_number < 1 or p_page_number > 200
    or p_pipeline_version is null or length(p_pipeline_version) < 1 or length(p_pipeline_version) > 100
    or p_lease_seconds is null or p_lease_seconds < 30 or p_lease_seconds > 600 then
    raise exception 'Invalid translated-page claim' using errcode = '22023';
  end if;

  insert into public.site_translated_pages as current_page (
    chapter_id, page_number, status, pipeline_version, lease_token, lease_expires_at, updated_at
  ) values (
    p_chapter_id, p_page_number, 'processing', p_pipeline_version,
    v_token, now() + make_interval(secs => p_lease_seconds), now()
  )
  on conflict (chapter_id, page_number) do update
    set status = 'processing', pipeline_version = excluded.pipeline_version,
        object_key = null, content_type = null, byte_size = null, sha256 = null,
        lease_token = excluded.lease_token, lease_expires_at = excluded.lease_expires_at,
        updated_at = excluded.updated_at
    where current_page.pipeline_version <> excluded.pipeline_version
      or (current_page.status <> 'ready'
        and (current_page.status = 'failed'
          or current_page.lease_expires_at is null
          or current_page.lease_expires_at < now()))
  returning * into v_row;

  if found then
    return query select true, v_row.status, v_row.object_key, v_row.lease_token;
    return;
  end if;

  select * into v_row from public.site_translated_pages
  where chapter_id = p_chapter_id and page_number = p_page_number;
  if not found then
    raise exception 'Translated-page claim conflict; retry' using errcode = '40001';
  end if;
  return query select false, v_row.status, v_row.object_key, null::uuid;
end;
$function$;

create or replace function public.complete_site_translated_page(
  p_chapter_id uuid, p_page_number integer, p_lease_token uuid,
  p_object_key text, p_byte_size bigint, p_sha256 text
)
returns boolean language plpgsql security invoker set search_path = public
as $function$
begin
  if p_object_key is null or length(p_object_key) > 1024
    or p_object_key like '/%' or p_object_key like '%..%'
    or p_byte_size is null or p_byte_size < 1 or p_byte_size > 25165824
    or p_sha256 is null or p_sha256 !~ '^[0-9a-f]{64}$' then
    raise exception 'Invalid translated-page completion metadata' using errcode = '22023';
  end if;

  update public.site_translated_pages
  set status = 'ready', object_key = p_object_key, content_type = 'image/webp',
      byte_size = p_byte_size, sha256 = p_sha256, lease_token = null,
      lease_expires_at = null, last_accessed_at = now(), updated_at = now()
  where chapter_id = p_chapter_id and page_number = p_page_number
    and status = 'processing' and lease_token = p_lease_token
    and lease_expires_at > now();
  return found;
end;
$function$;

create or replace function public.fail_site_translated_page(
  p_chapter_id uuid, p_page_number integer, p_lease_token uuid
)
returns boolean language plpgsql security invoker set search_path = public
as $function$
begin
  update public.site_translated_pages
  set status = 'failed', lease_token = null, lease_expires_at = null, updated_at = now()
  where chapter_id = p_chapter_id and page_number = p_page_number
    and status = 'processing' and lease_token = p_lease_token;
  return found;
end;
$function$;

create or replace function public.touch_site_translated_page(
  p_chapter_id uuid, p_page_number integer
)
returns boolean language plpgsql security invoker set search_path = public
as $function$
begin
  update public.site_translated_pages
  set last_accessed_at = now(), updated_at = now()
  where chapter_id = p_chapter_id and page_number = p_page_number and status = 'ready';
  return found;
end;
$function$;

revoke all on function public.claim_site_translated_page(uuid, integer, text, integer) from public, anon, authenticated;
revoke all on function public.complete_site_translated_page(uuid, integer, uuid, text, bigint, text) from public, anon, authenticated;
revoke all on function public.fail_site_translated_page(uuid, integer, uuid) from public, anon, authenticated;
revoke all on function public.touch_site_translated_page(uuid, integer) from public, anon, authenticated;
grant execute on function public.claim_site_translated_page(uuid, integer, text, integer) to service_role;
grant execute on function public.complete_site_translated_page(uuid, integer, uuid, text, bigint, text) to service_role;
grant execute on function public.fail_site_translated_page(uuid, integer, uuid) to service_role;
grant execute on function public.touch_site_translated_page(uuid, integer) to service_role;

      and lease_token is null and lease_expires_at is null
    )
  )
);

create unique index if not exists site_translated_pages_object_key_uidx
  on public.site_translated_pages (object_key) where object_key is not null;
create index if not exists site_translated_pages_lru_idx
  on public.site_translated_pages (last_accessed_at asc nulls first) where status = 'ready';
create index if not exists site_translated_pages_lease_idx
  on public.site_translated_pages (lease_expires_at) where status = 'processing';

alter table public.site_translated_pages enable row level security;
revoke all on public.site_translated_pages from public, anon, authenticated;
grant select, insert, update, delete on public.site_translated_pages to service_role;

create or replace function public.claim_site_translated_page(
  p_chapter_id uuid, p_page_number integer, p_pipeline_version text,
  p_lease_seconds integer default 180
)
returns table (claimed boolean, status text, object_key text, lease_token uuid)
language plpgsql security invoker set search_path = public
as $function$
declare
  v_row public.site_translated_pages%rowtype;
  v_token uuid := gen_random_uuid();
begin
  if p_chapter_id is null or p_page_number is null or p_page_number < 1 or p_page_number > 200
    or p_pipeline_version is null or length(p_pipeline_version) < 1 or length(p_pipeline_version) > 100
    or p_lease_seconds is null or p_lease_seconds < 30 or p_lease_seconds > 600 then
    raise exception 'Invalid translated-page claim' using errcode = '22023';
  end if;

  insert into public.site_translated_pages as current_page (
    chapter_id, page_number, status, pipeline_version, lease_token, lease_expires_at, updated_at
  ) values (
    p_chapter_id, p_page_number, 'processing', p_pipeline_version,
    v_token, now() + make_interval(secs => p_lease_seconds), now()
  )
  on conflict (chapter_id, page_number) do update
    set status = 'processing', pipeline_version = excluded.pipeline_version,
        object_key = null, content_type = null, byte_size = null, sha256 = null,
        lease_token = excluded.lease_token, lease_expires_at = excluded.lease_expires_at,
        updated_at = excluded.updated_at
    where current_page.pipeline_version <> excluded.pipeline_version
      or (current_page.status <> 'ready'
        and (current_page.status = 'failed'
          or current_page.lease_expires_at is null
          or current_page.lease_expires_at < now()))
  returning * into v_row;

  if found then
    return query select true, v_row.status, v_row.object_key, v_row.lease_token;
    return;
  end if;

  select * into v_row from public.site_translated_pages
  where chapter_id = p_chapter_id and page_number = p_page_number;
  if not found then
    raise exception 'Translated-page claim conflict; retry' using errcode = '40001';
  end if;
  return query select false, v_row.status, v_row.object_key, null::uuid;
end;
$function$;

create or replace function public.complete_site_translated_page(
  p_chapter_id uuid, p_page_number integer, p_lease_token uuid,
  p_object_key text, p_byte_size bigint, p_sha256 text
)
returns boolean language plpgsql security invoker set search_path = public
as $function$
begin
  if p_object_key is null or length(p_object_key) > 1024
    or p_object_key like '/%' or p_object_key like '%..%'
    or p_byte_size is null or p_byte_size < 1 or p_byte_size > 25165824
    or p_sha256 is null or p_sha256 !~ '^[0-9a-f]{64}$' then
    raise exception 'Invalid translated-page completion metadata' using errcode = '22023';
  end if;

  update public.site_translated_pages
  set status = 'ready', object_key = p_object_key, content_type = 'image/webp',
      byte_size = p_byte_size, sha256 = p_sha256, lease_token = null,
      lease_expires_at = null, last_accessed_at = now(), updated_at = now()
  where chapter_id = p_chapter_id and page_number = p_page_number
    and status = 'processing' and lease_token = p_lease_token
    and lease_expires_at > now();
  return found;
end;
$function$;

create or replace function public.fail_site_translated_page(
  p_chapter_id uuid, p_page_number integer, p_lease_token uuid
)
returns boolean language plpgsql security invoker set search_path = public
as $function$
begin
  update public.site_translated_pages
  set status = 'failed', lease_token = null, lease_expires_at = null, updated_at = now()
  where chapter_id = p_chapter_id and page_number = p_page_number
    and status = 'processing' and lease_token = p_lease_token;
  return found;
end;
$function$;

create or replace function public.touch_site_translated_page(
  p_chapter_id uuid, p_page_number integer
)
returns boolean language plpgsql security invoker set search_path = public
as $function$
begin
  update public.site_translated_pages
  set last_accessed_at = now(), updated_at = now()
  where chapter_id = p_chapter_id and page_number = p_page_number and status = 'ready';
  return found;
end;
$function$;

revoke all on function public.claim_site_translated_page(uuid, integer, text, integer) from public, anon, authenticated;
revoke all on function public.complete_site_translated_page(uuid, integer, uuid, text, bigint, text) from public, anon, authenticated;
revoke all on function public.fail_site_translated_page(uuid, integer, uuid) from public, anon, authenticated;
revoke all on function public.touch_site_translated_page(uuid, integer) from public, anon, authenticated;
grant execute on function public.claim_site_translated_page(uuid, integer, text, integer) to service_role;
grant execute on function public.complete_site_translated_page(uuid, integer, uuid, text, bigint, text) to service_role;
grant execute on function public.fail_site_translated_page(uuid, integer, uuid) to service_role;
grant execute on function public.touch_site_translated_page(uuid, integer) to service_role;
