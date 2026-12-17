create table if not exists public.studio_connectors (
    id text primary key,
    name text not null,
    category text not null,
    kind text not null,
    description text not null,
    status text not null default 'disconnected',
    config_json text not null default '{}',
    secrets_enc text not null default '',
    capabilities_json text not null default '[]',
    is_custom boolean not null default false,
    last_tested_at text,
    last_error text not null default '',
    updated_at text not null
);

alter table public.studio_connectors enable row level security;
revoke all on table public.studio_connectors from anon, authenticated;
grant select, insert, update, delete on table public.studio_connectors to service_role;
