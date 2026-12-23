#!/bin/sh
# Genera /etc/nginx/conf.d/aliases.conf: los dominios de DOMAIN_ALIASES
# redirigen (301) al dominio principal DOMAIN, conservando la ruta.
set -eu

OUT=/etc/nginx/conf.d/aliases.conf
ALIASES=$(printf '%s' "${DOMAIN_ALIASES:-}" | tr ',' ' ')
ALIASES=$(echo $ALIASES)

if [ -z "$ALIASES" ]; then
    rm -f "$OUT"
    exit 0
fi

for a in $ALIASES; do
    case "$a" in
        *[!A-Za-z0-9.-]*|"")
            echo "domain-aliases: nombre invalido en DOMAIN_ALIASES: $a" >&2
            exit 1
            ;;
    esac
done

PORT="${HTTPS_PUBLIC_PORT:-443}"
if [ "$PORT" = "443" ]; then
    TARGET="https://${DOMAIN}"
else
    TARGET="https://${DOMAIN}:${PORT}"
fi

cat > "$OUT" <<CONF
# Generado al iniciar por 16-domain-aliases.sh. No editar a mano.
# Dominios secundarios -> ${DOMAIN}

server {
    listen 80;
    server_name ${ALIASES};

    location /.well-known/acme-challenge/ {
        root /var/www/certbot;
        default_type text/plain;
    }

    location / {
        return 301 ${TARGET}\$request_uri;
    }
}

server {
    listen 443 ssl;
    http2 on;
    server_name ${ALIASES};

    include /etc/nginx/ssl/current.conf;

    return 301 ${TARGET}\$request_uri;
}
CONF

echo "domain-aliases: ${ALIASES} -> ${TARGET}"
