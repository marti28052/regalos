#!/bin/sh
# Actualiza la lista GeoIP una vez por dia y recarga nginx si quedo valida.
[ -z "${GEOIP_ALLOW_COUNTRIES:-}" ] && exit 0
INTERVAL="${GEOIP_REFRESH_INTERVAL:-86400}"
(
    while sleep "$INTERVAL"; do
        cp /etc/nginx/geoip/geo.conf /tmp/geo.conf.bak
        if /usr/local/bin/geoip-update && nginx -t -q; then
            nginx -s reload
        else
            echo "geoip: la actualizacion fallo, se mantiene la lista anterior" >&2
            cp /tmp/geo.conf.bak /etc/nginx/geoip/geo.conf
        fi
    done
) &
