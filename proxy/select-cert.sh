#!/bin/sh
# Elige el certificado que usa nginx:
#   - Let's Encrypt si existe /etc/letsencrypt/live/$DOMAIN
#   - si no, uno autofirmado (se genera la primera vez)
# Escribe /etc/nginx/ssl/current.conf, que incluye el server 443.
set -eu

DOMAIN="${DOMAIN:-regalos.local}"
LE_DIR="/etc/letsencrypt/live/$DOMAIN"
SS_DIR="/etc/nginx/ssl/selfsigned/$DOMAIN"
OUT="/etc/nginx/ssl/current.conf"

mkdir -p /etc/nginx/ssl

if [ -s "$LE_DIR/fullchain.pem" ] && [ -s "$LE_DIR/privkey.pem" ]; then
    CERT="$LE_DIR/fullchain.pem"
    KEY="$LE_DIR/privkey.pem"
    echo "select-cert: usando certificado de Let's Encrypt para $DOMAIN"
else
    if [ ! -s "$SS_DIR/fullchain.pem" ] || [ ! -s "$SS_DIR/privkey.pem" ]; then
        mkdir -p "$SS_DIR"
        openssl req -x509 -nodes -newkey rsa:2048 -days 825 \
            -subj "/CN=$DOMAIN" \
            -addext "subjectAltName=DNS:$DOMAIN" \
            -keyout "$SS_DIR/privkey.pem" \
            -out "$SS_DIR/fullchain.pem" >/dev/null 2>&1
        chmod 600 "$SS_DIR/privkey.pem"
    fi
    CERT="$SS_DIR/fullchain.pem"
    KEY="$SS_DIR/privkey.pem"
    echo "select-cert: no hay certificado de Let's Encrypt para $DOMAIN, usando autofirmado"
fi

printf 'ssl_certificate %s;\nssl_certificate_key %s;\n' "$CERT" "$KEY" > "$OUT"
