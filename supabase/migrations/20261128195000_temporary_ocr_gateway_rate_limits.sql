-- Rate-limit the public temporary OCR gateway across Edge Function isolates.
-- Only a keyed HMAC-SHA-256 digest of the client IP is stored; no raw IP or page data is persisted.

create table if not exists public.site_ocr_request_limits (
  ip_hash text primary key
    check (ip_hash ~ '^[0-9a-f]{64}$'),
  window_started_at timestamptz not null,
  request_count integer not null default 0
    check (request_count >= 0),
  updated_at timestamptz not null default now()
);

create index if not exists site_ocr_request_limits_updated_idx
  on public.site_ocr_request_limits (updated_at);

alter table public.site_ocr_request_limits enable row level security;
revoke all on public.site_ocr_request_limits from public, anon, authenticated;
grant usage on schema public to service_role;
grant select, insert, update, delete on public.site_ocr_request_limits to service_role;

create or replace function public.consume_site_ocr_rate_limit(
  p_ip_hash text,
  p_limit integer default 40
)
returns boolean
language plpgsql
security invoker
set search_path = public
as $function$
declare
  v_now timestamptz := clock_timestamp();
  v_bucket timestamptz := date_trunc('minute', v_now);
  v_count integer;
begin
  if p_ip_hash is null or p_ip_hash !~ '^[0-9a-f]{64}$' then
    raise exception 'Invalid OCR rate-limit key' using errcode = '22023';
  end if;
  if p_limit is null or p_limit < 1 or p_limit > 120 then
    raise exception 'Invalid OCR rate limit' using errcode = '22023';
  end if;

  insert into public.site_ocr_request_limits as current_limit (
    ip_hash, window_started_at, request_count, updated_at
  )
  values (p_ip_hash, v_bucket, 1, v_now)
  on conflict (ip_hash) do update
    set window_started_at = case
          when current_limit.window_started_at = excluded.window_started_at
            then current_limit.window_started_at
          else excluded.window_started_at
        end,
        request_count = case
          when current_limit.window_started_at = excluded.window_started_at
            then current_limit.request_count + 1
          else 1
        end,
        updated_at = excluded.updated_at
  returning request_count into v_count;

  -- Opportunistic cleanup keeps the hash-only limiter table bounded.
  delete from public.site_ocr_request_limits
  where updated_at < v_now - interval '24 hours';

  return v_count <= p_limit;
end;
$function$;

revoke all on function public.consume_site_ocr_rate_limit(text, integer) from public, anon, authenticated;
grant execute on function public.consume_site_ocr_rate_limit(text, integer) to service_role;
