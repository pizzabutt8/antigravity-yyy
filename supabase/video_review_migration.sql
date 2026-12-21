-- Lapemint Mandatory Video Review & Approval System Migration (Supabase PostgreSQL)
-- Safe, additive, idempotent migration: does NOT drop tables or delete existing data.
-- Run once in the Supabase SQL Editor for project `antigravity-yyy-connectors`.

-- 1. Disable automatic YouTube publishing globally (mandatory review before upload).
update public.cloud_schedule_config
set auto_publish = false,
    updated_at = now()
where id = 'daily';

-- 2. Add review, approval, rejection, and replacement tracking columns safely.
alter table public.cloud_scheduled_jobs
    add column if not exists review_video_storage_key text not null default '',
    add column if not exists thumbnail_storage_key text not null default '',
    add column if not exists duration_sec double precision not null default 0,
    add column if not exists rejection_reason text not null default '',
    add column if not exists replacement_count integer not null default 0,
    add column if not exists max_replacements integer not null default 3,
    add column if not exists parent_job_id text not null default '',
    add column if not exists previous_topics_json text not null default '[]',
    add column if not exists reviewed_at timestamptz,
    add column if not exists approved_at timestamptz,
    add column if not exists uploaded_at timestamptz,
    add column if not exists generated_at timestamptz;

-- 3. Expand job_type & status check constraints safely without touching existing rows.
do $$
declare
    c_name text;
begin
    for c_name in
        select conname
        from pg_constraint
        where conrelid = 'public.cloud_scheduled_jobs'::regclass
          and contype = 'c'
          and pg_get_constraintdef(oid) like '%job_type%'
    loop
        execute format('alter table public.cloud_scheduled_jobs drop constraint %I', c_name);
    end loop;

    alter table public.cloud_scheduled_jobs
        add constraint cloud_scheduled_jobs_job_type_check
        check (job_type in ('publish_project', 'daily_short', 'review_upload'));

    for c_name in
        select conname
        from pg_constraint
        where conrelid = 'public.cloud_scheduled_jobs'::regclass
          and contype = 'c'
          and pg_get_constraintdef(oid) like '%status%'
          and pg_get_constraintdef(oid) not like '%privacy_status%'
    loop
        execute format('alter table public.cloud_scheduled_jobs drop constraint %I', c_name);
    end loop;

    alter table public.cloud_scheduled_jobs
        add constraint cloud_scheduled_jobs_status_check
        check (status in (
            'scheduled', 'queued', 'processing', 'pending_review', 'approved',
            'uploading', 'completed', 'rejected', 'review_limit_reached',
            'failed', 'retry_pending', 'cancelled'
        ));
end $$;

-- 4. Force auto_publish = false on any unapproved pending/scheduled jobs.
update public.cloud_scheduled_jobs
set auto_publish = false
where approved_at is null
  and status in ('scheduled', 'pending_review', 'rejected', 'review_limit_reached');

-- 5. Indexes for review queue polling & replacement lineage.
create index if not exists idx_cloud_jobs_review_status
    on public.cloud_scheduled_jobs (status, updated_at desc);
create index if not exists idx_cloud_jobs_parent_job_id
    on public.cloud_scheduled_jobs (parent_job_id);

-- 6. Replace claim_due_cloud_jobs with strict approval enforcement:
--    - NEVER claims pending_review, rejected, review_limit_reached, completed, cancelled, or failed jobs.
--    - Generation jobs (daily_short) can be claimed when scheduled/retry_pending and due.
--    - Upload jobs (publish_project, review_upload) can ONLY be claimed when approved_at IS NOT NULL
--      AND rejection_reason = '' AND youtube_video_id = ''.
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
            (
                job_type = 'daily_short'
                and (
                    (status = 'scheduled' and scheduled_for <= now())
                    or (status = 'retry_pending' and coalesce(next_retry_at, scheduled_for) <= now())
                    or (status in ('queued', 'processing') and (lease_expires_at is null or lease_expires_at < now()))
                )
            )
            or (
                job_type in ('publish_project', 'review_upload')
                and approved_at is not null
                and rejection_reason = ''
                and youtube_video_id = ''
                and (
                    (status in ('approved', 'scheduled') and scheduled_for <= now())
                    or (status = 'retry_pending' and coalesce(next_retry_at, scheduled_for) <= now())
                    or (status in ('queued', 'processing', 'uploading') and (lease_expires_at is null or lease_expires_at < now()))
                )
            )
        )
        and status not in ('pending_review', 'rejected', 'review_limit_reached', 'completed', 'cancelled', 'failed')
        and attempt_count < max_attempts
        and is_permanent_error = false
        order by
            case when job_type in ('publish_project', 'review_upload') then 0 else 1 end asc,
            scheduled_for asc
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

-- 7. Keep RLS strict (service_role only).
revoke all on function public.claim_due_cloud_jobs(text, integer, integer) from public, anon, authenticated;
grant execute on function public.claim_due_cloud_jobs(text, integer, integer) to service_role;
