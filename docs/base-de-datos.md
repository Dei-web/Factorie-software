# Base de datos (PostgreSQL)

## URL de conexión

```
postgresql://factorie:factorie@127.0.0.1:5437/factorie
```

| Campo | Valor |
| --- | --- |
| Host | `127.0.0.1` |
| Puerto | `5437` |
| Base de datos | `factorie` |
| Usuario | `factorie` |
| Contraseña | `factorie` |

Es la base local de `docker-compose.yml` y el valor por defecto del harness: no hace falta configurar nada. La contraseña es solo de desarrollo; el puerto escucha únicamente en `127.0.0.1`.

Para usar otra base, define en `.env` (no se sube al repositorio):

```env
HARNESS_DATABASE_URL=postgresql://usuario:contraseña@host:5432/base
```

No escribas aquí la URL de una base remota o con datos reales.

## Uso

```bash
docker compose up -d --wait      # arrancar
docker compose stop              # parar (los datos se conservan)
docker exec -it factorie_db psql -U factorie    # consola SQL
docker exec factorie_db pg_dump -U factorie factorie > copia.sql    # copia de seguridad
```

`docker compose down -v` **borra los datos**.

## Contenido

Las tablas se crean solas en el primer uso (`src/harness/memory/database.py`):

| Tabla | Guarda |
| --- | --- |
| `executions` | Cada ejecución: proyecto, carpeta y modo |
| `conversations` | Qué ejecución usa cada canal (CLI, web, Telegram) |
| `flow_events` | Los eventos que muestra el panel |

El historial de mensajes de los agentes sigue en disco, en `data/strands_sessions/`.

## Migrar desde SQLite

```bash
uv run harness-migrate-sqlite
```

Copia `data/harness.db` a PostgreSQL. Se puede repetir sin duplicar datos y no modifica el archivo original.
