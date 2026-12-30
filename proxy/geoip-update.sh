#!/bin/sh
# Arma /etc/nginx/geoip/geo.conf con la variable $geo_allowed (1 = pasa, 0 = bloqueado)
# a partir de los rangos por pais de ipdeny.com.
#
#   GEOIP_ALLOW_COUNTRIES  paises permitidos, codigo ISO, ej: "ar" o "ar uy cl".
#                          Vacio = GeoIP apagado (pasa todo el mundo).
#   GEOIP_ALLOW_IPS        IPs/rangos extra permitidos, ej: "203.0.113.7 198.51.100.0/24"
#   GEOIP_SOURCE_V4/_V6    de donde bajar las listas (por defecto ipdeny.com)
#   GEOIP_APPLE_RELAY      1 (por defecto) = sumar las IPs de salida del Relay privado
#                          de iCloud que Apple asigna a esos paises (salen por Cloudflare,
#                          Akamai, etc. y ipdeny las marca como de otro pais)
#
# Las listas bajadas se guardan en /var/lib/geoip (volumen). Si la descarga falla
# se usa la ultima buena; si no hay ninguna, NO se bloquea (falla abierto) para
# no dejar el sitio caido por un problema de descarga.
set -eu

OUT_DIR=/etc/nginx/geoip
OUT="$OUT_DIR/geo.conf"
CACHE=/var/lib/geoip
SRC4="${GEOIP_SOURCE_V4:-https://www.ipdeny.com/ipblocks/data/aggregated}"
SRC6="${GEOIP_SOURCE_V6:-https://www.ipdeny.com/ipv6/ipaddresses/aggregated}"
MIN="${GEOIP_MIN_RANGES:-50}"
APPLE="${GEOIP_APPLE_RELAY:-1}"
APPLE_URL="${GEOIP_APPLE_RELAY_URL:-https://mask-api.icloud.com/egress-ip-ranges.csv}"
COUNTRIES=$(printf '%s' "${GEOIP_ALLOW_COUNTRIES:-}" | tr 'A-Z,' 'a-z ')
COUNTRIES=$(echo $COUNTRIES)
EXTRA=$(printf '%s %s' "${GEOIP_ALLOW_IPS:-}" "${ADMIN_ALLOW_IPS:-}" | tr ',' ' ')

mkdir -p "$OUT_DIR" "$CACHE"
TMP=$(mktemp)
trap 'rm -f "$TMP" "$TMP".*' EXIT

write_open() {
    cat > "$TMP" <<CONF
# Generado por geoip-update. No editar a mano.
# GeoIP apagado: $1
geo \$geo_allowed {
    default 1;
}
CONF
    mv "$TMP" "$OUT"
    echo "geoip: apagado ($1)"
}

if [ -z "$COUNTRIES" ]; then
    write_open "GEOIP_ALLOW_COUNTRIES vacio"
    exit 0
fi

for ip in $EXTRA; do
    case "$ip" in
        *[!0-9a-fA-F.:/]*) echo "geoip: valor invalido en GEOIP_ALLOW_IPS: $ip" >&2; exit 1 ;;
    esac
done

# fetch <url> <archivo destino> <patron>: baja, valida y reemplaza el cache
fetch() {
    if curl -fsS --max-time 60 "$1" -o "$TMP.dl" 2>/dev/null; then
        n=$(grep -cE "$3" "$TMP.dl" || true)
        if [ "$n" -ge "$MIN" ]; then
            grep -E "$3" "$TMP.dl" > "$2"
            echo "geoip: $(basename "$2"): $n rangos"
            return 0
        fi
        echo "geoip: $(basename "$2"): lista sospechosa ($n rangos), se usa la anterior" >&2
    else
        echo "geoip: no se pudo bajar $1, se usa la anterior" >&2
    fi
    return 1
}

V4='^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+/[0-9]+$'
V6='^[0-9a-fA-F:]+/[0-9]+$'
for cc in $COUNTRIES; do
    case "$cc" in
        [a-z][a-z]) ;;
        *) echo "geoip: codigo de pais invalido: $cc" >&2; exit 1 ;;
    esac
    fetch "$SRC4/$cc-aggregated.zone" "$CACHE/$cc-v4.zone" "$V4" || true
    MIN_SAVED=$MIN; MIN=1
    fetch "$SRC6/$cc-aggregated.zone" "$CACHE/$cc-v6.zone" "$V6" || true
    MIN=$MIN_SAVED
    if [ ! -s "$CACHE/$cc-v4.zone" ]; then
        write_open "sin lista para '$cc' (ni descargada ni guardada)"
        exit 0
    fi
done

# Relay privado de iCloud: CSV "prefijo,PAIS,region,ciudad,"
if [ "$APPLE" = "1" ]; then
    if curl -fsS --max-time 120 "$APPLE_URL" -o "$TMP.apple" 2>/dev/null; then
        CCS=$(echo "$COUNTRIES" | tr 'a-z' 'A-Z')
        awk -F, -v ccs=" $CCS " 'index(ccs, " " $2 " ") && $1 ~ /^[0-9a-fA-F.:]+\/[0-9]+$/ {print $1}' "$TMP.apple" > "$TMP.relay" || true
        n=$(wc -l < "$TMP.relay")
        if [ "$n" -gt 0 ]; then
            mv "$TMP.relay" "$CACHE/apple-relay.zone"
            echo "geoip: relay de iCloud: $n rangos"
        else
            echo "geoip: relay de iCloud: lista vacia, se usa la anterior" >&2
        fi
    else
        echo "geoip: no se pudo bajar la lista del relay de iCloud, se usa la anterior" >&2
    fi
fi

{
    echo "# Generado por geoip-update el $(date -u '+%Y-%m-%d %H:%M UTC'). No editar a mano."
    echo "# Paises permitidos: $COUNTRIES"
    echo 'geo $geo_allowed {'
    echo '    default 0;'
    echo '    # red local, docker y loopback siempre pasan'
    for n in 127.0.0.0/8 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 ::1/128 fc00::/7 fe80::/10; do
        echo "    $n 1;"
    done
    if [ -n "$EXTRA" ]; then
        echo '    # GEOIP_ALLOW_IPS'
        for ip in $EXTRA; do echo "    $ip 1;"; done
    fi
    for cc in $COUNTRIES; do
        echo "    # $cc"
        sed 's/^/    /; s/$/ 1;/' "$CACHE/$cc-v4.zone"
        [ -s "$CACHE/$cc-v6.zone" ] && sed 's/^/    /; s/$/ 1;/' "$CACHE/$cc-v6.zone"
    done
    if [ "$APPLE" = "1" ] && [ -s "$CACHE/apple-relay.zone" ]; then
        echo "    # relay privado de iCloud ($COUNTRIES)"
        sed 's/^/    /; s/$/ 1;/' "$CACHE/apple-relay.zone"
    fi
    echo '}'
} > "$TMP"
mv "$TMP" "$OUT"
echo "geoip: activo, permitidos: $COUNTRIES"
