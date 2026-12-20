-- Persistent Cloud Image Pack Management Schema (Supabase PostgreSQL)
-- Reuses the existing private Supabase Storage bucket: studio-state
-- Storage prefix for uploaded packs: image_pack/cloud_packs/<pack_id>/<filename>
-- Existing 194 image-pack files under studio-state/image_pack/* remain untouched.

create table if not exists public.cloud_image_packs (
    id text primary key,
    name text not null,
    description text not null default '',
    category text not null default 'minecraft',
    enabled boolean not null default true,
    source_type text not null default 'cloud_upload',
    image_count integer not null default 0,
    total_bytes bigint not null default 0,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table if not exists public.cloud_image_assets (
    id text primary key,
    pack_id text not null references public.cloud_image_packs(id) on delete cascade,
    file_name text not null,
    storage_key text not null unique,
    mime_type text not null,
    file_size bigint not null default 0,
    file_hash text not null,
    enabled boolean not null default true,
    created_at timestamptz not null default now(),
    unique (pack_id, file_hash)
);

create index if not exists idx_cloud_image_assets_pack_id
    on public.cloud_image_assets (pack_id);
create index if not exists idx_cloud_image_assets_hash
    on public.cloud_image_assets (file_hash);

alter table public.cloud_image_packs enable row level security;
alter table public.cloud_image_assets enable row level security;

revoke all on table public.cloud_image_packs from anon, authenticated;
revoke all on table public.cloud_image_assets from anon, authenticated;

grant select, insert, update, delete on table public.cloud_image_packs to service_role;
grant select, insert, update, delete on table public.cloud_image_assets to service_role;
