# Storage Manager

Self-hosted API to keep track of household boxes: which boxes exist, what is
inside them and where each item moved. Designed around one NFC tag per box
(optional) and a Home Assistant integration as the daily interface.

## Stack

- FastAPI (Python 3.13) + SQLAlchemy 2 + Alembic
- PostgreSQL 17 (`postgres:17-alpine`)
- Docker Compose

## Repository layout

```text
.
├── backend/
│   ├── app/
│   │   ├── main.py          # FastAPI app and router registration
│   │   ├── database.py      # engine, session and SQLAlchemy Base
│   │   ├── models/          # box, item, category, movement, box_inventory
│   │   ├── schemas/         # Pydantic request/response models
│   │   ├── routers/         # HTTP endpoints
│   │   └── services/        # data access logic
│   ├── migrations/          # Alembic migrations
│   ├── tests/               # pytest
│   ├── Dockerfile
│   └── requirements.txt
├── compose.yaml
└── .env.example
```

The Home Assistant integration lives in its own repository:
[**tronopen/ha-storage-manager**](https://github.com/tronopen/ha-storage-manager)
(installable from the Home Assistant Marketplace, formerly HACS).

## Quick start

The API can run on any machine with Docker, including the same host as Home
Assistant (it listens on port 8000 and is not exposed publicly by default).

```bash
cp .env.example .env
# edit .env and set POSTGRES_PASSWORD (and API_TOKEN to require X-API-Key)
docker compose up -d --build
docker compose ps
```

The API is served at `http://<host>:8000` and its docs at `/docs`.

Migrations (inside the API container or in an environment with the
dependencies installed):

```bash
alembic upgrade head
```

## Endpoints

| Method | Path | Response | Notes |
|---|---|---|---|
| GET | `/` | 200 | App name and version. |
| GET | `/health` | 200 / 503 | `SELECT 1` against the DB; 503 on failure. Never requires the API key. |
| POST | `/api/boxes` | 201 / 409 | Creates a box. 409 if `nfc_tag` or `code` already exist. |
| GET | `/api/boxes` | 200 | List; `?include_inactive=true` includes soft-deleted boxes. |
| GET | `/api/boxes/{id}` | 200 / 404 | Detail. |
| PATCH | `/api/boxes/{id}` | 200 / 404 / 409 | Partial update; 409 if the `nfc_tag` belongs to another box. |
| DELETE | `/api/boxes/{id}` | 204 / 404 | **Soft delete**: sets `active=false`, keeps the row. |
| GET | `/api/boxes/{id}/contents` | 200 / 404 | Box contents with quantities and `total_units`. |
| GET | `/api/boxes/by-token/{token}` | 200 / 404 | Same, looked up by the UUID `token` (used by Home Assistant). |
| GET | `/api/boxes/by-nfc-tag/{nfc_tag}` | 200 / 404 | Same, looked up by the exact `nfc_tag`; 404 if no box has that tag. |
| GET | `/api/categories` | 200 | Categories. |
| POST | `/api/categories` | 201 / 409 | 409 if the name exists, ignoring case and accents. |
| GET | `/api/items` | 200 | Search; `?q=` ranks by trigram similarity, `?category_id=`, `?include_inactive=`. |
| POST | `/api/items` | 201 / 409 | Normalises the name; 409 with the existing `id` on duplicates. |
| GET | `/api/items/{id}` | 200 / 404 | Detail with `total_quantity`, boxes holding it and aliases. |
| PATCH | `/api/items/{id}` | 200 / 404 / 409 | Recomputes `normalized` when the name changes. |
| POST | `/api/items/{id}/aliases` | 201 / 409 | Adds a synonym ("pen" → USB stick). |
| POST | `/api/movements` | 201 / 404 / 409 / 422 / 501 | `ADD`, `REMOVE` and `TRANSFER`; `ADJUST` returns 501. |
| GET | `/api/movements` | 200 | Filters `item_id`, `box_id`, `since`; pagination `limit`/`offset`. |

Box codes are generated as `CAJ-NNN` from a PostgreSQL sequence.

## Web

Además de la API, el backend sirve una web de administración en `/web`
(Jinja2 + HTMX vendorizado en `backend/app/web/static/htmx.min.js`, sin CDN,
CSS propio embebido y diseño responsive).

- **Acceso por usuarios**: al existir usuarios activos, `/web` exige sesión
  (usuario/contraseña local o SSO de Home Assistant) con una cookie de sesión
  firmada con `itsdangerous` (`HttpOnly`, `SameSite=Lax`, 12 h). Las sesiones
  se invalidan al cambiar la contraseña o borrar el usuario.
- **Primer acceso** (`/web/setup`): si no hay usuarios activos, la web redirige
  al alta del primer administrador. Si `API_TOKEN` está definido, pide ese
  token además de usuario y contraseña.
- **Roles**: `admin` puede gestionar todo, incluido el panel `/web/users`
  (listar, crear, cambiar rol, resetear contraseña, activar/desactivar y
  borrar). `viewer` solo puede hacer `GET`; cualquier `POST` devuelve 403.
  Siempre queda al menos un administrador activo: no se puede desactivar,
  borrar ni degradar al último.
- **Token de emergencia**: si `API_TOKEN` está definido, el login muestra el
  enlace «Entrar con token» y ese token sigue dando acceso total como admin.
- **SSO de Home Assistant** (opcional): activo solo si `HA_URL` está
  definido. Variables:
  - `HA_URL`: URL pública de Home Assistant que usa el navegador
    (p. ej. `https://hass.josecpolo.com`). La redirección a `/auth/authorize`
    usa siempre esta URL y admite `https` (WebSocket `wss`).
  - `HA_INTERNAL_URL`: opcional, URL de Home Assistant alcanzable desde el
    backend para el `POST /auth/token` y el WebSocket `/api/websocket`
    (p. ej. `http://192.168.50.113:8123`). Si está vacío, se usa `HA_URL`.
  - `HA_CLIENT_ID`: client id OAuth2 (por defecto
    `https://storage.josecpolo.com/`).
  - `HA_REDIRECT_URI`: redirect URI (por defecto
    `https://storage.josecpolo.com/web/auth/ha/callback`).

  El flujo usa OAuth2 + PKCE (`GET /web/auth/ha` → autorización en HA →
  `GET /web/auth/ha/callback`), canjea el código en `/auth/token` y resuelve la
  identidad con el WebSocket `auth/current_user` de HA. Los usuarios `owner`
  se vinculan como `admin` y el resto como `viewer`; se crea/actualiza su fila
  en `web_users` por `ha_user_id`. La contraseña local es opcional para estos
  usuarios.
- **Contraseñas locales**: PBKDF2-HMAC-SHA256, 600 000 iteraciones, salt de
  16 bytes (`app/web/passwords.py`, sin dependencias nuevas).
- **Rate limit de login**: en memoria, por IP: 5 fallos en 5 minutos → 429;
  se reinicia al acertar.
- **API sin cambios**: `/api/*` sigue exigiendo `X-API-Key` como antes;
  `/health` y `/openapi.json` siguen abiertos; `/web/*` (incluido
  `/web/auth/ha*`) está exento del middleware `X-API-Key`.
- **Vistas**:
  - **Buscar** (`/web`): buscador por nombre/alias que muestra el artículo,
    su unidad, el total y en qué cajas está (código, descripción, cantidad).
  - **Cajas** (`/web/boxes`): listado con descripción, ubicación, nº de
    artículos, unidades totales y NFC tag; crear, ver contenido, añadir
    artículo existente (datalist + cantidad), crear artículo y añadirlo,
    quitar cantidad, mover a otra caja, editar descripción/ubicación/NFC tag,
    baja lógica y enlace a sus movimientos.
  - **Artículos** (`/web/items`): listado con búsqueda, crear (aviso de
    artículos similares con botón para usar el existente), detalle con alias
    y cajas, añadir alias, fusionar duplicado eligiendo destino y baja lógica.
  - **Movimientos** (`/web/movements`): últimos 50 con filtro por caja y
    artículo.
  - **Usuarios** (`/web/users`, solo admin): listado con rol, estado, vínculo
    con Home Assistant y último acceso; alta, cambio de rol, reseteo de
    contraseña, activar/desactivar y borrar.

La web reutiliza los servicios de `backend/app/services` y no modifica los
contratos `/api`.

### Idiomas (i18n)

La web está disponible en español (`es`, por defecto) e inglés (`en`) sin
dependencias nuevas:

- **Catálogos**: `backend/app/web/locales/es.json` es la fuente y `en.json`
  debe tener exactamente las mismas claves (claves semánticas estables como
  `nav.*`, `login.*`, `errors.*`). Los parámetros se escriben `{nombre}` y se
  sustituyen con `t('clave', nombre=valor)`. Para añadir un texto, añade la
  clave a ambos JSON y úsala en la plantilla con `{{ t('clave') }}` o en el
  router con `_t(request, 'clave', ...)`.
- **Resolución del idioma**: cookie `sm_lang` → query `?lang=` → cabecera
  `Accept-Language` → `es`. El selector ES | EN del encabezado llama a
  `GET /web/lang/{code}?next=...`, que guarda la cookie (1 año, `HttpOnly`,
  `SameSite=Lax`) y redirige; `next` solo admite rutas que empiezan por `/web`.
- **Fechas**: el filtro Jinja `fmt_dt` convierte a `Europe/Madrid` (asumiendo
  UTC si el valor es naive) y formatea según el idioma:
  `14/12/2026 13:45` en español y `12/14/2026 1:45 PM` en inglés.
- **Códigos de error**: `user_service` lanza `ValueError` con códigos estables
  (`invalid_username`, `weak_password`, `username_taken`, `last_admin_*`…) y
  el router los traduce con el mapa de `errors.*`.

## Tests

Full suite (unit tests plus integration tests against a real PostgreSQL). The
integration tests only run when `POSTGRES_DB` ends in `_test`; they build the
schema with `alembic upgrade head`:

```bash
# throwaway database
docker exec storage-manager-db createdb -U storage storage_manager_test

docker cp backend storage-manager-api:/tmp/bt
docker exec -e POSTGRES_DB=storage_manager_test -w /tmp/bt \
  storage-manager-api python -m pytest -q

docker exec storage-manager-db dropdb -U storage storage_manager_test
```

The integration tests check invariants that mocks cannot see: insufficient
stock returns 409 without touching the inventory, removing exactly what is left
deletes the row, a `TRANSFER` moves units between boxes and a failed movement
leaves no orphan records.

## Security notes

- `.env` (with `POSTGRES_PASSWORD` and `API_TOKEN`) is listed in `.gitignore`
  and should stay `600`. It has never been committed; `.env.example` only
  contains `CHANGE_ME`.
- PostgreSQL does not publish ports to the host: it is only reachable from the
  internal network `storage-manager-internal`.
- Set `API_TOKEN` to require an `X-API-Key` header on everything except
  `/health` and `/openapi.json`. Leave it empty for a trusted local network
  without authentication.
- The Postgres volume `data/postgres` belongs to UID 70 (`postgres` inside the
  container). Do not change its owner or permissions.

## Workflow

- Default branch: `main`.
- Changes go through `feature/*` branches and a reviewed pull request.

## License

[GNU General Public License v3.0](LICENSE) — free to use, modify and share.
Derivative works must be distributed under the same license.
