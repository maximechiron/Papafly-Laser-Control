#!/bin/bash
set -euo pipefail

if [[ ${1:-} == --serve ]]; then
    IFS= read -r PAPAFLY_PASSWORD < "${CREDENTIALS_DIRECTORY:?}/web-password"
    export PAPAFLY_PASSWORD
    exec /usr/bin/python3 app.py
fi

if ! command -v systemctl >/dev/null || [[ $(uname -s) != Linux || $EUID -eq 0 ]]; then
    printf '%s\n' 'Lance cet installateur dans ta session SSH du Raspberry Pi, avec ton compte habituel.' >&2
    exit 1
fi

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
account=$(id -un)
if [[ ! $project =~ ^/[a-zA-Z0-9._/-]+$ || ! -f $project/app.py ]]; then
    printf '%s\n' 'Lance le script depuis le dossier Papafly-Laser-Control sur le Pi.' >&2
    exit 1
fi

bind=${PAPAFLY_BIND:-0.0.0.0}
port=${PAPAFLY_PORT:-8080}
if ! /usr/bin/python3 - "$bind" "$port" <<'PYTHON'
import ipaddress
import re
import sys

bind, port = sys.argv[1:]
try:
    ipaddress.IPv4Address(bind)
    if not re.fullmatch(r"[1-9][0-9]{0,4}", port) or int(port) > 65535:
        raise ValueError
except ValueError:
    raise SystemExit("Adresse IPv4 ou port Papafly invalide.")
PYTHON
then
    exit 1
fi

secret=/etc/papafly/web-password
unit=/etc/systemd/system/papafly.service
sudo -v
sudo install -d -m 0700 /etc/papafly

if ! sudo test -s "$secret"; then
    read -rsp 'Choisis le mot de passe web (12 caractères minimum) : ' password
    printf '\n'
    if (( ${#password} < 12 )); then
        printf '%s\n' 'Mot de passe trop court. Relance le script.' >&2
        exit 1
    fi
    read -rsp 'Confirme le mot de passe web : ' confirmation
    printf '\n'
    if [[ $password != "$confirmation" ]]; then
        printf '%s\n' 'Les deux saisies diffèrent. Relance le script.' >&2
        exit 1
    fi
    printf '%s\n' "$password" | sudo install -m 0600 /dev/stdin "$secret"
    unset password confirmation
fi

sudo tee "$unit" >/dev/null <<UNIT
[Unit]
Description=Papafly Laser Control
Wants=network-online.target
After=network-online.target

[Service]
Type=exec
User=$account
WorkingDirectory=$project
ExecStart=/bin/bash $project/installer-service.sh --serve
Environment=PAPAFLY_BIND=$bind
Environment=PAPAFLY_PORT=$port
Environment=PYTHONUNBUFFERED=1
LoadCredential=web-password:$secret
NoNewPrivileges=yes
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
UNIT

sudo systemctl daemon-reload
sudo systemctl enable papafly.service
sudo systemctl restart papafly.service

if ! /usr/bin/python3 - "$bind" "$port" <<'PY'
import sys
import time
import urllib.error
import urllib.request

address, port = sys.argv[1:]
if address == "0.0.0.0":
    address = "127.0.0.1"
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
for attempt in range(10):
    try:
        opener.open(f"http://{address}:{port}/api/status", timeout=1)
    except urllib.error.HTTPError as error:
        if error.code == 401 and error.headers.get("WWW-Authenticate") == 'Basic realm="Papafly"':
            break
    except (OSError, urllib.error.URLError):
        pass
    time.sleep(.5)
else:
    raise SystemExit(1)
PY
then
    sudo journalctl -u papafly.service -n 15 --no-pager
    printf 'Papafly ne répond pas sur le port %s. Consulte les lignes ci-dessus.\n' "$port" >&2
    exit 1
fi

printf '%s\n' 'Papafly est actif et démarrera automatiquement avec le Pi.'
if [[ $bind == 0.0.0.0 ]]; then
    printf 'Depuis ton navigateur, ouvre http://%s.local:%s ou utilise l’adresse IP du Pi.\n' "$(hostname -s)" "$port"
else
    printf 'Depuis ton navigateur, ouvre http://%s:%s.\n' "$bind" "$port"
fi
printf '%s\n' 'Identifiant web : papafly.' 
