# Concedido

*Tu deseo, mi regalo.*

Sistema web de listas de deseos para regalar algo util sin gran esfuerzo economico.

- Cada persona se registra y carga su lista de deseos (titulo, foto, link, precio aproximado, prioridad, detalles).
- Quien quiere regalar busca y sigue a otras personas para ver sus listas.
- Reserva un deseo por unos dias (3, 7, 14 o 30), asi nadie mas lo compra mientras tanto.
- Si no lo compra antes del vencimiento, la reserva se libera sola.
- Cuando lo compra, lo marca como "ya lo compre" y la reserva deja de vencer.
- El que lo recibe lo saca de su lista con "Ya lo recibi".
- El duenio de la lista nunca ve quien reservo que: es sorpresa.
- Cada lista tiene un link publico (`/l/<usuario>`) para mandar por WhatsApp: se ve sin cuenta,
  con vista previa (foto, nombre y cantidad de deseos). Para reservar hay que crear cuenta, y al
  registrarse se sigue automaticamente a esa persona. Se puede hacer privada desde "Mi perfil".
- Al cargar un deseo se puede pegar el link del producto y se completan solos titulo, precio y foto.
- Amigo invisible: grupos con tope de precio y fecha, invitacion por link (`/i/<codigo>`), sorteo
  secreto y acceso directo a la lista de quien te toco, filtrada por el tope.
- Filtro por presupuesto al mirar la lista de otra persona.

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

Dominios previstos: `concedido.ar` (principal) y `concedido.com.ar`, `consedido.ar`,
`consedido.com.ar` (secundarios: redirigen al principal con 301, conservando la ruta, asi
los links `/l/...` e `/i/...` escritos con S o con .com.ar tambien funcionan).

Cuando tengas los dominios:

1. Crear el registro DNS `A` de cada dominio apuntando a la IP publica.
2. Publicar el puerto 80 y 443 publicos hacia `HTTP_PORT` y `HTTPS_PORT` de este host
   (NAT/VIP en el firewall). Let's Encrypt valida siempre por el puerto 80 publico.
3. En `.env` completar:

   ```bash
   DOMAIN=concedido.ar
   DOMAIN_ALIASES=concedido.com.ar consedido.ar consedido.com.ar
   PUBLIC_BASE_URL=https://concedido.ar
   LE_EMAIL=tu-mail@ejemplo.com
   ```

   y aplicar:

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

Se pide un solo certificado con todos los nombres (principal + secundarios). Si mas adelante
agregas un dominio a `DOMAIN_ALIASES`, volve a correr el script: amplia el certificado existente.

El script hace una prueba previa de que `http://<cada dominio>/.well-known/acme-challenge/`
llega a este servidor. Si el firewall no hace hairpin NAT esa prueba puede fallar desde adentro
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

Backup de la base y de las fotos:

```bash
docker compose exec db pg_dump -U regalos regalos > backup.sql
docker run --rm -v regalos_uploads:/data -v "$PWD":/backup alpine tar czf /backup/uploads.tgz -C /data .
```

## Usuarios

- El @usuario es unico, en minusculas (se normaliza: `@Martin` -> `martin`) y publico.
  Al registrarse se avisa mientras se escribe si esta disponible (`GET /auth/check-username`).
- Usuarios reservados (admin, soporte, concedido..., ver `backend/app/usernames.py`):
  no se pueden registrar, para que nadie se haga pasar por el sitio.
- Mail repetido: el mensaje no confirma de quien es la cuenta, y al duenio del mail le
  llega un aviso "Intentaron crear una cuenta con tu mail" (como mucho uno por hora).
- El nombre para mostrar no es unico. En la busqueda de Personas se ve la foto, el @usuario,
  si esa persona te sigue y cuantas de las que seguis la siguen; el @usuario exacto sale primero.

## Privacidad de la cuenta

Se elige al registrarse y se cambia en Mi perfil:

| Nivel | Quien ve la lista | En la busqueda |
|---|---|---|
| Publica | cualquiera con el link, sin cuenta | si |
| Solo registrados | cualquier usuario con sesion | si |
| Privada | seguidores aprobados y quien tenga el link secreto | no |

- **Privada**: seguir queda como solicitud (Personas > Solicitudes, con contador en el menu).
  El link secreto (`/s/<clave>`, en Mi lista; no lleva el usuario y la clave es aleatoria de
  128 bits) muestra la lista sin cuenta. Al abrirlo la clave sale de la barra del navegador; quien entra o
  se registra desde ese link queda siguiendo sin aprobacion. "Generar uno nuevo" invalida el
  anterior; los seguidores siguen viendo.
