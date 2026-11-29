-- Galaxite profile identity fields, role types, and Owner-managed VIP expiry.
alter type public.app_role add value if not exists 'support';
alter type public.app_role add value if not exists 'tester';
alter type public.app_role add value if not exists 'developer';

alter table public.profiles
  add column if not exists avatar_key text not null default 'g0',
  add column if not exists vip_until timestamptz;

do $$
begin
  if not exists (
    select 1 from pg_constraint
    where conrelid = 'public.profiles'::regclass
      and conname = 'profiles_avatar_key_check'
  ) then
    alter table public.profiles
      add constraint profiles_avatar_key_check
      check (avatar_key in ('g0','g1','g2','g3','g4','g5','g6','g7','g8','g9','g10','g11'));
  end if;
end $$;

create or replace function public.assign_profile_role(target_profile_id uuid, requested_role text)
returns void
language plpgsql
security definer
set search_path to ''
as $function$
declare
  actor_id uuid := (select auth.uid());
  actor_role text;
  target_role text;
begin
  if actor_id is null then
    raise exception 'Authentication required' using errcode = '42501';
  end if;
  if requested_role not in ('user','moderator','admin','support','tester','developer') then
    raise exception 'Invalid role' using errcode = '22023';
  end if;

  select p.role::text into actor_role
  from public.profiles p where p.id = actor_id;

  if actor_role = 'owner' then
    null;
  elsif actor_role = 'admin' then
    if requested_role not in ('user','moderator') then
      raise exception 'Only the owner can assign this role' using errcode = '42501';
    end if;
  else
    raise exception 'Not authorized to manage roles' using errcode = '42501';
  end if;

  select p.role::text into target_role
  from public.profiles p
  where p.id = target_profile_id
  for update;

  if target_role is null then
    raise exception 'Account not found' using errcode = 'P0002';
  end if;
  if target_role = 'owner' then
    raise exception 'The owner role is permanent' using errcode = '42501';
  end if;
  if actor_role = 'admin' and target_role not in ('user','moderator') then
    raise exception 'Admins can only manage users and moderators' using errcode = '42501';
  end if;

  perform pg_catalog.set_config('app.role_assignment', 'trusted', true);
  update public.profiles
     set role = requested_role::public.app_role,
         updated_at = pg_catalog.now()
   where id = target_profile_id;
  perform pg_catalog.set_config('app.role_assignment', '', true);
end;
$function$;

revoke all on function public.assign_profile_role(uuid,text) from public, anon;
grant execute on function public.assign_profile_role(uuid,text) to authenticated;

create or replace function public.set_profile_vip(target_profile_id uuid, vip_days integer)
returns timestamptz
language plpgsql
security definer
set search_path to ''
as $function$
declare
  actor_role text;
  target_role text;
  next_vip_until timestamptz;
begin
  select p.role::text into actor_role
  from public.profiles p
  where p.id = (select auth.uid());

  if actor_role is distinct from 'owner' then
    raise exception 'Owner permission required' using errcode = '42501';
  end if;
  if vip_days < 0 or vip_days > 365 then
    raise exception 'VIP duration must be between 0 and 365 days' using errcode = '22023';
  end if;

  select p.role::text into target_role
  from public.profiles p
  where p.id = target_profile_id
  for update;

  if target_role is null then
    raise exception 'Account not found' using errcode = 'P0002';
  end if;
  if target_role = 'owner' then
    raise exception 'Owner profile already has its own permanent status' using errcode = '42501';
  end if;

  next_vip_until := case
    when vip_days = 0 then null
    else pg_catalog.now() + pg_catalog.make_interval(days => vip_days)
  end;

  update public.profiles
     set vip_until = next_vip_until,
         updated_at = pg_catalog.now()
   where id = target_profile_id;

  return next_vip_until;
end;
$function$;

revoke all on function public.set_profile_vip(uuid,integer) from public, anon;
grant execute on function public.set_profile_vip(uuid,integer) to authenticated;
