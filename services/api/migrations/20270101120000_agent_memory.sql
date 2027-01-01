-- Migración 20270101120000 — Memoria del agente de soporte (Hito 8, Parte 1): tablas `agent_memory`,
-- `agent_memory_proposals` y `agent_memory_audit` (PostgreSQL / Supabase).
--
-- Documentación: docs/agent/agent-memory.md. Se aplica una vez sobre la base de `DATABASE_URL`, desde el SQL Editor de
-- Supabase o con psql:
--
--     psql "<cadena de conexión de Supabase>" -v ON_ERROR_STOP=1 -f migrations/20270101120000_agent_memory.sql
--
-- Es idempotente: repetirla no cambia nada ni borra datos. No contiene credenciales. No toca ninguna otra tabla. Sin ella,
-- el agente responde igual, pero avisa de que la memoria no está disponible. En SQLite (desarrollo local y tests) la API
-- crea tablas equivalentes (`app/agent/memory/sql_store.py`).

begin;

-- 1. Recuerdos aprobados y vigentes. Una fila por usuario y asunto.
create table if not exists public.agent_memory (
    id                 uuid        primary key,
    user_id            text        not null,
    memory_key         text        not null,
    category           text        not null,
    content            text        not null,
    version            integer     not null,
    source_proposal_id uuid        not null,
    created_at         timestamptz not null,
    approved_at        timestamptz not null,
    expires_at         timestamptz not null,
    constraint agent_memory_user_key unique (user_id, memory_key),
    -- Una autorización no puede escribir dos veces.
    constraint agent_memory_source_proposal_id_key unique (source_proposal_id),
    constraint agent_memory_category_check
        check (category in ('carrier_rule', 'incident_context', 'client_report_preference')),
    constraint agent_memory_content_check check (char_length(content) between 1 and 500),
    constraint agent_memory_version_check check (version >= 1)
);

comment on table public.agent_memory is
    'Recuerdos del agente de soporte, aprobados uno a uno por su usuario. Independiente del RAG (Qdrant).';
comment on column public.agent_memory.memory_key is 'Asunto: p. ej. carrier_rule:seur:es. Único por usuario.';
comment on column public.agent_memory.source_proposal_id is 'Propuesta aprobada de la que sale la versión actual.';
comment on column public.agent_memory.expires_at is 'A partir de esta fecha no se usa y se borra en la siguiente limpieza.';

-- 2. Propuestas. Solo una pendiente por usuario y conversación.
create table if not exists public.agent_memory_proposals (
    id                 uuid        primary key,
    user_id            text        not null,
    conversation_id    uuid        not null,
    origin_trace_id    uuid        not null,
    parent_proposal_id uuid,
    operation          text        not null,
    category           text        not null,
    memory_key         text        not null,
    content            text        not null,
    content_hash       text        not null,
    justification      text        not null,
    evidence           text,
    target_memory_id   uuid,
    target_version     integer,
    status             text        not null,
    created_at         timestamptz not null,
    expires_at         timestamptz not null,
    resolved_at        timestamptz,
    constraint agent_memory_proposals_operation_check check (operation in ('create', 'update')),
    constraint agent_memory_proposals_category_check
        check (category in ('carrier_rule', 'incident_context', 'client_report_preference')),
    constraint agent_memory_proposals_status_check check (status in (
        'pending', 'committed', 'rejected', 'superseded', 'discarded', 'expired', 'conflict'
    )),
    constraint agent_memory_proposals_target_check
        check (operation = 'create' or (target_memory_id is not null and target_version is not null))
);

comment on table public.agent_memory_proposals is
    'Propuestas de recuerdo del agente. Una propuesta no es un recuerdo: solo se guarda si el usuario la aprueba.';
comment on column public.agent_memory_proposals.origin_trace_id is
    'Trace (agent_traces) del mensaje que la originó. El mensaje completo no se guarda.';
comment on column public.agent_memory_proposals.evidence is
    'Fragmento literal del mensaje. NULL si contenía algún dato que no se puede guardar.';

create unique index if not exists agent_memory_proposals_one_pending
    on public.agent_memory_proposals using btree (user_id, conversation_id) where status = 'pending';
create index if not exists agent_memory_proposals_key_idx
    on public.agent_memory_proposals using btree (user_id, memory_key);

-- 3. Auditoría. Solo inserciones.
create table if not exists public.agent_memory_audit (
    id               bigint      generated always as identity primary key,
    occurred_at      timestamptz not null,
    event            text        not null,
    user_id          text        not null,
    conversation_id  uuid,
    trace_id         uuid,
    proposal_id      uuid,
    memory_id        uuid,
    memory_version   integer,
    decision         text,
    proposed_content text,
    approved_content text,
    detail           jsonb       not null,
    constraint agent_memory_audit_event_check check (event in (
        'proposed', 'blocked', 'decision', 'memory_written', 'write_failed', 'memory_expired', 'duplicate_removed',
        'memory_deleted'
    )),
    constraint agent_memory_audit_decision_check check (decision in (
        'APPROVE', 'REJECT', 'EDIT', 'AMBIGUOUS', 'UNRELATED', 'EXPIRED'
    ))
);

comment on table public.agent_memory_audit is
    'Registro de la memoria del agente: propuestas, decisiones (también los rechazos) y escrituras. Solo inserción.';
comment on column public.agent_memory_audit.user_id is 'Usuario del token que decidió. Nunca sale del texto del mensaje.';

create index if not exists agent_memory_audit_user_idx on public.agent_memory_audit using btree (user_id, id);

-- UPDATE, DELETE y TRUNCATE fallan para cualquier rol, incluido el propietario.
create or replace function public.agent_memory_audit_reject_changes()
    returns trigger
    language plpgsql
    set search_path = ''
as $$
begin
    raise exception 'agent_memory_audit es de solo inserción: % no está permitido', tg_op
        using errcode = 'insufficient_privilege';
end;
$$;

revoke all on function public.agent_memory_audit_reject_changes() from public, anon, authenticated;

drop trigger if exists agent_memory_audit_no_update_delete on public.agent_memory_audit;
create trigger agent_memory_audit_no_update_delete
    before update or delete on public.agent_memory_audit
    for each row execute function public.agent_memory_audit_reject_changes();

drop trigger if exists agent_memory_audit_no_truncate on public.agent_memory_audit;
create trigger agent_memory_audit_no_truncate
    before truncate on public.agent_memory_audit
    for each statement execute function public.agent_memory_audit_reject_changes();

-- 4. Acceso. Solo la API, con el rol de `DATABASE_URL` (propietario). Los recuerdos son privados de cada usuario: la API
--    REST de Supabase no ve nada, tampoco con `service_role`.
alter table public.agent_memory enable row level security;
alter table public.agent_memory_proposals enable row level security;
alter table public.agent_memory_audit enable row level security;
revoke all on table public.agent_memory from public, anon, authenticated, service_role;
revoke all on table public.agent_memory_proposals from public, anon, authenticated, service_role;
revoke all on table public.agent_memory_audit from public, anon, authenticated, service_role;

commit;
