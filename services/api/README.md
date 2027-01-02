# TrackFlow API — Proveedores, incidencias e inventario

API de TrackFlow con cinco módulos, protegidos con autenticación JWT:

- **Directorio de proveedores** (`/suppliers`): el registro centralizado que sustituye a las hojas de cálculo de Carlos
  Vega (Carrier Operations) y Ana Whitfield (Warehouse Operations) y unifica los mercados de USA y España. Fuente de
  verdad de campos, categorías, estados y datos iniciales: [`CONTEXT-directorio.md`](../../CONTEXT-directorio.md).
- **Analizador de incidencias** (`/api/incidents`): valida el CSV de incidencias de CX y calcula sus métricas con el
  paquete compartido [`packages/analisis-incidencias`](../../packages/analisis-incidencias/README.md). Ver
  [Analizador de incidencias](#analizador-de-incidencias).
- **Gestor de incidencias** (también en `/api/incidents`): registro, listado con filtros, cambio de estado y resumen
  de las incidencias de TrackFlow, con el CSV del analizador como datos iniciales. Fuente de verdad:
  [`CONTEXT-gestor-incidencias.es.md`](../../CONTEXT-gestor-incidencias.es.md). Ver
  [Gestor de incidencias](#gestor-de-incidencias).
- **Inventario (Hito 5)** (`/inventory`): SKUs de los almacenes de Los Ángeles y Zaragoza y sus entradas y salidas de
  stock, con el stock calculado siempre por almacén. Base SQL con **SQLModel** (SQLite en local; PostgreSQL/Supabase
  con `DATABASE_URL`). Fuente de verdad: [`CONTEXT-gestor-inventario.es.md`](../../CONTEXT-gestor-inventario.es.md).
  Ver [Inventario](#inventario-hito-5) y la documentación completa en [`docs/inventario.md`](../../docs/inventario.md).
- **Solicitudes de propuesta (Hito 9)** (`/api/rfps`): recibe una RFP en PDF, la analiza en segundo plano y dice a Ventas qué
  pedir a cada departamento. Ver [Solicitudes de propuesta](#solicitudes-de-propuesta-rfp-hito-9).
- **Autenticación** (`/auth`, `/users`, `/profiles`): usuarios y perfiles en TinyDB, login con JWT Bearer y protección
  de rutas. Ver [Autenticación](#autenticación) y la documentación completa en
  [`docs/autenticacion.md`](../../docs/autenticacion.md).

**Stack:** Python ≥ 3.12, [uv](https://docs.astral.sh/uv/), FastAPI, Pydantic y TinyDB (base de datos en un fichero
JSON) para proveedores, incidencias y usuarios, una elección deliberada de esos ejercicios. El inventario usa SQLModel
(SQLAlchemy) sobre SQLite en local o PostgreSQL/Supabase (driver psycopg). Sin Docker. La consumen
las páginas `/proveedores`, `/incidencias` y `/gestor-incidencias` del [backoffice](../../uis/backoffice/README.md).

> Todas las rutas de proveedores e incidencias exigen un token (`Authorization: Bearer`). Solo son públicas
> `POST /users`, `POST /auth/login`, `POST /auth/token` y `/health`. Hoy se usa en **local**. Antes de publicarla, lee
> los riesgos pendientes de [`docs/autenticacion.md`](../../docs/autenticacion.md#auditoría-de-seguridad) y las
> instrucciones (no ejecutadas) de [`docs/despliegue-api.md`](../../docs/despliegue-api.md).

**Contratos de respuesta:** toda ruta con cuerpo JSON declara `response_model` en su decorador y responde con un
esquema de salida que enumera sus campos (nunca un modelo persistido, un esquema de entrada ni un `dict`). Al añadir
una ruta, haz lo mismo: `tests/test_serialization.py` falla si falta. Inventario, decisiones y excepciones (204 y la
descarga CSV) en [`docs/serialization-audit.md`](../../docs/serialization-audit.md).

## Instalación

Requiere `uv` (`uv --version`). Desde la raíz del repo, en Windows PowerShell (un comando por línea):

```powershell
cd services\api
uv sync
```

`uv sync` crea `.venv/` e instala las versiones exactas de `uv.lock` (FastAPI, Pydantic, TinyDB, uvicorn,
python-multipart, python-jose, libpass con bcrypt, SQLModel y el paquete local `analisis-incidencias` en modo editable; y
pytest + httpx2 + pytest-cov para los tests).

## Ejecución

La primera vez, crea el `.env` (ignorado en git) y genera la clave de firma de los tokens. Pega la clave en
`SECRET_KEY=`:

```powershell
Copy-Item .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Después:

```powershell
uv run seed
uv run --env-file .env create-admin tu.email@trackflow.test
uv run --env-file .env uvicorn app.main:app --reload --port 8000
```

- `create-admin` pide una contraseña y crea el primer administrador. Solo hace falta una vez.
- API: http://localhost:8000 · Swagger UI (botón **Authorize** con tu email y contraseña): http://localhost:8000/docs
- Comprobación rápida: http://localhost:8000/health → `{"status":"ok"}`
- Sin `SECRET_KEY` válida (falta, tiene menos de 32 caracteres o vale `change-me`) la API **no arranca** y explica
  cómo generarla. Tampoco arranca con un `REGISTRATION_CODE` de menos de 12 caracteres.

| Variable | Por defecto | Para qué |
| --- | --- | --- |
| `SECRET_KEY` | — (**obligatoria**) | Clave de firma de los JWT, de al menos 32 caracteres |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `30` | Minutos de validez de cada token |
| `REGISTRATION_CODE` | — (registro abierto) | Código de invitación que exige `POST /users` (≥ 12 caracteres). Mejora adicional de AUTH-02, fuera del enunciado ([detalle](../../docs/autenticacion.md#mejora-adicional-código-de-invitación-registration_code)). **Defínelo antes de publicar la API** |
| `AUTH_DB_PATH` | `services/api/db/auth.json` | Fichero de TinyDB de usuarios y perfiles |
| `SUPPLIERS_DB_PATH` | `services/api/db/suppliers.json` | Fichero de TinyDB de proveedores |
| `INCIDENTS_DB_PATH` | `services/api/db/incidents.json` | Fichero de TinyDB del gestor de incidencias |
| `DATABASE_URL` | SQLite en `services/api/db/inventory.db` | Base SQL del inventario (URL de SQLAlchemy). Para Supabase/PostgreSQL (cadena *Session pooler*, `postgresql+psycopg://…?sslmode=require`, entre comillas) ver [`docs/inventario.md`](../../docs/inventario.md#conectar-supabase) |
| `CORS_ALLOWED_ORIGINS` | `http://localhost:3002,http://127.0.0.1:3002` | Orígenes del navegador autorizados (el backoffice). Admite las cabeceras `Authorization`, `X-Request-Id` y `X-Session-Id` y expone `Content-Disposition` (descargas) y `X-Request-Id` |
| `TELEMETRY_PSEUDONYM_KEY` | — | Clave secreta (≥ 32 caracteres) de los seudónimos de usuario de la telemetría. Sin ella, los eventos que exigen `userId` se descartan (aviso al arrancar) |
| `TELEMETRY_ENDPOINT` | — | Reservada para un colector externo. Se valida al arrancar, pero no se usa: los eventos se guardan en `DATABASE_URL` |
| `TELEMETRY_ENVIRONMENT` | `development` | `environment` de los eventos (`development`, `test` o `production`) |

## Seeder

```powershell
uv run seed
```

Carga los **15 proveedores iniciales** de `CONTEXT-directorio.md` (copiados en [`app/seed.py`](./app/seed.py); un test
comprueba que son idénticos a los del CONTEXT). Cada uno pasa por el mismo modelo Pydantic que la API y recibe su
`updated_at` del servidor.

Es **idempotente**: identifica cada proveedor por `(name, country)` (el nombre sin distinguir mayúsculas) e inserta
solo los que falten. Los existentes no se modifican, así que no pisa tarifas ni estados cambiados desde la API.

Primera ejecución sobre una base vacía (lista cada proveedor con `+` y termina con el resumen):

```text
Base de datos: C:\...\services\api\db\suppliers.json
  + UPS Ground (USA)
  + FedEx Ground (USA)
  …
  + ReturnBear (USA)
Seeder completed.
Inserted: 15
Skipped: 0
Total: 15
```

Segunda ejecución: cada proveedor aparece como `= … (ya existe)` y el resumen es `Inserted: 0`, `Skipped: 15`,
`Total: 15`. Para empezar de cero, borra `db\suppliers.json` y vuelve a ejecutarlo.

> El candado de [`app/database.py`](./app/database.py) protege las peticiones dentro de la API, no entre procesos:
> ejecuta el seeder con la API parada o sin estar editando proveedores a la vez.

## Autenticación

Resumen. El detalle (permisos, errores, verificación y auditoría) está en
[`docs/autenticacion.md`](../../docs/autenticacion.md).

- `User` (email, `hashed_password` con bcrypt, `is_active`, `role` = `admin` · `manager` · `user`, `created_at`) y
  `Profile` (`name`, `phone`, `address`), 1 a 1, **solo en TinyDB** (`db/auth.json`). Sin tablas en ninguna otra base
  de datos.
- JWT HS256 con `sub` (UUID del usuario en TinyDB), `iat` y `exp`. Sin sesiones ni cookies.
- La dependencia `get_current_user` ([`app/dependencies.py`](./app/dependencies.py)) valida el token y devuelve el
  usuario activo. Cualquier fallo es un 401; actuar sobre algo ajeno es un 403. Desde AUTH-03 también rechaza los
  tokens emitidos antes del último cambio de contraseña (`password_changed_at`).
- **Recuperación de contraseña (AUTH-03):** enlaces opacos de un solo uso (30 min, solo su SHA-256 en
  `db/auth.json`, tabla `password_reset_tokens`) enviados con [Resend](https://resend.com) desde
  [`app/services/email.py`](./app/services/email.py). Variables: `RESEND_API_KEY` (sin ella no se envían emails),
  `MAIL_FROM` **entre comillas dobles** en el `.env` (`MAIL_FROM="TrackFlow <no-reply@tu-dominio>"`, dominio verificado
  en Resend), `FRONTEND_BASE_URL` (por defecto `http://localhost:3002`) y `RESET_TOKEN_EXPIRE_MINUTES` (15–60, 30 por
  defecto). Los tests nunca envían emails. **Si cambias el `.env`, para la API (`Ctrl+C`) y vuelve a arrancarla:**
  `--reload` recarga el código, pero no las variables. Comprueba también que no queden dos APIs arrancadas: la antigua
  seguiría ocupando el puerto 8000. Al pedir un enlace, la consola debe mostrar
  `trackflow.email: Email password_reset … enviado (id …)`.

| Método y ruta | Acceso |
| --- | --- |
| `POST /users` | pública: registro, siempre con rol `user`; con `REGISTRATION_CODE`, exige `invitation_code` (si no, 403) |
| `POST /auth/login` · `POST /auth/token` | pública: JSON `{email, password}` · formulario OAuth2 de Swagger |
| `GET /auth/me` | Bearer: email, rol y perfil |
| `POST /auth/forgot-password` | pública: siempre 200 con el mismo mensaje; si el email es de un usuario activo, envía el enlace por email (AUTH-03) |
| `POST /auth/reset-password` | pública: `{token, new_password}`; enlace de un solo uso (400 si no vale); cierra todas las sesiones (AUTH-03) |
| `POST /auth/change-password` | Bearer: `{current_password, new_password}` (400 si la actual no es correcta); devuelve un token nuevo y cierra las demás sesiones (AUTH-03) |
| `GET /users` · `GET /users/{id}` | Bearer: `admin`/`manager`, o el propio usuario en `/{id}` |
| `PUT /users/{id}` | Bearer: email, el propio usuario y con `current_password`; `role` e `is_active`, solo `admin`. Sin `password` (422): se cambia con `/auth/change-password` |
| `DELETE /users/{id}` | Bearer: el propio usuario o `admin` (borra también el perfil) |
| `GET /profiles/me` · `PUT /profiles/me` | Bearer: solo el propio perfil |
| Las 6 rutas de `/suppliers` y las 7 de `/api/incidents` (2 del analizador y 5 del gestor) | Bearer: cualquier usuario autenticado |
| `GET /health` | pública |

Desde PowerShell 5.1:

```powershell
$login = Invoke-RestMethod -Method Post -Uri "http://localhost:8000/auth/login" -ContentType "application/json" -Body '{"email": "tu.email@trackflow.test", "password": "tu-contraseña"}'
$h = @{ Authorization = "Bearer $($login.access_token)" }
Invoke-RestMethod "http://localhost:8000/auth/me" -Headers $h
```

Los ejemplos de proveedores e incidencias de más abajo usan esa variable `$h`.

## Modelo de proveedor

| Campo | Tipo | Lo envía | Reglas |
| --- | --- | --- | --- |
| `id` | entero | servidor | `doc_id` que asigna TinyDB |
| `name` | texto | cliente, obligatorio | no vacío |
| `country` | texto | cliente, obligatorio | `USA` o `Spain` |
| `categories` | lista | cliente, obligatorio | al menos 1 de: `carrier_last_mile`, `carrier_international`, `warehouse_supplies`, `packaging_materials`, `reverse_logistics`, `fleet_maintenance`, `it_and_wms_software`, `cleaning_and_facilities` (los repetidos se eliminan) |
| `rate_per_shipment` | número | cliente, obligatorio | `> 0`, finito; no admite texto ni booleanos |
| `currency` | texto | cliente, obligatorio | `USD` si el país es `USA`, `EUR` si es `Spain` (otra combinación → 422) |
| `status` | texto | cliente, obligatorio | `active` o `suspended` |
| `service_zone` | texto o `null` | cliente, opcional | |
| `contact_email` | texto o `null` | cliente, opcional | formato básico `algo@dominio.tld` |
| `notes` | texto o `null` | cliente, opcional | |
| `updated_at` | fecha ISO 8601 (UTC) | servidor | se genera al crear y **cada vez que cambia la tarifa**; cambiar el estado no lo toca. Si el cliente lo envía, se ignora |

Modelos en [`app/models.py`](./app/models.py): `SupplierCreate`, `SupplierRateUpdate`, `SupplierStatusUpdate` y
`Supplier` (respuesta).

## API

Endpoints en [`app/routes/suppliers.py`](./app/routes/suppliers.py). Todas las respuestas son JSON en UTF-8.
**Todos exigen `Authorization: Bearer <token>`**: sin él, o con un token no válido o caducado → 401.

| Método y ruta | Éxito | Errores |
| --- | --- | --- |
| `POST /suppliers` | 201 + proveedor creado | 422 datos no válidos |
| `GET /suppliers` | 200 + lista (filtros opcionales `country`, `category`) | 422 valor de filtro que no existe |
| `GET /suppliers/{id}` | 200 + proveedor | 404 |
| `PATCH /suppliers/{id}/rate` | 200 + proveedor con la nueva tarifa y `updated_at` renovado | 404 · 422 |
| `PATCH /suppliers/{id}/status` | 200 + proveedor con el nuevo estado | 404 · 422 |
| `DELETE /suppliers/{id}` | 204 sin cuerpo | 404 |

Los ejemplos de respuesta son salidas reales de la API con los datos del seeder.

### `GET /suppliers` y filtros

`country` (`USA`/`Spain`) y `category` (una de las 8 categorías) se pueden combinar; `category` devuelve los
proveedores que tienen esa categoría entre sus `categories`.

| Petición | Resultado con los datos del seeder |
| --- | --- |
| `GET /suppliers` | 15 proveedores |
| `GET /suppliers?country=Spain` | 6: MRW España, SEUR, DHL Express España, Nacex, Logística Inversa Iberia, Embalajes Zaragoza S.L. |
| `GET /suppliers?category=carrier_international` | 2: DHL Express USA, DHL Express España |
| `GET /suppliers?country=Spain&category=carrier_last_mile` | 4: MRW España, SEUR, DHL Express España, Nacex |
| `GET /suppliers?country=Mexico` | 422: `Input should be 'USA' or 'Spain'` |

`GET /suppliers?category=reverse_logistics` → 200:

```json
[
  {
    "name": "Logística Inversa Iberia",
    "country": "Spain",
    "categories": ["reverse_logistics"],
    "rate_per_shipment": 6.3,
    "currency": "EUR",
    "status": "active",
    "service_zone": null,
    "contact_email": "operaciones@liiberia.es",
    "notes": "Gestión de devoluciones para el almacén de Zaragoza.",
    "id": 12,
    "updated_at": "2026-09-27T22:34:26.592157Z"
  },
  {
    "name": "ReturnBear",
    "country": "USA",
    "categories": ["reverse_logistics"],
    "rate_per_shipment": 4.15,
    "currency": "USD",
    "status": "active",
    "service_zone": "West Coast",
    "contact_email": "partnerships@returnbear.com",
    "notes": "Gestión de devoluciones para clientes de Los Ángeles.",
    "id": 15,
    "updated_at": "2026-09-27T22:34:26.594619Z"
  }
]
```

### `GET /suppliers/{id}`

`GET /suppliers/11` → 200 con Nacex. `GET /suppliers/999` → 404:

```json
{ "detail": "Proveedor 999 no encontrado" }
```

### `POST /suppliers`

Cuerpo (sin `id` ni `updated_at`; los opcionales se pueden omitir):

```json
{
  "name": "Proveedor de ejemplo",
  "country": "USA",
  "categories": ["warehouse_supplies"],
  "rate_per_shipment": 1.25,
  "currency": "USD",
  "status": "active"
}
```

→ 201:

```json
{
  "name": "Proveedor de ejemplo",
  "country": "USA",
  "categories": ["warehouse_supplies"],
  "rate_per_shipment": 1.25,
  "currency": "USD",
  "status": "active",
  "service_zone": null,
  "contact_email": null,
  "notes": null,
  "id": 16,
  "updated_at": "2026-09-27T23:07:06.389797Z"
}
```

El mismo cuerpo con `"rate_per_shipment": 0` → 422 (formato de validación de FastAPI):

```json
{
  "detail": [
    {
      "type": "greater_than",
      "loc": ["body", "rate_per_shipment"],
      "msg": "Input should be greater than 0"
    }
  ]
}
```

Otros 422: `status` fuera de `active`/`suspended`, país o categoría inexistentes, `categories` vacía, email sin
formato, campo obligatorio ausente (`Field required`) o moneda que no corresponde al país
(`Un proveedor de USA debe usar la moneda USD (recibido: EUR)`). El 422 de toda la API lleva solo `type`, `loc` y `msg`:
no devuelve el valor recibido (`input`), que en el login o el registro sería la contraseña.

### `PATCH /suppliers/{id}/rate`

`PATCH /suppliers/11/rate` con `{"rate_per_shipment": 4.75}` → 200 con Nacex a 4.75 y `updated_at` nuevo
(`2026-09-27T22:34:26.591298Z` → `2026-09-27T23:07:06.419958Z`). `0` o negativos → 422 y la tarifa no cambia.

### `PATCH /suppliers/{id}/status`

`PATCH /suppliers/5/status` con `{"status": "active"}` → 200 con Laser Ship reactivado (su `updated_at` no cambia).
`{"status": "inactive"}` → 422 `Input should be 'active' or 'suspended'`.

### `DELETE /suppliers/{id}`

`DELETE /suppliers/16` → 204 sin cuerpo; repetirlo → 404. El flujo habitual de TrackFlow es **suspender, no
eliminar**: por eso el backoffice no ofrece borrar.

### Desde PowerShell 5.1

Además de Swagger UI (`/docs`), con el `$h` de [Autenticación](#autenticación):

```powershell
(Invoke-RestMethod "http://localhost:8000/suppliers?country=Spain&category=carrier_last_mile" -Headers $h) | Format-Table id, name, rate_per_shipment, currency, status
Invoke-RestMethod -Method Patch -Uri "http://localhost:8000/suppliers/1/rate" -Headers $h -ContentType "application/json" -Body '{"rate_per_shipment": 7.99}'
Invoke-RestMethod -Method Patch -Uri "http://localhost:8000/suppliers/1/status" -Headers $h -ContentType "application/json" -Body '{"status": "suspended"}'
curl.exe -s -H "Authorization: Bearer $($login.access_token)" "http://localhost:8000/suppliers?category=carrier_international"
```

- Los paréntesis del primer comando hacen falta: sin ellos, PowerShell 5.1 trata la lista JSON como un único objeto.
- En PowerShell, `curl` es un alias de `Invoke-WebRequest`: usa `curl.exe`. Para enviar cuerpos con acentos usa
  Swagger UI o `curl.exe --data-binary "@cuerpo.json"` (como argumento, Windows los envía mal codificados y la API
  responde 400).

## Analizador de incidencias

Endpoints en [`app/routes/incidents.py`](./app/routes/incidents.py); validación, métricas y exportación en
[`packages/analisis-incidencias`](../../packages/analisis-incidencias/README.md) (la misma lógica que
`scripts/analyze.py`). Contexto: [`CONTEXT-incidencias.es.md`](../../CONTEXT-incidencias.es.md). Documentación completa
(reglas, métricas, formato del CSV y decisiones): [`docs/analizador-incidencias.md`](../../docs/analizador-incidencias.md).

| Método y ruta | Éxito | Errores |
| --- | --- | --- |
| `POST /api/incidents/analyze` | 200 + métricas en JSON (`multipart/form-data`, CSV en el campo `file`) | 400 sin fichero · 413 > 5 MB · 415 no `.csv` · 422 contenido no procesable · 500 genérico |
| `GET /api/incidents/results/export` | 200 + `results.csv` (`text/csv; charset=utf-8`, `attachment`) | 404 sin análisis previo · 500 genérico |

- Ambos exigen `Authorization: Bearer <token>` (401 sin él).
- Prefijo `/api` porque así lo pide el ejercicio (proveedores usa `/suppliers` sin prefijo).
- El último análisis correcto se guarda **en memoria** (`app.state.ultimo_analisis`): se pierde al reiniciar y exige
  un solo proceso (un worker). Un análisis fallido no lo sustituye.
- Un error inesperado responde 500 `{"detail": "Error interno del servidor."}` y la traza queda en el log (ver
  [Gestión de errores](#gestión-de-errores)).
- El log (`trackflow.api.incidents`) registra una línea de resumen por análisis, sin correos:
  `Análisis de 'incidents-trackflow.csv': 100 registros (95 válidos, 5 inválidos)`.

Desde PowerShell 5.1, con el CSV de prueba (desde `services\api`):

```powershell
curl.exe -s -H "Authorization: Bearer $($login.access_token)" -F "file=@..\..\scripts\incidents-trackflow.csv" http://localhost:8000/api/incidents/analyze
curl.exe -s -H "Authorization: Bearer $($login.access_token)" -o results.csv http://localhost:8000/api/incidents/results/export
```

El `results.csv` descargado es idéntico byte a byte al que exporta `python analyze.py`. También se pueden probar desde
Swagger UI (`/docs`, botón “Try it out” y selector de fichero).

## Gestor de incidencias

Endpoints en [`app/routes/incident_manager.py`](./app/routes/incident_manager.py), modelos en
[`app/incident_models.py`](./app/incident_models.py) y acceso a TinyDB en
[`app/services/incidents.py`](./app/services/incidents.py). Los valores permitidos, la validación y las transiciones
vienen de `gestor.py`, en [`packages/analisis-incidencias`](../../packages/analisis-incidencias/README.md). Documentación
completa (modelo, seed, errores, backoffice y limitaciones): [`docs/gestor-incidencias.md`](../../docs/gestor-incidencias.md).

| Método y ruta | Éxito | Errores |
| --- | --- | --- |
| `POST /api/incidents` | 201 + incidencia creada, en estado `open` | 400 datos no válidos |
| `GET /api/incidents` | 200 + lista, de la más reciente a la más antigua (filtros opcionales `status`, `origin`, `branch`, `category`); `[]` sin datos | 400 valor de filtro que no existe |
| `GET /api/incidents/summary` | 200 + totales por estado, categoría, origen y sede (a 0 sin datos) | — |
| `GET /api/incidents/{id}` | 200 + incidencia | 404 · 400 id no numérico |
| `PATCH /api/incidents/{id}/status` | 200 + incidencia con el nuevo estado y `updated_at` renovado | 400 transición no permitida o estado desconocido · 404 |

- Todos exigen `Authorization: Bearer <token>` (401 sin él).
- Campos que envía el cliente, todos obligatorios: `title` (máx. 120), `description` (máx. 2.000), `category`,
  `origin` y `branch`. `id`, `status`, `created_at` y `updated_at` los pone el servidor.
- Transiciones: `open → in_progress | discarded` e `in_progress → resolved | discarded`. `resolved` y `discarded` son
  finales.
- **Errores propios de este router.** Los datos no válidos responden **400** (no el 422 del resto de la API) con un
  elemento por campo y el mensaje en español, sin devolver el valor recibido:
  `{"detail": [{"field": "description", "loc": ["body", "description"], "msg": "La descripción es obligatoria."}]}`.
  Un error inesperado responde 500 `{"detail": "Error interno del servidor."}` y la traza queda en el log.
- Además, cualquier error no controlado de **cualquier** ruta responde ese mismo 500 genérico (ver
  [Gestión de errores](#gestión-de-errores)).

### Seed del CSV histórico

Desde la **raíz del repo**, con la API parada:

```powershell
uv run --project services/api python scripts/seed_incidents.py
```

Carga las 95 filas válidas de `scripts/incidents-trackflow.csv` (descarta e informa de 5), con `origin = customer`. Es
idempotente: la segunda ejecución da 0 insertadas y 95 duplicadas. Tras el seed, `GET /api/incidents/summary` devuelve
29 `open`, 52 `resolved` y 14 `discarded`; y 14 `lost_parcel`, 45 `carrier_issue`, 19 `delivery_failure` y 17
`returns_issue`, los valores esperados del CONTEXT. Para empezar de cero, borra `db\incidents.json` y repítelo.

## Inventario (Hito 5)

Endpoints en [`app/routes/inventory.py`](./app/routes/inventory.py), tablas SQLModel en
[`app/inventory_models.py`](./app/inventory_models.py), schemas en [`app/inventory_schemas.py`](./app/inventory_schemas.py)
y reglas de negocio en [`app/services/inventory.py`](./app/services/inventory.py). Documentación completa (equivalencia
con la estructura del briefing, reglas, decisiones, Supabase y limitaciones): [`docs/inventario.md`](../../docs/inventario.md).

| Método y ruta | Éxito | Errores |
| --- | --- | --- |
| `GET /inventory/products` | 200 + SKUs con `current_stock` y `stock_by_warehouse` (filtro opcional `warehouse`) | 422 |
| `POST /inventory/products` | 201 + SKU con stock 0 | 409 código repetido · 422 |
| `GET /inventory/products/{id}` | 200 + SKU con su stock | 404 · 422 |
| `POST /inventory/orders/inbound` | 201 + `StockEntry` | 404 SKU inexistente · 422 |
| `POST /inventory/orders/outbound` | 201 + `StockExit` | 400 `Insufficient stock for SKU '…'. Available: n, requested: m.` · 404 · 422 (`dispatch` sin `tracking_number`, `loss` con él) |
| `GET /inventory/orders` | 200 + entradas y salidas con los datos del SKU, de la más reciente a la más antigua (filtros `warehouse`, `sku_id`) | 422 |

- Todos exigen `Authorization: Bearer <token>` (401 sin él). `user_uuid` es siempre el usuario del token (TinyDB).
- **Stock por almacén:** `current_stock` es el stock en el almacén del SKU y `stock_by_warehouse` el de LA y ZGZ por
  separado; nunca se suman. Cada salida se comprueba contra el stock de su almacén, antes de escribir.
- Datos semilla (6 SKUs del briefing, 7 entradas y 4 salidas), idempotentes y firmados por un usuario de TinyDB (el
  primer administrador o el del email indicado):

```powershell
uv run seed-inventory
uv run seed-inventory operario@trackflow.test
```

- **Supabase:** pon `DATABASE_URL` en el `.env` y ejecuta `uv run --env-file .env seed-inventory` (crea las tablas y
  carga los datos) y la API con `--env-file .env`. Guía paso a paso, con la activación de RLS:
  [`docs/inventario.md`](../../docs/inventario.md#conectar-supabase).

## Telemetría (captura, almacenamiento y reporte)

`POST /telemetry/events` recibe los lotes del backoffice (`{"events": [...]}`), valida **cada evento por separado**
con `TelemetryEvent` contra el catálogo aprobado (`app/telemetry/event-schemas.json`, copia exacta de
`docs/telemetry/`), pone el `userId` seudonimizado a partir del token y guarda los válidos en la tabla
`telemetry_events` con **un único INSERT** por lote. Responde `200 {"received": n, "stored": s, "rejected": r}`; los
eventos no válidos no cancelan el lote. 422 si el envelope está mal formado y 503 si la base falla (no se guarda nada).

La API emite además, tras el commit, los eventos que solo ella puede afirmar (`inbound_order_created`,
`outbound_order_created`, `stock_loss_recorded`, `inventory_order_rejected`, `direct_stock_edit_rejected`,
`login_succeeded`, `login_failed`) y los guarda en la misma tabla desde un hilo aparte. Cada respuesta lleva
`X-Request-Id`.

- Tabla: con `DATABASE_URL` (Supabase), aplica antes la migración
  [`migrations/20261110120000_telemetry_events.sql`](./migrations/20261110120000_telemetry_events.sql) (SQL Editor de
  Supabase); sin ella, el SQLite local la crea solo.
- Detalle: [`docs/telemetry/telemetry-capture.md`](../../docs/telemetry/telemetry-capture.md) (captura) y
  [`docs/telemetry/telemetry-storage.md`](../../docs/telemetry/telemetry-storage.md) (almacenamiento).

`GET /telemetry/report?start_date=…&end_date=…` (autenticado) devuelve el reporte técnico: eventos por día,
incidencias técnicas por tipo y por día, tasa de fallos de inicio de sesión y envíos fallidos por formulario. Fechas
ISO 8601 (sin zona = UTC), periodo `[from, to)`; sin fechas, los últimos 7 días. Lo calcula
`app/telemetry/analysis.py` (SQL + Pandas) y se guarda 60 s en caché por periodo. Detalle:
[`docs/telemetry/telemetry-report.md`](../../docs/telemetry/telemetry-report.md).

## Reporte semanal de desempeño (pipeline)

Pipeline que consolida cada semana ISO (UTC), por almacén y cliente, el volumen de entrada, el throughput de salida,
los quiebres de stock y la tasa de discrepancia a partir de `telemetry_events` (solo lectura) en la tabla
`reporting.weekly_warehouse_client_performance`. Es un flow de **Prefect 3** que vive fuera de la API, en
[`data/pipelines/pipeline.py`](../../data/pipelines/pipeline.py) (tasks extract → transform → observe → load →
snapshot; transformaciones puras en [`data/process/`](../../data/process/)); lo ejecuta un worker de Celery
([`app/tasks/reporting.py`](./app/tasks/reporting.py), que lo importa con [`app/reporting/runner.py`](./app/reporting/runner.py))
y la API sirve las lecturas y encola las ejecuciones. Idempotente (upsert + reconciliación),
con reintentos ante fallos transitorios, caché de la transformación y registro de cada ejecución en
`reporting.pipeline_runs`: fase completada (checkpoint), `X-Request-Id`, cambios por semana y avisos de
observabilidad (captura en silencio, órdenes del inventario sin evento). Cada fila del reporte guarda el `run_id` de la
ejecución que la escribió, y nunca hay dos ejecuciones a la vez (índice único parcial).

- `GET /reporting/weekly-warehouse-client-performance?week_start=…` (autenticado): filas de la semana; por defecto, la
  calculada más reciente.
- `GET /reporting/pipeline-runs/latest` (autenticado): estado y metadata de la última ejecución.
- `POST /reporting/pipeline-runs` (`admin` o `manager`): **encola** una ejecución manual de las 2 últimas semanas
  completas, o de `{"week_start": "2026-11-02", "weeks": 4}`, y responde 202 con `{"task_id"}`. El resultado se
  consulta en `GET /tasks/{task_id}` (ver [Tareas asíncronas](#tareas-asíncronas-celery--redis)).
- Línea de comandos (la del `cron` de los lunes), desde la raíz del monorepo:
  `uv run --project services/api --env-file services/api/.env python data/pipelines/pipeline.py` (`--week-start`,
  `--weeks`, `--dry-run`). `outcome` = `partial` si falló una etapa opcional (el reporte se cargó igual).
- Los tests del pipeline (`tests/reporting/`) importan el paquete `data` de la raíz (`pythonpath` en `pyproject.toml`)
  y arrancan un servidor de pruebas de Prefect para toda la sesión.
- Con `DATABASE_URL` (Supabase), aplica antes la migración
  [`migrations/20261113120000_reporting_weekly_performance.sql`](./migrations/20261113120000_reporting_weekly_performance.sql);
  en SQLite las tablas se crean solas.
- Diseño: [`data/pipelines/PIPELINE_DESIGN.md`](../../data/pipelines/PIPELINE_DESIGN.md). Operación y verificación:
  [`docs/reporting/weekly-performance-pipeline.md`](../../docs/reporting/weekly-performance-pipeline.md).

## Tareas asíncronas (Celery + Redis)

DEV-55. Documentación completa: [`docs/async-tasks.md`](../../docs/async-tasks.md). El pipeline semanal ya no se
ejecuta dentro de la petición: la API lo encola en **Redis** y lo ejecuta un **worker de Celery** (proceso aparte).

```text
Cliente → POST /reporting/pipeline-runs → 202 {"task_id"} → Redis (broker) → worker (pipeline real) → Redis (resultado)
Cliente → GET /tasks/{task_id} → pending | started | retrying | success (result) | failure (error)
```

- **Instancia de Celery:** [`app/celery_app.py`](./app/celery_app.py). Broker y result backend en `REDIS_URL` (por
  defecto `redis://127.0.0.1:6379/0`; en Docker, `redis://redis:6379/0`). JSON, `STARTED`, ACK tardío, límites de
  300/360 s, mensajes que caducan a la hora.
- **Tareas:** [`app/tasks/`](./app/tasks/): `reporting.run_weekly_performance` (negocio) y `diagnostics.ping`
  (comprobación). Reintentos solo ante fallos transitorios: 1 intento + 3 reintentos con backoff de 2, 4 y 8 s.
- **DLQ:** tabla `task_dead_letters` (migración
  [`20261116120000_task_dead_letters.sql`](./migrations/20261116120000_task_dead_letters.sql); en SQLite se crea sola)
  con los fallos definitivos, idempotente por `task_id`. `GET /tasks/dead-letters` (solo `admin`).
- **`GET /tasks/{task_id}`:** solo el usuario que la encoló (otro usuario o un id desconocido: 404).
- **Arranque:** `docker compose up -d redis backend worker flower` (Flower en http://localhost:5555 con
  `FLOWER_BASIC_AUTH`). Sin Docker, desde `servicespi` y con Redis en marcha:

```powershell
uv run --env-file .env celery -A app.celery_app worker --pool=solo --loglevel=INFO
```

- **Tests:** `uv run pytest tests/tasks` (unitarios; Celery en modo eager y Redis simulado solo en los tests). Contra
  PostgreSQL real: `TASKS_TEST_DATABASE_URL`. Extremo a extremo con Docker: `ASYNC_E2E_*` (ver
  `tests/tasks/test_e2e_docker.py`).

## Base de conocimiento RAG (Hito 7)

`POST /knowledge/query` (router [`app/routes/knowledge.py`](./app/routes/knowledge.py), con login) recibe
`{"question": "..."}` y devuelve solo `{"answer": "..."}`: el texto que redacta el modelo de generación a partir de la
documentación comercial recuperada en Qdrant. El router no recupera ni genera: llama a `query()` de
[`data/pipelines/rag.py`](../../data/pipelines/rag.py) (importación perezosa; sin `data/` en el despliegue, 503).
Errores: 422 (pregunta vacía, > 1.000 caracteres o campos extra), 401 y 503 sin detalles internos (Qdrant o gateway
caídos, configuración ausente).

- **Configuración** (`.env.example`): `GEEKS_LLM_API_KEY` (secreta), `GEEKS_LLM_BASE_URL`, `RAG_EMBEDDING_MODEL`,
  `RAG_GENERATION_MODEL` (distintos), `QDRANT_URL` y `QDRANT_API_KEY` (opcional). Sin ellas la API arranca igual.
- **Qdrant:** `docker compose up -d qdrant` desde la raíz (solo en `127.0.0.1:6333`).
- **Indexación** (desde la raíz): `uv run --project services/api --env-file services/api/.env python -m data.process.rag`.
- **Tests:** `uv run pytest tests/test_knowledge.py` (pipeline simulado). Diseño completo:
  [`docs/rag/rag-design.md`](../../docs/rag/rag-design.md).

## Agente de soporte (LangGraph)

`POST /agent/query` (router [`app/routes/agent.py`](./app/routes/agent.py), con login) recibe `{"question": "..."}` y
ejecuta el grafo de [`app/agent/`](./app/agent/). El agente decide qué necesita la pregunta: la documentación (RAG), el
gestor de incidencias, el inventario o varias fuentes. Los gestores se consultan a través del
[servidor MCP](../../mcps/trackflow-mcp/README.md), con la identidad OAuth del agente, solo en lectura y con 10 s de
timeout.

Devuelve `answer`, `status`, `trace_id` y `trace_stored`. `status` es `answered`, `partial`, `not_found`, `unavailable` (no
se ha podido consultar la fuente), `needs_details` (falta el número de la incidencia o el producto) o `no_context`. Errores:
422 (pregunta vacía o cuerpo no válido), 401 y 503 sin detalles internos. `/knowledge/query` no cambia.

**Memoria (Hito 8):** si el mensaje corrige algo que merezca recordarse, la respuesta termina proponiéndolo. Solo se guarda si
el usuario lo aprueba en el siguiente mensaje, enviado con el `conversation_id` que devuelve la respuesta. Los recuerdos son
privados de cada usuario: `GET /agent/memories`, `GET /agent/memories/audit` (registro de solo inserción) y
`DELETE /agent/memories/{memory_id}`. Diseño: [`docs/agent/agent-memory.md`](../../docs/agent/agent-memory.md).

- **Tablas de la memoria:** en SQLite se crean solas; en Supabase, aplica antes
  [`migrations/20270101120000_agent_memory.sql`](./migrations/20270101120000_agent_memory.sql). Sin ella, el agente responde
  igual y avisa de que la memoria no está disponible.
- **Traces:** tabla `agent_traces` de `DATABASE_URL`. En SQLite se crea sola; en Supabase, aplica antes
  [`migrations/20261227120000_agent_traces.sql`](./migrations/20261227120000_agent_traces.sql) y
  [`migrations/20261227230000_agent_traces_status.sql`](./migrations/20261227230000_agent_traces_status.sql). Consulta:
  `uv run --env-file .env python -m app.agent.trace_store [trace_id]`.
- **Configuración:** la del RAG y las cuatro variables del servidor MCP: `TRACKFLOW_MCP_URL`, `MCP_OAUTH_TOKEN_URL`,
  `MCP_CLIENT_ID` y `MCP_CLIENT_SECRET`. Sin ellas, el agente responde solo con la documentación.
- **Tests:** `uv run pytest tests/test_agent.py tests/test_agent_tools.py tests/test_agent_mcp_client.py
  tests/test_agent_endpoint.py`. Los de la memoria, `tests/test_agent_memory*.py`. Diseño, tools, formato del trace y evals:
  [`docs/agent/langgraph-agent.md`](../../docs/agent/langgraph-agent.md).

## Solicitudes de propuesta (RFP, Hito 9)

`POST /api/rfps` (router [`app/routes/rfps.py`](./app/routes/rfps.py), con login) recibe un PDF de hasta 10 MB en el campo `file`,
lo guarda en `data/raw/rfps/`, abre un ticket, encola el análisis y responde 202 con el `ticket_id`. El análisis lo ejecuta el
worker de Celery (tarea `rfp.process_ticket`) con el grafo de [`data/pipelines/rfp_intake/`](../../data/pipelines/rfp_intake/).

| Endpoint | Para qué |
| --- | --- |
| `GET /api/rfps` | Listado, de la más reciente a la más antigua (`limit`, `offset`) |
| `GET /api/rfps/{ticket_id}` | Estado (`analizando`, `descartado` o `analisis_completo`), pasos y resultado |
| `POST /api/rfps/{ticket_id}/retry` | Continúa un análisis que falló o se quedó parado. 409 si no procede |

- **Tablas:** cuatro, `rfp_*`, en `DATABASE_URL`. En SQLite se crean solas; en Supabase, aplica antes
  [`migrations/20270102120000_rfp_intake.sql`](./migrations/20270102120000_rfp_intake.sql). Sin ella, estas rutas responden 503 y
  el resto de la API funciona igual.
- **Configuración:** la del RAG y la de Celery; ninguna variable nueva. La API y el worker comparten disco. Con Docker,
  las variables del RAG van en el `.env` de la raíz ([guía](../../docs/agentic-workflows/rfp-intake.md#docker)).
- **Tests:** `uv run pytest tests/rfp`; con un PostgreSQL local y la migración, `RFP_TEST_DATABASE_URL`. Diseño, contrato del
  resultado y recuperación ante fallos: [`docs/agentic-workflows/rfp-intake.md`](../../docs/agentic-workflows/rfp-intake.md).

## Procesos en segundo plano (job runner)

[`app/jobs/job_runner.py`](./app/jobs/job_runner.py) registra las ejecuciones de los procesos en segundo plano en la
tabla `job_runs` (máquina de estados `pending → processing → completed | failed` y candado atómico con un índice único
parcial). Lo usa el proceso nocturno de telemetría [`scripts/nightly_export.py`](../../scripts/nightly_export.py)
(DEV-53), que se ejecuta **fuera** de la API (cron); la API no importa este paquete.

- Con `DATABASE_URL` (Supabase), aplica antes la migración
  [`migrations/20261115120000_job_runs.sql`](./migrations/20261115120000_job_runs.sql); en SQLite la tabla se crea sola.
- Tests: `uv run pytest tests/jobs` (los de PostgreSQL, con `JOBS_TEST_DATABASE_URL` apuntando a un PostgreSQL local).
- Documentación: [`docs/telemetry/nightly-export.md`](../../docs/telemetry/nightly-export.md).

## Tests

```powershell
uv run pytest -q
uv run pytest --cov --cov-branch --cov-report=term-missing
```

1160 tests con pytest: los 789 de integración con `TestClient` (gestor y analizador de incidencias, directorio de
proveedores, autenticación, recuperación y cambio de contraseña y gestión de errores; cada uno sobre una base TinyDB
temporal, nunca tocan `db/*.json`), los 118 del inventario (Hito 5, con una base SQLite temporal por test) y, desde AUTH-088, 253 unitarios por endpoint: 165 de autenticación en
[`tests/auth/`](./tests/auth/) y 88 del backoffice (proveedores y gestor de incidencias) en
[`tests/backoffice/`](./tests/backoffice/). Plan, casos, cobertura por ámbito y defectos encontrados:
[`TESTING.md`](../../TESTING.md). No hace falta `.env`: [`tests/conftest.py`](./tests/conftest.py) pone una `SECRET_KEY` de pruebas
y una base de usuarios temporal en cada test, borra las variables de email (ningún test envía emails de verdad) y el
fixture `client` va autenticado. Así los tests anteriores comprueban que las rutas protegidas siguen
funcionando con un token válido.

| Fichero | Qué cubre |
| --- | --- |
| [`tests/test_models.py`](./tests/test_models.py) | Proveedor válido, obligatorios, estados, países, categorías, tarifa 0/negativa/texto/booleano, moneda por país, email, campos del servidor |
| [`tests/test_database.py`](./tests/test_database.py) | Ruta, ids, UTF-8, reapertura, lectura desde otro proceso, escrituras concurrentes |
| [`tests/test_seed.py`](./tests/test_seed.py) | Seed idéntico al CONTEXT, 1.ª y 2.ª ejecución, inserción parcial, no sobrescribe, salida por consola |
| [`tests/test_serialization.py`](./tests/test_serialization.py) | Auditoría de serialización: todas las rutas JSON declaran `response_model`, OpenAPI las documenta, ninguna respuesta lleva contraseñas, hashes, tokens ni campos internos, registro/login/recuperación sin email, campos exactos por recurso y campos protegidos de entrada. Detalle en [`docs/serialization-audit.md`](../../docs/serialization-audit.md) |
| [`tests/test_api.py`](./tests/test_api.py) | Los 6 endpoints: 201/200/204, filtros y combinación, 404, 422, `updated_at`, persistencia al reiniciar (otro proceso), CORS, UTF-8 |
| [`tests/test_incidents.py`](./tests/test_incidents.py) | Valores esperados del CONTEXT, equivalencia con el script y exportación idéntica byte a byte, 400/404/413/415/422/500, último análisis, sin correos en JSON/log/exportación, CORS y `Content-Disposition` expuesto |
| [`tests/test_incident_models.py`](./tests/test_incident_models.py) | Gestor: modelos, campos obligatorios, valores permitidos, fechas, tabla TinyDB y datos inválidos que no llegan a la base |
| [`tests/test_seed_incidents.py`](./tests/test_seed_incidents.py) | Gestor: `scripts/seed_incidents.py` con los totales del CONTEXT, idempotencia, inválidas reportadas, sin correos y errores de fichero |
| [`tests/test_incident_manager.py`](./tests/test_incident_manager.py) | Gestor: los 5 endpoints, 400 por campo, filtros, 404, las 16 combinaciones de transición, resumen con y sin datos, 401, 500 sin traza y convivencia con el analizador y proveedores |
| [`tests/test_auth.py`](./tests/test_auth.py) | Usuarios y perfiles en TinyDB, bcrypt, roles, login, JWT (válido, malformado, caducado, otra firma, `alg: none`, sin claims, usuario borrado o desactivado), configuración, código de invitación (`REGISTRATION_CODE`), 401/403/404/409, ownership, las 8 rutas existentes protegidas, `create-admin` |
| [`tests/test_password_reset.py`](./tests/test_password_reset.py) | AUTH-03: enlaces (solo hash, caducidad, un solo uso, concurrencia, límite de 60 s, limpieza), `forgot-password` (misma respuesta exista o no el email), `reset-password` (tokens no válidos, cierre de sesiones), `change-password` y cambio de email con contraseña |
| [`tests/test_errors.py`](./tests/test_errors.py) | Gestión de errores común: 500 genérico con CORS fuera del gestor, fichero de base corrupto o ilegible (`StorageError`, candado liberado), 422 sin los valores recibidos, logs sin datos personales, nombre de fichero saneado y arranque con configuración no válida |
| [`tests/test_email.py`](./tests/test_email.py) | AUTH-03: configuración de Resend y `MAIL_FROM`, petición exacta a la API de Resend, errores del proveedor, logs sin datos sensibles y plantilla del email |
| [`tests/test_inventory.py`](./tests/test_inventory.py) | Inventario: los 6 endpoints, 401, 409, 404, 422, regla de stock insuficiente con el mensaje literal, `tracking_number` según `exit_type`, stock por almacén, salidas simultáneas, `user_uuid` del token y base no disponible |
| [`tests/test_seed_inventory.py`](./tests/test_seed_inventory.py) | Inventario: SKUs idénticos al briefing, mínimos de los datos semilla, stock resultante, idempotencia, usuario de TinyDB y salida por consola |
| [`tests/test_inventory_database.py`](./tests/test_inventory_database.py) | Inventario: `DATABASE_URL`, creación de tablas, cambio de motor y claves foráneas en SQLite |
| [`tests/auth/`](./tests/auth/) | AUTH-088: un módulo por endpoint de autenticación y autorización (registro, login, `/auth/token`, validación del token, `/me`, recuperación, reset, cambio de contraseña y los cuatro de `/users`), con reloj congelado y red bloqueada |
| [`tests/backoffice/`](./tests/backoffice/) | API-042: un módulo por endpoint de proveedores (6) y del gestor de incidencias (5), llamando a las funciones del router |
| [`tests/reporting/`](./tests/reporting/) | Pipeline de desempeño semanal: semanas ISO, cada subflow por separado (extract, validate, aggregate, load), flow (idempotencia, autorreparación, ejecuciones fallidas y abandonadas, concurrencia, origen sin cambios), línea de comandos y endpoints (el `POST` encola: 202 y resultado en `GET /tasks/{id}`); `test_postgres.py`, opcional, contra un PostgreSQL local (`REPORTING_TEST_DATABASE_URL`) |
| [`tests/tasks/`](./tests/tasks/) | DEV-55, tareas asíncronas: configuración de Celery y backoff, ciclo de vida (reintentos, fallos definitivos, límites de tiempo, expiración, logs JSON), DLQ (idempotencia, censura de secretos) y `GET /tasks`. Opcionales: `test_dead_letters_postgres.py` (`TASKS_TEST_DATABASE_URL`) y `test_e2e_docker.py` (API, Redis, worker y PostgreSQL reales; `ASYNC_E2E_*`) |
| [`tests/rfp/`](./tests/rfp/) | Hito 9, solicitudes de propuesta: endpoints (subida, ficheros no válidos, listado, detalle, reintento, 401/404/409/503 y respuestas sin datos internos), tarea (reintentos, DLQ, mensajes repetidos o caducados, límite de tiempo), tablas iguales a la migración y ficheros en disco; `test_postgres.py`, opcional (`RFP_TEST_DATABASE_URL`). Los del grafo están en [`tests/pipelines/`](../../tests/pipelines/) |

## Gestión de errores

Lo que es común a toda la API está en [`app/errors.py`](./app/errors.py) y [`app/database.py`](./app/database.py):

| Situación | Respuesta | En el log del servidor |
| --- | --- | --- |
| Datos no válidos | 422 con `type`, `loc` y `msg` por error, sin el valor recibido (el gestor de incidencias responde 400 con su formato propio) | nada |
| Error no controlado en cualquier ruta | 500 `{"detail": "Error interno del servidor."}`, con las cabeceras CORS: el backoffice lo distingue de una API apagada | traza completa |
| Fichero de la base ilegible, sin permisos o con JSON corrupto (`StorageError`) | el mismo 500 genérico | una línea: qué fichero falla y por qué, sin su contenido |
| Dato guardado que no cumple su modelo | el mismo 500 genérico | modelo, campo, tipo de fallo y línea del código; nunca el documento (email, hash) |
| Configuración no válida al arrancar | la API no arranca | `La API no puede arrancar: <motivo>` |

Nunca llegan al cliente trazas, rutas del servidor ni mensajes de excepción. Los comandos `uv run seed`,
`uv run create-admin` y `scripts/seed_incidents.py` convierten `StorageError` en un mensaje por stderr y código de
salida 1.

Capturas: [422 sin el valor recibido](./screenshots/screenshot%20errores%20422.jpg) (Swagger, `POST /auth/login` con la
contraseña mal tipada) y [`uv run seed` con la base corrupta](./screenshots/screenshot%20errores%20seed.png) (mensaje y
código de salida 1).

## Persistencia

Los datos se guardan con **TinyDB** en un fichero JSON en disco, así que sobreviven a los reinicios de la API:

| | |
| --- | --- |
| Ruta por defecto | `services/api/db/suppliers.json` (la carpeta se crea sola) |
| Tabla | `suppliers` (el `id` de cada proveedor es el `doc_id` que asigna TinyDB) |
| Cambiar la ruta | variable de entorno `SUPPLIERS_DB_PATH` (los tests usan un fichero temporal) |
| Usuarios y perfiles | `services/api/db/auth.json`, tablas `users` y `profiles` (el `id` es un UUID); variable `AUTH_DB_PATH` |
| Incidencias del gestor | `services/api/db/incidents.json`, tabla `incidents` (el `id` es el `doc_id`); variable `INCIDENTS_DB_PATH` |
| Inventario (SQL) | `services/api/db/inventory.db` (SQLite) o Supabase, tablas `skus`, `stock_entries` y `stock_exits`; variable `DATABASE_URL` |
| Git | `db/` está en `.gitignore`: la base local no se versiona |

El acceso está en [`app/database.py`](./app/database.py): cada uso abre el fichero, trabaja con la tabla y lo cierra
(lee siempre el estado del disco), con un candado para que las peticiones concurrentes no corrompan el JSON.

## Rendimiento: caché y tiempos

Dos lecturas se sirven desde una caché en memoria con caducidad ([`app/cache.py`](./app/cache.py)); decisiones y
mediciones en [`CACHING_REPORT.md`](../../CACHING_REPORT.md):

| Endpoint | TTL | Se invalida al |
| --- | --- | --- |
| `GET /inventory/products` | 30 s | dar de alta un SKU o registrar una entrada o una salida |
| `GET /api/incidents/summary` | 60 s | registrar una incidencia o cambiar su estado |

La autenticación se comprueba antes de leer la caché y las dos respuestas son iguales para cualquier usuario. La caché
es **de cada proceso**: con varios workers de uvicorn, una escritura solo la invalida en el worker que la atendió y los
demás pueden servir datos viejos hasta el TTL (la API se despliega con un worker). Los cambios hechos fuera de la API
(seeds, SQL directo) también tardan hasta el TTL en verse.

Cada petición deja una línea en el log `trackflow.api.timing` ([`app/timing.py`](./app/timing.py)), con la plantilla de
la ruta (sin ids, query strings ni tokens) y, en el inventario, las consultas SQL:

```text
INFO:     trackflow.api.timing: GET /inventory/products 200 42.16 ms sql=3
INFO:     trackflow.api.timing: GET /inventory/products 200 7.34 ms
```

La primera línea es un fallo de caché (3 consultas); la segunda, un acierto (ninguna).

## Estructura

```text
services/api/
├── pyproject.toml        # dependencias (incl. ../../packages/analisis-incidencias), scripts `seed`, `create-admin` y `seed-inventory`
├── uv.lock
├── .env.example          # SECRET_KEY, ACCESS_TOKEN_EXPIRE_MINUTES, REGISTRATION_CODE, RESEND_API_KEY, MAIL_FROM… (copiar a .env, ignorado)
├── app/
│   ├── main.py           # FastAPI, CORS, JSON UTF-8, logger `trackflow`, /health, comprobación de SECRET_KEY
│   ├── models.py         # modelos Pydantic de proveedores y valores válidos del CONTEXT
│   ├── incident_models.py  # modelos del gestor de incidencias (valores y reglas del paquete compartido)
│   ├── inventory_models.py   # tablas SQLModel del inventario: SKU, StockEntry, StockExit
│   ├── inventory_schemas.py  # schemas de petición y respuesta del inventario (current_stock calculado)
│   ├── auth_models.py    # User, Profile, Role, PasswordResetToken y schemas de entrada/salida de autenticación
│   ├── security.py       # bcrypt, JWT, código de invitación y enlaces de recuperación (configuración desde el entorno)
│   ├── email_templates.py  # email de recuperación de contraseña (HTML + texto)
│   ├── dependencies.py   # OAuth2PasswordBearer + get_current_user
│   ├── database.py       # TinyDB (proveedores, usuarios e incidencias) + motor SQLModel y get_db (inventario)
│   ├── cache.py          # caché en memoria con TTL e invalidación (inventario y resumen de incidencias)
│   ├── timing.py         # middleware de tiempos por petición y recuento de consultas SQL
│   ├── seed.py           # `uv run seed`
│   ├── create_admin.py   # `uv run create-admin <email>`
│   ├── seed_inventory.py # `uv run seed-inventory [email]`
│   ├── telemetry/        # captura, almacenamiento y reporte técnico de la telemetría
│   ├── agent/            # agente de soporte con LangGraph: grafo, enrutamiento, tools de solo lectura, memoria y traces
│   ├── rfp/              # solicitudes de propuesta: contratos, tablas, ficheros, persistencia y respuestas de la API
│   ├── rag_pipeline.py   # carga perezosa de data/pipelines/rag.py (la usan /knowledge y /agent)
│   ├── reporting/        # pipeline de desempeño semanal: weeks, extract, validate, aggregate, load, runs, flow, CLI
│   ├── jobs/             # job runner de los procesos en segundo plano (job_runs); la API no lo importa
│   ├── services/         # users.py, profiles.py (CRUD en TinyDB), password_reset.py (enlaces), email.py (Resend),
│   │                     # incidents.py (gestor de incidencias), inventory.py (stock y reglas del inventario)
│   └── routes/
│       ├── auth.py       # /auth
│       ├── users.py      # /users
│       ├── profiles.py   # /profiles
│       ├── suppliers.py  # /suppliers
│       ├── incidents.py  # /api/incidents (analizador: /analyze y /results/export)
│       ├── incident_manager.py  # /api/incidents (gestor: alta, listado, detalle, estado y resumen)
│       ├── inventory.py  # /inventory (SKUs y movimientos de stock)
│       ├── knowledge.py  # /knowledge (RAG: llama a query() de data/pipelines/rag.py)
│       ├── agent.py      # /agent (ejecuta el grafo de app/agent/)
│       ├── rfps.py       # /api/rfps (recepción de RFP; el análisis lo hace el worker)
│       ├── telemetry.py  # /telemetry (recepción de eventos y reporte técnico)
│       └── reporting.py  # /reporting (reporte semanal y ejecuciones del pipeline)
├── migrations/           # SQL versionado para PostgreSQL/Supabase (telemetría, reporting, job_runs, task_dead_letters, agent_traces, agent_memory y rfp_intake)
├── tests/
└── db/                   # base local (ignorada en git)
```

## Capturas

Tomadas por el desarrollador en local (carpeta [`screenshots/`](./screenshots/)):

- Seeder, dos ejecuciones seguidas (15/0/15 y 0/15/15): [`screenshot seeder.png`](./screenshots/screenshot%20seeder.png)
- `GET /suppliers?country=Spain` en Swagger UI (200, 6 proveedores): [parte 1](./screenshots/screenshot%20endpoint%20filtro%20pais1.png),
  [parte 2](./screenshots/screenshot%20endpoint%20filtro%20pais2.png),
  [parte 3](./screenshots/screenshot%20endpoint%20filtro%20pais3.png)

- `POST /api/incidents/analyze` en Swagger UI con el CSV de prueba (200, `access-control-expose-headers:
  Content-Disposition`): [`screenshot incidencias analyze.png`](./screenshots/screenshot%20incidencias%20analyze.png)

Las del backoffice (proveedores con filtros y análisis de incidencias) están en
[`uis/backoffice/screenshots/`](../../uis/backoffice/screenshots/).

## Limitaciones conocidas

- Autenticación: el registro es público salvo que se defina `REGISTRATION_CODE`, y cualquier usuario autenticado
  puede operar proveedores e incidencias; sin límite de intentos de login ni *refresh tokens* (ver riesgos en
  [`docs/autenticacion.md`](../../docs/autenticacion.md)).
- Si se borra el proveedor con el `id` más alto, TinyDB reutiliza ese `id` en el siguiente alta (calcula el siguiente
  como máximo + 1).
- Un único `updated_at` por proveedor (última actualización de tarifa): no se guarda el histórico de tarifas
  anteriores.
- El seeder y la API no se coordinan entre procesos (ver la nota del seeder).
- Gestor de incidencias: sin paginación, edición ni borrado; sin permisos por rol; la integridad la da el modelo
  Pydantic, no TinyDB (ver [`docs/gestor-incidencias.md`](../../docs/gestor-incidencias.md#limitaciones)).
- El último análisis de incidencias vive en memoria: se pierde al reiniciar, es compartido por todos los usuarios y con
  varios workers la exportación podría no encontrarlo.
- Inventario: Supabase preparado, pero cada desarrollador pone su propia `DATABASE_URL` en el `.env`; sin migraciones
  ni paginación, sin permisos por rol y con la regla de stock protegida para un solo worker en SQLite (ver
  [`docs/inventario.md`](../../docs/inventario.md#limitaciones-conocidas)).
