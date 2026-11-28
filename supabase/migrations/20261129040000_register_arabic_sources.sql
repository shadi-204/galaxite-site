-- Register additional Arabic discovery/catalogue sources without enabling ingestion.
-- All sources remain disabled and pending authorization until adapters and access
-- rules have been reviewed and tested.

insert into public.site_content_sources
  (source_key, display_name, base_url, adapter_key, enabled, authorization_status)
values
  ('azora', 'Azora', 'https://azorafly.com', 'azora', false, 'pending'),
  ('swat', 'Swat Manga', 'https://meshmanga.com', 'swat_manga', false, 'pending'),
  ('mangatek', 'MangaTek', 'https://mangatek.com', 'mangatek_catalogue', false, 'pending')
on conflict (source_key) do update
set display_name = excluded.display_name,
    base_url = excluded.base_url,
    adapter_key = excluded.adapter_key,
    enabled = false,
    authorization_status = case
      when public.site_content_sources.authorization_status = 'authorized' then 'authorized'
      else 'pending'
    end,
    updated_at = now();
