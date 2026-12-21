-- Persistent Background Gameplay Rotation State (Supabase PostgreSQL)
-- Ensures every generated Short uses a different uploaded gameplay clip until all clips
-- have been used, then reshuffles for a new cycle. Survives GitHub Actions runs & restarts.
-- Security: RLS enabled, service_role only.

create table if not exists public.gameplay_rotation_state (
    id text primary key default 'default',
    cycle_number integer not null default 1,
    queue_json text not null default '[]',
    used_ids_json text not null default '[]',
    last_gameplay_id text not null default '',
    version integer not null default 0,
    updated_at timestamptz not null default now()
);

insert into public.gameplay_rotation_state (id, cycle_number, queue_json, used_ids_json, last_gameplay_id, version, updated_at)
values ('default', 1, '[]', '[]', '', 0, now())
on conflict (id) do nothing;

alter table public.gameplay_rotation_state enable row level security;
revoke all on table public.gameplay_rotation_state from anon, authenticated;
grant select, insert, update, delete on table public.gameplay_rotation_state to service_role;
