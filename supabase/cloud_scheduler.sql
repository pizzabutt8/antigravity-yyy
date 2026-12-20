-- Persistent Lapemint Cloud Scheduler Schema (Supabase PostgreSQL)
-- Run this once in the Supabase SQL Editor for your project.
-- Security: RLS enabled, anonymous/authenticated access revoked; service_role only.

create table if not exists public.cloud_schedule_config (
    id text primary key default 'daily',
    enabled boolean not null default true,
    daily_time_local text not null default '19:40',
    timezone text not null default 'Asia/Kolkata',
    privacy_status text not null default 'public',
    auto_approve_scripts boolean not null default true,
    auto_publish boolean not null default true,
    min_director_score double precision not null default 7.0,
    categories_json text not null default '["Minecraft Mysteries","Gaming Facts","Shocking Experiments","Horror Lore"]',
    last_run_at timestamptz,
    next_run_at timestamptz,
    updated_at timestamptz not null default now()
);

-- Seed / update daily schedule to 19:40 IST (Asia/Kolkata)
insert into public.cloud_schedule_config (id, enabled, daily_time_local, timezone, privacy_status, auto_approve_scripts, auto_publish, updated_at)
values ('daily', true, '19:40', 'Asia/Kolkata', 'public', true, true, now())
on conflict (id) do update
set enabled = true,
    daily_time_local = '19:40',
    timezone = 'Asia/Kolkata',
    auto_publish = true,
    updated_at = now();

create table if not exists public.cloud_scheduled_jobs (
    id text primary key,
    idempotency_key text not null unique,
    job_type text not null check (job_type in ('publish_project', 'daily_short')),
    project_id text default '',
    title text not null default '',
    description text not null default '',
    tags_json text not null default '[]',
    category text not null default 'Minecraft Mysteries',
    privacy_status text not null default 'public' check (privacy_status in ('public', 'unlisted', 'private')),
    auto_publish boolean not null default false,
    video_storage_key text not null default '',
    video_local_path text not null default '',
    timezone text not null default 'Asia/Kolkata',
    scheduled_for timestamptz not null,
    status text not null default 'scheduled' check (
        status in ('scheduled', 'queued', 'processing', 'uploading', 'completed', 'failed', 'retry_pending', 'cancelled')
    ),
    attempt_count integer not null default 0,
    max_attempts integer not null default 4,
    next_retry_at timestamptz,
    is_permanent_error boolean not null default false,
    error_code text not null default '',
    last_error text not null default '',
    youtube_video_id text not null default '',
    youtube_url text not null default '',
    locked_by text not null default '',
    locked_at timestamptz,
    lease_expires_at timestamptz,
    completed_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create index if not exists idx_cloud_jobs_due
    on public.cloud_scheduled_jobs (status, scheduled_for, next_retry_at);

create table if not exists public.cloud_job_runs (
    id bigserial primary key,
    job_id text not null references public.cloud_scheduled_jobs(id) on delete cascade,
    worker_id text not null,
    attempt_number integer not null,
    status text not null,
    message text not null default '',
    error_code text not null default '',
    youtube_video_id text not null default '',
    started_at timestamptz not null default now(),
    finished_at timestamptz
);

create index if not exists idx_cloud_job_runs_job_id
    on public.cloud_job_runs (job_id, started_at desc);

-- Atomic job claiming function using SKIP LOCKED so concurrent workers never double-execute.
create or replace function public.claim_due_cloud_jobs(
    p_worker_id text,
    p_limit integer default 3,
    p_lease_seconds integer default 1800
)
returns setof public.cloud_scheduled_jobs
language plpgsql
security definer
set search_path = public
as $$
begin
    return query
    with candidates as (
        select id
        from public.cloud_scheduled_jobs
        where (
            (status = 'scheduled' and scheduled_for <= now())
            or (status = 'retry_pending' and coalesce(next_retry_at, scheduled_for) <= now())
            or (status in ('queued', 'processing', 'uploading') and (lease_expires_at is null or lease_expires_at < now()))
        )
        and attempt_count < max_attempts
        and is_permanent_error = false
        order by scheduled_for asc
        limit greatest(1, least(coalesce(p_limit, 3), 20))
        for update skip locked
    )
    update public.cloud_scheduled_jobs j
    set status = 'queued',
        locked_by = p_worker_id,
        locked_at = now(),
        lease_expires_at = now() + make_interval(secs => greatest(60, coalesce(p_lease_seconds, 1800))),
        attempt_count = j.attempt_count + 1,
        updated_at = now()
    from candidates c
    where j.id = c.id
    returning j.*;
end;
$$;

alter table public.cloud_schedule_config enable row level security;
alter table public.cloud_scheduled_jobs enable row level security;
alter table public.cloud_job_runs enable row level security;

revoke all on table public.cloud_schedule_config from anon, authenticated;
revoke all on table public.cloud_scheduled_jobs from anon, authenticated;
revoke all on table public.cloud_job_runs from anon, authenticated;
revoke all on sequence public.cloud_job_runs_id_seq from anon, authenticated;
revoke all on function public.claim_due_cloud_jobs(text, integer, integer) from public, anon, authenticated;

grant select, insert, update, delete on table public.cloud_schedule_config to service_role;
grant select, insert, update, delete on table public.cloud_scheduled_jobs to service_role;
grant select, insert, update, delete on table public.cloud_job_runs to service_role;
grant usage, select on sequence public.cloud_job_runs_id_seq to service_role;
grant execute on function public.claim_due_cloud_jobs(text, integer, integer) to service_role;
