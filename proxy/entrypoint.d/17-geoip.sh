#!/bin/sh
# Genera la lista GeoIP antes de arrancar nginx (ver geoip-update).
/usr/local/bin/geoip-update || {
    echo "geoip: fallo la generacion, queda apagado" >&2
    mkdir -p /etc/nginx/geoip
    printf 'geo $geo_allowed {\n    default 1;\n}\n' > /etc/nginx/geoip/geo.conf
}
