#!/bin/sh
# Quien puede llegar al panel /admin: red privada (LAN, docker, VPN) y ADMIN_ALLOW_IPS.
# Desde cualquier otro lado el proxy responde 404. El backend vuelve a controlarlo.
set -eu
OUT=/etc/nginx/geoip/admin.conf
mkdir -p /etc/nginx/geoip
EXTRA=$(printf '%s' "${ADMIN_ALLOW_IPS:-}" | tr ',' ' ')
{
    echo "# Generado por 19-admin-acl.sh. No editar a mano."
    echo 'geo $admin_allowed {'
    echo '    default 0;'
    for n in 127.0.0.0/8 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 ::1/128 fc00::/7 fe80::/10; do
        echo "    $n 1;"
    done
    for ip in $EXTRA; do
        case "$ip" in
            *[!0-9a-fA-F.:/]*) echo "admin-acl: valor invalido en ADMIN_ALLOW_IPS: $ip" >&2; exit 1 ;;
        esac
        echo "    $ip 1;"
    done
    echo '}'
} > "$OUT"
echo "admin-acl: /admin habilitado para red privada${EXTRA:+ y $EXTRA}"