- Estar en el mismo grupo de amigo invisible no da acceso a una lista privada: hay que pedir.
- Sacar a alguien de "Te siguen" le quita el acceso (sus reservas hechas siguen siendo suyas).
- Pasar de privada a publica/registrados acepta las solicitudes pendientes.
- El control esta en el backend (`can_view` en `main.py`): perfil, deseos, reservar, lista
  publica, pagina para WhatsApp y su imagen. Tests en `tests/test_privacy.py`.

## Ordenar, archivar y varias fotos

- **Orden**: en Mi lista se arrastra cada deseo desde la manija (mouse o dedo; SortableJS en
  `frontend/vendor/`, MIT). Los demas ven la lista en ese orden (`PUT /wishes/order`). Lo nuevo
  entra arriba. La prioridad queda como etiqueta.
- **Ya no lo quiero** (`POST /wishes/{id}/archive`): sale de la lista y queda en Archivados
  (solo lo ve el duenio; `POST /wishes/{id}/restore` lo devuelve arriba). Si estaba reservado
  sin comprar, la reserva se libera; si ya estaba comprado, sigue en Mis reservas de quien lo
  compro con un aviso. En los dos casos le llega un mail a quien reservo. Al duenio no se le dice
  nada. Eliminar un deseo reservado avisa igual.
- **Fotos**: hasta 6 por deseo (`POST /wishes/{id}/images`, `DELETE .../images/{img}`,
  `POST .../images/{img}/cover`). La primera es la portada (es la que usa la tarjeta de WhatsApp).
  Tocando la foto se abre la galeria (flechas, teclado o deslizar). Las fotos unicas de antes
  pasan solas a la galeria al arrancar.

## Panel de administracion (/admin)

1. Marcar tu usuario como admin (solo se puede desde el servidor):
   ```
   docker compose exec backend python -m app.cli make-admin martin
   ```
   Otros comandos: `remove-admin <usuario>`, `reset-2fa <usuario>` (si perdes el autenticador),
   `list-admins`.
2. Entrar a `https://concedido.com.ar/admin/` **desde la red privada** (LAN o VPN) o desde una IP
   de `ADMIN_ALLOW_IPS`. Desde cualquier otro lado `/admin` y `/api/admin/` dan 404 (lo corta el
   proxy y lo vuelve a controlar el backend).
3. Usuario y contrasena de siempre + codigo de Google Authenticator (la primera vez se escanea un QR).
   La sesion del panel dura `ADMIN_SESSION_MINUTES` (30). Hay limite de intentos del codigo.

Que se puede hacer: estadisticas, buscar usuarios (usuario, nombre o mail; filtros sin confirmar,
suspendidos, admins), suspender/reactivar (no puede entrar, sus sesiones dejan de valer y su lista
no se ve), mandar mail de nueva contrasena, marcar el mail como confirmado y eliminar la cuenta
(hay que escribir el usuario; sus grupos de amigo invisible pasan a otro miembro).
El panel **no muestra contenido** (deseos, fotos, reservas): solo datos de la cuenta y cantidades.
A otro admin no se lo puede suspender ni borrar desde el panel. Todo queda en el **Registro**
(fecha, admin, accion, usuario, IP).

Ojo: si algun dia el proxy queda detras de un balanceador, hay que configurar `REAL_IP_FROM`;
si no, todo el trafico llega desde una IP privada y el panel quedaria abierto.

## Listas para otra persona

Para alguien que no usa la app (un hijo, la abuela, una mascota). En Mi lista: "+ Lista para otra
persona" (nombre, cumpleanios opcional, privacidad; por defecto privada).

- Por dentro es un usuario con `is_managed` (sin mail ni clave: nadie entra como esa lista). Tiene su
  propio link, privacidad, link secreto, seguidores, fotos, orden y archivados, igual que una lista comun.
- Se edita desde el selector de arriba en Mi lista (`#/lista/<usuario>`). Por API, las rutas de
  "mi lista" aceptan el header `X-Act-As: <usuario de la lista>` si sos administrador.
- **Quien administra ve las reservas** (que y quien). A quien reserva se le avisa en la pagina.
- **Varios administradores**: se invita por @usuario; la invitacion aparece en Mi lista. Una lista no
  puede quedar sin administradores; cualquiera de ellos puede eliminarla.
