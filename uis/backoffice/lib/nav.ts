/** Secciones de la página de inicio (`/`) y páginas del backoffice. */
export const NAV_ITEMS = [
  { label: "Resumen", href: "/#resumen" },
  { label: "Áreas de negocio", href: "/#areas" },
  { label: "Iniciativas", href: "/#iniciativas" },
  { label: "Hitos del proyecto", href: "/#hitos" },
  { label: "Telemetría técnica", href: "/#telemetria" },
  { label: "Desempeño semanal", href: "/reporting" },
  { label: "Base de conocimiento", href: "/conocimiento" },
  { label: "Solicitudes de propuesta", href: "/rfps" },
  { label: "Proveedores", href: "/proveedores" },
  { label: "Análisis de incidencias", href: "/incidencias" },
  { label: "Incidencias", href: "/gestor-incidencias" },
  { label: "Registrar incidencia", href: "/gestor-incidencias/nueva" },
  { label: "Inventario", href: "/inventory/products" },
  { label: "Historial de movimientos", href: "/inventory/orders" },
] as const;
