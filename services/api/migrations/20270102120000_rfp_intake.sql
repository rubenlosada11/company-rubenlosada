-- Migración 20270102120000 — Flujo agéntico de RFPs (Hito 9, Parte 1): tablas `rfp_metadata`, `rfp_tickets`,
-- `rfp_department_sections` y `rfp_handoffs` (PostgreSQL / Supabase).
--
-- Documentación: docs/agentic-workflows/rfp-intake.md. Se aplica una vez sobre la base de `DATABASE_URL`, desde el SQL Editor
-- de Supabase o con psql:
--
--     psql "<cadena de conexión de Supabase>" -v ON_ERROR_STOP=1 -f migrations/20270102120000_rfp_intake.sql
--
-- Es idempotente (IF NOT EXISTS): repetirla no cambia nada ni borra datos. No contiene credenciales. No toca ninguna otra tabla.
-- Sin ella, `/api/rfps` responde 503 y el resto de la API funciona igual. En SQLite (desarrollo local y tests) la API crea
-- tablas equivalentes (`app/rfp/tables.py`).

begin;

-- 1. Metadatos de las RFP aceptadas. Un documento descartado no tiene fila.
create table if not exists public.rfp_metadata (
    rfp_id              uuid        primary key,
    client_name         text,
    client_country      text,
    currency            text,
    services_requested  jsonb       not null,
    monthly_volume      integer,
    monthly_volume_unit text,
    deadline            date,
    budget_range        text,
    departments_needed  jsonb,
    details             jsonb       not null,
    created_at          timestamptz not null,
    constraint rfp_metadata_client_country_check check (client_country in ('US', 'ES', 'other')),
    constraint rfp_metadata_currency_check check (currency in ('USD', 'EUR')),
    constraint rfp_metadata_monthly_volume_check check (monthly_volume > 0)
);

comment on table public.rfp_metadata is 'Metadatos de las RFP aceptadas. NULL = el documento no lo dice (no es un error).';
comment on column public.rfp_metadata.currency is 'Sale del país del cliente: US → USD, ES → EUR.';
comment on column public.rfp_metadata.deadline is 'Fecha límite de la propuesta, solo si el documento da día, mes y año.';
comment on column public.rfp_metadata.details is 'Contrato RfpMetadata completo, con la cita literal de cada dato.';

-- 2. Tickets: un PDF recibido.
create table if not exists public.rfp_tickets (
    ticket_id         uuid        primary key,
    rfp_id            uuid        references public.rfp_metadata (rfp_id),
    status            text        not null,
    original_filename text        not null,
    raw_pdf_path      text        not null,
    pdf_sha256        text        not null,
    pdf_bytes         integer     not null,
    uploaded_by       text        not null,
    task_id           text        not null,
    processing_state  text        not null,
    attempts          integer     not null,
    error_code        text,
    error_message     text,
    markdown_path     text,
    conversion        jsonb,
    classification    jsonb,
    discard_reason    text,
    routing_plan      jsonb,
    created_at        timestamptz not null,
    updated_at        timestamptz not null,
    finished_at       timestamptz,
    constraint rfp_tickets_rfp_id_key unique (rfp_id),
    constraint rfp_tickets_raw_pdf_path_key unique (raw_pdf_path),
    -- Solo los estados de la Parte 1. Las Partes 2 y 3 ampliarán esta lista con su propia migración.
    constraint rfp_tickets_status_check check (status in ('analizando', 'descartado', 'analisis_completo')),
    constraint rfp_tickets_processing_state_check
        check (processing_state in ('queued', 'running', 'retrying', 'succeeded', 'failed')),
    -- Un pipeline que ha fallado no puede dar un ticket por terminado, ni al revés.
    constraint rfp_tickets_finished_check check ((status = 'analizando') = (processing_state <> 'succeeded')),
    constraint rfp_tickets_finished_at_check check ((status = 'analizando') = (finished_at is null)),
    constraint rfp_tickets_discard_reason_check check ((status = 'descartado') = (discard_reason is not null)),
    constraint rfp_tickets_completed_check check (status <> 'analisis_completo' or rfp_id is not null),
    constraint rfp_tickets_error_check check ((processing_state = 'failed') = (error_code is not null))
);

comment on table public.rfp_tickets is 'Documentos recibidos como posible RFP y el estado de su análisis.';
comment on column public.rfp_tickets.status is 'Estado de negocio. El de la ejecución está en processing_state.';
comment on column public.rfp_tickets.task_id is 'Única tarea de Celery que puede escribir en el ticket.';
comment on column public.rfp_tickets.updated_at is 'Último avance. Si se queda quieto, el ticket está atascado y se puede reintentar.';
comment on column public.rfp_tickets.raw_pdf_path is 'Ruta relativa a la raíz del repositorio. Nunca sale por la API.';

create index if not exists rfp_tickets_created_at_idx on public.rfp_tickets using btree (created_at);

-- 3. Análisis por departamento: como mucho uno por ticket y departamento, aunque la tarea se repita.
create table if not exists public.rfp_department_sections (
    section_id          uuid        primary key,
    ticket_id           uuid        not null references public.rfp_tickets (ticket_id),
    department_id       text        not null,
    owner               text        not null,
    status              text        not null,
    key_aspects         jsonb,
    figures             jsonb,
    missing_information jsonb,
    contradictions      jsonb,
    alerts              jsonb,
    error_code          text,
    created_at          timestamptz not null,
    updated_at          timestamptz not null,
    constraint rfp_department_sections_ticket_department_key unique (ticket_id, department_id),
    constraint rfp_department_sections_department_check check (department_id in ('warehouse', 'lastmile', 'reverse')),
    constraint rfp_department_sections_status_check check (status in ('pending', 'completed', 'failed')),
    constraint rfp_department_sections_key_aspects_check check ((status = 'completed') = (key_aspects is not null))
);

comment on table public.rfp_department_sections is
    'Análisis de la RFP por departamento. Las Partes 2 y 3 añadirán el borrador, la evaluación y la aprobación.';
comment on column public.rfp_department_sections.owner is 'Responsable del departamento (CONTEXT-agentic-workflows.es.md §2.1).';

-- 4. Entrega a la Parte 2. La fila se escribe en la misma transacción que `analisis_completo`.
create table if not exists public.rfp_handoffs (
    ticket_id        uuid        primary key references public.rfp_tickets (ticket_id),
    contract_version text        not null,
    payload          jsonb       not null,
    created_at       timestamptz not null
);

comment on table public.rfp_handoffs is
    'Resultado del synthesizer con contrato versionado (docs/agentic-workflows/rfp-intake.md §7).';

-- 5. Acceso. Solo la API y el worker, con el rol de `DATABASE_URL` (propietario). Son datos de clientes: la API REST de
--    Supabase no ve nada, tampoco con `service_role`.
alter table public.rfp_metadata enable row level security;
alter table public.rfp_tickets enable row level security;
alter table public.rfp_department_sections enable row level security;
alter table public.rfp_handoffs enable row level security;
revoke all on table public.rfp_metadata from public, anon, authenticated, service_role;
revoke all on table public.rfp_tickets from public, anon, authenticated, service_role;
revoke all on table public.rfp_department_sections from public, anon, authenticated, service_role;
revoke all on table public.rfp_handoffs from public, anon, authenticated, service_role;

commit;
