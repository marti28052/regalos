#!/bin/sh
# Obtiene el certificado de Let's Encrypt para DOMAIN (definido en .env)
# y recarga el proxy para que lo use.
#
# Uso:
#   ./scripts/obtener-certificado.sh            certificado real
#   ./scripts/obtener-certificado.sh --staging  prueba contra staging (sin limites, no confiable)
#   ./scripts/obtener-certificado.sh --force    pedir de nuevo aunque ya exista (ej: despues de staging)
#
# Requisitos:
#   - DOMAIN apunta (registro A) a la IP publica de este servidor
#   - el puerto 80 publico llega al puerto HTTP_PORT de este host
#   - el stack esta levantado (docker compose up -d)
set -eu

cd "$(dirname "$0")/.."

if [ ! -f .env ]; then
    echo "ERROR: no existe .env (copiar .env.example a .env)"
    exit 1
fi
set -a
. ./.env
set +a

DOMAIN="${DOMAIN:-}"
LE_EMAIL="${LE_EMAIL:-}"
STAGING=""
FORCE=""

for arg in "$@"; do
    case "$arg" in
        --staging) STAGING="--staging" ;;
        --force)   FORCE="--force-renewal" ;;
        *) echo "Opcion desconocida: $arg"; exit 1 ;;
    esac
done

if [ -z "$DOMAIN" ] || [ "$DOMAIN" = "regalos.local" ]; then
    echo "ERROR: definir DOMAIN en .env con el dominio real (ej: regalos.midominio.com)"
    exit 1
fi
if [ -z "$LE_EMAIL" ]; then
    echo "ERROR: definir LE_EMAIL en .env (Let's Encrypt avisa ahi si un certificado esta por vencer)"
    exit 1
fi

echo "== Verificando que el proxy este corriendo"
if ! docker compose ps --status running --services | grep -qx proxy; then
    echo "ERROR: el contenedor proxy no esta corriendo. Ejecutar: docker compose up -d"
    exit 1
fi

echo "== Prueba previa: http://$DOMAIN/.well-known/acme-challenge/ debe llegar a este servidor"
TOKEN="ping-$(date +%s)"
docker compose run --rm --no-deps --entrypoint sh certbot -c \
    "mkdir -p /var/www/certbot/.well-known/acme-challenge && echo $TOKEN > /var/www/certbot/.well-known/acme-challenge/$TOKEN" >/dev/null
RESP="$(curl -fsS --max-time 10 "http://$DOMAIN/.well-known/acme-challenge/$TOKEN" 2>/dev/null || true)"
docker compose run --rm --no-deps --entrypoint sh certbot -c \
    "rm -f /var/www/certbot/.well-known/acme-challenge/$TOKEN" >/dev/null
if [ "$RESP" != "$TOKEN" ]; then
    echo "ERROR: no se pudo leer el archivo de prueba en http://$DOMAIN/.well-known/acme-challenge/$TOKEN"
    echo "Revisar: DNS del dominio, NAT/port forward del puerto 80 publico y firewall."
    echo "Nota: esta prueba sale desde este mismo servidor; si el firewall no hace hairpin NAT"
    echo "puede fallar aunque desde internet funcione. Para saltearla: SKIP_PRECHECK=1"
    if [ "${SKIP_PRECHECK:-0}" != "1" ]; then
        exit 1
    fi
    echo "SKIP_PRECHECK=1, se continua igual."
else
    echo "OK"
fi

echo "== Pidiendo certificado para $DOMAIN ${STAGING:+(STAGING)}"
docker compose run --rm --no-deps --entrypoint certbot certbot certonly \
    --webroot -w /var/www/certbot \
    -d "$DOMAIN" \
    --email "$LE_EMAIL" \
    --agree-tos --no-eff-email --non-interactive \
    --rsa-key-size 4096 \
    $STAGING $FORCE

echo "== Recargando proxy"
docker compose exec proxy reload-certs

echo "Listo. Probar: https://$DOMAIN"
