# Storage Manager

API para inventariar las cajas del trastero: qué cajas existen, qué contienen y
dónde se han movido. Diseñado para etiquetas NFC por caja (aún no implementado).

## Stack

- FastAPI (Python 3.13) + SQLAlchemy 2 + Alembic
- PostgreSQL 17 (`postgres:17-alpine`)
- Docker Compose

## Estructura

```text
.
├── backend/
│   ├── app/
│   │   ├── main.py          # aplicación FastAPI y registro de routers
│   │   ├── database.py      # engine, sesión y Base de SQLAlchemy
│   │   ├── models/          # box, item, category, movement, box_inventory
│   │   ├── schemas/         # modelos Pydantic de entrada/salida
│   │   ├── routers/         # endpoints HTTP
│   │   └── services/        # lógica de acceso a datos
│   ├── migrations/          # migraciones Alembic
│   ├── tests/               # pytest
│   ├── Dockerfile
│   └── requirements.txt
├── frontend/                # pendiente, sin implementar
├── compose.yaml
└── .env.example
```

## Puesta en marcha

```bash
cp .env.example .env
# editar .env y fijar POSTGRES_PASSWORD
docker compose up -d --build
docker compose ps
```

La API queda en `http://<host>:8000` y su documentación en `/docs`.

Migraciones (dentro del contenedor de la API o en un entorno con las
dependencias instaladas):

```bash
alembic upgrade head
```

## Endpoints

| Método | Ruta | Respuesta | Notas |
|---|---|---|---|
| GET | `/` | 200 | Nombre y versión de la aplicación. |
| GET | `/health` | 200 / 503 | `SELECT 1` contra la BD; 503 si falla. |
| POST | `/api/boxes` | 201 / 409 | Crea una caja. 409 si el `nfc_tag` o el código ya existen. |
| GET | `/api/boxes` | 200 | Lista; `?include_inactive=true` incluye las dadas de baja. |
| GET | `/api/boxes/{id}` | 200 / 404 | Detalle. |
| PATCH | `/api/boxes/{id}` | 200 / 404 / 409 | Actualización parcial; 409 si el `nfc_tag` ya está asignado. |
| DELETE | `/api/boxes/{id}` | 204 / 404 | **Baja lógica**: marca `active=false`, no borra la fila. |

El código de caja se genera automáticamente con el patrón `CAJ-NNN` a partir de
la secuencia de PostgreSQL.

## Tests

```bash
docker cp backend storage-manager-api:/tmp/bt
docker exec -w /tmp/bt storage-manager-api python -m pytest -q
```

La suite no necesita PostgreSQL real: la sesión y los servicios se mockean.
Resultado actual: **15 passed**.

## Seguridad

- `.env` (con `POSTGRES_PASSWORD`) está en `.gitignore` y debe quedarse en `600`.
  Nunca se ha versionado; `.env.example` solo contiene `CHANGE_ME`.
- PostgreSQL no publica puertos al host: solo es accesible desde la red interna
  `storage-manager-internal`.
- El volumen `data/postgres` pertenece al UID 70 (postgres del contenedor). No
  cambiar propietario ni permisos.
- En el LXC, `git` usa una deploy key de solo lectura. El `push` se hace desde
  el host de administración.

## Flujo de trabajo

- Rama por defecto: `main`.
- Cambios vía rama `feature/*` y Pull Request revisado antes del merge.