- No aparecen en la busqueda de Personas: se llega por el link o desde el perfil de quien la administra.
- Si el admin del sitio elimina una cuenta, las listas que solo administraba esa persona se borran tambien.

## Talles y medidas

En Mi perfil (y en los Ajustes de cada lista para otra persona): remera/camisa, pantalon, calzado,
campera/buzo, ropa interior, anillo y "otros datos" (texto libre). Cada uno muestra hace cuanto se
actualizo. Visibilidad: **solo usuarios con cuenta que ven la lista** (por defecto, no salen en el link
publico sin cuenta) o **igual que la lista**. Se ven en una tarjeta arriba de la lista.
Tambien se puede cargar el cumpleanios (se muestra dia y mes).

## Fotos

- Una foto por deseo y un avatar por usuario (sin avatar se muestran las iniciales).
- Fotos de deseos: Se aceptan JPG, PNG, WEBP y GIF de hasta `MAX_UPLOAD_MB` (8 MB por defecto).
- El backend la rota segun EXIF, la achica a 1200 px como maximo y la guarda en WEBP.
  Al re-codificarla se descartan los metadatos EXIF (incluida la ubicacion GPS de las fotos del celular).
- Se guardan en el volumen `uploads` con un nombre aleatorio. Se sirven sin token
  (las etiquetas `<img>` no lo envian), asi que solo puede verlas quien conozca la URL.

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
| GET | /me | Usuario actual (incluye email y list_public) |
| PATCH | /me | Cambiar nombre para mostrar o lista publica/privada |
| POST | /me/avatar | Subir/reemplazar avatar (multipart, campo `file`, se recorta 256x256) |
| DELETE | /me/avatar | Quitar avatar |
| GET | /wishes/mine | Mi lista |
| POST | /wishes | Agregar deseo |
| PATCH | /wishes/{id} | Editar deseo |
| DELETE | /wishes/{id} | Eliminar deseo |
| POST | /wishes/{id}/received | Lo recibi, sale de la lista |
| POST | /wishes/{id}/image | Subir/reemplazar foto (multipart, campo `file`) |
| DELETE | /wishes/{id}/image | Quitar foto |
| GET | /uploads/{archivo} | Servir foto (sin token, nombre aleatorio) |
| POST | /link-preview | Datos de un link de producto: titulo, foto, precio |
| POST | /wishes/{id}/image-from-url | Bajar la foto de un link y usarla en el deseo |
| GET | /public/users/{usuario} | Lista publica, sin token |
| GET | /share/{usuario} | HTML con Open Graph para WhatsApp (nginx lo sirve en /l/{usuario}) |
| GET | /share/{usuario}/og.jpg | Imagen 1200x630 de la vista previa |
| GET | /users/search?q= | Buscar personas |
| GET | /following | Personas que sigo |
| POST/DELETE | /users/{username}/follow | Seguir / dejar de seguir |
| GET | /users/{username}/wishes | Lista de otra persona con disponibilidad |
| POST | /wishes/{id}/reserve | Reservar (body opcional: {"days": 7}) |
| DELETE | /wishes/{id}/reserve | Liberar mi reserva |
| POST | /wishes/{id}/gifted | Ya lo compre, la reserva no vence |
| GET | /reservations/mine | Mis reservas vigentes |

Todas las rutas van bajo `/api` cuando se accede por nginx.

## Links compartidos

El link de cada lista es `https://<host>/l/<usuario>`. WhatsApp, Telegram, etc. leen las
etiquetas Open Graph de esa pagina y muestran una tarjeta con la foto, el nombre y las fotos
de los productos. Para que la vista previa funcione desde afuera:

- El sitio tiene que ser accesible desde internet (WhatsApp baja la pagina desde sus servidores).
- Conviene definir `PUBLIC_BASE_URL` en `.env` (ej: `https://regalos.midominio.com.ar`).
  Si esta vacio se arma con el host de cada pedido.
- WhatsApp guarda la vista previa en cache varios dias: si cambias la foto, puede tardar en verse.

## Autocompletar desde link (seguridad)

El backend descarga la pagina del link que pega el usuario. Para que no se pueda usar para
llegar a la red interna (SSRF):

- solo http/https, puertos 80, 443, 8080 y 8443, sin usuario:clave en la URL
- todas las IPs del dominio tienen que ser publicas (se bloquea 127.x, 10.x, 172.16-31.x,
  192.168.x, 169.254.x, 100.64.x, IPv6 locales, etc.), y se revalida en cada redireccion
- la conexion va a la IP ya validada (no se resuelve dos veces), con el nombre en Host/SNI y
  el certificado validado contra el nombre
