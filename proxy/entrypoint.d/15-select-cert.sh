#!/bin/sh
# Corre antes de arrancar nginx (lo ejecuta /docker-entrypoint.sh de la imagen oficial)
set -eu
/usr/local/bin/select-cert
