import type { Milestone } from "@/types";

/** Fuente: docs/hitos.md. Un hito se marca “entregado” cuando su Pull Request se fusiona en `main`. */
export const MILESTONES: readonly Milestone[] = [
  {
    number: 1,
    name: "Sitio web público",
    status: "delivered",
    summary: "Landing comercial y formulario de captación de leads con validación completa.",
    paths: ["uis/landing/"],
    demos: [{ label: "Demo pública", url: "https://landingtrackflow.rubenlosada.com/" }],
  },
  {
    number: 2,
    name: "Scripts de automatización y procesamiento de datos",
    status: "delivered",
    summary:
      "Modelos de dominio y utilidades TypeScript (filtrado, ordenamiento, búsqueda, agregaciones y validaciones) con interfaz de prueba manual.",
    paths: ["packages/shared/", "uis/script-automatizacion/"],
    demos: [{ label: "Demo pública", url: "https://scriptsautotrackflow.rubenlosada.com/" }],
  },
  {
    number: 3,
    name: "Talent Pipeline Tracker",
    status: "delivered",
    summary:
      "Aplicación Next.js de People & Talent para gestionar el pipeline de candidaturas sobre la API pública de Talent Tracker.",
    paths: ["uis/talent-pipeline-tracker/"],
    demos: [{ label: "Demo pública", url: "https://talent-pipeline-tracker.rubenlosada.com/" }],
  },
  {
    number: 4,
    name: "Ingeniería impulsada por IA",
    status: "delivered", // PR #3 fusionada en main el 2026-09-21
    summary:
      "Memory bank, AGENTS.md, reglas y skill para agentes; web corporativa y backoffice sobre el contexto de empresa.",
    paths: ["memory-bank/", "AGENTS.md", ".agents/", "uis/website/", "uis/backoffice/"],
    demos: [
      { label: "Demo website", url: "https://websitetrackflow.rubenlosada.com/" },
      { label: "Demo backoffice", url: "https://backofficetrackflow.rubenlosada.com/" },
    ],
  },
  {
    number: 5,
    name: "Gestión de inventario backend",
    status: "delivered", // PR #18 (API) y #19 (interfaz) fusionadas en main el 2026-11-01
    summary:
      "API de inventario unificada de Los Ángeles y Zaragoza (/inventory): SKUs, entradas y salidas de stock con SQLModel y stock calculado por almacén, con su interfaz de operaciones en el backoffice.",
    paths: ["services/api/", "uis/backoffice/"],
  },
  {
    number: 6,
    name: "Mejora del Pipeline: Subflows, Tests y Dashboard de Negocio",
    status: "delivered", // entregado al fusionar su PR en main (2026-11)
    summary:
      "Pipeline semanal de desempeño con subflows de Prefect 3 (extracción, transformación con una task por KPI y carga), tests unitarios de los KPIs y dashboard de negocio en el backoffice (/reporting).",
    paths: ["data/pipelines/", "data/process/", "tests/pipelines/", "uis/backoffice/"],
  },
  {
    number: 7,
    name: "RAG y Base de Conocimiento",
    status: "delivered", // entregado al fusionar su PR en main (2026-12)
    summary:
      "Asistente para el equipo Comercial que responde sobre SLA, devoluciones, transportistas y almacenamiento a partir de la documentación interna: chunking semántico, Qdrant, modelos de 4Geeks, POST /knowledge/query y página /conocimiento del backoffice.",
    paths: ["data/process/", "data/pipelines/", "services/api/", "uis/backoffice/", "docs/rag/"],
  },
  {
    number: 8,
    name: "Memoria y Auto-mejora de Agentes (Parte 1)",
    status: "delivered", // PR #44 fusionada en main el 2027-01-01
    summary:
      "El agente de soporte recuerda entre conversaciones las correcciones de cada usuario, solo si las aprueba de forma expresa: autoevaluación, propuesta, registro de auditoría, caducidad y datos prohibidos bloqueados por código.",
    paths: ["services/api/", "data/eval/agent/", "docs/agent/"],
  },
  {
    number: 8,
    name: "Aseguramiento de Agentes: Harness y Guardrails (Parte 2)",
    status: "delivered", // PR #46 fusionada en main el 2027-01-02
    summary:
      "El agente de soporte clasifica cada mensaje antes de actuar: vuelve a TrackFlow tras una charla y rechaza el uso personal, los intentos de cambiar sus instrucciones y la información protegida. Trata los documentos y los datos de las herramientas como datos, revisa sus respuestas y registra cada activación.",
    paths: ["services/api/", "data/eval/agent/", "docs/agent/"],
  },
  {
    number: 9,
    name: "Flujo Agéntico de RFPs: Recepción y Enrutamiento (Parte 1)",
    status: "delivered", // PR #49 fusionada en main el 2027-01-02
    summary:
      "Ventas sube una solicitud de propuesta en PDF y ve qué pide el cliente, qué tiene que pedir a cada departamento y a quién, y qué falta por preguntar. Lo analiza en segundo plano un grafo de agentes que trabaja por departamentos y deja cada dato con su cita.",
    paths: ["data/pipelines/", "services/api/", "uis/backoffice/", "docs/agentic-workflows/"],
  },
];
