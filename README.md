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
| Proxy      | nginx con TLS: Let's Encrypt, o autofirmado mientras no haya dominio |
| Certbot    | Obtiene y renueva los certificados de Let's Encrypt |
| Despliegue | Docker Compose (5 contenedores) |

```
navegador --https--> proxy (nginx :443) --> frontend (nginx :80) --/api/--> backend (uvicorn :8000) --> db (postgres :5432)
                                                                                    certbot (renovacion)
```

## Levantar con Docker

```bash
cp .env.example .env
# editar .env: POSTGRES_PASSWORD y JWT_SECRET (openssl rand -hex 32)
docker compose up -d --build
```

Abrir `https://<host>` (o `https://<host>:<HTTPS_PORT>` si no usas 443).
Mientras no haya dominio el certificado es autofirmado y el navegador muestra una advertencia.

- API docs (Swagger): `https://<host>/api/docs`
- Health: `https://<host>/api/health`

Si los puertos 80/443 del host ya estan ocupados, cambiar `HTTP_PORT` y `HTTPS_PORT` en `.env`.

## HTTPS con Let's Encrypt

Cuando tengas el dominio:

1. Crear el registro DNS `A` del dominio apuntando a la IP publica.
2. Publicar el puerto 80 y 443 publicos hacia `HTTP_PORT` y `HTTPS_PORT` de este host
   (NAT/VIP en el firewall). Let's Encrypt valida siempre por el puerto 80 publico.
3. En `.env` completar `DOMAIN` y `LE_EMAIL`, y aplicar:

   ```bash
   docker compose up -d
   ```

4. Probar primero contra staging (no tiene limites de pedidos):

   ```bash
   ./scripts/obtener-certificado.sh --staging
   ```

5. Si salio bien, pedir el certificado real:

   ```bash
   ./scripts/obtener-certificado.sh --force
   ```

El script hace una prueba previa de que `http://DOMAIN/.well-known/acme-challenge/` llega
a este servidor. Si el firewall no hace hairpin NAT esa prueba puede fallar desde adentro
aunque funcione desde internet; en ese caso usar `SKIP_PRECHECK=1 ./scripts/obtener-certificado.sh ...`.

La renovacion es automatica: el contenedor `certbot` corre `certbot renew` cada 12 h y el
proxy recarga el certificado cada 6 h. Para forzar la recarga a mano:

```bash
docker compose exec proxy reload-certs
```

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
- Grupos (familia, amigos) y eventos (cumpleanios, Navidad) con fecha.
- Notificar por email cuando una reserva esta por vencer.
