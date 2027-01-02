import { Badge } from "@/components/Badge";
import { PageSection } from "@/components/PageSection";
import { Quote } from "@/components/rfps/Quote";
import { entero, tamanoFichero } from "@/lib/formato";
import {
  CONFIDENCE_LABELS,
  DEPARTMENT_LABELS,
  DOCUMENT_KIND_LABELS,
  groupActions,
  LANGUAGE_LABELS,
  SERVICE_LABELS,
} from "@/lib/rfps";
import type {
  Classification,
  DepartmentBrief,
  DocumentInfo,
  Evidence,
  RequestedService,
  RfpMetadata,
  RfpResult,
  SalesAction,
} from "@/types/rfps";

const PANEL = "rounded-2xl border border-slate-200 bg-white p-5 shadow-sm";
const SUMMARY =
  "cursor-pointer rounded font-semibold text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-700";
const NOT_FOUND = "No consta en el documento";

/** Resultado para Ventas: primero qué hay que hacer y con quién; después, los datos y las citas que lo apoyan. */
export function RfpResultView({ result }: { result: RfpResult }) {
  const actions = groupActions(result.sales_actions);
  return (
    <div className="space-y-10">
      <p className={`${PANEL} leading-relaxed text-slate-800`}>{result.executive_summary}</p>

      {actions.first.length > 0 ? (
        <section aria-labelledby="antes" className="rounded-2xl border border-amber-200 bg-amber-50 p-5 text-amber-950">
          <h2 id="antes" className="font-heading text-xl">
            Antes de empezar
          </h2>
          <ul className="mt-3 list-disc space-y-2 pl-5 text-sm">
            {actions.first.map((action) => (
              <li key={action.text}>{action.text}</li>
            ))}
          </ul>
        </section>
      ) : null}

      <PageSection id="departamentos" title="Qué pedir a cada departamento">
        {actions.departments.length > 0 ? (
          <div className="space-y-4">
            {result.departments.map((brief) => (
              <Department key={brief.department_id} brief={brief} />
            ))}
          </div>
        ) : (
          <p className={`${PANEL} text-sm text-slate-700`}>
            Lo que pide el cliente no lo cubre ninguno de los departamentos que participan en las propuestas.
          </p>
        )}
        {result.inactive_departments.length > 0 ? (
          <div className="mt-4 text-sm text-slate-700">
            <p className="font-semibold">No intervienen</p>
            <ul className="mt-1 space-y-2">
              {result.inactive_departments.map((item) => (
                <li key={item.department_id}>
                  {item.department}: {item.reason}
                  {item.evidence ? <Quote evidence={item.evidence} /> : null}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
      </PageSection>

      {actions.client.length > 0 ? <ClientQuestions actions={actions.client} /> : null}

      {result.contradictions.length > 0 ? (
        <PageSection
          id="contradicciones"
          title="Datos que se contradicen"
          description="Se muestran todos tal como aparecen. Solo el cliente puede decir cuál vale."
        >
          <div className="space-y-4">
            {result.contradictions.map((item) => (
              <div key={item.description} className={PANEL}>
                <p className="font-semibold text-slate-900">{item.description}</p>
                <ul className="mt-2 space-y-2 text-sm text-slate-700">
                  {item.statements.map((statement, index) => (
                    <li key={index}>
                      <strong>{statement.value}</strong> · {statement.source}
                      <Quote evidence={statement.evidence} />
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        </PageSection>
      ) : null}

      {result.unassigned_needs.length > 0 ? (
        <PageSection
          id="sin-asignar"
          title="Peticiones sin departamento"
          description="El cliente lo pide, pero no lo cubre ninguno de los departamentos que participan en las propuestas."
        >
          <ul className={`${PANEL} space-y-3 text-sm text-slate-700`}>
            {result.unassigned_needs.map((item) => (
              <li key={item.mention}>
                <strong>{item.mention}</strong>
                <Quote evidence={item.evidence} />
              </li>
            ))}
          </ul>
        </PageSection>
      ) : null}

      <MetadataSection metadata={result.metadata} />
    </div>
  );
}

function Department({ brief }: { brief: DepartmentBrief }) {
  const { key_aspects: aspects, figures, missing_information: missing } = brief.analysis;
  return (
    <article data-department={brief.department_id} className={PANEL}>
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h3 className="font-heading text-lg text-slate-900">{brief.department}</h3>
        <p className="text-sm text-slate-700">
          Responsable: <strong>{brief.owner}</strong>
        </p>
      </div>
      <p className="mt-2 text-slate-800">{brief.request}</p>
      {figures.length > 0 ? (
        <dl className="mt-4 grid gap-x-6 gap-y-3 text-sm sm:grid-cols-2">
          {figures.map((figure) => (
            <div key={figure.concept}>
              <dt className="font-semibold text-slate-700">{figure.label}</dt>
              <dd className="text-slate-900">{figure.value}</dd>
            </div>
          ))}
        </dl>
      ) : null}
      {missing.length > 0 ? (
        <p className="mt-4 text-sm text-slate-700">
          <strong>Falta saber:</strong> {missing.map((item) => item.label.toLowerCase()).join(", ")}.
        </p>
      ) : null}
      <details className="mt-4 text-sm">
        <summary className={SUMMARY}>Aspectos clave y citas del documento ({aspects.length})</summary>
        <ul className="mt-3 space-y-3 text-slate-800">
          {aspects.map((aspect) => (
            <li key={aspect.text}>
              {aspect.text}
              <Quote evidence={aspect.evidence} />
            </li>
          ))}
        </ul>
      </details>
    </article>
  );
}

function ClientQuestions({ actions }: { actions: SalesAction[] }) {
  return (
    <PageSection
      id="preguntas"
      title="Qué preguntar al cliente"
      description="Datos que el documento no da y que hacen falta para preparar la propuesta."
    >
      <ul className={`${PANEL} space-y-3 text-sm text-slate-800`}>
        {actions.map((action) => (
          <li key={action.text}>
            {action.text}
            {action.department_id ? (
              <span className="text-slate-500"> · para {DEPARTMENT_LABELS[action.department_id]}</span>
            ) : null}
          </li>
        ))}
      </ul>
    </PageSection>
  );
}

const COUNTRY_NAMES = { US: "Estados Unidos", ES: "España" } as const;

function MetadataSection({ metadata }: { metadata: RfpMetadata }) {
  const country = metadata.client_country;
  const volume = metadata.monthly_volume;
  return (
    <PageSection id="datos" title="Datos de la solicitud" description="Cada dato lleva la cita del documento de la que sale.">
      <dl className={`${PANEL} grid gap-x-8 gap-y-5 text-sm md:grid-cols-2`}>
        <Datum label="Cliente" value={metadata.client_name?.text} evidence={metadata.client_name?.evidence} />
        <Datum
          label="País"
          value={country === "US" || country === "ES" ? COUNTRY_NAMES[country] : metadata.client_country_evidence?.text}
          evidence={metadata.client_country_evidence?.evidence}
        />
        <Services label="Servicios que pide" services={metadata.services_requested} />
        <Services label="Servicios que no necesita" services={metadata.services_excluded} empty="No excluye ninguno" />
        <Datum
          label="Volumen mensual"
          value={volume ? `${entero(volume.amount)} ${volume.unit}` : null}
          evidence={volume?.evidence}
        />
        <Datum label="Fecha límite de la propuesta" value={metadata.deadline?.text} evidence={metadata.deadline?.evidence} />
        <Datum label="Inicio del servicio" value={metadata.service_start?.text} evidence={metadata.service_start?.evidence} />
        <Datum label="Presupuesto" value={metadata.budget_range?.text} evidence={metadata.budget_range?.evidence} />
        <Datum label="Moneda de la propuesta" value={metadata.currency} missing="Depende del país del cliente" />
      </dl>
    </PageSection>
  );
}

interface DatumProps {
  label: string;
  value?: string | null;
  evidence?: Evidence;
  missing?: string;
}

function Datum({ label, value, evidence, missing = NOT_FOUND }: DatumProps) {
  return (
    <div>
      <dt className="font-semibold text-slate-700">{label}</dt>
      <dd className={value ? "text-slate-900" : "text-slate-500"}>
        {value ?? missing}
        {evidence ? <Quote evidence={evidence} /> : null}
      </dd>
    </div>
  );
}

function Services({ label, services, empty = NOT_FOUND }: { label: string; services: RequestedService[]; empty?: string }) {
  return (
    <div>
      <dt className="font-semibold text-slate-700">{label}</dt>
      <dd className={services.length > 0 ? "text-slate-900" : "text-slate-500"}>
        {services.length === 0
          ? empty
          : services.map((item) => (
              <div key={item.service} className="mb-2 last:mb-0">
                {SERVICE_LABELS[item.service]}
                <Quote evidence={item.evidence} />
              </div>
            ))}
      </dd>
    </div>
  );
}

/** En qué se basa la clasificación. En un descarte se muestra abierta y sin los motivos, que ya están encima. */
export function ClassificationPanel({ classification }: { classification: Classification }) {
  const showReasons = classification.outcome === "accepted";
  return (
    <details open={!showReasons} className={`${PANEL} text-sm`}>
      <summary className={SUMMARY}>
        Clasificación: {DOCUMENT_KIND_LABELS[classification.document_kind]}, confianza{" "}
        {CONFIDENCE_LABELS[classification.confidence]}
      </summary>
      <div className="mt-3 space-y-3 text-slate-800">
        {classification.needs_review ? <Badge tone="amber">Por confirmar</Badge> : null}
        {showReasons ? (
          <ul className="space-y-1">
            {classification.reasons.map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
        ) : null}
        <div>
          <p className="font-semibold">Citas en las que se basa</p>
          {classification.evidence.map((evidence) => (
            <Quote key={evidence.quote} evidence={evidence} />
          ))}
        </div>
        {classification.ambiguous_elements.length > 0 ? (
          <div>
            <p className="font-semibold">Elementos dudosos</p>
            <ul className="mt-1 list-disc pl-5">
              {classification.ambiguous_elements.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </div>
        ) : null}
      </div>
    </details>
  );
}

const DECIMAL = new Intl.NumberFormat("es-ES", { maximumFractionDigits: 1 });

export function DocumentPanel({ document, sizeBytes }: { document: DocumentInfo; sizeBytes: number }) {
  const { metrics, warnings } = document;
  const { readability } = metrics;
  const rows: [string, string][] = [
    ["Páginas", entero(metrics.pages)],
    ["Palabras", entero(metrics.words)],
    ["Secciones", entero(metrics.sections)],
    ["Tablas", entero(metrics.tables)],
    ["Idioma", LANGUAGE_LABELS[metrics.language]],
    ["Tamaño", tamanoFichero(sizeBytes)],
    ["Tokens estimados", entero(metrics.estimated_tokens)],
  ];
  const scores: [string, number | null][] = [
    ["Facilidad de lectura (Flesch)", readability.flesch_reading_ease],
    ["Curso escolar (Flesch-Kincaid)", readability.flesch_kincaid_grade],
    ["Índice de niebla (Gunning Fog)", readability.gunning_fog],
  ];
  return (
    <details className={`${PANEL} text-sm`} open={warnings.length > 0}>
      <summary className={SUMMARY}>
        Documento: {entero(metrics.pages)} {metrics.pages === 1 ? "página" : "páginas"}, {entero(metrics.words)} palabras
      </summary>
      {warnings.map((warning) => (
        <p key={warning} className="mt-3 rounded-xl border border-amber-200 bg-amber-50 px-4 py-2 text-amber-950">
          {warning}
        </p>
      ))}
      <dl className="mt-3 grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-4">
        {rows.map(([label, value]) => (
          <div key={label}>
            <dt className="text-slate-600">{label}</dt>
            <dd className="font-semibold text-slate-900">{value}</dd>
          </div>
        ))}
        {scores.map(([label, value]) =>
          value === null ? null : (
            <div key={label}>
              <dt className="text-slate-600">{label}</dt>
              <dd className="font-semibold text-slate-900">{DECIMAL.format(value)}</dd>
            </div>
          )
        )}
      </dl>
      {readability.applicable ? null : (
        <p className="mt-3 text-slate-600">Legibilidad no calculada: {readability.reason}</p>
      )}
    </details>
  );
}
