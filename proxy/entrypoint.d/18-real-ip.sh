#!/bin/sh
# Si el proxy queda detras de otro balanceador (AWS ALB, Azure App Gateway,
# Cloudflare con nube naranja), la IP real del visitante viene en un header.
#   REAL_IP_FROM    rangos de ese balanceador, ej: "10.0.0.0/16" (vacio = somos el borde)
#   REAL_IP_HEADER  header con la IP real (por defecto X-Forwarded-For;
#                   con Cloudflare: CF-Connecting-IP)
# Asi GeoIP, los limites de intentos y los logs ven la IP del visitante.
set -eu
OUT=/etc/nginx/conf.d/real-ip.conf
FROM=$(printf '%s' "${REAL_IP_FROM:-}" | tr ',' ' ')
if [ -z "$(echo $FROM)" ]; then
    rm -f "$OUT"
    exit 0
fi
HEADER="${REAL_IP_HEADER:-X-Forwarded-For}"
case "$HEADER" in *[!A-Za-z0-9-]*) echo "real-ip: REAL_IP_HEADER invalido" >&2; exit 1 ;; esac
{
    echo "# Generado por 18-real-ip.sh. No editar a mano."
    for n in $FROM; do
        case "$n" in *[!0-9a-fA-F.:/]*) echo "real-ip: valor invalido: $n" >&2; exit 1 ;; esac
        echo "set_real_ip_from $n;"
    done
    echo "real_ip_header $HEADER;"
    echo "real_ip_recursive on;"
} > "$OUT"
echo "real-ip: confiando en $FROM (header $HEADER)"