- limites: 8 s, 2 MB de HTML, 8 MB de imagen, 30 pedidos por minuto por usuario

Algunas tiendas bloquean pedidos automaticos; en ese caso la web avisa y se completa a mano.

## Amigo invisible

- Cualquiera crea un grupo (nombre, tope y fecha opcionales) y comparte el link de invitacion.
  Quien no tiene cuenta se registra desde el link y queda adentro del grupo.
- El organizador sortea cuando hay 3 personas o mas. El sorteo arma un solo ciclo al azar
  (A->B->C->...->A): nadie se saca a si mismo y no hay parejas cruzadas.
- Cada miembro ve solo a quien le toco. La API no devuelve el resultado de otros, ni al organizador.
- Despues del sorteo no se puede entrar ni salir. El organizador puede rehacer el sorteo
  (se borra el resultado para todos), quitar gente, generar otro link o borrar el grupo.

| Metodo | Ruta | Descripcion |
|--------|------|-------------|
| GET/POST | /groups | Mis grupos / crear grupo |
| GET/PATCH/DELETE | /groups/{id} | Ver, editar (organizador), borrar (organizador) |
| POST | /groups/{id}/draw | Sortear (organizador) |
| POST | /groups/{id}/reset | Rehacer sorteo (organizador) |
| POST | /groups/{id}/new-invite | Nuevo link de invitacion (organizador) |
| DELETE | /groups/{id}/members/{user_id} | Salir del grupo o quitar a alguien |
| GET | /invites/{codigo} | Datos publicos de la invitacion |
| POST | /invites/{codigo}/join | Sumarse |
| GET | /share-invite/{codigo} | Vista previa para WhatsApp (nginx: /i/{codigo}) |

## Limite de intentos de login

Dos capas:

- **nginx (proxy):** `/api/auth/` acepta 20 pedidos por minuto por IP (rafaga de 10). Lo que
  pase de eso recibe 429 sin llegar a la app.
- **Backend** (`backend/app/ratelimit.py`), cuenta intentos fallidos:
  - 5 fallos de la misma IP con el mismo usuario en 15 min -> bloqueo de 15 min para esa IP y ese usuario
    (desde otra IP el usuario puede seguir entrando, asi nadie puede bloquear la cuenta de otro)
  - 20 fallos de una IP con cualquier usuario en 15 min -> esa IP espera
  - 50 fallos contra un mismo usuario desde cualquier IP en 1 hora -> ese usuario espera (ataque distribuido)
  - 10 registros por IP por hora
  - un login correcto limpia los fallos de esa IP + usuario
  - mismo mensaje y mismo tiempo de respuesta exista o no el usuario

Los valores se pueden cambiar en `.env` (`LOGIN_MAX_FAILS_PAIR`, `LOGIN_MAX_FAILS_IP`,
`LOGIN_MAX_FAILS_USER`, `LOGIN_WINDOW_SECONDS`, `LOGIN_LOCK_SECONDS`, `REGISTER_MAX_PER_IP`).
El estado vive en memoria: se reinicia si se reinicia el backend, y alcanza mientras haya un
solo proceso de uvicorn.

El proxy pisa `X-Forwarded-For` con la IP real de quien se conecta, asi que no se puede
falsear la IP para esquivar los limites.

## GeoIP (filtro por pais)

Lo hace el proxy nginx con el modulo `geo` (viene con nginx, sin MaxMind ni licencias),
asi funciona igual en casa, en AWS o en Azure.

```
GEOIP_ALLOW_COUNTRIES=ar          # o "ar uy cl"
GEOIP_ALLOW_IPS=203.0.113.7       # excepciones
```

- Las listas por pais se bajan de ipdeny.com (IPv4 e IPv6) al arrancar y una vez por dia,
  y se guardan en el volumen `geoip`. Si la descarga falla se usa la ultima buena; si nunca
  hubo una, el filtro queda apagado (falla abierto) en vez de dejar el sitio caido.
- Desde otro pais se ve una pagina simple (403); los pedidos a `/api/` reciben el mismo
  mensaje en JSON. La red local y docker siempre pasan.
- **Relay privado de iCloud**: los iPhone con iCloud+ salen por IPs de Cloudflare/Akamai
  que ipdeny marca como de EE.UU. Con `GEOIP_APPLE_RELAY=1` (por defecto) se suman las IPs
  que Apple publica para los paises permitidos (mask-api.icloud.com/egress-ip-ranges.csv).
  Una VPN comun de otro pais sigue bloqueada.
