-- Migración 20261227120000 — Agente de soporte con LangGraph (Parte 1): tabla `agent_traces` (PostgreSQL / Supabase),
-- un trace por ejecución del agente.
--
-- Documentación: docs/agent/langgraph-agent.md. Se aplica una vez sobre la base de `DATABASE_URL`, desde el SQL Editor
-- de Supabase o con psql:
--
--     psql "<cadena de conexión de Supabase>" -v ON_ERROR_STOP=1 -f migrations/20261227120000_agent_traces.sql
--
-- Es idempotente (IF NOT EXISTS): repetirla no cambia nada ni borra datos. No contiene credenciales. No toca ninguna
-- otra tabla. En SQLite (desarrollo local y tests) la API crea una tabla equivalente sin esta migración
-- (`app/agent/trace_store.py`).

begin;

-- 1. Tabla.
create table if not exists public.agent_traces (
    trace_id    uuid             primary key,
    started_at  timestamptz      not null,
    status      text             not null,
    duration_ms double precision not null,
    trace       jsonb            not null,
    constraint agent_traces_status_check
        check (status in ('answered', 'no_context', 'invalid_question', 'error'))
);

comment on table public.agent_traces is
    'Un trace por ejecución del agente de soporte: nodos, routing, fuentes recuperadas y respuesta. Sin el texto de la pregunta.';
comment on column public.agent_traces.trace_id is 'El que devuelve POST /agent/query; también thread_id de los checkpoints.';
comment on column public.agent_traces.status is 'answered, no_context, invalid_question o error.';
comment on column public.agent_traces.trace is 'Trace completo (formato en docs/agent/langgraph-agent.md).';

-- 2. Índice. Consulta habitual: las últimas ejecuciones.
create index if not exists agent_traces_started_at_idx on public.agent_traces using btree (started_at);

-- 3. Acceso. La API lee y escribe con el rol de `DATABASE_URL` (propietario). La API REST de Supabase
--    (anon/authenticated) no ve nada: RLS activado sin políticas y sin privilegios. `service_role` solo lee.
alter table public.agent_traces enable row level security;
revoke all on table public.agent_traces from public, anon, authenticated, service_role;
grant select on table public.agent_traces to service_role;

commit;
