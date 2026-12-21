# Regalos

Sistema web de listas de deseos para regalar algo util sin gran esfuerzo economico.

- Cada persona se registra y carga su lista de deseos (titulo, link, precio aproximado, prioridad, detalles).
- Quien quiere regalar busca y sigue a otras personas para ver sus listas.
- Reserva un deseo por unos dias (3, 7, 14 o 30), asi nadie mas lo compra mientras tanto.
- Si no lo compra antes del vencimiento, la reserva se libera sola.
- Cuando lo compra, lo marca como "ya lo compre" y la reserva deja de vencer.
- El que lo recibe lo saca de su lista con "Ya lo recibi".
- El duenio de la lista nunca ve quien reservo que: es sorpresa.

## Stack

| Componente | Tecnologia |
|------------|------------|
| Backend    | Python 3.12, FastAPI, SQLAlchemy 2, JWT, bcrypt |
| Base       | PostgreSQL 16 |
| Frontend   | HTML + JS sin build, servido por nginx (tambien hace de proxy a /api) |
| Despliegue | Docker Compose (3 contenedores) |

```
navegador --> frontend (nginx :80) --/api/--> backend (uvicorn :8000) --> db (postgres :5432)
```

## Levantar con Docker

```bash
cp .env.example .env
# editar .env: POSTGRES_PASSWORD y JWT_SECRET (openssl rand -hex 32)
docker compose up -d --build
```

Abrir `http://<host>:8080` (o el puerto definido en `HTTP_PORT`).

- API docs (Swagger): `http://<host>:8080/api/docs`
- Health: `http://<host>:8080/api/health`

Comandos utiles:

```bash
docker compose logs -f backend
docker compose ps
docker compose down          # para todo, conserva la base
docker compose down -v       # para todo y BORRA la base
```

Backup de la base:

```bash
docker compose exec db pg_dump -U regalos regalos > backup.sql
```

## Desarrollo local sin Docker

```bash
cd backend
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt pytest httpx
python -m pytest -q tests        # usa SQLite
```

## API

| Metodo | Ruta | Descripcion |
|--------|------|-------------|
| POST | /auth/register | Alta de usuario, devuelve token |
| POST | /auth/login | Login, devuelve token |
| GET | /me | Usuario actual |
| GET | /wishes/mine | Mi lista |
| POST | /wishes | Agregar deseo |
| PATCH | /wishes/{id} | Editar deseo |
| DELETE | /wishes/{id} | Eliminar deseo |
| POST | /wishes/{id}/received | Lo recibi, sale de la lista |
| GET | /users/search?q= | Buscar personas |
| GET | /following | Personas que sigo |
| POST/DELETE | /users/{username}/follow | Seguir / dejar de seguir |
| GET | /users/{username}/wishes | Lista de otra persona con disponibilidad |
| POST | /wishes/{id}/reserve | Reservar (body opcional: {"days": 7}) |
| DELETE | /wishes/{id}/reserve | Liberar mi reserva |
| POST | /wishes/{id}/gifted | Ya lo compre, la reserva no vence |
| GET | /reservations/mine | Mis reservas vigentes |

Todas las rutas van bajo `/api` cuando se accede por nginx.

## Pendientes / ideas

- Migraciones con Alembic (hoy las tablas se crean al iniciar).
- Recuperacion de clave por email.
- HTTPS (poner un reverse proxy con certificado delante, o Traefik/Caddy).
- Grupos (familia, amigos) y eventos (cumpleanios, Navidad) con fecha.
- Notificar por email cuando una reserva esta por vencer.
