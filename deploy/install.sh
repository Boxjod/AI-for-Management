#!/usr/bin/env bash
set -euo pipefail
release=${1:?Supply the extracted release directory}
[[ "$release" == /opt/ai4m-pm/releases/* && -f "$release/app.py" ]]
id ai4m >/dev/null 2>&1 || useradd --system --home-dir /var/lib/ai4m-pm --shell /sbin/nologin ai4m
install -d -o ai4m -g ai4m -m 700 /var/lib/ai4m-pm
[[ -s /var/lib/ai4m-pm/auth.json ]] || { echo 'Configure /var/lib/ai4m-pm/auth.json before deployment'; exit 1; }
install -d -m 755 /www/wwwroot/pm.box2ai.com
if [[ ! -d /opt/ai4m-pm/venv ]]; then
    python3.11 -m venv /opt/ai4m-pm/venv
fi
/opt/ai4m-pm/venv/bin/pip install -r "$release/deploy/requirements.txt"
[[ -e "$release/data" ]] || ln -s /var/lib/ai4m-pm "$release/data"
if [[ -L /opt/ai4m-pm/current ]]; then
    readlink -f /opt/ai4m-pm/current > /opt/ai4m-pm/previous-release.txt
fi
ln -sfn "$release" /opt/ai4m-pm/current
install -m 644 "$release/deploy/ai4m-pm.service" /etc/systemd/system/
install -m 644 "$release/deploy/ai4m-pm-https.service" /etc/systemd/system/
install -m 644 "$release/deploy/ai4m-pm-https.timer" /etc/systemd/system/
systemctl daemon-reload
systemctl enable ai4m-pm.service ai4m-pm-https.timer
systemctl restart ai4m-pm.service
# Verify the login guard before removing the old proxy-level authentication.
python3.11 - <<'PY'
import time
from urllib.request import urlopen
from urllib.error import HTTPError
for attempt in range(30):
    try:
        with urlopen('http://127.0.0.1:8765/login', timeout=2) as response:
            assert response.status == 200
        try:
            urlopen('http://127.0.0.1:8765/api/state', timeout=2)
        except HTTPError as exc:
            assert exc.code == 401
        else:
            raise RuntimeError('Workspace API is not protected')
        break
    except OSError:
        if attempt == 29:
            raise
        time.sleep(1)
PY
target=/www/server/panel/vhost/nginx/html_pm.box2ai.com.conf
[[ ! -f "$target" ]] || cp -p "$target" "$target.before-portal"
template="$release/deploy/pm.http.conf"
[[ ! -f /etc/letsencrypt/live/pm.box2ai.com/fullchain.pem ]] || template="$release/deploy/pm.https.conf"
install -m 644 "$template" "$target"
if ! nginx -t; then
    [[ ! -f "$target.before-portal" ]] || cp -p "$target.before-portal" "$target"
    exit 1
fi
nginx -s reload
systemctl start ai4m-pm-https.timer
systemctl start ai4m-pm-https.service
