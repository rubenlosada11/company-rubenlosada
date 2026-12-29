# Servidor MCP de TrackFlow

Expone el gestor de incidencias y el inventario de TrackFlow como herramientas que un agente de IA puede descubrir y usar,
protegidas con OAuth. Lo usan el agente de soporte ([`docs/agent/langgraph-agent.md`](../../docs/agent/langgraph-agent.md))
y cualquier otro cliente MCP autorizado.

Es un proceso independiente. No tiene base de datos ni reglas de negocio propias: traduce cada herramienta a la API que ya
existe ([`services/api`](../../services/api/)), que no se ha modificado.

- **Incidencias:** consultar, contar, registrar y cambiar de estado.
- **Inventario:** solo lectura.

## 1. Arquitectura

```mermaid
graph LR
    A["Agente de soporte<br/>(LangGraph)"] -- "2 · MCP + token" --> S
    I["Otro cliente MCP<br/>(p. ej. Inspector)"] -- "2 · MCP + token" --> S
    A -. "1 · pide un token" .-> K["Proveedor OAuth<br/>(Keycloak)"]
    I -. "1 · login del usuario" .-> K
    subgraph S["Servidor MCP"]
        G["MCP Auth<br/>401 / 403"] --> T["6 tools"] --> L["Lista de rutas<br/>permitidas"]
    end
    S -. "claves públicas" .-> K
    L -- "3 · HTTP + cuenta de servicio" --> API["API de TrackFlow<br/>/api/incidents · /inventory"]
```

Qué ocurre cuando alguien pregunta al agente por la incidencia 12:

1. El router del agente decide que necesita el gestor de incidencias.
2. El agente pide un token al proveedor OAuth, o reutiliza el que tiene.
3. Abre una sesión MCP, descubre las tools y llama a `get_incident`.
4. El servidor comprueba el token: firma, emisor, audiencia, caducidad y scope.
5. El servidor llama a `GET /api/incidents/12` con **su propia** cuenta y valida la respuesta.
6. El agente recibe los datos y redacta la respuesta.

| Término | Aquí significa |
| --- | --- |
| **MCP** | Protocolo abierto con el que un modelo o un agente usa herramientas de otro programa |
| **Cliente MCP** | El programa que se conecta: el agente de soporte o el Inspector |
| **Discovery** | El cliente pregunta qué tools hay, con sus parámetros (`tools/list`). No las tiene escritas en su código |
| **Tool invocation** | El cliente pide ejecutar una con sus argumentos (`tools/call`) |
| **OAuth** | Estándar para dar acceso con un token limitado y temporal en lugar de una contraseña |
| **Resource Server** | Este servidor: valida tokens, pero no los emite ni ve contraseñas |
| **Protected Resource Metadata** | Documento público (RFC 9728) que dice a un cliente sin token dónde conseguirlo y qué scopes existen |
| **JWT** | El token: datos firmados por el proveedor. Se comprueba con su clave pública, sin llamarlo en cada petición |
| **Scope** | Permiso concreto que lleva el token, p. ej. `incidents:read` |

| Fichero | Contenido |
| --- | --- |
| [`server.py`](./trackflow_mcp/server.py) | Aplicación, transporte y arranque |
| [`config.py`](./trackflow_mcp/config.py) | Variables de entorno |
| [`auth.py`](./trackflow_mcp/auth.py) · [`scopes.py`](./trackflow_mcp/scopes.py) | OAuth con `mcpauth` y scope de cada tool |
| [`tools/`](./trackflow_mcp/tools/) · [`schemas.py`](./trackflow_mcp/schemas.py) | Las tools y sus datos de entrada y salida |
| [`api.py`](./trackflow_mcp/api.py) | Cliente de la API y lista de rutas permitidas |
| [`errors.py`](./trackflow_mcp/errors.py) · [`audit.py`](./trackflow_mcp/audit.py) | Códigos de error y registro de invocaciones |

