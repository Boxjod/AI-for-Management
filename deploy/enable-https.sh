#!/usr/bin/env bash
set -euo pipefail
domain=pm.box2ai.com
certificate=/etc/letsencrypt/live/$domain/fullchain.pem
target=/www/server/panel/vhost/nginx/html_pm.box2ai.com.conf
template=/opt/ai4m-pm/current/deploy/pm.https.conf
if [[ -f "$certificate" ]] && openssl x509 -checkend 2592000 -noout -in "$certificate" >/dev/null \
    && cmp -s "$template" "$target"; then
    exit 0
fi
if [[ ! -f "$certificate" ]] || ! openssl x509 -checkend 2592000 -noout -in "$certificate" >/dev/null; then
    if ! dig @223.5.5.5 +short A "$domain" | grep -Fxq '8.134.90.171'; then
        echo 'Waiting for pm.box2ai.com A record -> 8.134.90.171'
        exit 0
    fi
    certbot certonly --webroot -w /www/wwwroot/$domain -d "$domain" \
        --cert-name "$domain" --non-interactive --agree-tos --register-unsafely-without-email
fi
if ! cmp -s "$template" "$target"; then
    cp -p "$target" "$target.before-https"
    install -m 644 "$template" "$target"
    if ! nginx -t; then
        cp -p "$target.before-https" "$target"
        exit 1
    fi
fi
nginx -t
nginx -s reload
