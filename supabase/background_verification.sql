-- Background Source Verification & Drive Sync Metadata Migration
-- Records the exact Google Drive video used & verified on every generated Short.
-- Safe and repeatable (`ADD COLUMN IF NOT EXISTS`). Never drops existing data.

alter table public.cloud_scheduled_jobs
    add column if not exists background_source text not null default '';
alter table public.cloud_scheduled_jobs
    add column if not exists background_drive_file_id text not null default '';
alter table public.cloud_scheduled_jobs
    add column if not exists background_filename text not null default '';
alter table public.cloud_scheduled_jobs
    add column if not exists background_file_size bigint not null default 0;
alter table public.cloud_scheduled_jobs
    add column if not exists background_selected_at timestamptz;
alter table public.cloud_scheduled_jobs
    add column if not exists background_download_verified boolean not null default false;
alter table public.cloud_scheduled_jobs
    add column if not exists background_render_verified boolean not null default false;

alter table public.gameplay_rotation_state
    add column if not exists last_sync_at timestamptz;
alter table public.gameplay_rotation_state
    add column if not exists last_sync_status text not null default '';
alter table public.gameplay_rotation_state
    add column if not exists last_sync_error text not null default '';
alter table public.gameplay_rotation_state
    add column if not exists last_sync_total integer not null default 0;