## 2. Puesta en marcha

Requisitos: Python 3.12 o posterior, [`uv`](https://docs.astral.sh/uv/) y Docker para el proveedor OAuth de pruebas. Los
comandos son para PowerShell y, salvo que se diga otra cosa, desde `mcps\trackflow-mcp`. La API, Keycloak y el servidor se
quedan en marcha: cada uno necesita su propia terminal, y en ese orden.

**1. Dependencias**

```powershell
uv sync
```

Instala [FastMCP](https://gofastmcp.com) 4 (servidor MCP), [`mcpauth`](https://mcp-auth.dev) 0.2.0b1 (OAuth), `pyjwt`
(tokens), `httpx2` (llamadas a la API) y `uvicorn` (servidor HTTP), con las versiones exactas de `uv.lock`. Es un proyecto
aparte de `services/api` porque usan versiones incompatibles de la biblioteca `mcp`.

**2. API de TrackFlow.** Una de las dos, desde la raíz del repositorio:

- Con datos de prueba, sin tocar los tuyos. Crea la cuenta de servicio, la escribe en pantalla y lo borra todo al cerrar
  con Ctrl+C:

  ```powershell
  uv run --project services/api python scripts/temporary_api.py --port 8000
  ```

- Con tus datos: arranca la API como siempre y registra la cuenta de servicio en <http://127.0.0.1:8000/docs>
  (`POST /users`). Basta el rol `user`. Usa una cuenta solo para esto.

**3. Proveedor OAuth.** Copia `keycloak\.env.example` a `keycloak\.env`, rellena los valores y arranca Keycloak:

```powershell
docker run --rm --name trackflow-keycloak -p 127.0.0.1:8080:8080 --env-file keycloak/.env -v "${PWD}/keycloak/trackflow-realm.json:/opt/keycloak/data/import/trackflow-realm.json:ro" quay.io/keycloak/keycloak:26.8.4 start-dev --import-realm
```

**4. Servidor MCP.** Copia `.env.example` a `.env`, pon el email y la contraseña de la cuenta de servicio y arranca:

```powershell
uv run --env-file .env trackflow-mcp
```

**5. Comprobación**

```powershell
Invoke-RestMethod http://127.0.0.1:8100/health
Invoke-RestMethod http://127.0.0.1:8100/.well-known/oauth-protected-resource/mcp
```

La primera responde `ok`; la segunda, el identificador del recurso, el emisor y los scopes. El endpoint MCP es
`http://127.0.0.1:8100/mcp` y sin token responde 401.

**6. Agente de soporte (opcional).** En `services\api\.env`:

```ini
TRACKFLOW_MCP_URL=http://127.0.0.1:8100/mcp
MCP_OAUTH_TOKEN_URL=http://127.0.0.1:8080/realms/trackflow/protocol/openid-connect/token
MCP_CLIENT_ID=trackflow-support-agent
MCP_CLIENT_SECRET=<el SUPPORT_AGENT_CLIENT_SECRET de keycloak\.env>
```

Reinicia la API para que las lea. Si en el paso 2 usaste los datos de prueba, el puerto 8000 está ocupado: arranca la tuya en
otro, p. ej. con `--port 8001`. El agente consultará los datos de prueba.

### Variables de entorno

| Variable | Obligatoria | Uso |
| --- | --- | --- |
| `MCP_OAUTH_ISSUER` | Sí | Emisor OIDC de confianza. Tiene que estar en marcha al arrancar |
| `TRACKFLOW_API_EMAIL` · `TRACKFLOW_API_PASSWORD` | Sí | Cuenta de servicio en la API. **Secreta** |
| `MCP_SERVER_URL` | No: `http://127.0.0.1:<puerto>/mcp` | Dirección pública del endpoint, identificador del recurso y audiencia de los tokens |
| `TRACKFLOW_API_URL` | No: `http://127.0.0.1:8000` | API con las incidencias y el inventario |
| `MCP_SERVER_HOST` · `MCP_SERVER_PORT` | No: `127.0.0.1` · `8100` | Dónde escucha el proceso |
| `MCP_ALLOWED_ORIGINS` | No: ninguno | Orígenes de navegador autorizados (CORS) |

Con una variable ausente o insegura (p. ej. `http://` fuera de este equipo), el servidor **no arranca** y dice cuál es.

## 3. Herramientas

| Tool | Parámetros | Devuelve |
| --- | --- | --- |
| `get_incident` | `incident_id` | Una incidencia: `id`, `status`, `category`, `origin`, `branch`, `created_at`, `updated_at` |
| `list_incidents` | Opcionales: `status`, `category`, `origin`, `branch`, `limit` (20; máximo 100) | `total` y las más recientes en `incidents` |
| `create_incident` | `title`, `description`, `category`, `origin`, `branch` | La incidencia creada, siempre `open` |
| `update_incident_status` | `incident_id`, `status` | La incidencia con su estado nuevo |
| `get_inventory_product` | `sku_id` | Un SKU: `id`, `name`, `sku`, `client_name`, `category`, `warehouse`, `current_stock`, `stock_by_warehouse` |
| `list_inventory_products` | Opcional: `warehouse` (`LA` o `ZGZ`) | `total` y `products` |

- Los nombres y valores son los de la API. Sus significados viajan en la descripción de cada parámetro.
- Transiciones de estado: `open` → `in_progress` o `discarded`; `in_progress` → `resolved` o `discarded`. Las aplica la API.
- **Las respuestas no incluyen el título ni la descripción** de una incidencia: son texto libre y pueden llevar datos de un
  cliente.
- Las órdenes de inventario (`/inventory/orders`) no se exponen: llevan identificadores de empleados y números de
  seguimiento, y ninguna herramienta los necesita.

Ejemplos de argumentos, con valores ficticios:

```json
{"name": "get_incident", "arguments": {"incident_id": 12}}
{"name": "list_incidents", "arguments": {"status": "open", "category": "lost_parcel", "limit": 5}}
{"name": "create_incident", "arguments": {"title": "Pedido de ejemplo sin entregar", "description": "El transportista lo da por entregado y la marca no lo ha recibido.", "category": "lost_parcel", "origin": "customer", "branch": "zaragoza_office"}}
{"name": "update_incident_status", "arguments": {"incident_id": 12, "status": "in_progress"}}
{"name": "get_inventory_product", "arguments": {"sku_id": 2}}
```

La petición HTTP completa de la primera:

```http
POST /mcp HTTP/1.1
Host: 127.0.0.1:8100
Authorization: Bearer <access token>
Content-Type: application/json
Accept: application/json, text/event-stream

{"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_incident", "arguments": {"incident_id": 12}}}
```

## 4. Seguridad

### Permisos

Cada tool exige un único scope y ningún scope incluye a otro.

| Tool | Scope | Operación en la API | Con el scope | Sin el scope |
| --- | --- | --- | --- | --- |
| `get_incident` | `incidents:read` | `GET /api/incidents/{id}` | La incidencia | HTTP 403 |
| `list_incidents` | `incidents:read` | `GET /api/incidents` | Recuento y lista | HTTP 403 |
| `create_incident` | `incidents:write` | `POST /api/incidents` | Incidencia creada | HTTP 403, no se crea |
| `update_incident_status` | `incidents:manage` | `PATCH /api/incidents/{id}/status` | Estado cambiado | HTTP 403, no cambia |
| `get_inventory_product` | `inventory:read` | `GET /inventory/products/{id}` | El SKU y su stock | HTTP 403 |
| `list_inventory_products` | `inventory:read` | `GET /inventory/products` | Los SKUs y su stock | HTTP 403 |

Descubrir las tools (`tools/list`) exige un token válido, pero ningún scope: el catálogo es el mismo para todos y dice qué
permiso pide cada una.

### Cómo se valida un token

`mcpauth` actúa como *Resource Server*. Se rechaza con **401** el token que falta, está mal formado, ha caducado, no tiene
fecha de caducidad o es de otra firma, otro emisor u otra audiencia; y con **403**, el que es válido pero no tiene el scope.
La comprobación se hace dos veces: en HTTP, antes de que el protocolo MCP lea la petición, y justo antes de ejecutar la tool.

El token del cliente **nunca se reenvía** a la API, como exige la especificación de MCP: el servidor usa su propia cuenta.
La consecuencia es que la API ve siempre a esa cuenta, no a la persona. Quién hizo qué se sabe por el registro del servidor.

### Inventario de solo lectura

Lo impiden tres cosas independientes:

1. No existe ninguna tool que escriba. Pedir una inventada devuelve `unknown_tool` y lo explica.
2. El cliente de la API solo deja salir seis combinaciones de método y ruta. Cualquier escritura en `/inventory` se corta
   ahí con `inventory_read_only`, antes de llegar a la red.
3. No hay ningún scope de escritura de inventario.

### Otras medidas

- **TLS:** el servidor habla HTTP y el cifrado lo pone el proxy o el túnel que tenga delante. Fuera de este equipo solo
  acepta direcciones `https://`. Escucha en `127.0.0.1` por defecto.
- **CORS:** ningún origen autorizado por defecto. También se comprueba la cabecera `Host`.
- **Límites:** 5 s de espera a la API, sin reintentos, y 64 KB por petición.
- **Sin sesiones:** cada petición se valida por separado, así que nadie hereda la identidad de otra petición.
- **Registro:** una línea JSON por invocación, sin argumentos, tokens ni cabeceras:

  ```json
  {"timestamp": "2026-12-28T21:25:17.045+00:00", "tool": "update_incident_status", "client_id": "mcp-inspector", "outcome": "error", "error_code": "invalid_transition", "duration_ms": 22.2}
  ```

  `outcome` es `ok`, `error` (la tool ha fallado) o `denied` (401 o 403).

## 5. Errores

Los de autenticación y permisos son respuestas HTTP, para que un cliente estándar sepa reaccionar:

| Situación | Respuesta | `WWW-Authenticate` |
| --- | --- | --- |
| Sin token, no válido o caducado | 401 | Dónde están los metadatos para conseguir uno |
| Falta un scope | 403 | `insufficient_scope` y los scopes que hay que pedir |

Los demás llegan como resultado de la tool con `isError: true` y el texto `código: explicación`:

| Código | Significado |
| --- | --- |
| `invalid_arguments` | Falta un parámetro, sobra o no es válido. Dice cuál |
| `incident_not_found` · `product_not_found` | No existe ese id |
| `invalid_transition` | El cambio de estado no está permitido. Dice por qué |
| `unknown_tool` | No existe esa tool |
| `inventory_read_only` · `operation_not_allowed` | Operación bloqueada antes de salir hacia la API |
| `backend_timeout` · `backend_unavailable` | La API no ha respondido a tiempo o no está en marcha |
| `backend_auth_error` · `backend_error` | La API ha rechazado la cuenta de servicio o ha fallado |
| `insufficient_scope` · `internal_error` | Segunda comprobación del permiso · Fallo no previsto, sin detalles |

Tras un `backend_timeout` en `create_incident`, comprueba con `list_incidents` si se creó antes de repetir.

## 6. Proveedor OAuth

Sirve cualquier proveedor OAuth 2.1/OIDC que publique `/.well-known/openid-configuration` y emita *access tokens* JWT. Se ha
probado con **Keycloak 26.8.4**, con el realm de [`keycloak/trackflow-realm.json`](./keycloak/trackflow-realm.json). Es un
entorno de pruebas: los datos se pierden al parar el contenedor y se vuelven a importar al arrancarlo.

| Qué | Valor en el realm |
| --- | --- |
| Audiencia de los tokens | `MCP_SERVER_URL`, exactamente igual que en el servidor |
| Cliente `trackflow-support-agent` | Confidencial, *client credentials*. Solo puede pedir `incidents:read` e `inventory:read` |
| Cliente `mcp-inspector` | Público, *authorization code* con PKCE. Redirect URI: `http://127.0.0.1:6274/oauth/callback` |
| Usuario `operador` | Con el rol `incidents-operator`: puede recibir los cuatro scopes |
| Usuario `consulta` | Sin ese rol: Keycloak nunca le da `incidents:write` ni `incidents:manage`, aunque los pida |

Con otro proveedor hay que crear los cuatro scopes, los clientes y la audiencia, y poner su emisor en `MCP_OAUTH_ISSUER`.

## 7. Transporte: por qué Streamable HTTP

| | STDIO | Streamable HTTP |
| --- | --- | --- |
| Quién arranca el servidor | Cada cliente, como proceso hijo | Nadie: es un servicio que ya está en marcha |
| Clientes | Uno, en el mismo equipo | Varios, también remotos |
| Autenticación | La del sistema operativo; OAuth no se aplica | OAuth en cada petición |

El agente y los clientes externos son procesos distintos, con permisos distintos: STDIO no lo permite. Se usa la variante
sin sesiones y con respuestas JSON completas en lugar de *streaming*: las tools responden una sola vez, y así funciona
detrás de cualquier proxy.

## 8. Uso desde un cliente externo

Con [MCP Inspector](https://github.com/modelcontextprotocol/inspector), que necesita Node ^22.23.4, ^24.22.1 o ≥ 26.12.1.
Crea `inspector.json`:

```json
{
  "mcpServers": {
    "trackflow": {
      "type": "streamable-http",
      "url": "http://127.0.0.1:8100/mcp",
      "oauth": {
        "clientId": "mcp-inspector",
        "requestRefreshToken": false,
        "scopes": "incidents:read incidents:write incidents:manage inventory:read"
      }
    }
  }
}
```

```powershell
npx @modelcontextprotocol/inspector@2.21.0 --web --config inspector.json
```

Al conectar, abre el login de Keycloak: entra como `operador` o `consulta`. `requestRefreshToken: false` evita que pida un
token de larga duración, que este cliente no tiene permitido.

**Desde fuera de este equipo** hace falta una dirección HTTPS. Un túnel temporal (Cloudflare Tunnel, `localhost.run`…) debe
apuntar **solo** al puerto 8100. Pon la dirección pública, con `/mcp`, en `MCP_SERVER_URL` en los dos `.env` y reinicia
Keycloak y el servidor: si no coincide, todos los tokens se rechazan. Hazlo solo con los datos de prueba. El cliente también
tiene que poder llegar al proveedor OAuth; con el Keycloak local, eso solo ocurre en este equipo.

Desde otro programa en Python, con `langchain-mcp-adapters`, hay un ejemplo real en
[`mcp_client.py`](../../services/api/app/agent/mcp_client.py).

## 9. Integración con el agente de soporte

El agente era un cliente HTTP de la API y ahora es un cliente MCP. El grafo, el router y el RAG son los mismos.

| | Antes | Ahora |
| --- | --- | --- |
| Camino | Agente → API | Agente → servidor MCP → API |
| Identidad | El token de quien pregunta | El cliente OAuth `trackflow-support-agent` |
| Tools | Rutas escritas en su código | Descubiertas en el servidor |

`operational_api.py`, el cliente directo, se ha **borrado**. Un test comprueba que el agente no vuelve a tener otra vía. Solo
pide permisos de lectura, así que ni una pregunta manipulada puede crear o cambiar nada.

## 10. Pruebas

```powershell
uv lock --check
uv run pytest -q
```

165 tests. 161 usan una API simulada y un emisor de tokens propio, que permite fabricar tokens que un proveedor real nunca
emitiría; el servidor es el de verdad, por HTTP. Los 4 de [`test_integration.py`](./tests/test_integration.py) arrancan
además la API real con datos temporales.

Pruebas manuales del 2026-12-28 con Keycloak, la API real con datos de prueba, una dirección pública HTTPS temporal y MCP
Inspector 2.21.0:

| Prueba | Resultado |
| --- | --- |
| Discovery e invocación sin token | 401 |
| Conexión del Inspector: metadatos, login con PKCE y consentimiento | Conectado |
| Discovery con token | Las 6 tools |
| `get_incident` 12 | `resolved`, igual que en la API |
| `create_incident` | Incidencia 96, `open` |
| `update_incident_status` a `in_progress` y a `resolved` | Los dos cambios aplicados |
| Volver a `open` | `invalid_transition` |
| `get_incident` 4820 | `incident_not_found` |
| `get_inventory_product` 2 | 28 unidades en Zaragoza, 0 en Los Ángeles |
| `get_inventory_product` con `current_stock: 999` | `invalid_arguments` |
| Usuario con solo `incidents:read`, sobre el inventario | 403; el Inspector dice qué scope falta |
| `consulta` pide los cuatro scopes | Keycloak solo concede los de lectura |
| Token del agente: crear y cambiar estado | 403 en los dos casos |
| Token del agente: tool inventada `update_inventory_stock` | `unknown_tool`, «solo lectura» |
| Agente: «¿Qué servicios ofrece TrackFlow?» | Responde con el RAG, sin ninguna tool |
| Agente: «Consulta el estado de la incidencia 96.» | **resuelta**, la creada desde el Inspector |

El 2026-12-29 se repitieron las principales en local, sin la dirección pública. Capturas en
[`docs/screenshots/mcp-oauth-server/`](../../docs/screenshots/mcp-oauth-server/): las
[6 tools](../../docs/screenshots/mcp-oauth-server/01-tools.png), una
[consulta](../../docs/screenshots/mcp-oauth-server/02-consultar-incidencia.png), un
[alta](../../docs/screenshots/mcp-oauth-server/03-crear-incidencia.png), un
[cambio de estado](../../docs/screenshots/mcp-oauth-server/04-cambiar-estado.png), el inventario
[por SKU](../../docs/screenshots/mcp-oauth-server/05-inventario.png) y
[por almacén](../../docs/screenshots/mcp-oauth-server/06-inventario-completo.png), el
[permiso insuficiente](../../docs/screenshots/mcp-oauth-server/07-permiso-insuficiente.png), el
[agente](../../docs/screenshots/mcp-oauth-server/08-agente.png) y los
[tests](../../docs/screenshots/mcp-oauth-server/09-tests.png).

Estas pruebas no demuestran el comportamiento con mucha carga, con otro proveedor OAuth ni en producción.

## 11. Limitaciones

- **`mcpauth` 0.2.0b1 es una versión beta**, fijada a propósito: la estable (0.1.1) no publica los metadatos del recurso que
  exige MCP. Se han corregido tres carencias en `auth.py`: aceptaba tokens sin caducidad, descargaba las claves del
  proveedor en cada petición y no decía qué scope faltaba. Revísalo al actualizar.
- **No está desplegado.** No forma parte de `docker-compose.yml`. En Docker, el agente responde con la documentación, pero
  dice que las incidencias y el inventario no están conectados.
- Un token robado vale hasta que caduca (5 minutos en el realm de pruebas): los JWT no se consultan al proveedor.
- La API no sabe qué persona hay detrás de cada petición (sección 4).
- El stock puede tardar hasta 30 segundos en reflejar un movimiento, por la caché de la API.
- Un usuario puede crear incidencias sin límite de frecuencia.
