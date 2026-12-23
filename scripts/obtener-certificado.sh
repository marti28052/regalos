#!/bin/sh
# Obtiene el certificado de Let's Encrypt para DOMAIN y DOMAIN_ALIASES
# (definidos en .env), un solo certificado con todos los nombres,
# y recarga el proxy para que lo use.
#
# Uso:
#   ./scripts/obtener-certificado.sh            certificado real
#   ./scripts/obtener-certificado.sh --staging  prueba contra staging (sin limites, no confiable)
#   ./scripts/obtener-certificado.sh --force    pedir de nuevo aunque ya exista (ej: despues de staging)
#
# Requisitos:
#   - DOMAIN y cada dominio de DOMAIN_ALIASES apuntan (registro A) a la IP publica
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
ALIASES=$(printf '%s' "${DOMAIN_ALIASES:-}" | tr ',' ' ')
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

NAMES="$DOMAIN $ALIASES"
D_ARGS=""
for n in $NAMES; do
    D_ARGS="$D_ARGS -d $n"
done

echo "== Prueba previa: /.well-known/acme-challenge/ de cada dominio debe llegar a este servidor"
TOKEN="ping-$(date +%s)"
docker compose run --rm --no-deps --entrypoint sh certbot -c \
    "mkdir -p /var/www/certbot/.well-known/acme-challenge && echo $TOKEN > /var/www/certbot/.well-known/acme-challenge/$TOKEN" >/dev/null
FAILED=""
for n in $NAMES; do
    RESP="$(curl -fsS --max-time 10 "http://$n/.well-known/acme-challenge/$TOKEN" 2>/dev/null || true)"
    if [ "$RESP" = "$TOKEN" ]; then
        echo "  OK     $n"
    else
        echo "  FALLA  $n"
        FAILED="$FAILED $n"
    fi
done
docker compose run --rm --no-deps --entrypoint sh certbot -c \
    "rm -f /var/www/certbot/.well-known/acme-challenge/$TOKEN" >/dev/null
if [ -n "$FAILED" ]; then
    echo "ERROR: no llegaron a este servidor:$FAILED"
    echo "Revisar: registro A de cada dominio, NAT/port forward del puerto 80 publico y firewall."
    echo "Nota: esta prueba sale desde este mismo servidor; si el firewall no hace hairpin NAT"
    echo "puede fallar aunque desde internet funcione. Para saltearla: SKIP_PRECHECK=1"
    if [ "${SKIP_PRECHECK:-0}" != "1" ]; then
        exit 1
    fi
    echo "SKIP_PRECHECK=1, se continua igual."
fi

echo "== Pidiendo certificado para:$D_ARGS ${STAGING:+(STAGING)}"
# --cert-name fija la carpeta (live/$DOMAIN) aunque se agreguen o quiten dominios
# --expand permite sumar dominios nuevos al certificado existente
docker compose run --rm --no-deps --entrypoint certbot certbot certonly \
    --webroot -w /var/www/certbot \
    --cert-name "$DOMAIN" --expand \
    $D_ARGS \
    --email "$LE_EMAIL" \
    --agree-tos --no-eff-email --non-interactive \
    --rsa-key-size 4096 \
    $STAGING $FORCE

echo "== Recargando proxy"
docker compose exec proxy reload-certs

echo "Listo. Probar: https://$DOMAIN"
for a in $ALIASES; do
    echo "         y que https://$a redirija a https://$DOMAIN"
done
