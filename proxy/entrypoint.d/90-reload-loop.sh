#!/bin/sh
# Cada 6 horas vuelve a elegir certificado y recarga nginx,
# asi toma las renovaciones de certbot sin intervencion manual.
INTERVAL="${CERT_RELOAD_INTERVAL:-21600}"
(
    while sleep "$INTERVAL"; do
        /usr/local/bin/reload-certs || echo "reload-certs: fallo, se reintenta en el proximo ciclo"
    done
) &
