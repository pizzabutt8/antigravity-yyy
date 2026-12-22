-- Persistent Google Drive Parkour Background Video Library & Job Metadata Migration
-- Stores metadata in Supabase Postgres; large gameplay videos (600 MB-1.2 GB+) stay permanently
-- in Google Drive folder `Lapemint_Background_Library`.
-- Security: RLS enabled, zero anon/authenticated access, service_role only.

create table if not exists public.cloud_parkour_videos (
    id text primary key,
    drive_file_id text not null unique,
    title text not null,
    mime_type text not null default 'video/mp4',
    file_size_bytes bigint not null default 0,
    duration_sec double precision not null default 0,
    width integer not null default 0,
    height integer not null default 0,
    drive_md5_checksum text not null default '',
    drive_modified_time text not null default '',
    drive_web_view_link text not null default '',
    thumbnail_url text not null default '',
    is_active boolean not null default true,
    upload_status text not null default 'ready',
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create index if not exists idx_cloud_parkour_videos_active
    on public.cloud_parkour_videos (is_active);
create index if not exists idx_cloud_parkour_videos_drive_id
    on public.cloud_parkour_videos (drive_file_id);

alter table public.cloud_parkour_videos enable row level security;
revoke all on table public.cloud_parkour_videos from anon, authenticated;
grant select, insert, update, delete on table public.cloud_parkour_videos to service_role;

-- Record selected gameplay background video ID & title on every generated Short job
alter table public.cloud_scheduled_jobs
    add column if not exists gameplay_id text not null default '';
alter table public.cloud_scheduled_jobs
    add column if not exists gameplay_drive_file_id text not null default '';
alter table public.cloud_scheduled_jobs
    add column if not exists gameplay_title text not null default '';
