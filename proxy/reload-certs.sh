#!/bin/sh
# Vuelve a elegir certificado y recarga nginx sin cortar conexiones.
set -eu
/usr/local/bin/select-cert
nginx -t -q
nginx -s reload
echo "reload-certs: nginx recargado"
