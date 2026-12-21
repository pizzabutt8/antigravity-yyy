-- Dashboard-managed AI API keys (Supabase PostgreSQL)
-- Lets the authenticated admin rotate GEMINI_API_KEY directly from the Lapemint dashboard.
-- Security: RLS enabled, zero anon/authenticated access, service_role only.

create table if not exists public.cloud_ai_keys (
    id text primary key,
    api_key text not null default '',
    key_hint text not null default '',
    updated_at timestamptz not null default now()
);

alter table public.cloud_ai_keys enable row level security;
revoke all on table public.cloud_ai_keys from anon, authenticated;
grant select, insert, update, delete on table public.cloud_ai_keys to service_role;
