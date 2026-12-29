FROM nginx:1.27-alpine

RUN apk add --no-cache openssl curl

COPY templates/ /etc/nginx/templates/
COPY select-cert.sh /usr/local/bin/select-cert
COPY reload-certs.sh /usr/local/bin/reload-certs
COPY geoip-update.sh /usr/local/bin/geoip-update
COPY geo-blocked.html geo-blocked.json /etc/nginx/geoip-page/
COPY entrypoint.d/ /docker-entrypoint.d/

RUN chmod +x /usr/local/bin/select-cert /usr/local/bin/reload-certs /usr/local/bin/geoip-update /docker-entrypoint.d/*.sh \
    && rm -f /etc/nginx/conf.d/default.conf \
    && mkdir -p /etc/nginx/ssl /var/www/certbot

EXPOSE 80 443