- El puerto 80 deja pasar siempre `/.well-known/acme-challenge/`: Let's Encrypt valida
  desde varios paises y si no, no renueva el certificado.
- Ver que quedo cargado: `docker compose exec proxy head -3 /etc/nginx/geoip/geo.conf`
  y `docker compose exec proxy grep -c " 1;" /etc/nginx/geoip/geo.conf`.
- Forzar actualizacion: `docker compose exec proxy sh -c 'geoip-update && nginx -s reload'`.

**Detras de un balanceador** (AWS ALB, Azure Application Gateway, Cloudflare con nube
naranja) la conexion llega desde el balanceador, no del visitante. Para que GeoIP y los
limites de intentos sigan viendo la IP real:

```
REAL_IP_FROM=10.0.0.0/16          # rangos del balanceador
REAL_IP_HEADER=X-Forwarded-For    # con Cloudflare: CF-Connecting-IP
```

## Mails

La app manda:

- **Recuperar contrasena** (siempre): link de un solo uso que vence en 1 hora. En la base se guarda solo
  el hash del token. Se responde igual exista o no el mail, y hay limite de pedidos por IP y por mail.
- **Resultado del amigo invisible**: a cada participante, a quien le toco y el link al grupo.
- **Reserva por vencer**: 24 h antes (configurable con `REMINDER_HOURS_BEFORE`), un recordatorio a
  quien reservo. Lo revisa una tarea interna del backend cada 15 minutos, y no se repite.

- **Confirmar mail** (al registrarse): link de un solo uso que vence en 48 horas. Mientras no se
  confirme, la app se usa igual pero se ve un aviso con "Reenviar mail" (hasta 3 por hora) y no se
  mandan avisos automaticos a esa direccion. Los usuarios que ya existian quedan como confirmados.
- **Aviso a administradores**: por cada usuario nuevo, un mail a cada direccion de `ADMIN_EMAILS`
  (nombre, usuario, mail, privacidad de la lista y total de usuarios).

Los avisos (sorteo y reserva) se pueden apagar en Mi perfil. Si el servidor SMTP falla, el pedido
no se rompe: el error queda en el log del backend.

### Probar sin mandar mails reales (Mailpit)

```bash
# en .env
SMTP_HOST=mailpit
SMTP_PORT=1025
SMTP_SECURITY=none

docker compose --profile mail-test up -d
```

Todos los mails quedan en `http://<host>:8025`. No publiques ese puerto a internet.

### Produccion con un servicio de envio

1. Crear cuenta en un servicio de envio transaccional (Brevo, Mailgun, Amazon SES, Resend...).
2. Agregar el dominio `concedido.com.ar` en el servicio. Te va a dar registros DNS para cargar en
   Cloudflare (todos en "DNS only"):
   - **SPF** (TXT en `@`): por ejemplo `v=spf1 include:<el-del-servicio> ~all`. Si ya hay un SPF,
     se agrega el `include` al existente: tiene que haber uno solo.
   - **DKIM** (TXT o CNAME, con el nombre que indique el servicio).
   - **DMARC** (TXT en `_dmarc`): para empezar `v=DMARC1; p=none; rua=mailto:tu-mail@ejemplo.com`.
     Cuando todo ande unas semanas, se puede endurecer a `p=quarantine`.
3. Esperar a que el servicio marque el dominio como verificado.
4. En `.env`:
   ```bash
   SMTP_HOST=<host SMTP del servicio>
   SMTP_PORT=587
   SMTP_SECURITY=starttls
   SMTP_USER=<usuario SMTP>
   SMTP_PASSWORD=<clave SMTP>
   MAIL_FROM=Concedido <avisos@concedido.com.ar>
   ```
5. `docker compose up -d` y probar con "Olvidaste tu contrasena?" desde la web.

Para que las respuestas a `avisos@concedido.com.ar` no se pierdan, se puede activar "Email Routing"
en Cloudflare y reenviarlas a tu casilla personal.

## Pendientes / ideas

- Bloqueo por pais (GeoIP): via Cloudflare, MikroTik o nginx con GeoIP2. Cuidar no bloquear la
  validacion de Let's Encrypt ni los bots de vista previa (WhatsApp/Meta).

- Migraciones con Alembic (hoy las tablas se crean al iniciar).
- Recuperacion de clave por email.
- Grupos (familia, amigos) y eventos (cumpleanios, Navidad) con fecha.
- Notificar por email cuando una reserva esta por vencer.
