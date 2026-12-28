-- Migración 20261227230000 — Agente de soporte con LangGraph (Parte 2): estados nuevos en `agent_traces`
-- (PostgreSQL / Supabase).
--
-- La Parte 2 añade `partial`, `not_found`, `unavailable` y `needs_details`. Sin esta migración el agente responde igual,
-- pero los traces de esos estados no se guardan (`trace_stored: false`). Requiere 20261227120000_agent_traces.sql.
--
-- Se aplica desde el SQL Editor de Supabase o con psql:
--
--     psql "<cadena de conexión de Supabase>" -v ON_ERROR_STOP=1 -f migrations/20261227230000_agent_traces_status.sql
--
-- Es idempotente: repetirla no cambia nada. Solo sustituye la restricción de `status`; no toca las filas, los permisos ni
-- otras tablas. SQLite no la necesita.

begin;

alter table public.agent_traces drop constraint if exists agent_traces_status_check;
alter table public.agent_traces add constraint agent_traces_status_check
    check (status in (
        'answered', 'partial', 'not_found', 'unavailable', 'needs_details', 'no_context', 'invalid_question', 'error'
    ));

comment on column public.agent_traces.status is
    'answered, partial, not_found, unavailable, needs_details, no_context, invalid_question o error.';

commit;
